"""Find the club shaft in one view, frame by frame.

    uv run python lab/club.py <clip> <view> [--club-in 37] [--check out.jpg]

The shaft is a thin moving line that starts at the hands. For every frame this
looks along rays leaving the hands, scores how much each ray looks like a thin
line that is not part of the still background, then picks the path of angles
through the whole swing that is both strong and smooth.

Writes out/<clip>/<view>/club.json: per frame the angle (degrees, picture
coordinates, 0 = right, 90 = down), the visible length in pixels and a
strength score. Low strength means a guess carried over from nearby frames.
"""
import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
NA = 360
BONES = [
    ("head", "neck"), ("neck", "l_shoulder"), ("neck", "r_shoulder"),
    ("l_shoulder", "l_elbow"), ("l_elbow", "l_wrist"),
    ("r_shoulder", "r_elbow"), ("r_elbow", "r_wrist"),
    ("neck", "hip"), ("hip", "l_hip"), ("hip", "r_hip"),
    ("l_hip", "l_knee"), ("l_knee", "l_ankle"),
    ("r_hip", "r_knee"), ("r_knee", "r_ankle"),
    ("l_ankle", "l_heel"), ("l_ankle", "l_big_toe"),
    ("r_ankle", "r_heel"), ("r_ankle", "r_big_toe"),
]


def _stand_px(xy, idx):
    """Height in pixels matching measure.py, with segment-length floor for crouched/cropped clips."""
    P = lambda nm: xy[:, idx[nm]]
    heel = np.maximum(P("l_heel")[:, 1], P("r_heel")[:, 1])
    span = heel - P("head")[:, 1]
    stand = float(np.nanpercentile(span, 99)) if np.isfinite(span).any() else np.nan

    def seg_len(a, b):
        v = np.linalg.norm(P(a) - P(b), axis=1)
        return float(np.nanpercentile(v, 95)) if np.isfinite(v).any() else np.nan

    parts = [
        seg_len("head", "neck"),
        seg_len("neck", "hip"),
        float(np.nanmean([seg_len("l_hip", "l_knee"), seg_len("r_hip", "r_knee")])),
        float(np.nanmean([seg_len("l_knee", "l_ankle"), seg_len("r_knee", "r_ankle")])),
    ]
    seg_h = float(sum(parts)) if all(np.isfinite(x) for x in parts) else np.nan
    if (not np.isfinite(stand) or stand <= 0) or (np.isfinite(seg_h) and seg_h > 0 and stand < 0.78 * seg_h):
        if np.isfinite(seg_h) and seg_h > 0:
            stand = max(stand if np.isfinite(stand) else 0.0, 0.85 * seg_h)
    return stand


def _load_inputs(clip, view, out_dir):
    """Load skeleton points, metadata, and video path from points.npz + markers, or fall back to result.json."""
    npz_f = out_dir / "points.npz"
    res_f = out_dir / "result.json"
    m_f = ROOT / "markers" / f"{clip}.json"
    positions = []

    if npz_f.exists():
        d = np.load(npz_f, allow_pickle=True)
        names = [str(x) for x in d["names"]]
        xy = d["clean"].astype(float)
        width, height = [int(v) for v in d["size"]]
        video_path = ROOT / "clips" / clip / f"{view}.mp4"
        height_in = 70.0
        if m_f.exists():
            cfg = json.loads(m_f.read_text())
            height_in = float(cfg.get("height_in", 70.0))
            vpos = cfg.get("views", {}).get(view, {}).get("positions", {})
            positions = [{"p": p, "frame": int(f)} for p, f in vpos.items()]
        elif res_f.exists():
            r = json.loads(res_f.read_text())
            positions = r.get("positions", [])
        bones = list(BONES)
        return names, xy, width, height, video_path, height_in, None, bones, positions

    if not res_f.exists():
        sys.exit(f"Neither points.npz nor result.json found in {out_dir}")
    r = json.loads(res_f.read_text())
    c = r["clip"]
    names = r["points"]["names"]
    xy = np.array([[p if p else [np.nan, np.nan] for p in fr] for fr in r["points"]["xy"]], float)
    video_path = ROOT / c["video"]
    return (
        names, xy, int(c["width"]), int(c["height"]), video_path,
        None, float(c["inches_per_pixel"]), [tuple(b) for b in r["points"]["bones"]], r.get("positions", []),
    )


