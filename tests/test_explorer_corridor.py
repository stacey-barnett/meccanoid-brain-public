"""Explorer corridor fix (FLOOR_CORRIDOR, 2026-11-16). Offline, no robot, no network.
The hallway replay test reads recorded labels from HALLWAY_DIAG_DIR (default /workspace/homelab/hallway-2026-11-16/extract)
and skips if they are absent."""
import glob, json, os, pathlib, subprocess, sys, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
import explorer
explorer.FLOOR_URL = "http://127.0.0.1:9/floor_hint"

def z(l, c, r, near=None, conf=None, frac=None):
    d = {"left": l, "center": c, "right": r}
    if near: d["near"] = dict(zip(("left", "center", "right"), near))
    if conf: d["conf"] = dict(zip(("left", "center", "right"), conf))
    if frac: d["wood_frac"] = dict(zip(("left", "center", "right"), frac))
    return d

W, C = "wood", "carpet"
STRIP = z(C, W, C, near=(W, W, W), conf=(0.44, 0.99, 0.50))            # centered in a narrow strip, far band sees wall/carpet
WALL = z(C, C, C, near=(W, W, W), conf=(0.50, 0.50, 0.50))             # nose to the wall, 17:13:20
CARPET_AHEAD = z(C, C, C, near=(C, C, C), conf=(1.0, 1.0, 1.0))
CONF_SIDES = z(C, W, C, near=(C, W, C), conf=(0.9, 0.95, 0.9), frac=(0.30, 0.95, 0.10))

class Corridor(unittest.TestCase):
    def setUp(self):
        self.saved = (explorer.CORRIDOR, explorer.FLOOR_MODE, explorer.STEER, explorer._floor_zones,
                      explorer.hint_dir, dict(explorer._LAST_FLOOR), dict(explorer._ARC))
        explorer.CORRIDOR, explorer.FLOOR_MODE, explorer.STEER = True, "stay on wood", 0
    def tearDown(self):
        (explorer.CORRIDOR, explorer.FLOOR_MODE, explorer.STEER, explorer._floor_zones,
         explorer.hint_dir, lf, arc) = self.saved
        explorer._LAST_FLOOR.clear(); explorer._LAST_FLOOR.update(lf)
        explorer._ARC.clear(); explorer._ARC.update(arc)

    def fc(self, zones): return explorer.floor_choice("stay on wood", zones)

    def test_strip_keeps_straight_instead_of_backing_up(self):
        self.assertIsNone(self.fc(STRIP))
        explorer.CORRIDOR = False
        self.assertEqual(self.fc(STRIP), "back")

    def test_confident_sides_off_center_wood_never_backs(self):
        self.assertIsNone(self.fc(CONF_SIDES))             # Steer 0: no arc, keep straight
        explorer.STEER = 40
        self.assertEqual(self.fc(CONF_SIDES), "left")       # left wood_frac 0.30 vs right 0.10
        explorer.CORRIDOR = False
        self.assertEqual(self.fc(CONF_SIDES), "back")

    def test_wall_ahead_still_backs(self):
        # near band all wood, but the center far call is unsure carpet: that is the wall, not a corridor
        self.assertEqual(self.fc(WALL), "back")
        self.assertFalse(explorer._center_ok(WALL, "wood"))

    def test_carpet_ahead_backs(self):
        self.assertEqual(self.fc(CARPET_AHEAD), "back")

    def test_unsure_far_side_uses_near_band(self):
        zones = z(C, W, C, near=(W, W, C), conf=(0.40, 0.95, 0.90))
        self.assertEqual(self.fc(zones), "left")
        zones = z(C, W, C, near=(W, W, C), conf=(0.70, 0.95, 0.90))   # confident far call: keep it
        self.assertIsNone(self.fc(zones))

    def test_no_near_rescue_when_center_is_bad(self):
        zones = z(C, C, W, near=(W, C, W), conf=(0.40, 0.90, 0.90))
        self.assertEqual(explorer._side_label(zones, "left"), C)

    def test_legacy_labels_without_near_or_conf_are_unchanged(self):
        for zones, want in ((z(W, W, C), "left"), (z(C, W, W), "right"), (z(W, W, W), None),
                            (z(W, C, W), None), (z(W, C, C), "left")):
            self.assertEqual(self.fc(zones), want)
        self.assertEqual(explorer.floor_choice("stay on carpet", z(W, W, W)), "back")

    def test_lined_up_needs_center_conf_and_one_side(self):
        self.assertTrue(explorer._lined_up(z(W, W, C, conf=(0.9, 0.8, 0.9))))
        self.assertFalse(explorer._lined_up(z(W, W, C, conf=(0.9, 0.5, 0.9))))
        self.assertFalse(explorer._lined_up(z(C, W, C, near=(C, W, C), conf=(0.9, 0.8, 0.9))))
        self.assertTrue(explorer._lined_up(STRIP))         # near band rescues the unsure left side
        explorer.CORRIDOR = False
        self.assertFalse(explorer._lined_up(z(W, W, C, conf=(0.9, 0.8, 0.9))))

    def test_turn_done_waits_min_time_unless_view_clear(self):
        explorer._floor_zones = lambda: z(W, W, C, conf=(0.9, 0.9, 0.9))
        now = explorer.time.time()
        self.assertFalse(explorer._turn_done(now))          # lined up, but under 0.25 s
        self.assertTrue(explorer._turn_done(now - 0.3))
        explorer._floor_zones = lambda: z(W, W, W)
        self.assertTrue(explorer._turn_done(now))           # whole view preferred: stop at once
        explorer.CORRIDOR = False
        explorer._floor_zones = lambda: z(W, W, C, conf=(0.9, 0.9, 0.9))
        self.assertFalse(explorer._turn_done(now - 5))      # legacy: only the whole view stops it

    def test_best_turn_uses_near_band(self):
        self.assertEqual(explorer._best_turn(z(C, W, C, near=(W, W, C), conf=(0.40, 0.95, 0.9))), -1)

    def test_sonar_arcs_away_from_the_bad_floor_side(self):
        time = explorer.time
        explorer.hint_dir = lambda *a: 1                    # depth says right; floor must win
        explorer._ARC["encounter"] = None
        explorer._LAST_FLOOR.update(zones=z(C, W, W, conf=(0.9, 0.9, 0.9)), t=time.time())
        self.assertEqual(explorer._sonar_side(), "right")
        explorer._LAST_FLOOR.update(zones=z(W, W, C, conf=(0.9, 0.9, 0.9)), t=time.time())
        self.assertEqual(explorer._sonar_side(), "left")
        explorer._LAST_FLOOR.update(zones=z(W, W, W), t=time.time())   # no bad side: depth hint as before
        self.assertEqual(explorer._sonar_side(), "right")
        explorer.CORRIDOR = False
        explorer.hint_dir = lambda *a: -1
        explorer._LAST_FLOOR.update(zones=z(C, W, W, conf=(0.9, 0.9, 0.9)), t=time.time())
        self.assertEqual(explorer._sonar_side(), "left")

    def test_stale_floor_falls_back(self):
        explorer._floor_zones = lambda: None
        explorer._LAST_FLOOR.update(zones=z(C, W, W), t=0.0)
        self.assertIsNone(explorer._floor_away())

    def test_env_flag(self):
        code = "import sys; sys.path.insert(0, %r); import explorer; print(explorer.CORRIDOR)" % str(ROOT / "pi")
        for val, want in (("1", "True"), ("0", "False"), (None, "True")):
            env = dict(os.environ); env.pop("FLOOR_CORRIDOR", None)
            if val is not None: env["FLOOR_CORRIDOR"] = val
            out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True).stdout.strip()
            self.assertEqual(out.splitlines()[-1], want)

