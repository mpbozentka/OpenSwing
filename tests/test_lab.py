"""Unit and integration tests for lab/ tracking, stabilization, measurement, and 3D fusion."""

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lab import add_swing, fuse3d, hipline, measure, stabilize, track

NAMES = track.NAMES
IDX = track.IDX


def make_standing_skeleton(T, cx=320.0, ground_y=520.0, scale=1.0, crouch=1.0):
    """Build a synthetic (T, 26, 2) face-on golfer skeleton in image coordinates (y down).

    scale=1.0 produces ~340 px standing height (roughly rory-sim proportions on 720p).
    crouch < 1.0 compresses vertical spine/leg height while preserving segment lengths via knee/hip flex.
    """
    xy = np.zeros((T, len(NAMES), 2), dtype=float)
    # Proportions relative to height H ~ 340 * scale (rory-sim / rory-iron proportions)
    H = 340.0 * scale

    def set_pt(name, dx, dy_up):
        xy[:, IDX[name], 0] = cx + dx
        xy[:, IDX[name], 1] = ground_y - dy_up

    # Feet on ground
    set_pt("l_heel", 22 * scale, 4 * scale)
    set_pt("r_heel", -22 * scale, 4 * scale)
    set_pt("l_ankle", 24 * scale, 16 * scale)
    set_pt("r_ankle", -24 * scale, 16 * scale)
    set_pt("l_big_toe", 36 * scale, 2 * scale)
    set_pt("r_big_toe", -36 * scale, 2 * scale)
    set_pt("l_small_toe", 34 * scale, 3 * scale)
    set_pt("r_small_toe", -34 * scale, 3 * scale)

    # Legs: bend knees forward when crouched so thigh/shin segment lengths stay constant
    shin_len = 0.27 * H
    thigh_len = 0.25 * H
    torso_len = 0.33 * H
    head_len = 0.14 * H

    knee_dy = shin_len * crouch
    knee_dx = np.sqrt(max(0.0, shin_len ** 2 - knee_dy ** 2))
    hip_dy = knee_dy + thigh_len * crouch
    hip_dx = knee_dx - np.sqrt(max(0.0, thigh_len ** 2 - (thigh_len * crouch) ** 2))

    set_pt("l_knee", 24 * scale + knee_dx, 16 * scale + knee_dy)
    set_pt("r_knee", -24 * scale + knee_dx, 16 * scale + knee_dy)
    set_pt("l_hip", 20 * scale + hip_dx, 16 * scale + hip_dy)
    set_pt("r_hip", -20 * scale + hip_dx, 16 * scale + hip_dy)
    set_pt("hip", hip_dx, 16 * scale + hip_dy)

    # Torso & head: lean forward when crouched so torso and head-neck segment lengths stay constant
    torso_dy = torso_len * crouch
    torso_dx = np.sqrt(max(0.0, torso_len ** 2 - torso_dy ** 2))
    neck_x = hip_dx + torso_dx
    neck_up = 16 * scale + hip_dy + torso_dy
    sho_up = neck_up - 0.03 * H * crouch

    head_dy = head_len * crouch
    head_dx = np.sqrt(max(0.0, head_len ** 2 - head_dy ** 2))
    head_x = neck_x + head_dx
    head_up = neck_up + head_dy

    set_pt("l_shoulder", 34 * scale + neck_x, sho_up)
    set_pt("r_shoulder", -34 * scale + neck_x, sho_up)
    set_pt("neck", neck_x, neck_up)
    set_pt("head", head_x, head_up)
    set_pt("nose", neck_x + 0.5 * head_dx, neck_up + 0.5 * head_dy)
    set_pt("l_eye", 6 * scale + neck_x + 0.6 * head_dx, neck_up + 0.6 * head_dy)
    set_pt("r_eye", -6 * scale + neck_x + 0.6 * head_dx, neck_up + 0.6 * head_dy)
    set_pt("l_ear", 12 * scale + neck_x + 0.5 * head_dx, neck_up + 0.5 * head_dy)
    set_pt("r_ear", -12 * scale + neck_x + 0.5 * head_dx, neck_up + 0.5 * head_dy)

    # Arms hanging down toward address
    set_pt("l_elbow", 22 * scale + neck_x, max(40.0 * scale, sho_up - 0.15 * H))
    set_pt("r_elbow", -22 * scale + neck_x, max(40.0 * scale, sho_up - 0.15 * H))
    set_pt("l_wrist", 6 * scale + neck_x, max(20.0 * scale, sho_up - 0.29 * H))
    set_pt("r_wrist", -6 * scale + neck_x, max(20.0 * scale, sho_up - 0.29 * H))
    return xy


