"""Measure how the camera moved during a clip, so hand-held shake can be taken out.

    uv run python lab/stabilize.py markers/<clip>.json [--check]

The golf ball is the reference: the ball is followed from the
start of the clip until it is hit, and the picture is shifted so the ball stays
exactly where it was at address. After the hit there is no ball, so fixed
points on the ground and trees carry the correction on from the ball's last
position. The same fixed points are used on their own only if no ball is found.

Writes out/<clip>/<view>/camera.json: for every frame a 2x3 matrix that moves
a point in that frame to where it would be had the camera not moved since
address. lab/measure.py and lab/fuse3d.py use it when it is there.
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from scipy.signal import medfilt

ROOT = Path(__file__).resolve().parent.parent


def find_ball(out_dir, frames, s, f1, f7, body_px, later=()):
    """Follow the golf ball from the first frame until it is hit. Returns (track[frame] = x, y in these pixels, last frame) or None.

    The ball is the small bright blob nearest the clubhead at address (lab/club.py says where the clubhead is)."""
    cj = out_dir / "club.json"
    if not cj.exists():
        return None
    c = json.loads(cj.read_text())
    res = json.loads((out_dir / "result.json").read_text())
    L = c["club_in"] / res["clip"]["inches_per_pixel"] * s
    r = max(2.0, 0.84 / res["clip"]["inches_per_pixel"] * s)          # ball radius here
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


def run(marker_file, check=False):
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
        cap = cv2.VideoCapture(str(ROOT / "clips" / clip / f"{view}.mp4"))
        frames = []
        while True:
            ok, fr = cap.read()
            if not ok:
                break
            g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
            frames.append(cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s != 1 else g)
        cap.release()
        n = min(len(frames), len(xy))
        f1 = min(vcfg["positions"]["P1"], n - 1)
        h, w = frames[0].shape

        # where the golfer ever is (plus room for the arms and club near the body), and the sky above his head
        pts = xy[:n].reshape(-1, 2) * s
        pts = pts[~np.isnan(pts).any(axis=1)]
        x0, y0 = np.percentile(pts, 1, axis=0)
        x1, y1 = np.percentile(pts, 99, axis=0)
        padx, pady = 0.35 * (x1 - x0) + 0.25 * (y1 - y0), 0.12 * (y1 - y0)
        mask = np.full((h, w), 255, np.uint8)
        mask[max(0, int(y0 - pady)):int(y1 + pady), max(0, int(x0 - padx)):int(x1 + padx)] = 0
        head_y = np.nanmin(xy[f1, :, 1]) * s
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
                mats[:, a, b] = medfilt(mats[:, a, b], 5)
        mats[:, :, 2] /= s   # back to full-size pixels

        # --- the golf ball is the reference: hold it still. Background points only carry on after the ball is hit. ---
        ball = find_ball(out_dir, frames, s, f1, vcfg["positions"]["P7"], float(np.nanpercentile(pts[:, 1], 99) - np.nanpercentile(pts[:, 1], 1)),
                         later=[vcfg["positions"][p] for p in ("P2", "P3") if p in vcfg["positions"]])
        ball_info = None
        if ball is not None:
            track, first, last = ball                # half-size pixels, good from first to last
            b0 = track[max(first, min(f1, last))] / s   # the ball where it was first seen clearly
            bg_at_ball = np.array([m[:, :2] @ b0 + m[:, 2] - b0 for m in mats])   # what the background says, at the ball's spot
            shift = np.zeros((n, 2))
            shift[first:last + 1] = b0 - track[first:last + 1] / s
            shift[last + 1:] = shift[last] + (bg_at_ball[last + 1:] - bg_at_ball[last])
            shift[:first] = shift[first] + (bg_at_ball[:first] - bg_at_ball[first])
            agree = np.abs(shift[first:last + 1] - bg_at_ball[first:last + 1]).max()
            for k in range(2):
                shift[:, k] = medfilt(shift[:, k], 11)   # drops short blips, e.g. the clubhead touching the ball
            zero = np.median(shift[max(0, f1 - 8): f1 + 9], axis=0)
            b0 = b0 - zero                               # where the ball sat at address
            shift = shift - zero                         # address is the zero point
            mats = np.tile(np.array([[1, 0, 0], [0, 1, 0]], float), (n, 1, 1))
            mats[:, :, 2] = shift
            ball_info = {"at_address_px": [round(float(v), 1) for v in b0], "followed_from_frame": int(first), "followed_to_frame": int(last),
                         "largest_gap_to_background_px": round(float(agree), 1)}
            print("   ball at address (%.0f, %.0f), followed to frame %d; ball and background differ by at most %.1f px" % (b0[0], b0[1], last, agree))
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
            if ball is not None:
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
    run(sys.argv[1], "--check" in sys.argv)
