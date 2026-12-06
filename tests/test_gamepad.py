"""Xbox gamepad drive: stick mapping, dead-man, 0.5 s timeout, mode lockout.
Offline, no robot, no evdev, no Bluetooth."""
import pathlib, sys, time, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
sys.path.insert(0, str(ROOT / "mac"))
import gamepad as gp
import safety

_RAMP = {}
def setUpModule():   # one-tick trim checks; the drive ramp has its own tests (test_drive_ramp.py)
    for k in ("RAMP_UP_S", "RAMP_DOWN_S"): _RAMP[k] = safety.CFG[k]; safety.CFG[k] = "0"
def tearDownModule():
    safety.CFG.update(_RAMP)

class Clock:
    def __init__(self): self.t = 100.0
    def time(self): return self.t
    def advance(self, dt): self.t += dt

def snap(state="SAFE_IDLE", armed=False, mode="idle"):
    return {"state": state, "armed": armed, "mode": mode}

class Mapping(unittest.TestCase):
    def test_left_stick_up_is_forward(self):
        # Typical Xbox axis: center 0, up is negative Y
        fwd = -gp.normalize_axis(-32767, -32768, 32767, dead=0.18)
        self.assertGreater(fwd, 0.9)
        self.assertEqual(gp.normalize_axis(0, -32768, 32767, dead=0.18), 0.0)
        self.assertEqual(gp.normalize_axis(1000, -32768, 32767, dead=0.18), 0.0)  # inside deadzone

    def test_right_stick_turns_and_scales_by_speed(self):
        l, r = gp.mix_wheels(1.0, 0.0, 150)
        self.assertEqual((l, r), (150, 150))
        l, r = gp.mix_wheels(1.0, 1.0, 150)          # forward + right turn: left faster
        self.assertGreater(l, r)
        self.assertEqual(l, 255)                      # 150*(1+1) caps at HARD_MAX
        l, r = gp.mix_wheels(0.0, 1.0, 150)          # pivot right
        self.assertEqual((l, r), (150, -150))

    def test_hum_band_is_bumped_to_min_move(self):
        l, r = gp.mix_wheels(0.2, 0.0, 110)          # 22 would only hum
        self.assertEqual((l, r), (110, 110))
        self.assertEqual(gp.mix_wheels(0.0, 0.0, 255), (0, 0))

    def test_name_match(self):
        self.assertTrue(gp.xbox_name("Xbox Wireless Controller"))
        self.assertTrue(gp.xbox_name("Generic X-Box pad"))
        self.assertTrue(gp.xbox_name("something", 0x045E))
        self.assertFalse(gp.xbox_name("Logitech Gamepad"))

