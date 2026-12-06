"""Explorer Fix B (MOTION_STALL, 2026-11-16): faster stall from Mac /motion
and a forced post-avoid turn. Offline, no robot, no network."""
import os, pathlib, subprocess, sys, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
import explorer
explorer.FLOOR_URL = "http://127.0.0.1:9/floor_hint"

WOOD = {"left": "wood", "center": "wood", "right": "wood"}

class FixB(unittest.TestCase):
    def setUp(self):
        self.saved = (
            explorer.MOTION_STALL, explorer._MOTION_FETCH, explorer.FLOOR_MODE,
            explorer.FLOOR_HINT, explorer.TURN_MAX, explorer.BACK_S,
            explorer._floor_zones, explorer.hint_dir, explorer.boosted,
            explorer._snap_frame, dict(explorer._STALL),
        )
        explorer.MOTION_STALL = True
        explorer._MOTION_FETCH = lambda: None
        explorer.FLOOR_MODE = "stay on wood"
        explorer.FLOOR_HINT = True
        explorer.TURN_MAX = 0.9
        explorer._floor_zones = lambda: None
        explorer.hint_dir = lambda: None
        explorer._snap_frame = lambda: None
        self._reset_stall()

    def tearDown(self):
        (explorer.MOTION_STALL, explorer._MOTION_FETCH, explorer.FLOOR_MODE,
         explorer.FLOOR_HINT, explorer.TURN_MAX, explorer.BACK_S,
         explorer._floor_zones, explorer.hint_dir, explorer.boosted,
         explorer._snap_frame, stall) = self.saved
        explorer._STALL.clear(); explorer._STALL.update(stall)

    def _reset_stall(self):
        explorer._STALL.update(t=0.0, fwd=0.0, mark=None, sonar=None, frame=None)

    def _ticks(self, n, now0=100.0, s=None, fetch=None):
        """Advance _stall_due n times, 1 s apart (the function samples once per second)."""
        state = s or {"sonar_cm": 80, "sonar_age_ms": 0}
        out = False
        for i in range(n):
            out = explorer._stall_due(state, now0 + i, motion_fetch=fetch)
            if out:
                return i, True
        return n - 1, out

    def test_stall_suspect_fires_at_about_two_seconds(self):
        fetch = lambda: {"stall_suspect": True, "moving": False, "enabled": True, "age_s": 0.1}
        i, hit = self._ticks(5, fetch=fetch)
        self.assertTrue(hit)
        self.assertGreaterEqual(i, 2)
        self.assertLessEqual(i, 3)

    def test_unreachable_motion_keeps_the_ten_second_rule(self):
        i, hit = self._ticks(5, fetch=lambda: (_ for _ in ()).throw(OSError("down")))
        self.assertFalse(hit)
        self.assertEqual(i, 4)
        self._reset_stall()
        i, hit = self._ticks(12, now0=200.0, fetch=lambda: None)
        self.assertTrue(hit)
        self.assertGreaterEqual(i, 10)
        self.assertLessEqual(i, 11)

    def test_stale_or_disabled_motion_falls_back(self):
        stale = lambda: {"stall_suspect": True, "moving": False, "enabled": True, "age_s": 9.0}
        i, hit = self._ticks(5, fetch=stale)
        self.assertFalse(hit)
        off = lambda: {"stall_suspect": True, "moving": False, "enabled": False, "age_s": 0.1}
        self._reset_stall()
        i, hit = self._ticks(5, now0=300.0, fetch=off)
        self.assertFalse(hit)

    def test_moving_resets_and_does_not_fire(self):
        fetch = lambda: {"stall_suspect": False, "moving": True, "enabled": True, "age_s": 0.1}
        i, hit = self._ticks(12, fetch=fetch)
        self.assertFalse(hit)

    def test_flag_off_ignores_stall_suspect(self):
        explorer.MOTION_STALL = False
        fetch = lambda: {"stall_suspect": True, "moving": False, "enabled": True, "age_s": 0.1}
        i, hit = self._ticks(5, fetch=fetch)
        self.assertFalse(hit)
        self._reset_stall()
        i, hit = self._ticks(12, now0=400.0, fetch=fetch)
        self.assertTrue(hit)
        self.assertGreaterEqual(i, 10)

    def test_motion_status_timeout_is_short(self):
        self.assertEqual(explorer.MOTION_TIMEOUT, 0.3)
        self.assertTrue(explorer.MOTION_URL.endswith("/motion"))

    def test_avoid_turn_duration_is_capped_by_the_slider(self):
        explorer.TURN_MAX = 0.9
        self.assertAlmostEqual(explorer._avoid_turn_dur(0.4), 0.4)
        explorer.TURN_MAX = 0.3
        self.assertAlmostEqual(explorer._avoid_turn_dur(0.4), 0.3)

    def test_avoid_turns_when_the_view_is_all_wood(self):
        seen = []
        explorer._floor_zones = lambda: dict(WOOD)
        explorer.boosted = lambda l, r, secs, deadline=None, stop=None: seen.append(secs) or "ok"
        explorer._guided_turn(force_min_s=0.4)
        self.assertEqual(seen, [0.4])
        explorer.TURN_MAX = 0.3
        seen.clear()
        explorer._guided_turn(force_min_s=0.4)
        self.assertEqual(seen, [0.3])

    def test_flag_off_skips_the_turn_when_the_view_is_all_wood(self):
        seen = []
        explorer.MOTION_STALL = False
        explorer._floor_zones = lambda: dict(WOOD)
        explorer.boosted = lambda l, r, secs, deadline=None, stop=None: seen.append(secs) or "ok"
        explorer._guided_turn(force_min_s=0.4)
        self.assertEqual(seen, [])

    def test_floor_avoid_does_not_force_a_turn(self):
        seen = []
        explorer._floor_zones = lambda: dict(WOOD)
        explorer.boosted = lambda l, r, secs, deadline=None, stop=None: seen.append(("drive", secs)) or "ok"
        # Backup is skipped on force with BACK_S; just check _guided_turn path via avoid.
        explorer.BACK_S = 0
        explorer.avoid({"sonar_cm": 80, "sonar_age_ms": 0}, force=True, reason="floor")
        self.assertEqual(seen, [])
        explorer.BACK_S = 0
        explorer.avoid({"sonar_cm": 10, "sonar_age_ms": 0}, reason="stall")
        self.assertEqual(seen, [("drive", 0.4)])

    def test_flag_defaults_on(self):
        code = "import sys; sys.path.insert(0, %r); import explorer; print(explorer.MOTION_STALL)" % str(ROOT / "pi")
        def run(val):
            env = dict(os.environ); env.pop("MOTION_STALL", None)
            if val is not None: env["MOTION_STALL"] = val
            out = subprocess.check_output([sys.executable, "-c", code], env=env, text=True)
            return out.strip()
        self.assertEqual(run(None), "True")
        self.assertEqual(run("1"), "True")
        self.assertEqual(run("0"), "False")

if __name__ == "__main__":
    unittest.main()
