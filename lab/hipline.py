"""Hip slide the way a coach draws it: how far the outside edge of the lead hip moves from address.

    uv run python lab/hipline.py markers/<clip>.json [--check]

Face on only. At address a line is laid along the outside of the lead hip, from the belt to mid thigh.
At each P position the same edge is found again and the sideways gap is the slide, in inches,
plus toward the target. Camera movement is taken out first (lab/stabilize.py, golf ball reference).
Writes out/<clip>/face-on/hipline.json.
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent


def body_mask(bgr, pts, I, width):
    """Cut the golfer out of the picture around the hips (GrabCut, seeded from the skeleton)."""
    h, w = bgr.shape[:2]
    mask = np.full((h, w), cv2.GC_BGD, np.uint8)
    # hips and thighs only: the shirt is left out so its colour is not mistaken for the shorts
    bones = [("l_hip", "r_hip"), ("l_hip", "l_knee"), ("r_hip", "r_knee")]
    def draw(val, thick):
        for a, b in bones:
            cv2.line(mask, tuple(int(v) for v in pts[I[a]]), tuple(int(v) for v in pts[I[b]]), val, max(1, int(thick)))
    draw(cv2.GC_PR_BGD, 3.2 * width)   # might be either
    draw(cv2.GC_PR_FGD, 0.75 * width)   # probably the golfer
    draw(cv2.GC_FGD, 0.25 * width)      # surely the golfer
    cv2.grabCut(bgr, mask, None, np.zeros((1, 65)), np.zeros((1, 65)), 4, cv2.GC_INIT_WITH_MASK)
    return (mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)


def edge_x(fg, y, x_in, direction, reach, lab=None, ref=None):
    """Walk outward from the thigh along row y until the golfer ends, then step back onto the shorts colour."""
    xs = np.arange(int(x_in), int(x_in + direction * reach), direction)
    xs = xs[(xs >= 0) & (xs < fg.shape[1])]
    row = fg[y, xs]
    if len(xs) < 8 or not row[:3].any():
        return None
    for i in range(len(xs) - 4):
        if not row[i:i + 4].any():
            if lab is not None:   # a glove or a white sign right beside the hip can be swept in; come back to the clothing
                # ref = the address picture and its cut-out. Anything outside the golfer at address that still
                # looks the same now is background (a sign, a flag), not hip.
                lab0, fg0 = ref
                while i > 3 and not fg0[y, xs[i - 1]] and np.linalg.norm(lab[y, xs[i - 1]].astype(np.float32) - lab0[y, xs[i - 1]].astype(np.float32)) < 40:
                    i -= 1
                if i <= 3:
                    return None
            return float(xs[i])
    return None


def run(marker_file, check=False):
    cfg = json.loads(Path(marker_file).read_text())
    out_dir = ROOT / "out" / cfg["clip"] / "face-on"
    res = json.loads((out_dir / "result.json").read_text())
    cam = np.array(json.loads((out_dir / "camera.json").read_text())["matrix"])
    xy = [[q if q else [0, 0] for q in fr] for fr in res["points"]["xy"]]
    out = measure(cfg, res["points"]["names"], xy, cam, res["clip"]["inches_per_pixel"], check)
    print(cfg["clip"], "lead hip edge from address, in:", " ".join("%s %s" % (p, v) for p, v in out["at"].items()), "| rows", list(out["rows_used"].values()))


def measure(cfg, names, xy, cam, ipp, check=False):
    """xy: points as filmed, per frame. cam: 2x3 camera correction per frame. Returns {"at": {P: inches}} and writes hipline.json."""
    clip, v = cfg["clip"], cfg["views"]["face-on"]
    out_dir = ROOT / "out" / clip / "face-on"
    I = {n: i for i, n in enumerate(names)}
    lead = "l" if cfg.get("handed", "right") == "right" else "r"
    sign = v["positive_x"]
    pos = v["positions"]
    f1 = min(pos["P1"], len(xy) - 1)
    M1 = cam[min(f1, len(cam) - 1)]
    pts1 = np.nan_to_num(np.array(xy[f1], float)) @ M1[:, :2].T + M1[:, 2]
    w0 = max(1.0, abs(float(pts1[I["l_hip"], 0] - pts1[I["r_hip"], 0])))

    cap = cv2.VideoCapture(str(ROOT / "clips" / clip / "face-on.mp4"))
    frames = {}
    try:
        if cap.isOpened():
            for p, f in pos.items():
                f_clamped = min(f, len(xy) - 1)
                cap.set(cv2.CAP_PROP_POS_FRAMES, f_clamped)
                ok, fr = cap.read()
                if not ok or fr is None:
                    continue
                # shift the picture so the camera's movement is gone and every frame lines up with address
                M = cam[min(f_clamped, len(cam) - 1)]
                fr = cv2.warpAffine(fr, M, (fr.shape[1], fr.shape[0]))
                pts = np.nan_to_num(np.array(xy[f_clamped], float)) @ M[:, :2].T + M[:, 2]
                labimg = cv2.cvtColor(cv2.GaussianBlur(fr, (5, 5), 0), cv2.COLOR_BGR2LAB)
                frames[p] = body_mask(fr, pts, I, w0), fr, labimg
    finally:
        cap.release()

    out = {"clip": clip, "what": "outside edge of the lead hip, belt to mid thigh, sideways from address", "unit": "in", "at": {}, "rows_used": {}}
    if "P1" not in frames:
        for p in pos:
            out["at"][p] = None
            out["rows_used"][p] = 0
        (out_dir / "hipline.json").write_text(json.dumps(out, indent=1))
        return out

    hip = pts1[I[lead + "_hip"]]
    knee = pts1[I[lead + "_knee"]]
    trail_hip = pts1[I[("r" if lead == "l" else "l") + "_hip"]]
    width = max(1.0, abs(float(hip[0] - trail_hip[0])))
    frame_h = frames["P1"][1].shape[0]
    rows = np.linspace(hip[1] + 0.05 * (knee[1] - hip[1]), hip[1] + 0.5 * (knee[1] - hip[1]), 12).astype(int)
    rows = np.clip(rows, 0, frame_h - 1)
    edges = {}
    for p, f in pos.items():
        if p not in frames:
            edges[p] = [None] * len(rows)
            continue
        f_clamped = min(f, len(xy) - 1)
        M = cam[min(f_clamped, len(cam) - 1)]
        h = M[:, :2] @ np.nan_to_num(np.array(xy[f_clamped][I[lead + "_hip"]], float)) + M[:, 2]
        k = M[:, :2] @ np.nan_to_num(np.array(xy[f_clamped][I[lead + "_knee"]], float)) + M[:, 2]
        ex = []
        for y in rows:
            t = (y - h[1]) / max(k[1] - h[1], 1)
            x_in = h[0] + np.clip(t, 0, 1) * (k[0] - h[0])     # on the thigh bone line at this height
            ex.append(edge_x(frames[p][0], y, x_in, sign, 1.2 * width, *((frames[p][2], (frames["P1"][2], frames["P1"][0])) if p != "P1" else ())))
        edges[p] = ex
    base = edges["P1"]
    for p in pos:
        d = [sign * (e - b) * ipp for e, b in zip(edges[p], base) if e is not None and b is not None]
        out["at"][p] = round(float(np.median(d)), 1) if len(d) >= 5 else None
        out["rows_used"][p] = len(d)
    (out_dir / "hipline.json").write_text(json.dumps(out, indent=1))
    if check:
        for p in ("P1", "P7"):
            if p not in frames or p not in edges:
                continue
            img = frames[p][1].copy()
            for y, b, e in zip(rows, base, edges[p]):
                if b is not None:
                    cv2.circle(img, (int(b), int(y)), 3, (60, 60, 255), -1)
                if e is not None and p != "P1":
                    cv2.circle(img, (int(e), int(y)), 3, (0, 221, 255), -1)
            y0, y1 = int(max(0, hip[1] - 2.2 * width)), int(min(img.shape[0], knee[1] + 1.2 * width))
            x0, x1 = int(max(0, hip[0] - 3 * width)), int(min(img.shape[1], hip[0] + 3 * width))
            crop = img[y0:y1, x0:x1]
            if crop.size > 0:
                cv2.imwrite(str(out_dir / f"hipline-check-{p}.jpg"), crop)

    return out

if __name__ == "__main__":
    run(sys.argv[1], "--check" in sys.argv)