def make_synthetic_swing_xy(T=80):
    """Build a synthetic face-on golf swing (T, 26, 2) with clear address, backswing, top, impact, finish."""
    xy = make_standing_skeleton(T)
    t = np.linspace(0.0, 1.0, T)
    # Phase timeline:
    # 0.00 - 0.12: still at address
    # 0.12 - 0.45: backswing (hands go trail & up above shoulder)
    # 0.45 - 0.60: fast downswing through impact
    # 0.60 - 0.80: follow-through (hands go lead & up)
    # 0.80 - 1.00: calm finish
    hx = np.zeros(T)
    hy = np.zeros(T)
    base_x, base_y = 320.0, 340.0
    for i, u in enumerate(t):
        if u <= 0.12:
            hx[i], hy[i] = base_x, base_y
        elif u <= 0.45:
            p = (u - 0.12) / 0.33
            s = 0.5 - 0.5 * np.cos(np.pi * p)
            hx[i] = base_x - 95.0 * s
            hy[i] = base_y - 180.0 * s
        elif u <= 0.60:
            p = (u - 0.45) / 0.15
            hx[i] = (base_x - 95.0) + 115.0 * (p ** 1.3)
            hy[i] = (base_y - 180.0) + 195.0 * (p ** 1.4)
        elif u <= 0.80:
            p = (u - 0.60) / 0.20
            s = 0.5 - 0.5 * np.cos(np.pi * p)
            hx[i] = (base_x + 20.0) + 90.0 * s
            hy[i] = (base_y + 15.0) - 185.0 * s
        else:
            hx[i], hy[i] = base_x + 110.0, base_y - 170.0

    xy[:, IDX["l_wrist"], 0] = hx + 3.0
    xy[:, IDX["l_wrist"], 1] = hy
    xy[:, IDX["r_wrist"], 0] = hx - 3.0
    xy[:, IDX["r_wrist"], 1] = hy + 2.0
    # Slight elbow follow
    xy[:, IDX["l_elbow"]] = 0.5 * (xy[:, IDX["l_shoulder"]] + xy[:, IDX["l_wrist"]])
    xy[:, IDX["r_elbow"]] = 0.5 * (xy[:, IDX["r_shoulder"]] + xy[:, IDX["r_wrist"]])
    return xy


class TestTrack(unittest.TestCase):
    """Tests for lab/track.py cleaning and multi-person anchor selection."""

    def test_clean_normal_glitch_and_gaps(self):
        T, K = 30, len(NAMES)
        xy = make_standing_skeleton(T)
        # Smooth linear motion on wrist
        xy[:, IDX["l_wrist"], 0] = np.linspace(300.0, 360.0, T)
        xy[:, IDX["l_wrist"], 1] = np.linspace(340.0, 280.0, T)
        sc = np.full((T, K), 0.9, dtype=float)

        # Single-frame glitch spike (> 0.12 * body_h)
        xy[10, IDX["l_wrist"], 0] += 150.0
        # Short gap (3 frames <= MAX_GAP=8) -> filled (state=1)
        sc[15:18, IDX["r_wrist"]] = 0.1
        # Long gap (12 frames > MAX_GAP=8) -> missing (state=2, NaN)
        sc[10:22, IDX["nose"]] = 0.1

        cleaned, state = track.clean(xy, sc, body_h=340.0)
        self.assertEqual(cleaned.shape, xy.shape)
        self.assertEqual(state.shape, (T, K))
        # Glitch frame should be filled and close to true smooth line (~320.7)
        self.assertEqual(state[10, IDX["l_wrist"]], 1)
        self.assertLess(abs(cleaned[10, IDX["l_wrist"], 0] - 320.7), 5.0)
        # Short gap filled
        self.assertTrue(np.all(state[15:18, IDX["r_wrist"]] == 1))
        self.assertTrue(np.all(np.isfinite(cleaned[15:18, IDX["r_wrist"]])))
        # Long gap marked missing and NaN
        self.assertTrue(np.all(state[10:22, IDX["nose"]] == 2))
        self.assertTrue(np.all(np.isnan(cleaned[10:22, IDX["nose"]])))

    def test_clean_short_clips_and_all_nan_keypoint(self):
        # T=4 (< 5 seen frames): all keypoints marked missing cleanly without crash
        xy4 = make_standing_skeleton(4)
        sc4 = np.full((4, len(NAMES)), 0.9)
        cl4, st4 = track.clean(xy4, sc4, body_h=340.0)
        self.assertTrue(np.all(st4 == 2))
        self.assertTrue(np.all(np.isnan(cl4)))

        # T=6 with one all-NaN keypoint (even with high confidence score)
        xy6 = make_standing_skeleton(6)
        xy6[:, IDX["nose"], :] = np.nan
        sc6 = np.full((6, len(NAMES)), 0.9)
        cl6, st6 = track.clean(xy6, sc6, body_h=340.0)
        self.assertTrue(np.all(st6[:, IDX["nose"]] == 2))
        self.assertTrue(np.all(np.isnan(cl6[:, IDX["nose"]])))
        # Other valid keypoints remain seen and finite
        self.assertTrue(np.all(st6[:, IDX["l_hip"]] == 0))
        self.assertTrue(np.all(np.isfinite(cl6[:, IDX["l_hip"]])))

        # T=0 empty clip
        cl0, st0 = track.clean(np.zeros((0, len(NAMES), 2)), np.zeros((0, len(NAMES))), body_h=340.0)
        self.assertEqual(cl0.shape, (0, len(NAMES), 2))
        self.assertEqual(st0.shape, (0, len(NAMES)))

    def test_multiperson_selection_rejects_far_bystander_jump(self):
        golfer_base = make_standing_skeleton(1, cx=220.0, ground_y=520.0, scale=1.0)[0]
        bystander_base = make_standing_skeleton(1, cx=680.0, ground_y=500.0, scale=0.7)[0]
        sc_ok = np.full(len(NAMES), 0.9, dtype=float)

        # 8 frames: frames 0..2 golfer + bystander; frame 3 ONLY far-away bystander; frames 4..7 golfer returns
        detections = []
        for f in range(8):
            g = golfer_base.copy()
            g[:, 0] += f * 1.5
            b = bystander_base.copy()
            if f == 3:
                detections.append((np.stack([b]), np.stack([sc_ok])))
            else:
                detections.append((np.stack([b, g]), np.stack([sc_ok, sc_ok])))

        class FakeCap:
            def __init__(self, n):
                self.i = 0
                self.n = n

            def isOpened(self):
                return True

            def get(self, prop):
                if prop == cv2.CAP_PROP_FPS:
                    return 30.0
                if prop == 3:
                    return 960
                if prop == 4:
                    return 640
                if prop == cv2.CAP_PROP_FRAME_COUNT:
                    return self.n
                return 0

            def read(self):
                if self.i >= self.n:
                    return False, None
                self.i += 1
                return True, np.zeros((640, 960, 3), dtype=np.uint8)

            def release(self):
                pass

        class FakeModel:
            def __init__(self, **kwargs):
                self.i = 0

            def __call__(self, frame):
                kp, sc = detections[self.i]
                self.i += 1
                return kp, sc

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            argv = ["track.py", "fake.mp4", str(out_dir)]
            with mock.patch.object(sys, "argv", argv), \
                 mock.patch.object(track.cv2, "VideoCapture", return_value=FakeCap(len(detections))), \
                 mock.patch.object(track, "BodyWithFeet", FakeModel), \
                 contextlib.redirect_stdout(io.StringIO()):
                track.main()

            d = np.load(out_dir / "points.npz", allow_pickle=True)
            raw = d["raw"]
            scores = d["scores"]
            cleaned = d["clean"]
            # Frame 3 only had bystander far away (> 0.35 * body_h) -> must be rejected as NaN/zero score
            self.assertTrue(np.all(np.isnan(raw[3])))
            self.assertTrue(np.all(scores[3] == 0.0))
            # Frames 0..2 and 4..7 must stay anchored to golfer near x=220 (never jump to x=680)
            for f in (0, 1, 2, 4, 5, 6, 7):
                cx_f = float(np.nanmean(raw[f, :, 0]))
                self.assertLess(abs(cx_f - (220.0 + f * 1.5)), 20.0)
            # Cleaned gap at frame 3 interpolated near golfer, not bystander
            self.assertLess(abs(float(cleaned[3, IDX["hip"], 0]) - 224.5), 10.0)


