"""Measure how the camera moved during a clip, so hand-held shake can be taken out.

    uv run python lab/stabilize.py markers/<clip>.json [--check] [--background-only]

The golf ball is the reference: the ball is followed from the
start of the clip until it is hit, and the picture is shifted so the ball stays
exactly where it was at address. After the hit there is no ball, so fixed
points on the ground and trees carry the correction on from the ball's last
position. The same fixed points are used on their own only if no ball is found
(or when --background-only is passed).

Writes out/<clip>/<view>/camera.json: for every frame a 2x3 matrix that moves
a point in that frame to where it would be had the camera not moved since
address. lab/measure.py and lab/fuse3d.py use it when it is there.
"""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from scipy.ndimage import median_filter

ROOT = Path(__file__).resolve().parent.parent


def _safe_medfilt(x, k):
    n = len(x)
    w = min(k, n if n % 2 == 1 else max(1, n - 1))
    return median_filter(x, size=w, mode="nearest") if w >= 3 else x.copy()


def _estimate_ipp(out_dir, xy, I, height_in):
    res_f = out_dir / "result.json"
    if res_f.exists():
        return float(json.loads(res_f.read_text())["clip"]["inches_per_pixel"])
    cj = out_dir / "club.json"
    if cj.exists():
        c = json.loads(cj.read_text())
        if c.get("inches_per_pixel"):
            return float(c["inches_per_pixel"])
    heel = np.maximum(xy[:, I["l_heel"], 1], xy[:, I["r_heel"], 1])
    span = heel - xy[:, I["head"], 1]
    stand_px = float(np.nanpercentile(span, 99)) if np.isfinite(span).any() else np.nan
    if not np.isfinite(stand_px) or stand_px <= 0:
        return None
    return float(height_in) / stand_px


def find_ball(out_dir, frames, s, f1, f7, body_px, later=(), ipp=None):
    """Follow the golf ball from the first frame until it is hit. Returns (track[frame] = x, y in these pixels, first frame, last frame) or None.

    The ball is the small bright blob nearest the clubhead at address (lab/club.py says where the clubhead is)."""
    cj = out_dir / "club.json"
    if not cj.exists():
        return None
    c = json.loads(cj.read_text())
    if ipp is None:
        res_f = out_dir / "result.json"
        if res_f.exists():
            ipp = float(json.loads(res_f.read_text())["clip"]["inches_per_pixel"])
        elif c.get("inches_per_pixel"):
            ipp = float(c["inches_per_pixel"])
        else:
            return None
    L = c["club_in"] / ipp * s
    r = max(2.0, 0.84 / ipp * s)          # ball radius here
    hx, hy = np.array(c["hands_px"][f1]) * s
    a = np.deg2rad(c["angle_deg"][f1])
    head = np.array([hx + np.cos(a) * L, hy + np.sin(a) * L])

    def blobs(img, centre, reach):
        x0, y0 = int(max(0, centre[0] - reach)), int(max(0, centre[1] - reach))
        patch = img[y0:int(centre[1] + reach), x0:int(centre[0] + reach)].astype(np.float32)
        if patch.size == 0:
            return []
        top = cv2.morphologyEx(patch, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(6 * r) | 1, int(6 * r) | 1)))
        out = []
        # a few cut-offs: at the lowest one the ball can be joined to the clubhead resting beside it
        for share in (0.5, 0.7, 0.85):
            thr = max(25.0, share * float(top.max()))
            num, lab, st, cen = cv2.connectedComponentsWithStats((top > thr).astype(np.uint8))
            for k in range(1, num):
                w_, h_, area = st[k, 2], st[k, 3], st[k, 4]
                if 0.3 * np.pi * r * r < area < 4 * np.pi * r * r and max(w_, h_) < 4.5 * r and 0.5 < w_ / max(h_, 1) < 2:
                    ys, xs = np.nonzero(lab == k)
                    wgt = top[ys, xs]
                    q = np.array([x0 + (xs * wgt).sum() / wgt.sum(), y0 + (ys * wgt).sum() / wgt.sum()])
                    out.append(q)
            if out:
                break
        return out

    # at address the clubhead can sit against the ball and hide its shape, so if it is not found there,
    # look again a little later in the backswing once the club has moved away
    f0 = cand = None
    for f0 in (f1,) + tuple(later):
        cand = blobs(frames[f0], head, 0.3 * L)
        if cand:
            break
    if not cand:
        return None
    start = min(cand, key=lambda q: np.linalg.norm(q - head))
    n = len(frames)
    track = np.full((n, 2), np.nan)
    track[f0] = start

    def walk(order):
        prev, last = start.copy(), f0
        for f in order:
            cs = blobs(frames[f], prev, 3.5 * r)
            cs = [q for q in cs if np.linalg.norm(q - prev) < 1.5 * r]
            if not cs:
                if abs(f - last) > 12:
                    break
                continue
            prev = min(cs, key=lambda q: np.linalg.norm(q - prev))
            track[f] = prev
            last = f
        return last

    first = walk(range(f0 - 1, -1, -1))
    last = walk(range(f0 + 1, min(n, f7 + 1)))
    seen = ~np.isnan(track[:, 0])
    if seen[first: last + 1].sum() < 0.5 * (last + 1 - first):
        return None
    for k in range(2):   # short gaps, e.g. the clubhead passing in front
        col = track[first: last + 1, k]
        bad = np.isnan(col)
        col[bad] = np.interp(np.flatnonzero(bad), np.flatnonzero(~bad), col[~bad])
    print("   ball seen in %d of %d frames from frame %d up to the hit" % (seen[first: last + 1].sum(), last + 1 - first, first))
    return track, first, last