def _prep_frame(fr, scale, M_scaled, out_wh):
    g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
    if scale != 1:
        g = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    if M_scaled is not None:
        g = cv2.warpAffine(g, M_scaled, out_wh, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return g


def run(clip, view, club_in, check):
    out_dir = ROOT / "out" / clip / view
    names, xy_raw, vid_w, vid_h, video_path, height_in, ipp_fixed, bones, positions = _load_inputs(clip, view, out_dir)
    i = {n: k for k, n in enumerate(names)}
    scale = min(1.0, 960 / max(vid_w, vid_h))

    # Load camera stabilization if available so background subtraction and ray scoring run in stabilized coordinates
    cam_A = None
    cam_file = out_dir / "camera.json"
    if cam_file.exists():
        A = np.array(json.loads(cam_file.read_text())["matrix"], float)
        if len(A) > 0:
            cam_A = A

    # Pass 1: stream video to sample up to 60 evenly spaced frames for median background and get exact frame count
    cap = cv2.VideoCapture(str(video_path))
    samples = []
    n_vid = 0
    H = W = 0
    try:
        if not cap.isOpened():
            sys.exit(f"Could not open video: {video_path}")
        total_est = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        n_est = min(total_est, len(xy_raw)) if total_est > 0 else len(xy_raw)
        step = max(1, n_est // 60)
        limit = len(xy_raw)
        while n_vid < limit:
            want = (n_vid % step == 0) and (len(samples) < 60)
            if want:
                ok, fr = cap.read()
                if not ok:
                    break
                g0 = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
                if scale != 1:
                    g0 = cv2.resize(g0, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                H, W = g0.shape
                if cam_A is not None:
                    M_s = cam_A[min(n_vid, len(cam_A) - 1)].copy()
                    M_s[:, 2] *= scale
                    g0 = cv2.warpAffine(g0, M_s, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                samples.append(g0)
            else:
                if not cap.grab():
                    break
            n_vid += 1
    finally:
        cap.release()

    n = min(n_vid, len(xy_raw))
    if n == 0 or not samples:
        sys.exit(f"Video has no readable frames: {video_path}")

    bg = np.median(samples, axis=0).astype(np.float32)
    del samples

    xy_full = xy_raw[:n].copy()
    if cam_A is not None:
        A_n = cam_A[:n] if len(cam_A) >= n else np.concatenate([cam_A, np.repeat(cam_A[-1:], n - len(cam_A), axis=0)], axis=0)
        xy_full = np.einsum("fab,fjb->fja", A_n[:, :, :2], xy_full) + A_n[:, None, :, 2]
        cam_A_n = A_n
    else:
        cam_A_n = None

    if ipp_fixed is not None:
        in_per_px = ipp_fixed
    else:
        stand = _stand_px(xy_full, i)
        if not np.isfinite(stand) or stand <= 0:
            stand = float(vid_h) * 0.6
        in_per_px = height_in / stand

    xy = xy_full * scale
    L = club_in / in_per_px * scale  # club length in these pixels

    # hands: a little past the wrists along the forearms
    hands = np.zeros((n, 2))
    for s in ("l_", "r_"):
        w, e = xy[:, i[s + "wrist"]], xy[:, i[s + "elbow"]]
        d = w - e
        d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-6)
        hands += (w + d * 0.035 * L) / 2
    for k in range(2):
        col = hands[:, k]
        bad = np.isnan(col)
        if bad.any() and not bad.all():
            col[bad] = np.interp(np.flatnonzero(bad), np.flatnonzero(~bad), col[~bad])
        elif bad.all():
            col[:] = 0.0

    speed = np.convolve(np.linalg.norm(np.diff(hands, axis=0, prepend=hands[:1]), axis=1), np.ones(min(5, n)) / min(5, n), mode="same")
    fast = speed > 0.35 * np.percentile(speed, 99)
    ang = np.deg2rad(np.arange(NA) * 360.0 / NA)
    ca, sa = np.cos(ang), np.sin(ang)
    rs = np.linspace(0.12 * L, 1.0 * L, 56)
    off = max(3.0, 0.02 * L)  # how far to the side "not the shaft" is
    score = np.zeros((n, NA), np.float32)
    reach = np.zeros((n, NA), np.float32)

    check_need = {min(int(p["frame"]), n - 1) for p in positions} if check else set()
    check_frames = {}

    # Pass 2: stream frame-by-frame to score shaft rays without holding the full clip in RAM
    cap = cv2.VideoCapture(str(video_path))
    try:
        if not cap.isOpened():
            sys.exit(f"Could not open video: {video_path}")
        for f in range(n):
            ok, fr = cap.read()
            if not ok:
                n = f
                score, reach, hands = score[:n], reach[:n], hands[:n]
                break
            M_s = None
            if cam_A_n is not None:
                M_s = cam_A_n[f].copy()
                M_s[:, 2] *= scale
            g_u8 = _prep_frame(fr, scale, M_s, (W, H))
            if f in check_need:
                check_frames[f] = g_u8
            g = g_u8.astype(np.float32)
            # the shaft shows up against the background, and as a thin line in the frame itself
            d = cv2.GaussianBlur(np.abs(g - bg), (0, 0), 1.0)
            hx, hy = hands[f]
            px = hx + np.outer(ca, rs)
            py = hy + np.outer(sa, rs)

            def samp(img, dx, dy):
                return cv2.remap(img, (px + dx[:, None]).astype(np.float32), (py + dy[:, None]).astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)

            mid = samp(d, 0 * ca, 0 * sa)
            lft = samp(d, -sa * off, ca * off)
            rgt = samp(d, sa * off, -ca * off)
            ridge = np.clip(mid - np.maximum(lft, rgt), 0, None)   # brighter than both sides
            gm = samp(g, 0 * ca, 0 * sa)
            gl = samp(g, -sa * off, ca * off)
            gr = samp(g, sa * off, -ca * off)
            thin = np.minimum(np.abs(gm - gl), np.abs(gm - gr)) * (np.sign(gm - gl) == np.sign(gm - gr))
            resp = ridge + 0.5 * thin
            # the body is not the club: blank out arms, legs, trunk and head
            mask = np.zeros((H, W), np.uint8)
            th = max(4, int(0.11 * L))
            P = lambda nm: (int(xy[f, i[nm], 0]), int(xy[f, i[nm], 1])) if not np.isnan(xy[f, i[nm], 0]) else None
            for a_, b_ in bones:
                # through the hitting area the shaft crosses in front of the legs, so they are left unmasked while the
                # hands are moving fast. When the golfer is still (address) a leg edge can pass for a shaft, so it stays masked.
                if fast[f] and any(w in a_ + b_ for w in ("knee", "ankle", "heel", "toe")):
                    continue
                pa, pb = P(a_), P(b_)
                if pa and pb:
                    cv2.line(mask, pa, pb, 255, th if "wrist" not in (a_ + b_) else int(th * 0.8))
            quad = [P(nm) for nm in ("l_shoulder", "r_shoulder", "r_hip", "l_hip")]
            if all(quad):
                cv2.fillPoly(mask, [np.array(quad, np.int32)], 255)
                cv2.polylines(mask, [np.array(quad, np.int32)], True, 255, th)
            if P("head") and P("neck"):
                hc = ((P("head")[0] + P("neck")[0]) // 2, (P("head")[1] + P("neck")[1]) // 2)
                cv2.circle(mask, hc, int(0.16 * L), 255, -1)
            body = samp(mask.astype(np.float32), 0 * ca, 0 * sa) > 0
            resp = resp * ~body
            inside = (px >= 0) & (px < W) & (py >= 0) & (py < H)
            on = (resp > 6) & inside
            # a real shaft is continuous: count the samples that light up, favour the near two thirds
            near = rs < 0.7 * L
            score[f] = (np.minimum(resp, 40) * on)[:, near].mean(axis=1) + 0.5 * (np.minimum(resp, 40) * on).mean(axis=1)
            # visible length: the farthest lit sample in a mostly lit run
            cum = np.cumsum(on, axis=1) / (np.arange(len(rs)) + 1)
            good = on & (cum > 0.5)
            idx = np.where(good.any(axis=1), len(rs) - 1 - np.argmax(good[:, ::-1], axis=1), 0)
            reach[f] = rs[idx]
    finally:
        cap.release()

    if n == 0:
        sys.exit(f"No frames processed for {video_path}")

    # smooth in angle a touch, then the best smooth path through time (wraps around the circle)
    k = np.array([0.25, 0.5, 0.25], np.float32)
    score = sum(np.roll(score, s, axis=1) * w for s, w in zip((-1, 0, 1), k))
    span = 30
    shifts = np.arange(-span, span + 1)
    pen = 0.012 * shifts.astype(np.float32) ** 2
    best = score[0].copy()
    back = np.zeros((n, NA), np.int16)
    for f in range(1, n):
        cand = np.stack([np.roll(best, s) - p for s, p in zip(shifts, pen)])
        arg = cand.argmax(axis=0)
        best = cand.max(axis=0) + score[f]
        back[f] = shifts[arg]
    path = np.zeros(n, int)
    path[-1] = int(best.argmax())
    for f in range(n - 1, 0, -1):
        path[f - 1] = (path[f] - back[f, path[f]]) % NA

    strength = score[np.arange(n), path]
    length = reach[np.arange(n), path]
    # sub-degree parabolic peak refinement around path[f], then unwrap so the angle does not jump at 360
    s_prev = score[np.arange(n), (path - 1) % NA]
    s_curr = score[np.arange(n), path]
    s_next = score[np.arange(n), (path + 1) % NA]
    denom = s_prev - 2.0 * s_curr + s_next
    delta = np.where(
        (denom < -1e-6) & (s_curr >= s_prev) & (s_curr >= s_next),
        0.5 * (s_prev - s_next) / np.where(np.abs(denom) > 1e-6, denom, 1.0),
        0.0,
    )
    delta = np.clip(delta, -0.5, 0.5)
    a = np.rad2deg(np.unwrap(np.deg2rad((path + delta) * 360.0 / NA)))
    out = {
        "clip": clip, "view": view, "club_in": club_in,
        "stabilized": bool(cam_A_n is not None),
        "inches_per_pixel": round(float(in_per_px), 4),
        "angle_deg": np.round(a, 1).tolist(),
        "visible_px": np.round(length / scale, 1).tolist(),
        "strength": np.round(strength, 2).tolist(),
        "hands_px": np.round(hands / scale, 1).tolist(),
    }
    (out_dir / "club.json").write_text(json.dumps(out, separators=(",", ":")))
    print(view, "frames", n, "median strength %.1f" % np.median(strength), "weak frames (<3):", int((strength < 3).sum()))

    if check and positions:
        tiles = []
        for p in positions:
            f = min(int(p["frame"]), n - 1)
            if f not in check_frames:
                continue
            img = cv2.cvtColor(check_frames[f], cv2.COLOR_GRAY2BGR)
            hx, hy = hands[f]
            t = np.deg2rad(a[f])
            ex, ey = hx + np.cos(t) * L, hy + np.sin(t) * L
            cv2.line(img, (int(hx), int(hy)), (int(ex), int(ey)), (0, 220, 255), 2)
            cv2.circle(img, (int(hx), int(hy)), 5, (0, 0, 255), -1)
            x0, y0 = int(max(0, hx - 1.25 * L)), int(max(0, hy - 1.25 * L))
            x1, y1 = int(min(W, hx + 1.25 * L)), int(min(H, hy + 1.25 * L))
            crop = img[y0:y1, x0:x1]
            if crop.size == 0:
                crop = np.zeros((300, 300, 3), np.uint8)
            else:
                crop = cv2.resize(crop, (300, 300))
            cv2.putText(crop, "%s f%d s%.0f" % (p["p"], f, strength[f]), (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
            tiles.append(crop)
        if tiles:
            cols = min(5, len(tiles))
            rows_list = []
            for r0 in range(0, len(tiles), cols):
                chunk = tiles[r0:r0 + cols]
                while len(chunk) < cols:
                    chunk.append(np.zeros((300, 300, 3), np.uint8))
                rows_list.append(np.hstack(chunk))
            sheet = np.vstack(rows_list)
            cv2.imwrite(check, sheet)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("clip")
    ap.add_argument("view")
    ap.add_argument("--club-in", type=float, default=37)
    ap.add_argument("--check")
    a = ap.parse_args()
    run(a.clip, a.view, a.club_in, a.check)
