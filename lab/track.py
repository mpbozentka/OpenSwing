"""Step 1: skeleton tracking on one video.

Usage: uv run python lab/track.py <video> <out_dir> [--mode performance]

Finds the golfer's 26 body points (with feet) in every frame with RTMPose,
then cleans them: weak points are dropped, short gaps filled, and the path smoothed.
Saves raw + cleaned points, a tracking report, and an overlay video.
Nothing here knows any published answer.
"""
import argparse, json, sys, time
from pathlib import Path
import cv2, numpy as np
from scipy.signal import savgol_filter
from rtmlib import BodyWithFeet

NAMES = ["nose","l_eye","r_eye","l_ear","r_ear","l_shoulder","r_shoulder","l_elbow","r_elbow",
         "l_wrist","r_wrist","l_hip","r_hip","l_knee","r_knee","l_ankle","r_ankle",
         "head","neck","hip","l_big_toe","r_big_toe","l_small_toe","r_small_toe","l_heel","r_heel"]
IDX = {n: i for i, n in enumerate(NAMES)}
BONES = [("head","neck"),("neck","l_shoulder"),("neck","r_shoulder"),("l_shoulder","l_elbow"),
         ("l_elbow","l_wrist"),("r_shoulder","r_elbow"),("r_elbow","r_wrist"),("neck","hip"),
         ("hip","l_hip"),("hip","r_hip"),("l_hip","l_knee"),("l_knee","l_ankle"),("r_hip","r_knee"),
         ("r_knee","r_ankle"),("l_ankle","l_heel"),("l_ankle","l_big_toe"),("r_ankle","r_heel"),
         ("r_ankle","r_big_toe")]
ARMS = ["l_shoulder","r_shoulder","l_elbow","r_elbow","l_wrist","r_wrist"]
YELLOW = (24, 197, 245)  # chrome yellow #F5C518 in BGR
CONF = 0.35      # below this a point is treated as not seen
MAX_GAP = 8      # frames; longer gaps are left empty rather than invented
JUMP = 0.12      # a point that jumps more than this (x body height) in one frame is a glitch


def clean(xy, sc, body_h):
    """xy: (T,K,2) raw, sc: (T,K). Returns cleaned xy, state (0 seen, 1 filled, 2 missing)."""
    T, K, _ = xy.shape
    out = xy.astype(float).copy()
    state = np.zeros((T, K), np.uint8)
    if T == 0:
        return out, state
    t = np.arange(T)
    for k in range(K):
        ok = (sc[:, k] >= CONF) & np.isfinite(out[:, k]).all(axis=1)
        # glitch rejection: compare with a running median of the seen points
        if ok.sum() > 9:
            med = np.stack([np.interp(t, t[ok], out[ok, k, d]) for d in range(2)], 1)
            from scipy.ndimage import median_filter
            medf = np.stack([median_filter(med[:, d], size=9, mode="nearest") for d in range(2)], 1)
            ok &= np.linalg.norm(out[:, k] - medf, axis=1) < JUMP * body_h
        if ok.sum() < 5:
            out[:, k] = np.nan; state[:, k] = 2; continue
        seen = t[ok]
        for d in range(2):
            out[:, k, d] = np.interp(t, seen, out[ok, k, d])
        # how far is each frame from the nearest seen frame
        prev = np.maximum.accumulate(np.where(ok, t, -10**6))
        nxt = np.minimum.accumulate(np.where(ok, t, 10**6)[::-1])[::-1]
        gap = nxt - prev - 1
        state[~ok, k] = np.where(gap[~ok] <= MAX_GAP, 1, 2)
        win = min(7, T if T % 2 == 1 else T - 1)
        if win >= 5:
            for d in range(2):
                out[:, k, d] = savgol_filter(out[:, k, d], win, 2, mode="nearest")
        out[state[:, k] == 2, k] = np.nan
    return out, state


