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
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
NA = 360


def read_gray(path, scale):
    cap = cv2.VideoCapture(str(path))
    frames = []
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        if scale != 1:
            g = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        frames.append(g)
    cap.release()
    return np.array(frames)


def run(clip, view, club_in, check):
    out_dir = ROOT / "out" / clip / view
    r = json.loads((out_dir / "result.json").read_text())
    c = r["clip"]
    names = r["points"]["names"]
    i = {n: k for k, n in enumerate(names)}
    xy = np.array([[p if p else [np.nan, np.nan] for p in fr] for fr in r["points"]["xy"]], float)
    scale = min(1.0, 960 / max(c["width"], c["height"]))
    gray = read_gray(ROOT / c["video"], scale)
    n = min(len(gray), len(xy))
    gray, xy = gray[:n], xy[:n] * scale
    H, W = gray.shape[1:]
    L = club_in / c["inches_per_pixel"] * scale  # club length in these pixels

    # what moved: difference from the still background
    bg = np.median(gray[:: max(1, n // 60)], axis=0).astype(np.float32)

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

    bones = [b for b in r["points"]["bones"]]
    speed = np.convolve(np.linalg.norm(np.diff(hands, axis=0, prepend=hands[:1]), axis=1), np.ones(5) / 5, mode="same")
    fast = speed > 0.35 * np.percentile(speed, 99)
    ang = np.deg2rad(np.arange(NA) * 360.0 / NA)
    ca, sa = np.cos(ang), np.sin(ang)
    rs = np.linspace(0.12 * L, 1.0 * L, 56)
    off = max(3.0, 0.02 * L)  # how far to the side "not the shaft" is
    score = np.zeros((n, NA), np.float32)
    reach = np.zeros((n, NA), np.float32)
    for f in range(n):
        g = gray[f].astype(np.float32)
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
    # sub-degree refinement and unwrap so the angle does not jump at 360
    a = np.rad2deg(np.unwrap(np.deg2rad(path * 360.0 / NA)))
    out = {
        "clip": clip, "view": view, "club_in": club_in,
        "angle_deg": np.round(a, 1).tolist(),
        "visible_px": np.round(length / scale, 1).tolist(),
        "strength": np.round(strength, 2).tolist(),
        "hands_px": np.round(hands / scale, 1).tolist(),
    }
    (out_dir / "club.json").write_text(json.dumps(out, separators=(",", ":")))
    print(view, "frames", n, "median strength %.1f" % np.median(strength), "weak frames (<3):", int((strength < 3).sum()))

    if check:
        pos = [p["frame"] for p in r["positions"]]
        tiles = []
        for p, f in zip(r["positions"], pos):
            f = min(f, n - 1)
            img = cv2.cvtColor(gray[f], cv2.COLOR_GRAY2BGR)
            hx, hy = hands[f]
            t = np.deg2rad(a[f])
            ex, ey = hx + np.cos(t) * L, hy + np.sin(t) * L
            cv2.line(img, (int(hx), int(hy)), (int(ex), int(ey)), (0, 220, 255), 2)
            cv2.circle(img, (int(hx), int(hy)), 5, (0, 0, 255), -1)
            x0, y0 = int(max(0, hx - 1.25 * L)), int(max(0, hy - 1.25 * L))
            crop = img[y0:int(hy + 1.25 * L), x0:int(hx + 1.25 * L)]
            crop = cv2.resize(crop, (300, 300))
            cv2.putText(crop, "%s f%d s%.0f" % (p["p"], f, strength[f]), (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
            tiles.append(crop)
        sheet = np.vstack([np.hstack(tiles[:5]), np.hstack(tiles[5:10])])
        cv2.imwrite(check, sheet)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("clip")
    ap.add_argument("view")
    ap.add_argument("--club-in", type=float, default=37)
    ap.add_argument("--check")
    a = ap.parse_args()
    run(a.clip, a.view, a.club_in, a.check)
