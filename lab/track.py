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
    t = np.arange(T)
    for k in range(K):
        ok = sc[:, k] >= CONF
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
        win = 7 if T >= 7 else (T // 2) * 2 + 1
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
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(a.video)
    fps = cap.get(cv2.CAP_PROP_FPS); W = int(cap.get(3)); H = int(cap.get(4))
    model = BodyWithFeet(mode=a.mode, to_openpose=False, backend="onnxruntime", device="cpu")
    raw, scs, t0 = [], [], time.time()
    last_c = None
    while True:
        ok, f = cap.read()
        if not ok: break
        kp, sc = model(f)
        if len(kp) == 0:
            raw.append(np.full((26, 2), np.nan)); scs.append(np.zeros(26)); continue
        # choose the golfer: nearest to last frame's golfer, else the biggest person
        cents = np.nanmean(kp[:, :, :], axis=1)
        if last_c is None:
            size = [np.ptp(k[:, 1]) for k in kp]; pick = int(np.argmax(size))
        else:
            pick = int(np.argmin(np.linalg.norm(cents - last_c, axis=1)))
        last_c = cents[pick]
        raw.append(kp[pick]); scs.append(sc[pick])
    cap.release()
    raw = np.array(raw, float); scs = np.array(scs, float); T = len(raw)
    secs = time.time() - t0
    body_h = float(np.nanmedian(np.nanmax(raw[:, :, 1], 1) - np.nanmin(raw[:, :, 1], 1)))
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
        rep.setdefault("max_one_frame_jump_pct_body", {})[f"{a_}-{b_}"] = round(float(np.nanmax(np.abs(np.diff(L))) / body_h * 100), 1)
    (out / "report.json").write_text(json.dumps(rep, indent=1))

    cap = cv2.VideoCapture(a.video)
    vw = cv2.VideoWriter(str(out / "overlay_raw.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))
    scale = H / 1080
    for i in range(T):
        ok, f = cap.read()
        if not ok: break
        f = (f * 0.75).astype(np.uint8)
        draw(f, np.nan_to_num(cl[i]), state[i], scale)
        cv2.putText(f, f"FRAME {i+1} / {T}", (24, 44), cv2.FONT_HERSHEY_SIMPLEX, 0.8 * scale, (255, 255, 255), 2, cv2.LINE_AA)
        vw.write(f)
    vw.release(); cap.release()
    print(json.dumps({k: v for k, v in rep.items() if k not in ("per_point",)}, indent=1))

if __name__ == "__main__":
    main()
