"""Floor edge fixes (2026-11-19 10:20 PM run): an unsure far-band carpet call that persists is believed,
and floor arcs use at least FLOOR_ARC_STEER. Offline, no robot, no network."""
import pathlib, sys, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
import explorer
explorer.FLOOR_URL = "http://127.0.0.1:9/floor_hint"

# The real frames: far left carpet at low confidence, near band still wood, center and right wood.
EDGE = {"left": "carpet", "center": "wood", "right": "wood",
        "near": {"left": "wood", "center": "wood", "right": "wood"},
        "conf": {"left": 0.3, "center": 0.9, "right": 0.9}}
CLEAR = {"left": "wood", "center": "wood", "right": "wood",
         "near": {"left": "wood", "center": "wood", "right": "wood"},
         "conf": {"left": 0.9, "center": 0.9, "right": 0.9}}

class Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t

class Persist(unittest.TestCase):
    def setUp(self):
        self.saved = (explorer.CORRIDOR, explorer.FLOOR_MODE, explorer.STEER, explorer.FAR_PERSIST_S, explorer.time.time)
        explorer.CORRIDOR, explorer.FLOOR_MODE, explorer.FAR_PERSIST_S = True, "stay on wood", 1.0
        self.clock = Clock(); explorer.time.time = self.clock
        explorer._FAR_SINCE.clear()
    def tearDown(self):
        (explorer.CORRIDOR, explorer.FLOOR_MODE, explorer.STEER, explorer.FAR_PERSIST_S, explorer.time.time) = self.saved
        explorer._FAR_SINCE.clear()
    def step(self, zones, dt=0.25):
        self.clock.t += dt
        return explorer.floor_choice("stay on wood", zones)

    def test_unsure_far_carpet_counts_after_one_second(self):
        self.assertIsNone(self.step(EDGE, 0))         # first unsure frame: near band wins, keep going
        self.assertIsNone(self.step(EDGE))            # 0.25 s
        self.assertIsNone(self.step(EDGE))            # 0.5 s
        self.assertIsNone(self.step(EDGE))            # 0.75 s
        self.assertEqual(self.step(EDGE), "right")    # 1.0 s: believed, arc away from the left carpet

    def test_flicker_resets_the_count(self):
        for _ in range(3): self.step(EDGE)
        self.assertIsNone(self.step(CLEAR))
        for _ in range(3): self.assertIsNone(self.step(EDGE))

    def test_hint_gap_restarts_the_count(self):
        self.step(EDGE, 0); self.step(EDGE, 0.5)
        self.assertIsNone(self.step(EDGE, 1.0))       # gap over 0.6 s: count starts again

    def test_off_switch(self):
        explorer.FAR_PERSIST_S = 0
        for _ in range(10): self.assertIsNone(self.step(EDGE))

class FloorArc(unittest.TestCase):
    def setUp(self): self.saved = explorer.STEER
    def tearDown(self): explorer.STEER = self.saved
    def test_floor_strength_overrides_a_gentle_slider(self):
        explorer.STEER = 30
        self.assertEqual(explorer._wheels(255, "right", 0.35), (255, 205))   # slider strength (old floor arc)
        self.assertEqual(explorer._wheels(255, "right", 0.35, max(explorer.STEER, 60)), (255, 156))
        self.assertEqual(explorer._wheels(255, "left", 0.35, 60), (156, 255))
    def test_default_is_60(self):
        self.assertEqual(explorer.FLOOR_ARC_STEER, 60)

if __name__ == "__main__":
    unittest.main()
