"""Explorer with the Dell chest cam as floor and obstacle camera (2026-11-19). Offline, no robot, no network."""
import pathlib, sys, unittest
from unittest.mock import patch
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
import explorer
explorer.FLOOR_URL = "http://127.0.0.1:9/floor_hint"

def hint(l, c, r, words=("wood", "wood", "wood")):
    return {"left": words[0], "center": words[1], "right": words[2], "age_s": 0.05,
            "near_cm": {"left": l, "center": c, "right": r}}

class DellCam(unittest.TestCase):
    def setUp(self):
        self.saved = (explorer._CAM_FETCH, explorer.hint_dir, explorer.FLOOR_MODE, explorer.FLOOR_HINT, dict(explorer._BLIND))
        explorer.FLOOR_HINT = True
        self.saved_near = dict(explorer._CAM_NEAR)
        explorer._CAM_NEAR.clear()
        explorer.hint_dir = lambda fetch=None: None
    def tearDown(self):
        explorer._CAM_FETCH, explorer.hint_dir, explorer.FLOOR_MODE, explorer.FLOOR_HINT, b = self.saved
        explorer._BLIND.clear(); explorer._BLIND.update(b)
        explorer._CAM_NEAR.clear(); explorer._CAM_NEAR.update(self.saved_near)
    def use(self, h):
        explorer._CAM_FETCH = lambda: h
        explorer._TICK[0] += 1

    def test_open_floor_keeps_going(self):
        self.use(hint(None, None, None)); self.assertIsNone(explorer.cam_steer())
        self.use(hint(300, 200, 400)); self.assertIsNone(explorer.cam_steer())

    def test_turns_early_toward_the_open_side_and_harder_when_closer(self):
        self.use(hint(60, 70, None))
        side, far_frac, cm = explorer.cam_steer()
        self.assertEqual((side, cm), ("right", 70))
        self.use(hint(60, 40, None))
        side, near_frac, _ = explorer.cam_steer()
        self.assertEqual(side, "right")
        self.assertLess(near_frac, far_frac)

    def test_keeps_its_side_while_close_in_when_neither_side_is_clearly_open(self):
        explorer._CAMSIDE[0] = None
        self.use(hint(100, 70, 110)); first = explorer.cam_steer()[0]
        self.use(hint(110, 60, 100)); self.assertEqual(explorer.cam_steer()[0], first)
        self.use(hint(100, None, 100)); self.assertIsNone(explorer.cam_steer())
        self.assertIsNone(explorer._CAMSIDE[0])

    def test_very_close_ahead_backs_up(self):
        self.use(hint(100, 25, 100)); self.assertEqual(explorer.cam_steer(), "back")

    def test_a_close_side_arcs_away_gently(self):
        self.use(hint(40, None, 300)); self.assertEqual(explorer.cam_steer()[:2], ("right", 0.6))
        self.use(hint(300, None, 35)); self.assertEqual(explorer.cam_steer()[:2], ("left", 0.6))

    def test_turn_side_prefers_the_camera_then_the_head_depth_hint(self):
        self.use(hint(50, 60, 200)); self.assertEqual(explorer.pick_dir(), (1, "camera open side"))
        self.use(hint(100, 60, 110)); explorer.hint_dir = lambda fetch=None: -1
        self.assertEqual(explorer.pick_dir(), (-1, "depth hint"))

    def test_floor_words_come_from_the_same_hint(self):
        explorer.FLOOR_MODE = "stay on wood"
        self.use(hint(None, None, None, ("wood", "wood", "carpet")))
        self.assertEqual(explorer._floor_zones()["right"], "carpet")
        explorer.FLOOR_MODE = "ignore"
        self.assertIsNone(explorer._floor_zones())
        self.assertIsNone(explorer.cam_steer())   # obstacle cue still read with Floor on ignore (open here)

    def test_missing_sonar_is_not_blind_while_the_camera_sees(self):
        self.use(hint(200, 150, 200))
        for t in range(6): kind = explorer._watch_forward({"sonar_cm": None}, 100.0 + t)
        self.assertEqual(kind, "missing")
        explorer._CAM_FETCH = lambda: (_ for _ in ()).throw(OSError("down")); explorer._TICK[0] += 1
        for t in range(6): kind = explorer._watch_forward({"sonar_cm": None}, 200.0 + t)
        self.assertEqual(kind, "blind")

    def test_stale_hint_is_ignored(self):
        h = hint(10, 10, 10); h["age_s"] = 5.0
        self.use(h); self.assertIsNone(explorer.cam_steer())

    def test_unknown_range_is_not_clear_or_a_turn_target(self):
        explorer.FLOOR_MODE = "stay on wood"
        h = hint(40, None, None)
        h["range_state"] = {"left": "edge", "center": "unknown", "right": "unknown"}
        self.use(h)
        self.assertIsNone(explorer.cam_steer())
        self.assertIsNone(explorer.open_dir())
        self.assertFalse(explorer._view_clear())
        for t in range(6):
            kind = explorer._watch_forward({"sonar_cm": None}, 100.0 + t)
        self.assertEqual(kind, "blind")

    def test_occlusion_bound_requests_the_existing_recovery(self):
        h = hint(None, 26.7, None)
        h.update(ts=1, blind_cm=26.7, range_state={"left": "open", "center": "occluded", "right": "open"})
        self.use(h)
        self.assertEqual(explorer.cam_steer(), "back")

    def test_near_range_carries_into_blind_area_and_expires_at_observation_age(self):
        close = hint(None, 28.7, None)
        close.update(ts=1, blind_cm=26.7, range_state={"left": "open", "center": "edge", "right": "open"})
        opened = hint(None, None, None)
        opened.update(ts=2, blind_cm=26.7, range_state=dict.fromkeys(("left", "center", "right"), "open"))
        with patch.object(explorer.time, "time") as clock, patch.object(explorer, "CAM_HOLD_S", 0.8):
            clock.return_value = 10.0
            self.use(close)
            self.assertEqual(explorer.cam_steer(), "back")
            clock.return_value = 10.5
            self.use(close)
            self.assertEqual(explorer.cam_steer(), "back")
            clock.return_value = 10.6
            self.use(opened)
            self.assertEqual(explorer.cam_steer(), "back")
            clock.return_value = 10.8
            self.use(opened)
            self.assertIsNone(explorer.cam_steer())

    def test_wheel_edge_beats_broad_words_through_a_short_dropout(self):
        explorer.FLOOR_MODE = "stay on wood"
        opened = hint(None, None, None)
        opened.update(ts=2, blind_cm=26.7, range_state=dict.fromkeys(("left", "center", "right"), "open"))
        edge = dict(opened, ts=1, wheel_floor={"left": {"label": "carpet", "conf": 0.8}})
        with patch.object(explorer.time, "time") as clock, patch.object(explorer, "CAM_HOLD_S", 0.8):
            clock.return_value = 10.0
            self.use(edge)
            self.assertEqual(explorer.floor_steer(), "right")
            self.assertFalse(explorer._view_clear())
            clock.return_value = 10.5
            self.use(opened)
            self.assertEqual(explorer.floor_steer(), "right")
            self.assertFalse(explorer._view_clear())
            clock.return_value = 10.8
            self.use(opened)
            self.assertIsNone(explorer.floor_steer())
            self.assertTrue(explorer._view_clear())

    def test_weak_wheel_cue_uses_existing_floor_decision(self):
        explorer.FLOOR_MODE = "stay on wood"
        h = hint(None, None, None)
        h.update(ts=1, range_state=dict.fromkeys(("left", "center", "right"), "open"),
                 wheel_floor={"left": {"label": "carpet", "conf": 0.5}})
        self.use(h)
        self.assertIsNone(explorer.floor_steer())
        self.assertTrue(explorer._view_clear())

if __name__ == "__main__":
    unittest.main()
