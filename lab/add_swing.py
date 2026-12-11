"""Add a swing to the Lab: copy the video in, track the skeleton, place rough P1-P10 guesses, run the numbers.

Usage:
  uv run python lab/add_swing.py <video> --id my-swing-1 --view face-on|down-the-line
         [--title "Driver, face on"] [--height 70] [--left]

The source video is only read. Rough positions come from the skeleton and are meant to be corrected
in the viewer (Shift + number). Keep student names out of --id and --title.
"""
import argparse, json, re, shutil, subprocess, sys
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
ORDER = ["P%d" % i for i in range(1, 11)]


def auto_markers(npz, lead="l"):
    """Rough P1-P10 from the cleaned skeleton. Returns (positions, positive_x for face on, positive_x for down the line)."""
    d = np.load(npz, allow_pickle=True); xy = d["clean"].astype(float); n = [str(x) for x in d["names"]]; I = n.index
    T = len(xy); trail = "r" if lead == "l" else "l"
    if T == 0:
        return dict(zip(ORDER, [0] * 10)), 1, 1
    lw, rw = xy[:, I("l_wrist")], xy[:, I("r_wrist")]
    hands = np.where(np.isnan(lw), rw, np.where(np.isnan(rw), lw, (lw + rw) / 2.0))
    t_idx = np.arange(T)
    for dim in range(2):
        col = hands[:, dim]
        good = np.isfinite(col)
        if good.any() and not good.all():
            hands[~good, dim] = np.interp(t_idx[~good], t_idx[good], col[good])
        elif not good.any():
            hands[:, dim] = 0.0
    valid_y = ~np.isnan(xy[:, :, 1]).all(axis=1)
    if valid_y.any():
        body_h = float(np.nanmedian(np.nanmax(xy[valid_y, :, 1], 1) - np.nanmin(xy[valid_y, :, 1], 1)))
    else:
        body_h = np.nan
    if not np.isfinite(body_h) or body_h <= 0:
        body_h = 1.0
    if T < 10:
        P = [int(round(i * max(0, T - 1) / 9)) for i in range(10)]
    else:
        k = np.ones(min(5, T)) / min(5, T)
        sp = np.convolve(np.linalg.norm(np.diff(hands, axis=0, prepend=hands[:1]), axis=1), k, mode="same")
        peak = int(np.argmax(sp))                                   # fastest hands: just after impact
        # top: hands highest before the fastest point
        if peak > 0:
            hy = np.where(np.isfinite(hands[:, 1]), hands[:, 1], np.inf)
            p4 = int(np.argmin(np.where(np.arange(T) < peak, hy, np.inf)))
        else:
            p4 = 0
        # impact: between where the hands are lowest and where they are fastest
        if peak > p4 and np.isfinite(hands[p4:peak + 1, 1]).any():
            low = p4 + int(np.nanargmax(hands[p4:peak + 1, 1]))
        else:
            low = peak
        p7 = (low + peak) // 2                                      # impact falls between hands-lowest and hands-fastest (rough; set from one clip)
        # address: walking back from the top, the last frame where the hands are still where they started
        start_end = max(1, min(T, max(5, p4 // 6)))
        start = np.nanmedian(hands[:start_end], axis=0)
        moved = np.linalg.norm(hands - start, axis=1) > 0.02 * body_h
        still = np.where(~moved[:p4])[0] if p4 > 0 else np.array([], int)
        p1 = int(still[-1]) if len(still) else 0

        def level(side, a, b, rising):
            a_ = max(0, min(T - 1, a)); b_ = max(0, min(T, b))
            arm = xy[:, I(f"{side}_wrist")] - xy[:, I(f"{side}_shoulder")]
            up = -arm[:, 1]                                          # positive when the hands are above the shoulder
            idx = [f for f in range(a_ + 1, b_)
                   if np.isfinite(up[f - 1]) and np.isfinite(up[f])
                   and (up[f - 1] < 0 <= up[f]) == rising and (up[f - 1] < 0) != (up[f] < 0)]
            return idx
        c = level(lead, p1, p4, True);  p3 = c[-1] if c else int(p1 + 0.6 * (p4 - p1))
        c = level(lead, p4, p7, False); p5 = c[0] if c else int(p4 + 0.6 * (p7 - p4))
        c = level(trail, p7, T, True);  p9 = c[0] if c else min(T - 2, p7 + max(3, (p7 - p5)))
        p2 = int(p1 + 0.71 * (p3 - p1)); p6 = int(p5 + 0.63 * (p7 - p5)); p8 = int(p7 + 0.75 * (p9 - p7))
        calm = sp < 0.004 * body_h
        p10 = next((f for f in range(min(T, p9 + 5), max(min(T, p9 + 5), T - 10)) if calm[f:f + 10].all()), max(0, T - 2))
        P = [max(0, min(p1, T - 10)), p2, p3, p4, p5, p6, p7, p8, p9, p10]
        for i in range(1, 10):                                       # keep them in order
            P[i] = min(T - 1 - (9 - i), max(P[i], P[i - 1] + 1))
    f1 = P[0]
    ls_x, ts_x = xy[f1, I(f"{lead}_shoulder"), 0], xy[f1, I(f"{trail}_shoulder"), 0]
    tx_fo = 1 if (not (np.isfinite(ls_x) and np.isfinite(ts_x)) or ls_x >= ts_x) else -1
    toe_diffs = [xy[f1, I("l_big_toe"), 0] - xy[f1, I("l_heel"), 0], xy[f1, I("r_big_toe"), 0] - xy[f1, I("r_heel"), 0]]
    finite_toes = [v for v in toe_diffs if np.isfinite(v)]
    toes = float(np.mean(finite_toes)) if finite_toes else 1.0
    return dict(zip(ORDER, [int(v) for v in P])), tx_fo, (1 if toes >= 0 else -1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video"); ap.add_argument("--id", required=True); ap.add_argument("--view", required=True, choices=["face-on", "down-the-line"])
    ap.add_argument("--title", default=None); ap.add_argument("--height", type=float, default=70.0); ap.add_argument("--left", action="store_true")
    ap.add_argument("--skip-measure", action="store_true", help="stop after saving markers/<clip>.json (skip stabilize and measure)")
    a = ap.parse_args()
    if not re.match(r"^[a-z0-9][a-z0-9-]*$", a.id): sys.exit("--id must be lowercase letters, numbers and dashes")
    src = Path(a.video).expanduser()
    if not src.is_file(): sys.exit(f"no such video: {src}")
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg is not installed. Run: brew install ffmpeg")
    clip_dir = ROOT / "clips" / a.id; clip_dir.mkdir(parents=True, exist_ok=True)
    dst = clip_dir / f"{a.view}.mp4"
    # Phone slow-motion files have uneven frame timing. Re-encode so every source frame is kept and each one
    # lasts exactly 1/30 s, which makes frame stepping exact. The source is only read.
    # The original time of each frame is saved next to it, so times noted elsewhere can be matched to frames.
    r = subprocess.run(["ffmpeg", "-hide_banner", "-y", "-i", str(src), "-an", "-vf", "showinfo,setpts=N/30/TB", "-r", "30",
                        "-c:v", "libx264", "-crf", "16", "-preset", "fast", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(dst)],
                       capture_output=True, text=True)
    if r.returncode != 0: sys.exit(r.stderr[-800:])
    times = [float(m) for m in re.findall(r"pts_time:([-0-9.eE+]+)", r.stderr)]
    (clip_dir / f"{a.view}.times.json").write_text(json.dumps(times))
    source_fps = None
    if len(times) >= 2:
        diffs = np.diff(times)
        pos_diffs = diffs[diffs > 0]
        if len(pos_diffs) > 0:
            med_dt = float(np.median(pos_diffs))
            if med_dt > 0:
                source_fps = round(1.0 / med_dt, 2)
    out = ROOT / "out" / a.id / a.view
    subprocess.run([sys.executable, str(ROOT / "lab" / "track.py"), str(dst.relative_to(ROOT)), str(out.relative_to(ROOT))], cwd=ROOT, check=True)
    pos, tx_fo, tx_dtl = auto_markers(out / "points.npz", "r" if a.left else "l")
    mfile = ROOT / "markers" / f"{a.id}.json"
    mfile.parent.mkdir(parents=True, exist_ok=True)
    cfg = json.loads(mfile.read_text()) if mfile.exists() else {
        "clip": a.id, "title": a.title or f"Swing {a.id}", "handed": "left" if a.left else "right", "height_in": a.height,
        "capture_note": "", "markers_source": "rough guesses from the skeleton, not yet checked", "note": "", "views": {}}
    v_entry = {"positive_x": tx_fo if a.view == "face-on" else tx_dtl, "positions": pos}
    if source_fps is not None:
        v_entry["source_fps"] = source_fps
    cfg["views"][a.view] = v_entry
    mfile.write_text(json.dumps(cfg, indent=1))
    if not a.skip_measure:
        # take hand-held camera movement out before measuring
        subprocess.run([sys.executable, str(ROOT / "lab" / "stabilize.py"), str(mfile.relative_to(ROOT))], cwd=ROOT, check=False)
        subprocess.run([sys.executable, str(ROOT / "lab" / "measure.py"), str(mfile.relative_to(ROOT))], cwd=ROOT, check=True)
    rep = json.loads((out / "report.json").read_text())
    print(json.dumps({"open": f"http://127.0.0.1:8765/viewer/?swing=out/{a.id}/swing.json", "frames": rep["frames"], "fps": rep["fps"],
                      "arms_seen": rep["arms_seen_frames"], "arms_filled": rep["arms_filled_frames"], "arms_lost": rep["arms_lost_frames"],
                      "rough_positions": pos}, indent=1))

if __name__ == "__main__":
    main()
