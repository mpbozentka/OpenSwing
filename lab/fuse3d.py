"""Merge the face-on and down-the-line skeletons into one 3D body.

    uv run python lab/fuse3d.py markers/<clip>.json

Face on gives side to side (x, toward the target) and height (y).
Down the line gives depth (z, toward the ball). The two views are lined
up in time by their P1-P10 markers, so this treats them as one swing even
when they were filmed as two. Cameras are treated as flat (no perspective),
so this is a picture of the motion, not a measurement.

Writes out/<clip>/avatar3d.json: joints in inches, x to the target, y up,
z to the ball, origin on the ground between the feet at address.
"""
import json
import sys
from pathlib import Path

import numpy as np
from scipy.signal import savgol_filter

ROOT = Path(__file__).resolve().parent.parent
ORDER = ["P%d" % i for i in range(1, 11)]
# parent -> child chains whose lengths are held constant
CHAINS = [
    ["l_shoulder", "l_elbow", "l_wrist"], ["r_shoulder", "r_elbow", "r_wrist"],
    ["l_hip", "l_knee", "l_ankle"], ["r_hip", "r_knee", "r_ankle"],
]


def load_view(clip, view):
    r = json.loads((ROOT / "out" / clip / view / "result.json").read_text())
    names = r["points"]["names"]
    xy = np.array([[p if p else [np.nan, np.nan] for p in fr] for fr in r["points"]["xy"]], float)
    # fill any holes along time so every frame has every point
    for j in range(xy.shape[1]):
        for k in range(2):
            col = xy[:, j, k]
            bad = np.isnan(col)
            if bad.all():
                col[:] = 0
            elif bad.any():
                col[bad] = np.interp(np.flatnonzero(bad), np.flatnonzero(~bad), col[~bad])
    cam = ROOT / "out" / clip / view / "camera.json"
    if cam.exists():  # take the camera's own movement out
        A = np.array(json.loads(cam.read_text())["matrix"])[:len(xy)]
        if len(A) == len(xy):
            xy = np.einsum("fab,fjb->fja", A[:, :, :2], xy) + A[:, None, :, 2]
    return r, names, xy


def to_inches(r, names, xy, sign, p1):
    """Horizontal (signed, from mid-ankle at address) and height above the ground, in inches."""
    ipp = r["clip"]["inches_per_pixel"]
    i = {n: k for k, n in enumerate(names)}
    a = xy[p1]
    x0 = (a[i["l_ankle"], 0] + a[i["r_ankle"], 0]) / 2
    ground = max(a[i[n], 1] for n in ("l_heel", "r_heel", "l_big_toe", "r_big_toe"))
    h = sign * (xy[:, :, 0] - x0) * ipp
    up = (ground - xy[:, :, 1]) * ipp
    return h, up


def hold_lengths(J, names):
    """Hold limb lengths steady so arms and legs do not stretch, and keep feet on or above the ground."""
    i = {n: k for k, n in enumerate(names)}
    for chain in CHAINS:
        for a, b in zip(chain, chain[1:]):
            d = J[:, i[b]] - J[:, i[a]]
            L = np.linalg.norm(d, axis=1)
            target = np.median(L)
            new_b = J[:, i[a]] + d / np.maximum(L, 1e-6)[:, None] * target
            shift = new_b - J[:, i[b]]
            J[:, i[b]] = new_b
            # carry the rest of the chain, and the foot, along
            rest = chain[chain.index(b) + 1:]
            if b.endswith("ankle"):
                rest = rest + [b[:2] + s for s in ("heel", "big_toe", "small_toe")]
            for c in rest:
                J[:, i[c]] += shift
    J[:, :, 1] = np.maximum(J[:, :, 1], 0)