class TestAddSwing(unittest.TestCase):
    """Tests for lab/add_swing.py auto_markers."""

    def _save_npz(self, path, xy):
        np.savez_compressed(
            path,
            raw=xy,
            scores=np.ones((len(xy), len(NAMES))),
            clean=xy,
            state=np.zeros((len(xy), len(NAMES)), dtype=np.uint8),
            names=NAMES,
            fps=30.0,
            size=(640, 640),
        )

    def test_auto_markers_normal_swing_right_and_left(self):
        xy = make_synthetic_swing_xy(80)
        with tempfile.TemporaryDirectory() as tmp:
            npz = Path(tmp) / "points.npz"
            self._save_npz(npz, xy)
            pos, tx_fo, tx_dtl = add_swing.auto_markers(npz, lead="l")
            self.assertEqual(list(pos.keys()), add_swing.ORDER)
            vals = [pos[p] for p in add_swing.ORDER]
            self.assertTrue(all(0 <= v < 80 for v in vals))
            self.assertTrue(all(vals[i] < vals[i + 1] for i in range(9)))
            self.assertIn(tx_fo, (-1, 1))
            self.assertIn(tx_dtl, (-1, 1))
            # Right-handed lead shoulder (l_shoulder) is at +x relative to trail (r_shoulder)
            self.assertEqual(tx_fo, 1)

            # Left-handed flips lead/trail shoulder direction
            pos_l, tx_fo_l, tx_dtl_l = add_swing.auto_markers(npz, lead="r")
            self.assertEqual(list(pos_l.keys()), add_swing.ORDER)
            self.assertEqual(tx_fo_l, -1)
            self.assertIn(tx_dtl_l, (-1, 1))

    def test_auto_markers_short_clips_and_nan_wrists(self):
        with tempfile.TemporaryDirectory() as tmp:
            # T = 12 (barely >= 10)
            xy12 = make_synthetic_swing_xy(12)
            p12 = Path(tmp) / "p12.npz"
            self._save_npz(p12, xy12)
            pos12, tx_fo12, tx_dtl12 = add_swing.auto_markers(p12)
            self.assertEqual(list(pos12.keys()), add_swing.ORDER)
            vals12 = [pos12[p] for p in add_swing.ORDER]
            self.assertTrue(all(0 <= v < 12 for v in vals12))
            self.assertTrue(all(vals12[i] < vals12[i + 1] for i in range(9)))
            self.assertIn(tx_fo12, (-1, 1))
            self.assertIn(tx_dtl12, (-1, 1))

            # T = 5 (< 10 fallback)
            xy5 = make_synthetic_swing_xy(5)
            p5 = Path(tmp) / "p5.npz"
            self._save_npz(p5, xy5)
            pos5, tx_fo5, tx_dtl5 = add_swing.auto_markers(p5)
            self.assertEqual(list(pos5.keys()), add_swing.ORDER)
            vals5 = [pos5[p] for p in add_swing.ORDER]
            self.assertTrue(all(0 <= v < 5 for v in vals5))
            self.assertTrue(all(vals5[i] <= vals5[i + 1] for i in range(9)))
            self.assertIn(tx_fo5, (-1, 1))
            self.assertIn(tx_dtl5, (-1, 1))

            # Clip with NaN wrist frames (some partial, some both wrists NaN)
            xy_nan = make_synthetic_swing_xy(40)
            xy_nan[5:12, IDX["l_wrist"]] = np.nan
            xy_nan[10:18, IDX["r_wrist"]] = np.nan
            xy_nan[0, IDX["l_wrist"]] = np.nan
            xy_nan[0, IDX["r_wrist"]] = np.nan
            p_nan = Path(tmp) / "p_nan.npz"
            self._save_npz(p_nan, xy_nan)
            pos_n, tx_fo_n, tx_dtl_n = add_swing.auto_markers(p_nan)
            self.assertEqual(list(pos_n.keys()), add_swing.ORDER)
            vals_n = [pos_n[p] for p in add_swing.ORDER]
            self.assertTrue(all(0 <= v < 40 for v in vals_n))
            self.assertTrue(all(vals_n[i] < vals_n[i + 1] for i in range(9)))
            self.assertIn(tx_fo_n, (-1, 1))
            self.assertIn(tx_dtl_n, (-1, 1))


