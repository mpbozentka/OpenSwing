"""Step 2: measurements one camera does well, per view, at P1-P10.

Usage: uv run python lab/measure.py markers/rory-sim.json

Reads the cleaned skeleton points (out/<clip>/<view>/points.npz) and the P1-P10 marker frames,
writes out/<clip>/<view>/result.json for the viewer.
"""
import json, sys
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
P_NAMES = {"P1": "Address", "P2": "Shaft parallel, takeaway", "P3": "Lead arm parallel, backswing", "P4": "Top",
           "P5": "Lead arm parallel, downswing", "P6": "Shaft parallel, downswing", "P7": "Impact",
           "P8": "Shaft parallel, follow-through", "P9": "Trail arm parallel", "P10": "Finish"}
BONES = [("head","neck"),("neck","l_shoulder"),("neck","r_shoulder"),("l_shoulder","l_elbow"),("l_elbow","l_wrist"),
         ("r_shoulder","r_elbow"),("r_elbow","r_wrist"),("neck","hip"),("hip","l_hip"),("hip","r_hip"),
         ("l_hip","l_knee"),("l_knee","l_ankle"),("r_hip","r_knee"),("r_knee","r_ankle"),("l_ankle","l_heel"),
         ("l_ankle","l_big_toe"),("r_ankle","r_heel"),("r_ankle","r_big_toe")]


def angle3(a, b, c):
    """Angle at b, degrees, per frame."""
    u, v = a - b, c - b
    cos = (u * v).sum(1) / (np.linalg.norm(u, axis=1) * np.linalg.norm(v, axis=1) + 1e-9)
    return np.degrees(np.arccos(np.clip(cos, -1, 1)))


def lean(lower, upper, sign):
    """Lean of the line lower->upper from straight up, degrees. sign=+1: leaning toward +x is positive."""
    d = upper - lower
    return np.degrees(np.arctan2(sign * d[:, 0], -d[:, 1]))