def depth_guess(h, up, names, view, pos, height, handed):
    """Depth for a swing filmed from one side only: the direction the camera looks along, which it cannot see.

    h, up: frames x joints, in inches (h across the picture, signed toward the target or the ball).
    Each limb's true length is taken as about the longest it ever looks; whatever it looks shorter
    than that is depth, and simple rules about how a golf swing moves say which way (toward the
    camera or away). The viewer only ever shows this body from the camera's own angle, where depth
    cannot be seen, so a wrong guess only changes which limb is drawn in front of which.
    Face on: returns z (toward the ball). Down the line: returns x (toward the target).
    """
    i = {n: k for k, n in enumerate(names)}
    T = len(h)
    f = np.arange(T)
    P = {p: pos[p] for p in ORDER}
    D = np.zeros((T, len(names)))
    P2 = np.stack([h, up], axis=2)

    def span(a, b):
        return np.linalg.norm(P2[:, i[b]] - P2[:, i[a]], axis=1)

    def hidden(a, b, true_len=None):
        seen = span(a, b)
        L = true_len if true_len is not None else max(np.percentile(seen, 97), 1e-3)
        return np.sqrt(np.clip(L * L - seen * seen, 0, None))

    # lead side: the left side for a right-hander, the right side for a left-hander
    lead = "r_" if handed == "left" else "l_"
    trail = "r_" if lead == "l_" else "l_"

    fo = view == "face-on"
    for pair, ratio in (("shoulder", 0.21), ("hip", 0.15)):
        if fo:
            d = hidden(lead + pair, trail + pair)
            # the lead side turns toward the ball going back; the trail side comes toward it once the body is square again coming down
            win = (f >= P["P4"]) & (f <= P["P8"])
            seen = span(lead + pair, trail + pair)
            square = int(f[win][np.argmax(seen[win])]) if win.any() else P["P7"]
            s_lead = np.where(f < square, 1.0, -1.0)
        else:
            d = hidden(lead + pair, trail + pair, ratio * height)
            s_lead = np.where(f < P["P9"], 1.0, -1.0)   # lead side nearer the target until the body has turned through
        D[:, i[lead + pair]] = s_lead * d / 2
        D[:, i[trail + pair]] = -s_lead * d / 2

    # arms: elbows and hands hang toward the ball (face on); away from the target until impact, then toward it (down the line)
    arm_sign = np.ones(T) if fo else np.where(f < P["P7"], -1.0, 1.0)
    for side in ("l_", "r_"):
        D[:, i[side + "elbow"]] = D[:, i[side + "shoulder"]] + arm_sign * hidden(side + "shoulder", side + "elbow")
        D[:, i[side + "wrist"]] = D[:, i[side + "elbow"]] + arm_sign * hidden(side + "elbow", side + "wrist")
    # legs: knees forward and shins back (face on); each leg out to its own side (down the line)
    for side in ("l_", "r_"):
        out = 1.0 if side == lead else -1.0
        k = (1.0 if fo else out) * hidden(side + "hip", side + "knee")
        a = (-1.0 if fo else out) * hidden(side + "knee", side + "ankle")
        D[:, i[side + "knee"]] = D[:, i[side + "hip"]] + k
        D[:, i[side + "ankle"]] = D[:, i[side + "knee"]] + a
        for foot in ("heel", "big_toe", "small_toe"):
            D[:, i[side + foot]] = D[:, i[side + "ankle"]] + ((2.5 if "toe" in foot else -1.0) if fo else 0.0)
    # head and the middle points sit between the shoulders and the hips
    mid_sh = (D[:, i["l_shoulder"]] + D[:, i["r_shoulder"]]) / 2
    for n in ("nose", "l_eye", "r_eye", "l_ear", "r_ear", "head", "neck"):
        D[:, i[n]] = mid_sh + (2.0 if (fo and n in ("nose", "l_eye", "r_eye")) else 0.0)
    D[:, i["hip"]] = (D[:, i["l_hip"]] + D[:, i["r_hip"]]) / 2
    return D


def _smooth(arr, win, poly=2):
    """Savitzky-Golay filter along axis 0, guarding short clips."""
    n = len(arr)
    w = min(win, n if n % 2 == 1 else n - 1)
    if w < 5 or w <= poly:
        return arr
    return savgol_filter(arr, w, poly, axis=0, mode="nearest")


