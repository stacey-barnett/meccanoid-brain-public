"""The floor edge beats a camera arc (2026-11-19: a 12 s camera arc left drove onto the carpet). Offline."""
import pathlib, sys, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
import explorer

NAMES = ("state", "can_drive", "_stall_due", "_watch_forward", "cam_steer", "floor_steer", "call", "STEER")

class FloorBeatsCam(unittest.TestCase):
    def setUp(self):
        self.saved = {n: getattr(explorer, n) for n in NAMES}
        self.sent = []
        explorer.state = lambda: {"state": "ACTIVE", "mode": "explore"}
        explorer.can_drive = lambda s: True
        explorer._stall_due = lambda s, now: False
        explorer._watch_forward = lambda s, now: "clear"
        explorer.cam_steer = lambda h=None: ("left", 0.5, 70)
        explorer.STEER = 30
        def call(path, body=None, timeout=1.0):
            if path == "/drive": self.sent.append((body["l"], body["r"]))
            return 200, {}
        explorer.call = call
        explorer._stop_arc()
    def tearDown(self):
        for n, v in self.saved.items(): setattr(explorer, n, v)
        explorer._stop_arc()

    def drive_once(self):
        explorer._drive_hold(200, 200, 0.0, None)
        return self.sent[-1]

    def test_floor_turn_wins_over_camera_arc(self):
        explorer.floor_steer = lambda: "right"
        l, r = self.drive_once()
        self.assertGreater(l, r)                       # turning right, away from the carpet
        self.assertEqual(explorer._ARC["why"], "floor")

    def test_camera_arc_when_floor_is_fine(self):
        explorer.floor_steer = lambda: None
        l, r = self.drive_once()
        self.assertLess(l, r)                          # the camera's left arc
        self.assertEqual(explorer._ARC["why"], "camera")

    def test_floor_back_still_backs_up_during_a_camera_arc(self):
        explorer.floor_steer = lambda: "back"
        self.assertEqual(explorer._drive_hold(200, 200, 0.0, None), "floor_back")

if __name__ == "__main__":
    unittest.main()