class TestStabilize(unittest.TestCase):
    """Tests for lab/stabilize.py median filtering and ball-anchored transform preservation."""

    def test_safe_medfilt_short_clips(self):
        for n in (0, 1, 2, 3, 4, 5, 8):
            arr = np.arange(n, dtype=float)
            res = stabilize._safe_medfilt(arr, 11)
            self.assertEqual(res.shape, arr.shape)
            self.assertTrue(np.all(np.isfinite(res)))
        # Removes a single-frame spike on n=7
        spiky = np.array([1.0, 1.0, 1.0, 50.0, 1.0, 1.0, 1.0])
        smoothed = stabilize._safe_medfilt(spiky, 5)
        self.assertEqual(smoothed[3], 1.0)
        # Boundary values must not be dragged toward 0 by zero-padding
        const = np.full(10, 12.0)
        np.testing.assert_allclose(stabilize._safe_medfilt(const, 11), const)

    def test_ball_anchored_stabilization_preserves_rotation_and_zoom(self):
        # Create a textured synthetic video with known camera tilt + zoom + shift over 15 frames
        W, H, T = 480, 360, 15
        rng = np.random.default_rng(42)
        base = np.full((H, W), 40, dtype=np.uint8)
        # Put rich high-contrast corner features in the background (outside golfer box in center)
        for _ in range(120):
            x = int(rng.integers(20, W - 20))
            y = int(rng.integers(100, H - 20))
            if 150 <= x <= 330 and 60 <= y <= 330:
                continue
            cv2.rectangle(base, (x - 4, y - 4), (x + 4, y + 4), int(rng.integers(160, 255)), -1)
        base = cv2.GaussianBlur(base, (3, 3), 0)

        f1 = 2
        f7 = 11
        ball_addr = np.array([250.0, 310.0], dtype=float)
        # Per-frame camera motion (maps address -> frame f)
        cam_zooms = np.linspace(1.0, 1.04, T)
        cam_zooms -= (cam_zooms[f1] - 1.0)  # 1.0 at f1
        cam_degs = np.linspace(-0.5, 2.0, T)
        cam_degs -= cam_degs[f1]            # 0.0 at f1
        cam_shifts = np.stack([np.linspace(-2.0, 10.0, T), np.linspace(1.0, -6.0, T)], axis=1)
        cam_shifts -= cam_shifts[f1]

        # Build frames and ground-truth ball position in each frame
        frames_bgr = []
        ball_track = np.zeros((T, 2), dtype=float)
        for f in range(T):
            ang = np.deg2rad(cam_degs[f])
            c, s_ = np.cos(ang) * cam_zooms[f], np.sin(ang) * cam_zooms[f]
            # Forward transform M_fwd maps address point p_addr -> p_frame
            M_fwd = np.array([[c, -s_, cam_shifts[f, 0]], [s_, c, cam_shifts[f, 1]]], dtype=np.float32)
            warped = cv2.warpAffine(base, M_fwd, (W, H), borderMode=cv2.BORDER_REPLICATE)
            frames_bgr.append(cv2.cvtColor(warped, cv2.COLOR_GRAY2BGR))
            ball_track[f] = M_fwd[:, :2] @ ball_addr + M_fwd[:, 2]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            clip = "stab-test"
            view = "face-on"
            clip_dir = tmp_root / "clips" / clip
            out_dir = tmp_root / "out" / clip / view
            markers_dir = tmp_root / "markers"
            clip_dir.mkdir(parents=True)
            out_dir.mkdir(parents=True)
            markers_dir.mkdir(parents=True)

            # Write lossless-ish synthetic video
            video_path = clip_dir / f"{view}.mp4"
            vw = cv2.VideoWriter(str(video_path), cv2.VideoWriter_fourcc(*"mp4v"), 30.0, (W, H))
            for fr in frames_bgr:
                vw.write(fr)
            vw.release()

            # Skeleton centered in middle so background mask excludes center only
            xy = make_standing_skeleton(T, cx=240.0, ground_y=300.0, scale=0.55)
            np.savez_compressed(
                out_dir / "points.npz",
                raw=xy,
                scores=np.ones((T, len(NAMES))),
                clean=xy,
                state=np.zeros((T, len(NAMES)), dtype=np.uint8),
                names=NAMES,
                fps=30.0,
                size=(W, H),
            )
            pos = {f"P{i}": i for i in range(1, 11)}
            pos["P1"] = f1
            pos["P7"] = f7
            marker_file = markers_dir / f"{clip}.json"
            marker_file.write_text(json.dumps({
                "clip": clip,
                "title": "Stab Test",
                "handed": "right",
                "height_in": 70,
                "views": {view: {"positive_x": 1, "positions": pos}},
            }))

            # Patch find_ball to return the exact transformed ball track (s == 1.0 since max(W, H) <= 960)
            with mock.patch.object(stabilize, "ROOT", tmp_root), \
                 mock.patch.object(stabilize, "find_ball", return_value=(ball_track, 0, f7)), \
                 contextlib.redirect_stdout(io.StringIO()):
                stabilize.run(str(marker_file))

            cam = json.loads((out_dir / "camera.json").read_text())
            self.assertEqual(cam["reference"], "golf ball")
            mats = np.array(cam["matrix"], dtype=float)
            self.assertEqual(mats.shape, (T, 2, 3))

            # 1. Address frame f1 is exact identity and pins ball to b0
            np.testing.assert_allclose(mats[f1], np.array([[1, 0, 0], [0, 1, 0]], float), atol=1e-4)
            b0 = np.array(cam["ball"]["at_address_px"], dtype=float)
            np.testing.assert_allclose(b0, ball_addr, atol=0.5)

            # 2. Background rotation + zoom are preserved (NOT reset to identity!)
            R_late = mats[f7, :, :2]
            zoom_late = float(np.sqrt(abs(np.linalg.det(R_late))))
            tilt_late = float(np.degrees(np.arctan2(R_late[1, 0], R_late[0, 0])))
            # M_corr approximates inverse of M_fwd, so zoom_late ~ 1 / cam_zooms[f7] and tilt_late ~ -cam_degs[f7]
            self.assertAlmostEqual(zoom_late, 1.0 / cam_zooms[f7], delta=0.015)
            self.assertAlmostEqual(tilt_late, -cam_degs[f7], delta=0.5)
            self.assertGreater(abs(tilt_late), 0.5, "Expected non-zero tilt to be preserved")

            # 3. Ball stays pinned to b0 across frames [0..f7]
            for f in range(0, f7 + 1):
                mapped = mats[f, :, :2] @ ball_track[f] + mats[f, :, 2]
                np.testing.assert_allclose(mapped, b0, atol=1.0)