def _interp_weak_angle(ang_rad, strength, min_strength=2.5):
    """Unwrap shaft angle and linearly interpolate weak/occluded frames (strength < min_strength) from strong neighbors."""
    ang = np.unwrap(np.asarray(ang_rad, float))
    if strength is None:
        return ang
    st = np.asarray(strength, float)
    if len(st) != len(ang):
        return ang
    strong = np.isfinite(st) & (st >= min_strength) & np.isfinite(ang)
    if strong.any() and not strong.all():
        t = np.arange(len(ang))
        ang = ang.copy()
        ang[~strong] = np.interp(t[~strong], t[strong], ang[strong])
    return ang


def single_club(clip, view, vcfg, n):
    """Shaft direction from the one video, flat to the camera (its depth cannot be seen). None if not tracked."""
    try:
        c = json.loads((ROOT / "out" / clip / view / "club.json").read_text())
    except FileNotFoundError:
        return None
    raw_a = np.deg2rad(np.array(c["angle_deg"], float))[:n]
    if len(raw_a) < n or n == 0:
        return None
    st = np.array(c["strength"], float)[:n] if "strength" in c else None
    a = _interp_weak_angle(raw_a, st)
    across, upv = vcfg["positive_x"] * np.cos(a), -np.sin(a)
    d = np.zeros((n, 3))
    if view == "face-on":
        d[:, 0], d[:, 1] = across, upv
    else:
        d[:, 2], d[:, 1] = across, upv
    d = _smooth(d, 7)
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-6)
    return {"length_in": c.get("club_in", 37), "dir": np.round(d, 3).tolist(),
            "note": "Shaft direction from one video only, drawn flat to the camera."}


def run_single(cfg, view):
    """Only one video: build the body from it, with depth guessed (see depth_guess)."""
    clip = cfg["clip"]
    r, names, xy = load_view(clip, view)
    v = cfg["views"][view]
    pos = v["positions"]
    h, up = to_inches(r, names, xy, v["positive_x"], pos["P1"])
    height = cfg.get("height_in", 70)
    D = depth_guess(h, up, names, view, pos, height, cfg.get("handed", "right"))
    J = np.stack([h, up, D], axis=2) if view == "face-on" else np.stack([D, up, h], axis=2)
    J = _smooth(J, 9)
    hold_lengths(J, names)
    n = len(J)
    out = {
        "club": single_club(clip, view, v, n),
        "clip": clip,
        "single": view,
        "note": "Built from the " + view.replace("-", " ") + " video only. Depth is guessed, so it is only shown from the camera's own angle.",
        "names": names,
        "height_in": height,
        "handed": cfg.get("handed", "right"),
        "rows": {view: list(range(n))},
        "frames": np.round(J, 2).tolist(),
    }
    dest = ROOT / "out" / clip / "avatar3d.json"
    dest.write_text(json.dumps(out, separators=(",", ":")))
    print("wrote", dest, "frames", n, "(one view:", view + ")")


def fuse_club(clip, cfg, vf, vd, lo, hi, w, n_fo):
    """3D shaft direction from the shaft angle seen in each view (lab/club.py). None if not tracked."""
    try:
        cf = json.loads((ROOT / "out" / clip / "face-on" / "club.json").read_text())
        cd = json.loads((ROOT / "out" / clip / "down-the-line" / "club.json").read_text())
    except FileNotFoundError:
        return None
    af_raw = np.deg2rad(np.array(cf["angle_deg"], float))[:n_fo]
    ad_raw = np.deg2rad(np.array(cd["angle_deg"], float))
    if len(af_raw) < n_fo or len(ad_raw) == 0 or n_fo == 0:
        return None
    sf = np.array(cf["strength"], float)[:n_fo] if "strength" in cf else None
    sd = np.array(cd["strength"], float) if "strength" in cd else None
    af = _interp_weak_angle(af_raw, sf)
    ad_all = _interp_weak_angle(ad_raw, sd)
    ad = ad_all[np.minimum(lo, len(ad_all) - 1)] * (1 - w) + ad_all[np.minimum(hi, len(ad_all) - 1)] * w
    ux, uy = vf["positive_x"] * np.cos(af), -np.sin(af)      # face on: toward target, up
    vz, vy = vd["positive_x"] * np.cos(ad), -np.sin(ad)      # down the line: toward ball, up
    d = np.zeros((len(af), 3))
    a = b = 0.8  # how long the shaft looks in each view, as a share of its real length
    for f in range(len(af)):
        for _ in range(12):
            v = np.array([ux[f] * a, (uy[f] * a + vy[f] * b) / 2, vz[f] * b])
            v /= max(np.linalg.norm(v), 1e-6)
            a = max(0.15, float(np.hypot(v[0], v[1])))
            b = max(0.15, float(np.hypot(v[2], v[1])))
        d[f] = v
    d = _smooth(d, 7)
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-6)
    return {"length_in": cf.get("club_in", 37), "dir": np.round(d, 3).tolist(),
            "note": "Shaft direction found in each video and merged. A guess where the club is hidden by the body or blurred."}