def run(marker_file, check=False, background_only=False):
    cfg = json.loads(Path(marker_file).read_text())
    clip = cfg["clip"]
    for view, vcfg in cfg["views"].items():
        out_dir = ROOT / "out" / clip / view
        d = np.load(out_dir / "points.npz", allow_pickle=True)
        names = [str(n) for n in d["names"]]
        I = {n: i for i, n in enumerate(names)}
        xy = d["clean"]
        W, H = [int(v) for v in d["size"]]
        s = min(1.0, 960 / max(W, H))
        video_path = ROOT / "clips" / clip / f"{view}.mp4"
        cap = cv2.VideoCapture(str(video_path))
        frames = []
        try:
            if not cap.isOpened():
                print(view, f"could not open video: {video_path}; skipped")
                continue
            while True:
                ok, fr = cap.read()
                if not ok:
                    break
                g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
                frames.append(cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s != 1 else g)
        finally:
            cap.release()
        if len(frames) == 0:
            print(view, f"video has no readable frames: {video_path}; skipped")
            continue
        n = min(len(frames), len(xy))
        if n == 0:
            print(view, "no tracked frames to stabilize; skipped")
            continue
        f1 = min(vcfg["positions"]["P1"], n - 1)
        h, w = frames[0].shape

        # where the golfer ever is (plus room for the arms and club near the body), and the sky above his head
        pts = xy[:n].reshape(-1, 2) * s
        pts = pts[~np.isnan(pts).any(axis=1)]
        if len(pts) == 0:
            print(view, "no valid skeleton points; skipped")
            continue
        x0, y0 = np.percentile(pts, 1, axis=0)
        x1, y1 = np.percentile(pts, 99, axis=0)
        padx, pady = 0.35 * (x1 - x0) + 0.25 * (y1 - y0), 0.12 * (y1 - y0)
        mask = np.full((h, w), 255, np.uint8)
        mask[max(0, int(y0 - pady)):int(y1 + pady), max(0, int(x0 - padx)):int(x1 + padx)] = 0
        head_y = np.nanmin(xy[f1, :, 1]) * s
        if np.isfinite(head_y):
            mask[:max(0, int(head_y - 0.25 * (y1 - y0))), :] = 0     # clouds drift; leave the sky out

        ref = frames[f1]
        p0 = cv2.goodFeaturesToTrack(ref, 900, 0.005, 9, mask=mask, blockSize=7)
        if p0 is None or len(p0) < 12:
            print(view, "not enough fixed detail to follow the camera; skipped")
            continue
        lk = dict(winSize=(31, 31), maxLevel=4, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))
        mats = np.tile(np.array([[1, 0, 0], [0, 1, 0]], float), (n, 1, 1))
        inl = np.zeros(n, int)

        def follow(order):
            guess = p0.copy()
            for f in order:
                p1, st, _ = cv2.calcOpticalFlowPyrLK(ref, frames[f], p0, guess.copy(), flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
                back, st2, _ = cv2.calcOpticalFlowPyrLK(frames[f], ref, p1, p0.copy(), flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
                good = (st.ravel() == 1) & (st2.ravel() == 1) & (np.linalg.norm((back - p0).reshape(-1, 2), axis=1) < 1.0)
                if good.sum() < 10:
                    continue
                A, keep = cv2.estimateAffinePartial2D(p1[good], p0[good], method=cv2.RANSAC, ransacReprojThreshold=1.5)
                if A is None:
                    continue
                mats[f] = A
                inl[f] = int(keep.sum())
                # start the next frame's search from where this camera position puts every point
                Ai = cv2.invertAffineTransform(A)
                guess = (p0.reshape(-1, 2) @ Ai[:, :2].T + Ai[:, 2]).reshape(-1, 1, 2).astype(np.float32)

        follow(range(f1, n))
        follow(range(f1, -1, -1))
        # a light median over time knocks out one-frame slips
        for a in range(2):
            for b in range(3):
                mats[:, a, b] = _safe_medfilt(mats[:, a, b], 5)
        mats[:, :, 2] /= s   # back to full-size pixels

        # anchor the background transform at f1 so address has exact identity (zero shift, zoom=1, tilt=0)
        R1 = mats[f1, :, :2]
        if abs(float(np.linalg.det(R1))) > 1e-6:
            R1_inv = np.linalg.inv(R1)
            t1 = mats[f1, :, 2].copy()
            mats[:, :, :2] = np.einsum("ab,fbc->fac", R1_inv, mats[:, :, :2])
            mats[:, :, 2] = np.einsum("ab,fb->fa", R1_inv, mats[:, :, 2] - t1[None, :])

        # --- the golf ball is the reference: hold it still while keeping background tilt/zoom. ---
        # Background points carry on smoothly before the ball is seen and after it is hit.
        ball = None
        if not background_only:
            ipp = _estimate_ipp(out_dir, xy, I, cfg.get("height_in", 70.0))
            ball = find_ball(out_dir, frames, s, f1, vcfg["positions"]["P7"],
                             float(np.nanpercentile(pts[:, 1], 99) - np.nanpercentile(pts[:, 1], 1)),
                             later=[vcfg["positions"][p] for p in ("P2", "P3") if p in vcfg["positions"]],
                             ipp=ipp)
        ball_info = None
        if ball is not None:
            track, first, last = ball                # scaled pixels, good from first to last
            R = mats[:, :, :2]                       # preserve background rotation (tilt) and zoom
            t_bg = mats[:, :, 2].copy()              # background translation in full-size pixels
            b_ref_idx = max(first, min(f1, last))
            b0 = track[b_ref_idx] / s                # the ball where it was first seen clearly
            t_ball = np.zeros((n, 2))
            t_ball[first:last + 1] = b0[None, :] - np.einsum("fab,fb->fa", R[first:last + 1], track[first:last + 1] / s)
            t_ball[last + 1:] = t_ball[last] + (t_bg[last + 1:] - t_bg[last])
            t_ball[:first] = t_ball[first] + (t_bg[:first] - t_bg[first])
            delta = t_ball - t_bg
            agree = float(np.abs(delta[first:last + 1] - delta[b_ref_idx]).max())
            for k in range(2):
                delta[:, k] = _safe_medfilt(delta[:, k], 11)   # drops short blips, e.g. the clubhead touching the ball
            t_comb = t_bg + delta
            # anchor at f1 (where R[f1] == I) so mats[f1] @ b0 == b0 and address has zero shift
            zero = (R[f1] @ b0 + t_comb[f1]) - b0
            b0 = b0 - zero                           # where the ball sat at address
            mats[:, :, 2] = t_comb - zero
            ball_info = {"at_address_px": [round(float(v), 1) for v in b0], "followed_from_frame": int(first), "followed_to_frame": int(last),
                         "largest_gap_to_background_px": round(float(agree), 1)}
            print("   ball at address (%.0f, %.0f), followed to frame %d; ball and background differ by at most %.1f px" % (b0[0], b0[1], last, agree))
        elif background_only:
            print("   background-only mode; using the background points")
        else:
            print("   ball not found; using the background points")

        # how far that moved the golfer's spot in the picture
        c = np.nanmean(xy[f1], axis=0)
        moved = np.array([m[:, :2] @ c + m[:, 2] - c for m in mats])   # correction applied at the golfer, px
        zoom = np.sqrt(np.abs(np.linalg.det(mats[:, :, :2])))
        tilt = np.degrees(np.arctan2(mats[:, 1, 0], mats[:, 0, 0]))
        pos = vcfg["positions"]
        out = {
            "clip": clip, "view": view, "reference_frame": f1, "points_followed": int(len(p0)),
            "reference": "golf ball" if ball_info else "background points", "ball": ball_info,
            "matrix": np.round(mats, 5).tolist(), "inliers": inl.tolist(),
            "summary": {
                "max_shift_px": round(float(np.abs(moved).max()), 1),
                "shift_px_at": {p: [round(float(v), 1) for v in moved[min(f, n - 1)]] for p, f in pos.items()},
                "zoom_range": [round(float(zoom.min()), 4), round(float(zoom.max()), 4)],
                "tilt_deg_range": [round(float(tilt.min()), 2), round(float(tilt.max()), 2)],
                "weak_frames": int((inl < 25).sum()),
            },
        }
        (out_dir / "camera.json").write_text(json.dumps(out, separators=(",", ":")))
        print(view, "followed", len(p0), "points; median kept %d; weak frames %d" % (np.median(inl), (inl < 25).sum()))
        print("   camera shift at the golfer, px (x right, y down):", " ".join("%s %+.0f/%+.0f" % (p, *moved[min(f, n - 1)]) for p, f in pos.items()))
        print("   zoom %.3f to %.3f, tilt %.2f to %.2f deg" % (zoom.min(), zoom.max(), tilt.min(), tilt.max()))

        if check:
            # address frame next to the impact frame, raw and corrected, with fixed points marked
            f7 = min(pos["P7"], n - 1)
            M = mats[f7].copy(); M[:, 2] *= s
            if ball is not None and not np.isnan(ball[0][f1]).any():
                bx, by = (ball[0][f1]).astype(int)
                cv2.circle(ref, (bx, by), 12, 255, 2)
            fixed = cv2.warpAffine(frames[f7], M, (w, h))
            row = []
            for img, label in ((ref, "address"), (frames[f7], "impact, as filmed"), (fixed, "impact, corrected")):
                im = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
                for q in p0.reshape(-1, 2)[::6]:
                    cv2.circle(im, (int(q[0]), int(q[1])), 5, (0, 220, 255), 1)
                cv2.putText(im, label, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
                row.append(im)
            cv2.imwrite(str(out_dir / "camera-check.jpg"), np.hstack(row))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Measure and remove camera movement in a swing clip.")
    ap.add_argument("marker_file")
    ap.add_argument("--check", action="store_true", help="write camera-check.jpg side-by-side image")
    ap.add_argument("--background-only", action="store_true", help="use background optical flow only, skip ball tracking")
    args = ap.parse_args()
    run(args.marker_file, check=args.check, background_only=args.background_only)