class TestMeasure(unittest.TestCase):
    """Tests for lab/measure.py helpers and end-to-end run()."""

    def test_turn_from_width_edge_cases(self):
        pos_bad = {"P4": 10, "P7": 5}
        dx = np.linspace(50.0, -50.0, 20)
        # p4 >= p7 must not raise on either face-on or down-the-line
        t_fo = measure.turn_from_width(dx, 60.0, "face-on", pos_bad)
        t_dtl = measure.turn_from_width(dx, 60.0, "down-the-line", pos_bad)
        self.assertEqual(t_fo.shape, (20,))
        self.assertEqual(t_dtl.shape, (20,))
        self.assertTrue(np.all(np.isfinite(t_fo)))
        self.assertTrue(np.all(np.isfinite(t_dtl)))

        # w0 == 0 returns all-NaN without ZeroDivisionError
        t_zero = measure.turn_from_width(dx, 0.0, "face-on", {"P4": 5, "P7": 12})
        self.assertTrue(np.all(np.isnan(t_zero)))

        # Short clips (T=0, T=3)
        self.assertEqual(len(measure.turn_from_width([], 50.0, "face-on", {"P4": 0, "P7": 0})), 0)
        t3 = measure.turn_from_width([30.0, 10.0, -10.0], 40.0, "down-the-line", {"P4": 1, "P7": 2})
        self.assertEqual(t3.shape, (3,))
        self.assertTrue(np.all(np.isfinite(t3)))

    def test_wobble_short_and_nan_series(self):
        self.assertEqual(measure.wobble([]), 0.0)
        self.assertEqual(measure.wobble([5.0]), 0.0)
        self.assertEqual(measure.wobble([5.0, 6.0]), 0.0)
        self.assertEqual(measure.wobble([np.nan, np.nan, np.nan, np.nan]), 0.0)
        self.assertAlmostEqual(measure.wobble([10.0] * 15), 0.0, places=10)
        # Partial NaNs must return finite non-negative float
        partial = [1.0, 2.0, np.nan, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0]
        w = measure.wobble(partial)
        self.assertTrue(np.isfinite(w))
        self.assertGreaterEqual(w, 0.0)
        # Noisy series has noticeably higher wobble than smooth series
        noisy = [10.0 + (4.0 if i % 2 == 0 else -4.0) for i in range(20)]
        self.assertGreater(measure.wobble(noisy), 3.0)

    def test_compute_stand_px_normal_vs_crouched(self):
        # Normal upright posture (rory-sim / rory-iron proportions)
        xy_up = make_standing_skeleton(30, scale=1.0, crouch=1.0)
        P_up = lambda n: xy_up[:, IDX[n]]
        stand_up = measure.compute_stand_px(P_up)
        expected_span = float(np.nanpercentile(
            np.maximum(P_up("l_heel")[:, 1], P_up("r_heel")[:, 1]) - P_up("head")[:, 1], 99
        ))
        self.assertAlmostEqual(stand_up, expected_span, places=2)

        # Deeply crouched posture: vertical heel-to-head shrinks below 0.78 * seg_height,
        # so segment-length floor (0.85 * seg_height) kicks in to prevent over-inflating in/px.
        xy_crouch = make_standing_skeleton(30, scale=1.0, crouch=0.55)
        P_cr = lambda n: xy_crouch[:, IDX[n]]
        raw_crouch_span = float(np.nanpercentile(
            np.maximum(P_cr("l_heel")[:, 1], P_cr("r_heel")[:, 1]) - P_cr("head")[:, 1], 99
        ))
        stand_cr = measure.compute_stand_px(P_cr)
        self.assertGreater(stand_cr, raw_crouch_span * 1.15)
        # Also test against real rory-sim result keypoints when present
        rory_res = ROOT / "out" / "rory-sim" / "face-on" / "result.json"
        if rory_res.is_file():
            r = json.loads(rory_res.read_text())
            r_names = r["points"]["names"]
            r_I = {n: i for i, n in enumerate(r_names)}
            r_xy = np.array([[p if p else [np.nan, np.nan] for p in fr] for fr in r["points"]["xy"]], float)
            r_stand = measure.compute_stand_px(lambda n: r_xy[:, r_I[n]])
            self.assertGreater(r_stand, 100.0)
            self.assertTrue(np.isfinite(r_stand))

    def test_measure_run_end_to_end_source_fps_and_impact_shaft_lean(self):
        T = 40
        xy = make_synthetic_swing_xy(T)
        # Inject one missing keypoint frame to verify JSON serialization never emits NaN
        xy[12, IDX["nose"]] = np.nan

        pos = {
            "P1": 3, "P2": 8, "P3": 12, "P4": 18, "P5": 22,
            "P6": 24, "P7": 26, "P8": 29, "P9": 32, "P10": 37,
        }
        f7 = pos["P7"]

        # Construct shaft angles & hands near impact (face-on, tx = +1):
        # Ball at (300, 520). Hands near (336, 320) -> to_ball = atan2(36, 200) ~ +10.2 deg.
        # Shaft angle_deg = 90 + lean_deg (in image coords, straight down is 90 deg, handle ahead is > 90).
        # Rapid acceleration through impact smears a 5-frame median filter on (dx, dy),
        # while the unsmoothed ball-crossing interpolation lands on the exact crossing lean.
        ball0 = np.array([300.0, 520.0])
        hands_px = np.tile(np.array([336.0, 320.0]), (T, 1))
        # Hands move slowly forward across impact
        hands_px[f7 - 2:f7 + 3, 0] = [328.0, 332.0, 336.0, 340.0, 344.0]
        angle_deg = np.full(T, 95.0, dtype=float)
        # Fast swing through impact: leans = [+65, +45, +25, -15, -60] around f7
        angle_deg[f7 - 2:f7 + 3] = [155.0, 135.0, 115.0, 75.0, 30.0]

        # Compute exact expected ball-crossing lean between f7 and f7+1
        to_ball_f7 = float(np.degrees(np.arctan2(hands_px[f7, 0] - ball0[0], ball0[1] - hands_px[f7, 1])))
        to_ball_f7p1 = float(np.degrees(np.arctan2(hands_px[f7 + 1, 0] - ball0[0], ball0[1] - hands_px[f7 + 1, 1])))
        gap0 = 25.0 - to_ball_f7
        gap1 = -15.0 - to_ball_f7p1
        t_cross = gap0 / (gap0 - gap1)
        expected_impact_lean = to_ball_f7 + t_cross * (to_ball_f7p1 - to_ball_f7)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            clip = "synth-measure"
            view = "face-on"
            out_dir = tmp_root / "out" / clip / view
            markers_dir = tmp_root / "markers"
            out_dir.mkdir(parents=True)
            markers_dir.mkdir(parents=True)

            np.savez_compressed(
                out_dir / "points.npz",
                raw=xy,
                scores=np.ones((T, len(NAMES))),
                clean=xy,
                state=np.zeros((T, len(NAMES)), dtype=np.uint8),
                names=NAMES,
                fps=30.0,
                size=(640, 640),
            )
            (out_dir / "report.json").write_text(json.dumps({
                "model": "RTMPose BodyWithFeet (synthetic)",
                "arms_seen_frames": T,
                "arms_filled_frames": 0,
                "arms_lost_frames": 0,
            }))
            # Identity camera with golf ball location at address
            cam_mats = np.tile(np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]), (T, 1, 1)).tolist()
            (out_dir / "camera.json").write_text(json.dumps({
                "clip": clip,
                "view": view,
                "matrix": cam_mats,
                "ball": {"at_address_px": ball0.tolist()},
                "summary": {"max_shift_px": 0.0},
            }))
            (out_dir / "club.json").write_text(json.dumps({
                "club_in": 37.0,
                "angle_deg": angle_deg.tolist(),
                "hands_px": hands_px.tolist(),
                "stabilized": True,
            }))
            marker_file = markers_dir / f"{clip}.json"
            marker_file.write_text(json.dumps({
                "clip": clip,
                "title": "Synth Measure",
                "handed": "right",
                "height_in": 70,
                "views": {
                    view: {
                        "positive_x": 1,
                        "source_fps": 240.0,
                        "positions": pos,
                    }
                },
            }))

            with mock.patch.object(measure, "ROOT", tmp_root), \
                 mock.patch.object(hipline, "ROOT", tmp_root), \
                 contextlib.redirect_stdout(io.StringIO()):
                measure.run(str(marker_file))

            res_text = (out_dir / "result.json").read_text()
            swing_text = (tmp_root / "out" / clip / "swing.json").read_text()
            # Strict JSON parse: forbid NaN / Infinity tokens
            def reject_const(c):
                raise ValueError(f"Non-standard JSON constant found: {c}")

            res = json.loads(res_text, parse_constant=reject_const)
            swing = json.loads(swing_text, parse_constant=reject_const)

            self.assertEqual(swing["clip"], clip)
            self.assertIn("face-on", swing["views"])
            self.assertEqual(res["clip"]["source_fps"], 240.0)

            shaft_lean = next(m for m in res["measurements"] if m["id"] == "shaft_lean")
            impact_at = shaft_lean["at"]["P7"]
            smeared_series_p7 = shaft_lean["series"][f7]
            self.assertIsNotNone(impact_at)
            self.assertIsNotNone(smeared_series_p7)
            self.assertAlmostEqual(impact_at, round(expected_impact_lean, 1), places=1)
            # Unsmoothed ball-crossing lean beats smeared median-5 value at f7 by a wide margin
            self.assertLess(
                abs(impact_at - expected_impact_lean),
                abs(smeared_series_p7 - expected_impact_lean) - 10.0,
            )