def run(marker_file):
    cfg = json.loads(Path(marker_file).read_text())
    clip = cfg["clip"]
    have = [v for v in ("face-on", "down-the-line") if v in cfg.get("views", {}) and (ROOT / "out" / clip / v / "result.json").exists()]
    if len(have) == 1:
        return run_single(cfg, have[0])
    if not have:
        sys.exit("no tracked video for " + clip)
    fo_r, names, fo = load_view(clip, "face-on")
    dl_r, names2, dl = load_view(clip, "down-the-line")
    assert names == names2
    vf, vd = cfg["views"]["face-on"], cfg["views"]["down-the-line"]
    pf = [vf["positions"][p] for p in ORDER]
    pd = [vd["positions"][p] for p in ORDER]

    x, y_fo = to_inches(fo_r, names, fo, vf["positive_x"], pf[0])
    z, y_dl = to_inches(dl_r, names, dl, vd["positive_x"], pd[0])

    # time: face-on frame -> matching down-the-line frame, through the P markers
    n_fo, n_dl = len(fo), len(dl)
    kf = [0] + pf + [n_fo - 1]
    kd = [max(0, pd[0] - pf[0])] + pd + [min(n_dl - 1, pd[-1] + (n_fo - 1 - pf[-1]))]
    f = np.arange(n_fo)
    g = np.clip(np.interp(f, kf, kd), 0, n_dl - 1)
    lo = np.floor(g).astype(int)
    hi = np.minimum(lo + 1, n_dl - 1)
    w = (g - lo)[:, None]
    zf = z[lo] * (1 - w) + z[hi] * w
    ydl = y_dl[lo] * (1 - w) + y_dl[hi] * w

    # height: face on leads; the two cameras rarely agree exactly, so lean 70/30
    y = 0.7 * y_fo + 0.3 * ydl
    J = np.stack([x, y, zf], axis=2)  # frames, joints, 3
    J = _smooth(J, 9)

    hold_lengths(J, names)
    i = {n: k for k, n in enumerate(names)}

    # down-the-line frame -> row in this file
    dl_to_row = np.clip(np.round(np.interp(np.arange(n_dl), kd, kf)), 0, n_fo - 1).astype(int)

    club = fuse_club(clip, cfg, vf, vd, lo, hi, w[:, 0], n_fo)

    out = {
        "club": club,
        "clip": clip,
        "note": "Face on and down the line merged as if one swing, lined up by P1-P10. Flat cameras assumed; for looking, not measuring.",
        "names": names,
        "height_in": cfg.get("height_in", 70),
        "handed": cfg.get("handed", "right"),
        "rows": {"face-on": list(range(n_fo)), "down-the-line": dl_to_row.tolist()},
        "frames": np.round(J, 2).tolist(),
    }
    dest = ROOT / "out" / clip / "avatar3d.json"
    dest.write_text(json.dumps(out, separators=(",", ":")))
    print("wrote", dest, "frames", n_fo)
    for a, b in (("l_shoulder", "l_elbow"), ("l_elbow", "l_wrist"), ("l_hip", "l_knee"), ("l_knee", "l_ankle"), ("l_shoulder", "r_shoulder"), ("l_hip", "r_hip")):
        L = np.linalg.norm(J[:, i[a]] - J[:, i[b]], axis=1)
        print("  %-22s median %.1f in  (min %.1f, max %.1f)" % (a + " to " + b, np.median(L), L.min(), L.max()))


if __name__ == "__main__":
    run(sys.argv[1])