def draw(frame, pts, state, scale):
    th = max(2, int(3 * scale))
    for a, b in BONES:
        i, j = IDX[a], IDX[b]
        if state[i] == 2 or state[j] == 2: continue
        cv2.line(frame, tuple(int(v) for v in pts[i]), tuple(int(v) for v in pts[j]), YELLOW, th, cv2.LINE_AA)
    for n in ["l_shoulder","r_shoulder","l_elbow","r_elbow","l_wrist","r_wrist","l_hip","r_hip",
              "l_knee","r_knee","l_ankle","r_ankle"]:
        i = IDX[n]
        if state[i] == 2: continue
        c = tuple(int(v) for v in pts[i])
        cv2.circle(frame, c, int(6 * scale), (20, 20, 20), -1, cv2.LINE_AA)
        # white ring = seen, orange ring = filled in
        cv2.circle(frame, c, int(6 * scale), (255, 255, 255) if state[i] == 0 else (40, 140, 255), th, cv2.LINE_AA)
    if state[IDX["head"]] != 2 and state[IDX["neck"]] != 2:
        h, n = pts[IDX["head"]], pts[IDX["neck"]]
        cv2.circle(frame, tuple(int(v) for v in (h + n) / 2 + (h - n) * 0.15), int(np.linalg.norm(h - n) * 0.55), YELLOW, th, cv2.LINE_AA)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video"); ap.add_argument("out")
    ap.add_argument("--mode", default="performance")
    ap.add_argument("--device", default="cpu", help="inference device (cpu, mps, cuda)")
    ap.add_argument("--overlay", action="store_true", help="also write overlay_raw.mp4")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(a.video)
    try:
        if not cap.isOpened():
            sys.exit(f"Could not open video: {a.video}")
        fps = cap.get(cv2.CAP_PROP_FPS); W = int(cap.get(3)); H = int(cap.get(4))
        total_est = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        model = BodyWithFeet(mode=a.mode, to_openpose=False, backend="onnxruntime", device=a.device)
        raw, scs, t0 = [], [], time.time()
        anchor_c, anchor_h = None, None
        frame_idx = 0
        while True:
            ok, f = cap.read()
            if not ok: break
            frame_idx += 1
            kp, sc = model(f)
            if len(kp) == 0:
                raw.append(np.full((26, 2), np.nan)); scs.append(np.zeros(26))
            else:
                # Choose the golfer: anchor to centroid + height so bystanders cannot hijack tracking
                cents = np.nanmean(kp[:, :, :], axis=1)
                sizes = np.array([float(np.nanmax(k[:, 1]) - np.nanmin(k[:, 1])) for k in kp])
                if anchor_c is None:
                    pick = int(np.argmax(sizes))
                    anchor_c = cents[pick].copy()
                    anchor_h = max(float(sizes[pick]), 1.0)
                    raw.append(kp[pick]); scs.append(sc[pick])
                else:
                    dists = np.linalg.norm(cents - anchor_c, axis=1)
                    max_jump = max(0.35 * anchor_h, 25.0)
                    valid = np.where(dists <= max_jump)[0]
                    if len(valid) > 0:
                        # Among candidates near the anchor, prefer closest centroid and matching height
                        cost = dists[valid] + 0.25 * np.abs(sizes[valid] - anchor_h)
                        pick = int(valid[int(np.argmin(cost))])
                        anchor_c = 0.5 * anchor_c + 0.5 * cents[pick]
                        anchor_h = 0.9 * anchor_h + 0.1 * max(float(sizes[pick]), 1.0)
                        raw.append(kp[pick]); scs.append(sc[pick])
                    else:
                        # Sudden far-away jump (e.g. golfer missed, bystander detected): keep anchor intact
                        raw.append(np.full((26, 2), np.nan)); scs.append(np.zeros(26))
            if frame_idx % 25 == 0:
                print(f"PROGRESS {frame_idx}/{max(total_est, frame_idx)}", flush=True)
    finally:
        cap.release()
    if len(raw) == 0:
        sys.exit(f"Video has no readable frames: {a.video}")
    raw = np.array(raw, float); scs = np.array(scs, float); T = len(raw)
    print(f"PROGRESS {T}/{T}", flush=True)
    secs = time.time() - t0
    valid_h = ~np.isnan(raw[:, :, 1]).all(axis=1)
    if valid_h.any():
        body_h = float(np.nanmedian(np.nanmax(raw[valid_h, :, 1], 1) - np.nanmin(raw[valid_h, :, 1], 1)))
    else:
        body_h = np.nan
    if not np.isfinite(body_h) or body_h <= 0:
        body_h = max(float(H) * 0.5, 1.0)
    raw_f = np.nan_to_num(raw)
    cl, state = clean(raw_f, scs, body_h)
    np.savez_compressed(out / "points.npz", raw=raw, scores=scs, clean=cl, state=state, names=NAMES, fps=fps, size=(W, H))

    arm_idx = [IDX[n] for n in ARMS]
    arms_seen = (state[:, arm_idx] == 0).all(1)
    arms_ok = (state[:, arm_idx] != 2).all(1)
    rep = {
        "video": a.video, "frames": T, "fps": fps, "size": [W, H], "model": f"RTMPose BodyWithFeet ({a.mode})",
        "seconds_to_process": round(secs, 1),
        "arms_seen_frames": int(arms_seen.sum()), "arms_filled_frames": int((arms_ok & ~arms_seen).sum()),
        "arms_lost_frames": int((~arms_ok).sum()),
        "lost_frame_list": [int(i) for i in np.where(~arms_ok)[0]],
        "filled_frame_list": [int(i) for i in np.where(arms_ok & ~arms_seen)[0]],
        "per_point": {n: {"seen": int((state[:, i] == 0).sum()), "filled": int((state[:, i] == 1).sum()),
                          "lost": int((state[:, i] == 2).sum()), "mean_conf": round(float(scs[:, i].mean()), 2),
                          "min_conf": round(float(scs[:, i].min()), 2)} for n, i in IDX.items()},
    }
    # bone-length steadiness: how much each arm bone's on-screen length jitters frame to frame (glitch signal)
    for a_, b_ in [("l_shoulder","l_elbow"),("l_elbow","l_wrist"),("r_shoulder","r_elbow"),("r_elbow","r_wrist")]:
        L = np.linalg.norm(cl[:, IDX[a_]] - cl[:, IDX[b_]], axis=1)
        dL = np.abs(np.diff(L)) if len(L) >= 2 else np.array([])
        val = round(float(np.nanmax(dL) / body_h * 100), 1) if len(dL) and np.isfinite(dL).any() else 0.0
        rep.setdefault("max_one_frame_jump_pct_body", {})[f"{a_}-{b_}"] = val
    (out / "report.json").write_text(json.dumps(rep, indent=1))

    if a.overlay:
        cap = cv2.VideoCapture(a.video)
        vw = cv2.VideoWriter(str(out / "overlay_raw.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))
        try:
            scale = H / 1080
            for i in range(T):
                ok, f = cap.read()
                if not ok: break
                f = (f * 0.75).astype(np.uint8)
                draw(f, np.nan_to_num(cl[i]), state[i], scale)
                cv2.putText(f, f"FRAME {i+1} / {T}", (24, 44), cv2.FONT_HERSHEY_SIMPLEX, 0.8 * scale, (255, 255, 255), 2, cv2.LINE_AA)
                vw.write(f)
        finally:
            vw.release(); cap.release()
    print(json.dumps({k: v for k, v in rep.items() if k not in ("per_point",)}, indent=1))

if __name__ == "__main__":
    main()