class TestFuse3D(unittest.TestCase):
    """Tests for lab/fuse3d.py limb length holding, depth guessing, short smoothing, and weak club interp."""

    def test_hold_lengths_keeps_bones_constant_and_feet_above_ground(self):
        T = 20
        J = np.zeros((T, len(NAMES), 3), dtype=float)
        # Create a 3D skeleton whose arm & leg lengths wobble frame-to-frame and ankles dip below y=0
        for f in range(T):
            stretch = 1.0 + 0.25 * np.sin(f)
            J[f, IDX["l_shoulder"]] = [6.0, 56.0, 0.0]
            J[f, IDX["l_elbow"]] = [6.0, 56.0 - 12.0 * stretch, 2.0]
            J[f, IDX["l_wrist"]] = [6.0, 56.0 - 22.0 * stretch, 4.0]
            J[f, IDX["r_shoulder"]] = [-6.0, 56.0, 0.0]
            J[f, IDX["r_elbow"]] = [-6.0, 56.0 - 12.0 * stretch, 2.0]
            J[f, IDX["r_wrist"]] = [-6.0, 56.0 - 22.0 * stretch, 4.0]
            J[f, IDX["l_hip"]] = [5.0, 35.0, 0.0]
            J[f, IDX["l_knee"]] = [5.0, 35.0 - 18.0 * stretch, 1.0]
            J[f, IDX["l_ankle"]] = [5.0, 35.0 - 36.0 * stretch, 0.0]  # dips below 0 on some frames
            J[f, IDX["r_hip"]] = [-5.0, 35.0, 0.0]
            J[f, IDX["r_knee"]] = [-5.0, 35.0 - 18.0 * stretch, 1.0]
            J[f, IDX["r_ankle"]] = [-5.0, 35.0 - 36.0 * stretch, 0.0]

        # Record pre-hold median upper-arm length
        med_ua = float(np.median(np.linalg.norm(J[:, IDX["l_elbow"]] - J[:, IDX["l_shoulder"]], axis=1)))
        fuse3d.hold_lengths(J, NAMES)

        # Ground clamp: no joint below y=0
        self.assertGreaterEqual(float(J[:, :, 1].min()), 0.0)
        # Upper-arm length constant across all frames (above ground so unaffected by clamp)
        ua_after = np.linalg.norm(J[:, IDX["l_elbow"]] - J[:, IDX["l_shoulder"]], axis=1)
        np.testing.assert_allclose(ua_after, med_ua, atol=1e-5)

    def test_depth_guess_face_on_and_dtl_both_hands(self):
        T = 20
        xy = make_standing_skeleton(T)
        h = (xy[:, :, 0] - 320.0) * 0.2
        up = (520.0 - xy[:, :, 1]) * 0.2
        # Narrow shoulder width slightly in backswing so hidden depth > 0
        h[3:10, IDX["l_shoulder"]] *= 0.6
        h[3:10, IDX["r_shoulder"]] *= 0.6
        pos = {f"P{i}": min(T - 1, i * 2 - 2) for i in range(1, 11)}

        for view in ("face-on", "down-the-line"):
            D_r = fuse3d.depth_guess(h, up, NAMES, view, pos, 70.0, "right")
            D_l = fuse3d.depth_guess(h, up, NAMES, view, pos, 70.0, "left")
            self.assertEqual(D_r.shape, (T, len(NAMES)))
            self.assertEqual(D_l.shape, (T, len(NAMES)))
            self.assertTrue(np.all(np.isfinite(D_r)))
            self.assertTrue(np.all(np.isfinite(D_l)))
            # Before square/P9, right-handed puts l_shoulder positive; left-handed puts r_shoulder positive
            self.assertGreater(D_r[5, IDX["l_shoulder"]], 0.0)
            self.assertLess(D_r[5, IDX["r_shoulder"]], 0.0)
            self.assertGreater(D_l[5, IDX["r_shoulder"]], 0.0)
            self.assertLess(D_l[5, IDX["l_shoulder"]], 0.0)

    def test_short_clip_smoothing_and_weak_club_interpolation(self):
        # Short clips T=5 and T=3
        arr5 = np.linspace(0.0, 4.0, 5)[:, None] * np.ones((1, 3))
        sm5 = fuse3d._smooth(arr5, 9)
        self.assertEqual(sm5.shape, (5, 3))
        self.assertTrue(np.all(np.isfinite(sm5)))

        arr3 = np.array([[0.0], [1.0], [2.0]])
        sm3 = fuse3d._smooth(arr3, 9)
        np.testing.assert_array_equal(sm3, arr3)

        # Weak-confidence club frames (strength < 2.5) interpolated from strong neighbors
        angles_deg = np.array([10.0, 20.0, 175.0, -140.0, 50.0, 60.0])  # frames 2,3 are wild glitches
        strength = np.array([5.0, 4.0, 1.2, 0.5, 4.5, 5.0])
        interp_rad = fuse3d._interp_weak_angle(np.deg2rad(angles_deg), strength, min_strength=2.5)
        interp_deg = np.rad2deg(interp_rad)
        np.testing.assert_allclose(interp_deg, [10.0, 20.0, 30.0, 40.0, 50.0, 60.0], atol=1e-6)

        # End-to-end single_club on a T=5 clip with one weak frame
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            clip = "club-short"
            view = "face-on"
            out_dir = tmp_root / "out" / clip / view
            out_dir.mkdir(parents=True)
            (out_dir / "club.json").write_text(json.dumps({
                "club_in": 37.0,
                "angle_deg": [90.0, 95.0, 10.0, 105.0, 110.0],
                "strength": [4.0, 4.0, 1.0, 4.0, 4.0],
            }))
            with mock.patch.object(fuse3d, "ROOT", tmp_root):
                club = fuse3d.single_club(clip, view, {"positive_x": 1}, n=5)
            self.assertIsNotNone(club)
            self.assertEqual(len(club["dir"]), 5)
            # Frame 2 (weak glitch 10 deg) interpolated to ~100 deg -> pointing mostly down (y ~ -sin(100) ~ -0.98)
            self.assertLess(club["dir"][2][1], -0.9)


