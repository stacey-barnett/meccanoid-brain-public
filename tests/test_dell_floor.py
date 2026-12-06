"""Offline Dell projection, floor profile, and surface checks."""
import pathlib
import sys
import unittest

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mac"))
import dell_floor as df


def floor_inv(h=480, w=640):
    """Inverse optical depth of flat floor grows linearly below the horizon."""
    rows = (np.arange(h, dtype=np.float32)[:, None] + 0.5) / h
    return np.repeat(np.maximum(rows - df.HORIZON, 0.0), w, axis=1)


def obstacle(row, start, end):
    inv = floor_inv()
    inv[:row, start:end] = inv[row, 0]
    return inv


class FreeFloor(unittest.TestCase):
    def test_geometry_matches_the_measured_blind_zone(self):
        x, distance = df.ground_xy(1.0, 0.5)
        self.assertAlmostEqual(x, 0.0)
        self.assertAlmostEqual(distance, 26.67, places=2)
        self.assertAlmostEqual(distance + df.FRONT_SETBACK_CM, 30.48, places=2)
        self.assertLess(df.BLIND_CM, 30)

    def test_open_floor_reaches_the_horizon(self):
        clear, cm, blocked, state = df.zones_from_free(*df.free_floor(floor_inv()))
        for k in df.ZONES:
            self.assertGreater(clear[k], 0.9)
            self.assertFalse(blocked[k])
            self.assertIsNone(cm[k])
            self.assertEqual(state[k], "open")

    def test_wall_outside_the_body_path_is_a_side_cue(self):
        inv = obstacle(430, 0, 90)
        _, cm, blocked, state = df.zones_from_free(*df.free_floor(inv))
        self.assertTrue(blocked["left"])
        self.assertLess(cm["left"], df.NEAR_CM)
        self.assertEqual(state["center"], "open")
        self.assertEqual(state["right"], "open")

    def test_narrow_obstacle_in_body_path_outside_image_middle_can_trigger_backup(self):
        inv = obstacle(460, 181, 215)
        _, cm, blocked, state = df.zones_from_free(*df.free_floor(inv))
        self.assertTrue(blocked["center"])
        self.assertLess(cm["center"], 30)
        self.assertGreater(cm["center"], df.BLIND_CM)
        self.assertEqual(state["center"], "edge")

    def test_farther_obstacle_reads_farther(self):
        a, b = obstacle(300, 250, 400), obstacle(400, 250, 400)
        ca = df.zones_from_free(*df.free_floor(a))[1]["center"]
        cb = df.zones_from_free(*df.free_floor(b))[1]["center"]
        self.assertGreater(ca, cb)

    def test_local_occlusion_uses_visibility_bound(self):
        inv = obstacle(479, 285, 355)
        _, cm, _, state = df.zones_from_free(*df.free_floor(inv))
        self.assertEqual(cm["center"], df.BLIND_CM)
        self.assertEqual(state["center"], "occluded")
        self.assertEqual(state["left"], "open")

    def test_no_floor_gradient_is_unknown(self):
        free, top = df.free_floor(np.ones((480, 640), np.float32))
        self.assertTrue(np.isnan(free).all())
        _, cm, blocked, state = df.zones_from_free(free, top)
        self.assertEqual(cm, {})
        self.assertEqual(blocked, {})
        self.assertEqual(set(state.values()), {"unknown"})


class Words(unittest.TestCase):
    def test_uses_the_dell_strip_not_the_head_strip(self):
        img = np.full((480, 640, 3), (30, 95, 150), np.uint8)
        img[220:260, :] = (200, 200, 200)  # baseboard above Dell lookahead
        d = df.words(img)
        for k in df.ZONES:
            self.assertEqual(d[k], "wood")

    def test_close_wheel_patch_detects_carpet_outside_the_broad_wood_vote(self):
        img = np.full((480, 640, 3), (25, 50, 180), np.uint8)
        rows = (np.arange(480)[:, None] + 0.5) / 480
        cols = (np.arange(640) + 0.5) / 640
        x, _ = df.ground_xy(np.maximum(rows, df.HORIZON + 0.01), cols)
        carpet = (rows >= df.SPLIT) & (np.abs(x + df.WHEEL_TRACK_CM / 2) <= 3.1)
        stripes = (np.arange(640) // 3 % 2).astype(bool)
        img[carpet & stripes] = (235, 235, 235)
        img[carpet & ~stripes] = (205, 205, 205)
        d = df.hint(img, floor_inv())
        self.assertEqual(d["center"], "wood")
        self.assertEqual(d["wheel_floor"]["left"]["label"], "carpet")
        self.assertGreaterEqual(d["wheel_floor"]["left"]["conf"], 0.6)
        self.assertEqual(d["wheel_floor"]["right"]["label"], "wood")

    def test_unknown_depth_does_not_supply_wheel_floor_observations(self):
        img = np.full((480, 640, 3), (30, 95, 150), np.uint8)
        d = df.hint(img, np.ones((480, 640), np.float32))
        self.assertEqual(d["wheel_floor"], {})
        self.assertEqual(df.overlay(img, d).shape, img.shape)


if __name__ == "__main__":
    unittest.main()