class DeadmanAndTimeout(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(); self.calls = []
        def call(path, body=None):
            self.calls.append((path, body)); return 200, {"ok": True}
        self.drv = gp.Driver(call_fn=call, settings_fn=lambda: {"gamepad_drive": True, "explore_speed": 150, "wheel_trim": -2}, now_fn=self.clock.time)
        self.drv.set_enabled(True); self.drv.set_connected(True, "Xbox Wireless Controller")
        # hold RB and push left stick forward
        self.drv.apply_event("btn", gp.BTN_TR, 1)
        self.drv.apply_event("abs", gp.ABS_Y, -32767, -32768, 32767)

    def test_no_drive_until_deadman_is_held(self):
        self.drv.btn_rb = False
        acts = self.drv.tick(snap("SAFE_IDLE", False, "idle"))
        kinds = [a[0] for a in (acts or [])]
        self.assertNotIn("drive", kinds)
        self.drv.apply_event("btn", gp.BTN_TR, 1)
        acts = self.drv.tick(snap("SAFE_IDLE", False, "idle"))
        self.assertIn(("mode", "gamepad"), acts)
        self.assertTrue(any(a[0] == "drive" and a[1] > 0 and a[2] > 0 for a in acts))

    def test_release_deadman_sends_zero_immediately(self):
        self.drv.tick(snap("SAFE_IDLE", False, "idle"))
        self.drv.apply_event("btn", gp.BTN_TR, 0)
        acts = self.drv.tick(snap("ACTIVE", True, "gamepad"))
        self.assertIn(("drive", 0, 0), acts)
        self.assertIn(("mode", "idle"), acts)

    def test_steady_hold_keeps_driving(self):
        # Xbox pads are silent while a trigger and stick are held steady; that must not stop the wheels.
        self.drv.tick(snap("SAFE_IDLE", False, "idle"))
        self.clock.advance(5.0)
        acts = self.drv.tick(snap("ACTIVE", True, "gamepad"))
        self.assertFalse(any(a == ("mode", "idle") for a in (acts or [])))
        self.assertNotIn(("drive", 0, 0), acts or [])

    def test_disconnect_sends_zero(self):
        self.drv.tick(snap("SAFE_IDLE", False, "idle"))
        acts = self.drv.set_connected(False)
        self.assertIn(("drive", 0, 0), acts)

    def test_b_is_user_stop_not_estop(self):
        self.assertEqual(self.drv.apply_event("btn", gp.BTN_EAST, 1), "user_stop")
        self.drv.run_actions([("user_stop",)])
        self.assertEqual(self.calls[-1][0], "/stop")
        self.assertFalse(any(p == "/estop" or p == "/go" for p, _ in self.calls))
        # release then press again is a new STOP; a held B does not repeat
        self.assertIsNone(self.drv.apply_event("btn", gp.BTN_EAST, 1))
        self.drv.apply_event("btn", gp.BTN_EAST, 0)
        self.assertEqual(self.drv.apply_event("btn", gp.BTN_EAST, 1), "user_stop")

    def test_speed_is_read_on_enable_and_held(self):
        self.assertEqual(self.drv.speed, 150)
        self.assertEqual(self.drv.trim, -2)
        self.drv.settings_fn = lambda: {"gamepad_drive": True, "explore_speed": 200, "wheel_trim": 0}
        self.drv.load_settings(speeds=False)
        self.assertEqual(self.drv.speed, 150)  # not live

class ModeLockout(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.drv = gp.Driver(now_fn=self.clock.time)
        self.drv.enabled = True; self.drv.connected = True
        self.drv.apply_event("btn", gp.BTN_TR, 1)
        self.drv.apply_event("abs", gp.ABS_Y, -32767, -32768, 32767)

    def test_yields_to_explore_and_does_not_stop_the_mode(self):
        self.drv.in_control = True; self.drv.last_drive = (150, 150)
        acts = self.drv.tick(snap("ACTIVE", True, "explore"))
        self.assertIsNone(acts)          # do not /stop or /drive over Explore
        self.assertFalse(self.drv.in_control)

    def test_no_drive_in_follow_or_patrol(self):
        for mode in ("follow", "patrol", "calibrate", "sentry", "roast"):
            self.assertIsNone(self.drv.tick(snap("ACTIVE", True, mode)), mode)

    def test_never_enters_mode_from_estop(self):
        acts = self.drv.tick(snap("ESTOP", False, "idle"))
        self.assertIsNone(acts)

    def test_toggle_off_yields(self):
        self.drv.in_control = True; self.drv.last_drive = (120, 120)
        acts = self.drv.set_enabled(False)
        self.assertIn(("drive", 0, 0), acts)
        self.assertIn(("mode", "idle"), acts)

class SafetyMode(unittest.TestCase):
    def test_gamepad_mode_allows_drive_idle_does_not(self):
        n = safety.FakeNano(); s = safety.Safety(n)
        now = time.time(); s.hb_last = now; s.hb_streak = 10
        s.state, s.armed, s.mode = "ACTIVE", True, "gamepad"
        s.mode_until = now + 60
        ok, r = s.request_drive(120, 120, 300)
        self.assertTrue(ok)
        s.mode = "idle"
        ok, r = s.request_drive(120, 120, 300)
        self.assertFalse(ok)
        self.assertIn("gamepad", safety.DRIVE_MODES)
        ok, r = s.set_mode("gamepad", 30, "test")
        self.assertTrue(ok)

    def test_gamepad_is_in_the_deploy_table(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import deploy_plan
        import settings
        self.assertEqual(settings.SPEC["gamepad_drive"][:2], ("bool", False))
        self.assertEqual(settings.entity("gamepad_drive"), "input_boolean.meccanoid_gamepad_drive")
        rows = [r for r in deploy_plan.TABLE if r[0] == "pi/gamepad.py"]
        self.assertEqual(rows[0][1:4], ("pi", "safety/gamepad.py", ("meccanoid-gamepad",)))
        self.assertIn("meccanoid-gamepad", deploy_plan.PI_SERVICE_ORDER)
        planned = deploy_plan.plan_changes(["pi/systemd/meccanoid-gamepad.service"])
        self.assertEqual(planned["pi"]["files"], [])
        src = (ROOT / "pi" / "gamepad.py").read_text()
        self.assertNotIn("/estop", src)
        self.assertNotIn('"/go"', src)

if __name__ == "__main__":
    unittest.main()


class ToggleRereadsTrim(unittest.TestCase):
    def test_toggle_on_picks_up_new_trim(self):
        snap = {"explore_speed": 200, "wheel_trim": 0, "gamepad_drive": "on"}
        d = gp.Driver(call_fn=lambda *a, **k: (200, {}), settings_fn=lambda: snap)
        d.set_enabled(True); self.assertEqual(d.trim, 0)
        d.set_enabled(False)
        snap["wheel_trim"] = -4; snap["explore_speed"] = 180
        d.set_enabled(True)
        self.assertEqual((d.trim, d.speed), (-4, 180))


class ReverseTrim(unittest.TestCase):
    def _ready(self):
        n = safety.FakeNano(); s = safety.Safety(n)
        now = time.time(); s.hb_last = now; s.hb_streak = 10
        s.state, s.armed, s.mode = "ACTIVE", True, "gamepad"; s.mode_until = now + 60
        return n, s

    def test_backward_uses_reverse_trim_forward_uses_wheel_trim(self):
        n, s = self._ready()
        s.request_drive(-200, -200, 300, trim=-4, trim_rev=10)
        s.drive_tick()
        self.assertEqual(n.sent[-1][1], "D -200 -180")   # +10 slows the right wheel backward
        s.request_drive(200, 200, 300, trim=-4, trim_rev=10)
        s.drive_tick()
        self.assertEqual(n.sent[-1][1], "D 192 200")     # -4 slows the left wheel forward

    def test_gamepad_sends_reverse_trim(self):
        sent = []
        snap = {"explore_speed": 200, "wheel_trim": -4, "reverse_trim": 6, "gamepad_drive": "on"}
        d = gp.Driver(call_fn=lambda p, b=None: sent.append((p, b)) or (200, {}), settings_fn=lambda: snap)
        d.set_enabled(True)
        d.run_actions([("drive", -150, -150)])
        self.assertEqual(sent[-1][1]["trim_rev"], 6)
        self.assertEqual(sent[-1][1]["trim"], -4)