def wobble(series, win=9):
    """Frame-to-frame tracking wobble: typical gap between the value and its own short running average."""
    s = np.asarray(series, float)
    if len(s) == 0 or not np.isfinite(s).any():
        return 0.0
    w = min(win, len(s) if len(s) % 2 == 1 else max(1, len(s) - 1))
    if w < 3:
        return 0.0
    k = np.ones(w) / w
    sm = np.convolve(np.pad(s, w // 2, mode="edge"), k, mode="valid")
    diff = np.abs(s - sm)
    return float(np.nanmedian(diff) * 1.4826 * 2) if np.isfinite(diff).any() else 0.0


def turn_from_width(dx, w0, view, pos, can_pass_side_on=True):
    """Rough turn (degrees, open to target positive, closed negative) from how wide a body line looks.
    dx: signed on-screen width lead minus trail, already flipped so that it is positive when the lead side
    is toward the target (face on) or toward the ball (down the line). w0: the line's full width in pixels.
    Face on the width shrinks with the cosine of turn; down the line it grows with the sine."""
    dx = np.asarray(dx, float)
    T = len(dx)
    if T == 0 or not np.isfinite(w0) or abs(float(w0)) < 1e-9:
        return np.full(T, np.nan)
    r = np.clip(dx / w0, -1, 1)
    out = np.zeros(T)
    p4 = int(np.clip(pos["P4"], 0, T - 1))
    p7 = int(np.clip(pos["P7"], 0, T - 1))
    if view == "face-on":
        mag = np.degrees(np.arccos(r))            # 0 square, 90 side on, >90 past side on
        # one camera cannot tell shut from open: the body is shut until it passes square on the way down
        seg = mag[p4:min(T, p7 + 40)]
        if len(seg) > 0 and np.isfinite(seg).any():
            lo = p4 + int(np.nanargmin(seg))
        else:
            lo = p7
        out[:lo] = -mag[:lo]; out[lo:] = mag[lo:]
    else:
        a = -np.degrees(np.arcsin(r))             # shut negative; folds back on itself past 90
        out = a.copy()
        # backswing fold: if it reaches side on before the top, mirror the stretch around the top
        seg = a[:p7]
        if can_pass_side_on and len(seg) > 0 and np.isfinite(seg).any() and np.nanmin(seg) < -75:
            pre = a[:p4 + 1]
            mid = a[p4:p7]
            if len(pre) > 0 and np.isfinite(pre).any() and len(mid) > 0 and np.isfinite(mid).any():
                i1 = int(np.nanargmin(pre)); i2 = p4 + int(np.nanargmin(mid))
                if i2 > i1:
                    out[i1:i2 + 1] = -180 - a[i1:i2 + 1]
        # follow-through fold
        post = a[p7:]
        if len(post) > 0 and np.isfinite(post).any() and np.nanmax(post) > 75:
            j = p7 + int(np.nanargmax(post))
            out[j:] = 180 - a[j:]
    return out


def compute_stand_px(P):
    """Standing height in pixels from heel-to-head 99th percentile, floored by summed skeleton segments on cropped/crouched clips."""
    heel = np.maximum(P("l_heel")[:, 1], P("r_heel")[:, 1])
    span = heel - P("head")[:, 1]
    stand_px = float(np.nanpercentile(span, 99)) if np.isfinite(span).any() else np.nan

    def seg_len(a, b):
        v = np.linalg.norm(P(a) - P(b), axis=1)
        return float(np.nanpercentile(v, 95)) if np.isfinite(v).any() else np.nan

    parts = [
        seg_len("head", "neck"),
        seg_len("neck", "hip"),
        float(np.nanmean([seg_len("l_hip", "l_knee"), seg_len("r_hip", "r_knee")])),
        float(np.nanmean([seg_len("l_knee", "l_ankle"), seg_len("r_knee", "r_ankle")])),
    ]
    seg_height = float(sum(parts)) if all(np.isfinite(x) for x in parts) else np.nan
    if (not np.isfinite(stand_px) or stand_px <= 0) or (np.isfinite(seg_height) and seg_height > 0 and stand_px < 0.78 * seg_height):
        if np.isfinite(seg_height) and seg_height > 0:
            stand_px = max(stand_px if np.isfinite(stand_px) else 0.0, 0.85 * seg_height)
    return stand_px


def run(marker_file):
    cfg = json.loads(Path(marker_file).read_text())
    clip = cfg["clip"]; lead = "l" if cfg.get("handed", "right") == "right" else "r"; trail = "r" if lead == "l" else "l"
    index = {"clip": clip, "title": cfg["title"], "note": cfg.get("note", ""), "views": {}}
    for view, vcfg in cfg["views"].items():
        d = np.load(ROOT / "out" / clip / view / "points.npz", allow_pickle=True)
        names = [str(n) for n in d["names"]]; I = {n: i for i, n in enumerate(names)}
        raw = d["clean"]; state = d["state"]; T = len(raw); W, H = [int(v) for v in d["size"]]
        # measure on points with the camera's own movement taken out (lab/stabilize.py); draw with the points as filmed
        xy = raw; camera = None; cam = None; A_cam = None
        cam_file = ROOT / "out" / clip / view / "camera.json"
        if cam_file.exists():
            cam = json.loads(cam_file.read_text()); A = np.array(cam["matrix"])[:T]
            if len(A) == T:
                A_cam = A
                xy = np.einsum("fab,fjb->fja", A[:, :, :2], raw) + A[:, None, :, 2]
                camera = dict(cam["summary"], corrected=True)
        rep = json.loads((ROOT / "out" / clip / view / "report.json").read_text())
        P = lambda n: xy[:, I[n]]
        hip = (P("l_hip") + P("r_hip")) / 2
        sho = (P("l_shoulder") + P("r_shoulder")) / 2
        head = np.nanmean(np.stack([P(n) for n in ["nose", "l_eye", "r_eye", "l_ear", "r_ear"]]), 0)
        # scale: tallest he ever stands on screen (the finish) is taken as his full height, with segment-length floor
        stand_px = compute_stand_px(P)
        if not np.isfinite(stand_px) or stand_px <= 0:
            stand_px = max(float(H) * 0.6, 1.0)
        in_per_px = cfg["height_in"] / stand_px
        f1 = vcfg["positions"]["P1"]
        tx = vcfg["positive_x"]  # +1 if the positive direction (target or ball) is toward the right of the picture

        M = []
        hip_edge = None
        pelvis_sway_arr = None
        def add(id, label, sub, unit, trust, series, why, from_address=False):
            s = np.asarray(series, float)
            if from_address: s = s - s[f1]
            M.append({"id": id, "label": label, "sub": sub, "unit": unit, "trust": trust, "why": why,
                      "from_address": from_address, "wobble": round(wobble(s), 2),
                      "series": [None if np.isnan(v) else round(float(v), 2) for v in s],
                      "at": {p: (None if np.isnan(s[f]) else round(float(s[f]), 1)) for p, f in vcfg["positions"].items()}})

        across = "moves across the picture"

        def club_measures():
            """Shaft lean and wrist angles from the shaft found by lab/club.py. Nothing is added if the club was not tracked."""
            cj = ROOT / "out" / clip / view / "club.json"
            if not cj.exists():
                return
            from scipy.signal import medfilt
            cj_ = json.loads(cj.read_text())
            ang = np.array(cj_["angle_deg"], float)[:T]
            if len(ang) < T:
                return
            a = np.radians(ang)
            raw_dx, raw_dy = np.cos(a), np.sin(a)                         # unsmoothed hands-to-clubhead unit vector
            if A_cam is not None and not cj_.get("stabilized"):
                rot = np.einsum("fab,fb->fa", A_cam[:, :, :2], np.stack([raw_dx, raw_dy], axis=1))
                nrm = np.maximum(np.linalg.norm(rot, axis=1, keepdims=True), 1e-9)
                raw_dx, raw_dy = rot[:, 0] / nrm[:, 0], rot[:, 1] / nrm[:, 0]
            win = min(5, T if T % 2 == 1 else max(1, T - 1))
            dx = medfilt(raw_dx, win) if win >= 3 else raw_dx.copy()      # smoothed for general frame-by-frame display
            dy = medfilt(raw_dy, win) if win >= 3 else raw_dy.copy()
            fore = P(f"{lead}_wrist") - P(f"{lead}_elbow")               # lead forearm, elbow to wrist
            fl = np.maximum(np.linalg.norm(fore, axis=1), 1e-6)
            between = np.degrees(np.arccos(np.clip((fore[:, 0] * dx + fore[:, 1] * dy) / fl, -1, 1)))
            club_seen = "from the shaft found in the video; a guess where the club is blurred or hidden by the body"
            if view == "face-on":
                # club hanging below the hands and not past impact: address, early takeaway, and the last part of the downswing
                down = (dy > 0.7) & (np.arange(T) <= vcfg["positions"]["P7"] + 3)
                lean_ = np.where(down, np.degrees(np.arctan2(-tx * dx, dy)), np.nan)
                add("shaft_lean", "Shaft lean", "handle ahead of the clubhead is +", "°", "Fair", lean_, club_seen + ". Shown at address and coming into impact, where the club hangs below the hands")
                arm_lean = np.degrees(np.arctan2(-tx * fore[:, 0], fore[:, 1]))
                bow = np.where(down & (fore[:, 1] / fl > 0.35), lean_ - arm_lean, np.nan)
                add("lead_wrist", "Lead wrist", "bowed is +, cupped is −", "°", "Fair", bow,
                    "the bend between the lead forearm and the shaft as seen face on. Shown at address and coming into impact, where face on shows it")
                # Impact falls between two video frames and the shaft swings a long way in one frame. At the moment of
                # contact the clubhead is at the ball, so use unsmoothed raw_dx/raw_dy to find the exact ball-crossing instant.
                try:
                    hp = np.array(cj_["hands_px"], float)[:T]
                    ball0 = np.array(cam["ball"]["at_address_px"], float)
                    if not cj_.get("stabilized") and A_cam is not None:
                        hp = np.einsum("fab,fb->fa", A_cam[:, :, :2], hp) + A_cam[:, :, 2]
                    f7 = vcfg["positions"]["P7"]
                    raw_lean = np.degrees(np.arctan2(-tx * raw_dx, raw_dy))
                    to_ball = np.degrees(np.arctan2(tx * (hp[:, 0] - ball0[0]), ball0[1] - hp[:, 1]))
                    gap = raw_lean - to_ball                                              # + while the clubhead is still short of the ball
                    for g in range(max(1, f7 - 2), min(T - 1, f7 + 3)):
                        if gap[g] > 0 >= gap[g + 1]:
                            t_ = gap[g] / (gap[g] - gap[g + 1])
                            at_ball = float(to_ball[g] + t_ * (to_ball[g + 1] - to_ball[g]))
                            arm_ = float(arm_lean[g] + t_ * (arm_lean[g + 1] - arm_lean[g]))
                            how = " The impact number is read at the instant the clubhead reaches the ball, between two frames"
                            M[-2]["at"]["P7"] = round(at_ball, 1); M[-2]["why"] += "." + how
                            M[-1]["at"]["P7"] = round(at_ball - arm_, 1); M[-1]["why"] += "." + how
                            break
                except Exception:
                    pass
                add("wrist_hinge", "Wrist hinge", "lead arm to shaft, 180 is a straight line", "°", "Fair", 180 - between,
                    "the angle between the lead forearm and the shaft as seen face on, the lag you would draw on the video. " + club_seen)
            else:
                add("arm_shaft", "Arm to shaft", "lead arm to shaft, 180 is a straight line", "°", "Rough", 180 - between,
                    "as seen down the line. The club is hard to find from this side early in the takeaway and after impact")
        if view == "face-on":
            sway_raw = tx * hip[:, 0] * in_per_px
            pelvis_sway_arr = sway_raw - sway_raw[f1]
            add("pelvis_sway", "Pelvis sway", "toward target", "in", "Good", sway_raw, across, True)
            # Hip slide as a coach draws it: the outside edge of the lead hip, address to each P position.
            # One number only. The edge is corrected for pelvis turn further down, once the turn is known.
            try:
                try:
                    from lab import hipline
                except ImportError:
                    import hipline
                A_ = A_cam if A_cam is not None else np.tile(np.array([[1., 0, 0], [0, 1, 0]]), (T, 1, 1))
                hl = hipline.measure(cfg, names, raw, A_, in_per_px)["at"]
                if all(hl.get(p) is not None for p in ("P1", "P7")):
                    hip_edge = hl
            except Exception as e:
                print("   hip edge not found, keeping the middle of the hips:", e)
            add("pelvis_lift", "Pelvis lift", "up from address", "in", "Good", -hip[:, 1] * in_per_px, across, True)
            add("head_sway", "Head sway", "toward target", "in", "Good", tx * head[:, 0] * in_per_px, across, True)
            add("head_lift", "Head lift", "up from address", "in", "Good", -head[:, 1] * in_per_px, across, True)
            add("side_bend", "Side bend", "upper body leaning away from target", "°", "Good", lean(hip, sho, -tx),
                "moves across the picture, but turn mixes into it late in the swing")
            add("lead_knee", "Lead knee", "180 is straight", "°", "Fair",
                angle3(P(f"{lead}_hip"), P(f"{lead}_knee"), P(f"{lead}_ankle")), "worse when the leg points at the camera")
            add("trail_elbow", "Trail elbow", "180 is straight", "°", "Fair",
                angle3(P(f"{trail}_shoulder"), P(f"{trail}_elbow"), P(f"{trail}_wrist")), "worse when the arm points at the camera")
            add("lead_elbow", "Lead elbow", "180 is straight", "°", "Fair",
                angle3(P(f"{lead}_shoulder"), P(f"{lead}_elbow"), P(f"{lead}_wrist")), "worse when the arm points at the camera")
            club_measures()
        else:
            add("forward_bend", "Forward bend", "upper body leaning toward the ball", "°", "Good", lean(hip, sho, tx),
                "moves across the picture, but turn mixes into it away from address")
            add("pelvis_thrust", "Toward the ball", "pelvis, from address", "in", "Good", tx * hip[:, 0] * in_per_px, across, True)
            add("pelvis_lift", "Pelvis lift", "up from address", "in", "Good", -hip[:, 1] * in_per_px, across, True)
            add("head_thrust", "Head toward the ball", "from address", "in", "Good", tx * head[:, 0] * in_per_px, across, True)
            add("head_lift", "Head lift", "up from address", "in", "Good", -head[:, 1] * in_per_px, across, True)
            add("trail_knee", "Trail knee", "180 is straight", "°", "Fair",
                angle3(P(f"{trail}_hip"), P(f"{trail}_knee"), P(f"{trail}_ankle")), "worse when the leg points at the camera")
            club_measures()

        # --- Rough: turn guessed from how wide the shoulders and hips look. One camera hides this motion. ---
        pos = vcfg["positions"]; widths = {}
        for seg, a_, b_, lab in [("chest", f"{lead}_shoulder", f"{trail}_shoulder", "Chest turn"),
                                 ("pelvis", f"{lead}_hip", f"{trail}_hip", "Pelvis turn")]:
            dx = tx * (P(a_)[:, 0] - P(b_)[:, 0])
            norms = np.linalg.norm(P(a_) - P(b_), axis=1)
            w0 = float(np.nanpercentile(norms, 98)) if np.isfinite(norms).any() else np.nan
            widths[seg] = (dx / w0) if (np.isfinite(w0) and abs(w0) > 1e-9) else np.full(T, np.nan)
            t = turn_from_width(dx, w0, view, pos, can_pass_side_on=(seg == "chest"))  # a pelvis does not turn past side on going back
            add(f"{seg}_turn", lab, "open to the target is +, shut is −", "°", "Rough", t,
                "turn is guessed from how wide the " + ("shoulders" if seg == "chest" else "hips") + " look to one camera")
        if view == "face-on" and hip_edge and pelvis_sway_arr is not None:
            # An open pelvis is seen partly end on, so its outside edge sits closer to its centre than at address.
            # Add that back so the number is the slide of the pelvis centre. Pelvis taken as 0.2 of height wide, 0.64 as deep.
            hl = hip_edge
            turn = np.radians(np.clip(np.abs(np.array([np.nan if v is None else v for v in M[-1]["series"]], float)), 0, 90))
            a_ = 0.1 * cfg["height_in"]; b_ = 0.64 * a_
            half = np.sqrt((a_ * np.cos(turn)) ** 2 + (b_ * np.sin(turn)) ** 2)
            fix = np.nan_to_num(half[f1] - half)
            pm = next(m for m in M if m["id"] == "pelvis_sway")
            pts_f, pts_off = [], []
            for p, f in sorted(vcfg["positions"].items(), key=lambda kv: kv[1]):
                if hl.get(p) is not None and 0 <= f < T and np.isfinite(pelvis_sway_arr[f]):
                    pts_f.append(f)
                    pts_off.append((hl[p] + float(fix[f])) - float(pelvis_sway_arr[f]))
            if pts_f:
                offset = np.interp(np.arange(T), pts_f, pts_off)
                new_series = pelvis_sway_arr + offset
                pm.update(label="Hip slide", sub="pelvis centre, toward target",
                          why="outside edge of the lead hip at each P position, corrected for how far the pelvis has turned; good to about half an inch",
                          wobble=round(wobble(new_series), 2),
                          series=[None if np.isnan(v_) else round(float(v_), 2) for v_ in new_series],
                          at={p: (None if hl.get(p) is None else round(hl[p] + float(fix[f]), 1)) for p, f in vcfg["positions"].items()})
        ch = np.array([np.nan if v is None else v for v in M[-2]["series"]]); pe = np.array([np.nan if v is None else v for v in M[-1]["series"]])
        add("x_factor", "X-factor", "chest turn minus pelvis turn", "°", "Rough", np.abs(ch - pe), "built from two guessed turns")
        np.savez(ROOT / "out" / clip / view / "widths.npz", chest=widths["chest"], pelvis=widths["pelvis"])

        hands = (raw[:, I["l_wrist"]] + raw[:, I["r_wrist"]]) / 2
        clip_meta = {"id": clip, "title": cfg["title"], "view": view, "video": f"clips/{clip}/{view}.mp4",
                     "fps": float(d["fps"]), "frames": T, "width": W, "height": H,
                     "capture_note": cfg.get("capture_note", ""), "inches_per_pixel": round(in_per_px, 4)}
        if vcfg.get("source_fps") is not None:
            clip_meta["source_fps"] = vcfg["source_fps"]
        res = {
            "camera": camera,
            "clip": clip_meta,
            "tracking": {"model": rep["model"], "arms_seen": rep["arms_seen_frames"], "arms_filled": rep["arms_filled_frames"],
                         "arms_lost": rep["arms_lost_frames"]},
            "positions": [{"p": p, "frame": f, "name": P_NAMES[p]} for p, f in vcfg["positions"].items()],
            "markers_source": cfg.get("markers_source", ""),
            "points": {"names": names, "bones": BONES,
                       "xy": [[None if np.isnan(p[0]) else [round(float(p[0]), 1), round(float(p[1]), 1)] for p in fr] for fr in raw],
                       "state": state.tolist()},
            "hand_path": [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in hands],
            "measurements": M,
        }
        out = ROOT / "out" / clip / view / "result.json"
        def clean(x):                      # a frame where tracking was lost must be saved as "no value", which browsers can read
            if isinstance(x, float): return x if np.isfinite(x) else None
            if isinstance(x, dict): return {k: clean(v) for k, v in x.items()}
            if isinstance(x, (list, tuple)): return [clean(v) for v in x]
            return x
        out.write_text(json.dumps(clean(res), allow_nan=False))
        index["views"][view] = f"out/{clip}/{view}/result.json"
        print(view, "scale %.3f in/px" % in_per_px)
        for m in M:
            print("  %-22s %-5s wob %-5s " % (m["label"], m["trust"], m["wobble"]), " ".join("%6s" % m["at"][p] for p in vcfg["positions"]))
    (ROOT / "out" / clip / "swing.json").write_text(json.dumps(index, indent=1))

if __name__ == "__main__":
    run(sys.argv[1])
