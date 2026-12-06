"""Drive ramp in motion-safety (2026-11-19): every source gets a soft start, soft stop, and reversals through 0.
Fake clock, fake Nano, no hardware."""
import pathlib, sys, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
import safety

class Clock:
    def __init__(self): self.t = 1000.0
    def time(self): return self.t
    def sleep(self, dt): self.t += float(dt)

class Nano(safety.FakeNano):
    def __init__(self, clock): super().__init__(); self.c = clock
    def cmd(self, c, wait=0, **kwargs):
        return super().cmd(c, wait, **kwargs)

def wheels(n):
    return [(t, tuple(int(x) for x in c.split()[1:])) for t, c in n.sent if c.startswith("D ")]

class Ramp(unittest.TestCase):
    def setUp(self):
        self.saved = {k: safety.CFG[k] for k in ("RAMP_UP_S", "RAMP_DOWN_S", "RAMP_STEP_S", "RAMP_START")}
        safety.CFG.update({"RAMP_UP_S": "0.25", "RAMP_DOWN_S": "0.10", "RAMP_STEP_S": "0.025", "RAMP_START": "90"})
        self.real = safety.time; self.c = Clock(); safety.time = self.c
        self.n = Nano(self.c); s = self.s = safety.Safety(self.n)
        s.hb_last = self.c.t; s.hb_streak = 10
        s.state, s.armed, s.mode, s.mode_until = "ACTIVE", True, "explore", self.c.t + 60
    def tearDown(self):
        safety.time = self.real; safety.CFG.update(self.saved)
    def run_for(self, secs, l=None, r=None):
        end = self.c.t + secs
        while self.c.t < end - 1e-9:
            if l is not None: self.s.request_drive(l, r, 400)
            self.s.hb_last = self.c.t
            self.s.drive_tick(); self.c.sleep(0.025)
    def test_ramp_up_reaches_target_in_quarter_second(self):
        self.run_for(0.40, 255, 255)
        w = wheels(self.n); t0 = w[0][0]
        self.assertEqual(w[0][1], (90, 90))   # first step stays under the 110 stall floor
        hit = next(t for t, p in w if p == (255, 255))
        self.assertAlmostEqual(hit - t0, 0.25, delta=0.03)
        vals = [p[0] for _, p in w]
        self.assertEqual(vals, sorted(vals))   # never jumps back down on the way up
    def test_normal_stop_eases_to_zero(self):
        self.run_for(0.4, 255, 255); self.n.sent.clear()
        t_stop = self.c.t; self.s.drive_until = t_stop   # the last /drive window ends now
        self.run_for(0.3)
        w = wheels(self.n)
        self.assertGreater(len(w), 2)
        self.assertTrue(0 < w[0][1][0] < 255)   # not an instant jump to 0
        mags = [p[0] for _, p in w]; self.assertEqual(mags, sorted(mags, reverse=True))
        zero = next(t for t, p in w if p == (0, 0))
        self.assertLessEqual(zero - t_stop, 0.15)
    def test_idle_mode_eases_too(self):
        self.run_for(0.4, 255, 255); self.n.sent.clear(); t0 = self.c.t
        self.s.set_mode("idle", 0, "test"); self.run_for(0.3)
        w = wheels(self.n); self.assertGreater(len(w), 2); self.assertEqual(w[-1][1], (0, 0))
        self.assertLessEqual(w[-1][0] - t0, 0.15)
    def test_reversal_passes_through_zero(self):
        self.run_for(0.4, 200, 200); self.n.sent.clear()
        self.run_for(0.6, 200, -200)
        right = [p[1] for _, p in wheels(self.n)]
        i0 = right.index(0)
        self.assertTrue(all(v > 0 for v in right[:i0]))
        self.assertTrue(all(v < 0 for v in right[i0 + 1:]))
        self.assertEqual(right[-1], -200)
        self.assertTrue(all(abs(v) <= 200 for v in right))
        self.assertTrue(all(p[0] == 200 for _, p in wheels(self.n)))   # left wheel untouched
    def test_estop_eases_down_within_bound_and_ignores_drive(self):
        self.run_for(0.4, 255, 255); self.n.sent.clear(); t0 = self.c.t
        refused = []
        real_cmd = self.n.cmd
        def cmd(c, wait=0, **kwargs):   # a /drive arriving in the middle of the ease-down
            if c.startswith("D ") and c != "D 0 0": refused.append(self.s.request_drive(255, 255, 400))
            return real_cmd(c, wait, **kwargs)
        self.n.cmd = cmd
        self.s.trip("estop (test)", "ESTOP")
        w = wheels(self.n)
        self.assertGreater(len(w), 2)
        self.assertTrue(0 < w[0][1][0] < 255)
        self.assertEqual(w[-1][1], (0, 0))
        self.assertLessEqual(w[-1][0] - t0, 0.15)
        mags = [p[0] for _, p in w]; self.assertEqual(mags, sorted(mags, reverse=True))
        self.assertTrue(refused and all(not ok for ok, _ in refused))
        self.assertEqual((self.s.state, self.s.armed, self.s.mode), ("ESTOP", False, "idle"))
        self.assertFalse(self.s.request_drive(255, 255, 400)[0])   # still latched
        self.n.sent.clear(); self.run_for(0.3)
        self.assertEqual([p for _, p in wheels(self.n)], [])
    def test_stop_and_heartbeat_trip_ease_too(self):
        self.run_for(0.4, 255, 255); self.n.sent.clear(); t0 = self.c.t
        self.s.trip("stop (test)", "SAFE_IDLE")
        w = wheels(self.n); self.assertGreater(len(w), 2); self.assertEqual(w[-1][1], (0, 0))
        self.assertLessEqual(w[-1][0] - t0, 0.15); self.assertEqual(self.s.state, "SAFE_IDLE")
        s2 = safety.Safety(Nano(self.c)); s2.state, s2.armed, s2.mode = "ACTIVE", True, "explore"
        s2.mode_until = self.c.t + 60; s2.sent_drive = (200, 200); s2.hb_last = self.c.t - 6
        t0 = self.c.t; s2.drive_tick()
        w = wheels(s2.n); self.assertEqual(w[-1][1], (0, 0)); self.assertLessEqual(w[-1][0] - t0, 0.15)
        self.assertGreater(len(w), 2); self.assertEqual(s2.state, "SAFE_IDLE")
    def test_second_stop_during_ease_zeroes_at_once(self):
        self.run_for(0.4, 255, 255); self.n.sent.clear()
        real_cmd = self.n.cmd; fired = []
        def cmd(c, wait=0, **kwargs):
            r = real_cmd(c, wait, **kwargs)
            if c.startswith("D ") and c != "D 0 0" and not fired: fired.append(1); self.s.trip("stop (test)", "SAFE_IDLE")
            return r
        self.n.cmd = cmd
        self.s.trip("estop (test)", "ESTOP")
        w = [p for _, p in wheels(self.n)]
        i = w.index((0, 0)); self.assertTrue(all(p == (0, 0) for p in w[i:]))
        self.assertEqual(len([p for p in w if p != (0, 0)]), 1)
        self.assertFalse(self.s.stopping)
    def test_bound_holds_even_if_config_is_slow(self):
        safety.CFG["RAMP_DOWN_S"] = "2.0"
        self.run_for(0.4, 255, 255); self.n.sent.clear(); t0 = self.c.t
        self.s.trip("estop (test)", "ESTOP")
        self.assertLessEqual(wheels(self.n)[-1][0] - t0, 0.15)
    def test_zero_turns_it_off(self):
        safety.CFG.update({"RAMP_UP_S": "0", "RAMP_DOWN_S": "0"})
        self.s.request_drive(255, 255, 400); self.s.drive_tick()
        self.assertEqual(wheels(self.n), [(self.c.t, (255, 255))])
        self.n.sent.clear(); self.s.trip("estop (test)", "ESTOP")
        self.assertEqual([p for _, p in wheels(self.n)], [(0, 0), (0, 0)])
    def test_keepalive_still_5hz_when_steady(self):
        self.run_for(0.4, 255, 255); self.n.sent.clear()
        self.run_for(1.0, 255, 255)   # tick every 25 ms here; the real loop slows to 5 Hz when steady
        n = len(wheels(self.n)); self.assertGreaterEqual(n, 4); self.assertLessEqual(n, 6)

if __name__ == "__main__":
    unittest.main()