class TestHipline(unittest.TestCase):
    """Tests for lab/hipline.py edge detection and resource/error handling."""

    def test_edge_x_basic_and_background_stepback(self):
        fg = np.zeros((20, 60), dtype=bool)
        fg[10, 15:35] = True

        # Walking right (+1) from inside (x=25) finds outside edge at x=35
        self.assertEqual(hipline.edge_x(fg, 10, 25, +1, 25), 35.0)
        # Walking left (-1) from inside (x=25) finds outside edge at x=14
        self.assertEqual(hipline.edge_x(fg, 10, 25, -1, 25), 14.0)
        # Starting outside foreground returns None
        self.assertIsNone(hipline.edge_x(fg, 10, 5, +1, 20))
        # Foreground extending to full reach returns None
        self.assertIsNone(hipline.edge_x(fg, 10, 20, +1, 10))

        # Background-colored pixels swept into mask (35..38) step back to true hip edge (35)
        fg_now = fg.copy()
        fg_now[10, 35:39] = True
        lab0 = np.full((20, 60, 3), 120, dtype=np.uint8)
        lab_now = lab0.copy()
        # Same Lab color outside fg0 -> stepped back to x=35
        self.assertEqual(
            hipline.edge_x(fg_now, 10, 25, +1, 25, lab=lab_now, ref=(lab0, fg)),
            35.0,
        )

    def test_measure_missing_video_and_closes_capture(self):
        T = 12
        xy = make_standing_skeleton(T)
        cam = np.tile(np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]), (T, 1, 1))
        pos = {f"P{i}": i for i in range(1, 11)}
        cfg = {
            "clip": "no-video-clip",
            "handed": "right",
            "views": {"face-on": {"positive_x": 1, "positions": pos}},
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            out_dir = tmp_root / "out" / cfg["clip"] / "face-on"
            out_dir.mkdir(parents=True)

            # 1. Missing video file: returns all-None cleanly and writes hipline.json
            with mock.patch.object(hipline, "ROOT", tmp_root):
                res = hipline.measure(cfg, NAMES, xy, cam, 0.2)
            self.assertTrue((out_dir / "hipline.json").is_file())
            for p in pos:
                self.assertIsNone(res["at"][p])
                self.assertEqual(res["rows_used"][p], 0)

            # 2. Verify cap.release() is called even if cap.read() raises
            released = {"count": 0}

            class FailingCap:
                def isOpened(self):
                    return True

                def set(self, *args):
                    pass

                def read(self):
                    raise RuntimeError("boom")

                def release(self):
                    released["count"] += 1

            with mock.patch.object(hipline, "ROOT", tmp_root), \
                 mock.patch.object(hipline.cv2, "VideoCapture", return_value=FailingCap()):
                with self.assertRaises(RuntimeError):
                    hipline.measure(cfg, NAMES, xy, cam, 0.2)
            self.assertEqual(released["count"], 1)


if __name__ == "__main__":
    unittest.main()