DIAG = pathlib.Path(os.environ.get("HALLWAY_DIAG_DIR", "/workspace/homelab/hallway-2026-11-16/extract"))
class HallwayReplay(unittest.TestCase):
    def test_recorded_runs(self):
        runs = sorted(glob.glob(str(DIAG / "r[1-9]*" / "rec.jsonl")))
        if not runs: raise unittest.SkipTest("no hallway recordings in %s" % DIAG)
        saved = (explorer.CORRIDOR, explorer.FLOOR_MODE, explorer.STEER)
        explorer.FLOOR_MODE, explorer.STEER = "stay on wood", 0
        old = new = 0
        try:
            for p in runs:
                with open(p) as f: lines = f.readlines()
                for line in lines:
                    d = json.loads(line); fh = d.get("fh") or {}
                    if (d.get("st") or {}).get("mode") != "explore": continue
                    if any(fh.get(k) not in ("wood", "carpet", "rug") for k in ("left", "center", "right")): continue
                    explorer.CORRIDOR = False; o = explorer.floor_choice("stay on wood", fh)
                    explorer.CORRIDOR = True; n = explorer.floor_choice("stay on wood", fh)
                    old += o == "back"; new += n == "back"
                    if n == "back": self.assertFalse(explorer._center_ok(fh, "wood"), d.get("hms"))
                    if explorer._center_ok(fh, "wood"): self.assertNotEqual(n, "back")
        finally:
            explorer.CORRIDOR, explorer.FLOOR_MODE, explorer.STEER = saved
        self.assertLess(new, old)

if __name__ == "__main__": unittest.main()
