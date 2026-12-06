"""Software checks for explore speed/duration settings and the existing safety ceiling.

No hardware and no motion. 150–255 has not been tried on the robot.
"""
import pathlib, sys, time, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
sys.path.insert(0, str(ROOT / "mac"))
import explorer, safety, settings
explorer.FLOOR_URL = "http://127.0.0.1:9/floor_hint"   # unmocked tests fail fast instead of waiting on the LAN

_RAMP = {}
def setUpModule():   # these tests check one-tick trim math; the drive ramp has its own tests (test_drive_ramp.py)
    for k in ("RAMP_UP_S", "RAMP_DOWN_S"): _RAMP[k] = safety.CFG[k]; safety.CFG[k] = "0"
def tearDownModule():
    safety.CFG.update(_RAMP)

ACTIVE = {"state": "ACTIVE", "armed": True, "mode": "explore", "sonar_cm": 100, "drive_blocked": None}

def ready(sonar=80, l=110, r=110, hb_age=0.0, mode_left=100, sent=(0, 0)):
    n = safety.FakeNano(); n.sonar = sonar
    s = safety.Safety(n)
    now = time.time()
    s.state, s.armed, s.mode = "ACTIVE", True, "explore"
    s.mode_until = now + mode_left
    s.hb_last = now - hb_age
    s.drive_target = (l, r)
    s.drive_until = now + 1
    s.sent_drive = sent
    return s

def ds(s):
    return [c for _, c in s.n.sent if c.startswith("D ")]

class Clock:
    def __init__(self):
        self.t = 0.0
        self.steps = []
    def time(self):
        return self.t
    def sleep(self, dt):
        self.steps.append(float(dt))
        self.t += float(dt)

class Settings(unittest.TestCase):
    def setUp(self):
        self.token = settings.E.get("HA_PUB_TOKEN")
        settings.E["HA_PUB_TOKEN"] = "x"
        self.get = settings.httpx.get
    def tearDown(self):
        settings.httpx.get = self.get
        if self.token is None: settings.E.pop("HA_PUB_TOKEN", None)
        else: settings.E["HA_PUB_TOKEN"] = self.token

    def test_spec_ranges_and_defaults(self):
        self.assertEqual(settings.SPEC["explore_speed"][1:5], (110, 100, 255, 5))
        self.assertEqual(settings.SPEC["explore_turn_speed"][1:5], (120, 100, 255, 5))
        self.assertEqual(settings.SPEC["explore_drive_s"][1:5], (1.75, 0.4, 120.0, 0.05))
        self.assertEqual(settings.SPEC["explore_rest_s"][1:5], (0.7, 0.0, 60.0, 0.05))
        self.assertEqual(settings.SPEC["explore_back_s"][1:5], (1.5, 0.0, 5.0, 0.1))
        self.assertEqual(settings.SPEC["explore_back_s"][5], "Reverse time (s)")
        self.assertEqual(settings.clamp("explore_back_s", 9), 5.0)
        self.assertEqual(settings.clamp("explore_back_s", -1), 0.0)
        self.assertEqual(settings.SPEC["explore_turn_max_s"][1:6], (0.9, 0.3, 2.5, 0.1, "Max turn time"))
        self.assertEqual(settings.SPEC["explore_turn_max_s"][6], "explore")
        self.assertEqual(settings.entity("explore_turn_max_s"), "input_number.meccanoid_explore_turn_max_s")
        self.assertEqual(settings.clamp("explore_turn_max_s", 9), 2.5)
        self.assertEqual(settings.clamp("explore_turn_max_s", 0.1), 0.3)
        self.assertEqual(settings.clamp("explore_turn_max_s", 0.9), 0.9)
        self.assertEqual(settings.SPEC["explore_steer"][1:6], (65, 0, 100, 1, "Steer strength"))
        self.assertEqual(settings.clamp("explore_steer", 140), 100)
        self.assertEqual(settings.clamp("explore_steer", -5), 0)
        self.assertEqual(settings.clamp("explore_steer", 65), 65)
        self.assertEqual(settings.SPEC["explore_kick_s"][1:5], (0.3, 0.0, 1.5, 0.05))
        self.assertEqual(settings.SPEC["explore_kick_s"][6], "explore")
        self.assertEqual(settings.SPEC["explore_speed"][6], "explore")
        self.assertEqual(settings.SPEC["wheel_trim"][1:5], (0, -20, 20, 1))
        self.assertEqual(settings.SPEC["wheel_trim"][5], "Wheel trim")
        self.assertEqual(settings.SPEC["wheel_trim"][6], "explore")
        self.assertEqual(settings.clamp("wheel_trim", "50"), 20)
        self.assertEqual(settings.clamp("wheel_trim", "-25"), -20)
        self.assertEqual(settings.clamp("wheel_trim", "-3.2"), -3)
        self.assertEqual(settings.clamp("wheel_trim", "nope"), 0)
        self.assertEqual(settings.SPEC["explore_drive_s"][6], "explore")
        self.assertEqual(settings.SPEC["explore_rest_s"][6], "explore")
        self.assertEqual(settings.SPEC["explore_jokes"][1], False)
        self.assertEqual(settings.SPEC["floor_mode"][0], "select")
        self.assertEqual(settings.SPEC["floor_mode"][1], "ignore")
        self.assertEqual(settings.SPEC["floor_mode"][4], ["stay on wood", "stay on carpet", "ignore"])
        self.assertEqual(settings.clamp("floor_mode", "stay on wood"), "stay on wood")
        self.assertEqual(settings.clamp("floor_mode", "nope"), "ignore")
        self.assertEqual(settings.SPEC["explore_speed"][3], explorer.HARD_MAX)

    def test_clamp_and_cache_update(self):
        self.assertEqual(settings.clamp("explore_speed", "400"), 255)
        self.assertEqual(settings.clamp("explore_speed", "50"), 100)
        self.assertEqual(settings.clamp("explore_speed", "150"), 150)
        self.assertEqual(settings.clamp("explore_turn_speed", 999), 255)
        self.assertEqual(settings.clamp("explore_drive_s", 0.1), 0.4)
        self.assertEqual(settings.clamp("explore_drive_s", 1.75), 1.75)
        self.assertEqual(settings.clamp("explore_drive_s", 20), 20.0)
        self.assertEqual(settings.clamp("explore_drive_s", 200), 120.0)
        self.assertEqual(settings.clamp("explore_rest_s", 0), 0.0)
        self.assertEqual(settings.clamp("explore_rest_s", -3), 0.0)
        self.assertEqual(settings.clamp("explore_rest_s", 9), 9.0)
        self.assertEqual(settings.clamp("explore_rest_s", 90), 60.0)
        self.assertEqual(settings.clamp("explore_kick_s", 0), 0.0)
        self.assertEqual(settings.clamp("explore_kick_s", 0.3), 0.3)
        self.assertEqual(settings.clamp("explore_kick_s", 5), 1.5)
        seen = {"speed": "400", "rest": "0"}
        def fake_get(url, headers=None, timeout=None):
            class R:
                status_code = 200
                def json(self):
                    if url.endswith("meccanoid_explore_speed"): return {"state": seen["speed"]}
                    if url.endswith("meccanoid_explore_rest_s"): return {"state": seen["rest"]}
                    return {"state": None}
            return R()
        settings.httpx.get = fake_get
        v = settings.all_settings()
        self.assertEqual(v["explore_speed"], 255)
        self.assertEqual(v["explore_rest_s"], 0.0)
        self.assertEqual(v["explore_drive_s"], 1.75)   # missing helper -> default
        self.assertEqual(v["wheel_trim"], 0)
        self.assertEqual(settings.all_settings()["explore_speed"], 255)   # each request reads again
        def fail_get(url, headers=None, timeout=None):
            raise settings.httpx.ConnectError("down")
        settings.httpx.get = fail_get
        self.assertEqual(settings.all_settings()["explore_speed"], 110)   # HA down -> default, not 255

class SafetyCeiling(unittest.TestCase):
    def test_clamp_ms_and_ports_unchanged(self):
        self.assertNotIn("SONAR_STOP_CM", safety.CFG)
        self.assertEqual(safety.I("MAX_DRIVE_MS"), 400)
        self.assertEqual(safety.F("DRIVE_HZ"), 5.0)
        s = ready()
        ok, r = s.request_drive(300, -400, 5000)
        self.assertTrue(ok)
        self.assertEqual((r["l"], r["r"], r["ms"]), (255, -255, 400))

    def test_sonar_does_not_zero_forward_and_backup_still_allowed(self):
        close = ready(sent=(40, 40)); close.n.sonar = 25; close.poll_sonar()
        self.assertEqual(close.sonar_cm, 25)
        self.assertIsNotNone(close.snapshot()["sonar_age_ms"])
        close.drive_tick()
        self.assertIsNone(close.drive_blocked)
        self.assertIn("D 110 110", ds(close))
        clear = ready(); clear.n.sonar = 57; clear.poll_sonar()
        clear.drive_tick()
        self.assertIsNone(clear.drive_blocked)
        self.assertIn("D 110 110", ds(clear))
        back = ready(sonar=10, l=-80, r=-80)
        back.drive_tick()
        self.assertIn("D -80 -80", ds(back))
        self.assertIsNone(back.drive_blocked)
        turn = ready(sonar=10, l=90, r=-90)
        turn.drive_tick()
        self.assertIn("D 90 -90", ds(turn))

    def test_sonar_watch_expires_and_never_drives(self):
        s = safety.Safety(safety.FakeNano())
        before = (s.state, s.armed, s.mode, s.drive_target, s.sent_drive)
        self.assertFalse(s.sonar_due())
        self.assertEqual(s.sonar_watch(900)["seconds"], 600)
        self.assertTrue(s.sonar_due())
        self.assertGreater(s.snapshot()["sonar_watch_s_left"], 590)
        self.assertEqual(s.snapshot()["sonar_cm"], None)
        s.n.sent.clear()
        s.poll_sonar()
        self.assertTrue(any(c == "S" for _, c in s.n.sent))
        self.assertFalse(any(c.startswith("D") for _, c in s.n.sent))
        self.assertFalse(s.request_drive(110, 110, 300)[0])
        self.assertEqual((s.state, s.armed, s.mode, s.drive_target, s.sent_drive), before)
        s.sonar_watch_until = time.time() - 1
        self.assertFalse(s.sonar_due())
        self.assertEqual(s.snapshot()["sonar_watch_s_left"], 0)
        self.assertEqual(s.sonar_watch(0)["seconds"], 0)
        self.assertEqual(s.sonar_watch(-4)["seconds"], 0)
        self.assertEqual(s.sonar_watch("nope")["seconds"], 0)
        self.assertFalse(s.sonar_due())
        s.state, s.mode = "ACTIVE", "explore"
        self.assertTrue(s.sonar_due())

    def test_wheel_trim_sign_floor_spin_and_kick(self):
        T = safety.apply_wheel_trim
        self.assertEqual(safety.WHEEL_FLOOR, 110)
        self.assertEqual(T(200, 200, 0), (200, 200))
        self.assertEqual(T(200, 200, "nope"), (200, 200))
        self.assertEqual(T(0, 0, -10), (0, 0))
        self.assertEqual(T(150, 0, -10), (150, 0))
        self.assertEqual(T(120, -120, -10), (120, -120))
        self.assertEqual(T(-90, 90, 15), (-90, 90))
        self.assertEqual(T(200, 200, -10), (180, 200))
        self.assertEqual(T(200, 200, 10), (200, 180))
        self.assertEqual(T(-200, -200, -10), (-180, -200))
        self.assertEqual(T(-200, -200, 10), (-200, -180))
        self.assertEqual(T(255, 255, -10), (229, 255))
        self.assertEqual(T(255, 255, 20), (255, 204))
        self.assertEqual(T(120, 120, -20), (110, 120))
        self.assertEqual(T(100, 100, -10), (100, 100))
        self.assertEqual(T(255, 255, 50), (255, 204))
        s = ready(l=255, r=255, sent=(0, 0))
        self.assertEqual(s.snapshot()["wheel_trim"], 0)
        ok, r = s.request_drive(255, 255, 300, -10)
        self.assertTrue(ok)
        self.assertEqual(r["trim"], -10)
        s.drive_tick()
        self.assertEqual(ds(s)[-1], "D 229 255")
        self.assertEqual(s.snapshot()["wheel_trim"], -10)
        self.assertEqual(s.drive_target, (255, 255))
        ok, r = s.request_drive(255, 255, 300)
        self.assertEqual(r["trim"], -10)   # omitted trim keeps the last one
        back = ready(l=-200, r=-200, sent=(0, 0))
        back.request_drive(-200, -200, 300, 10)
        back.drive_tick()
        self.assertEqual(ds(back)[-1], "D -200 -200")   # backward uses Reverse trim (PR #38), not Wheel trim
        back.request_drive(-200, -200, 300, 10, 10)
        back.drive_tick()
        self.assertEqual(ds(back)[-1], "D -200 -180")
        spin = ready(l=120, r=-120, sent=(0, 0))
        spin.request_drive(120, -120, 300, -15)
        spin.drive_tick()
        self.assertEqual(ds(spin)[-1], "D 120 -120")
        stopped = ready(sent=(200, 200))
        stopped.wheel_trim = -20
        stopped.trip("test", "ESTOP")
        self.assertEqual(ds(stopped)[-1], "D 0 0")
        self.assertFalse(hasattr(safety, "cached_trim"))

    def test_bad_trim_on_drive_becomes_zero(self):
        s = ready(l=200, r=200, sent=(0, 0))
        s.request_drive(200, 200, 300, "nope")
        self.assertEqual(s.wheel_trim, 0)
        s.drive_tick()
        self.assertEqual(ds(s)[-1], "D 200 200")

    def test_stop_and_heartbeat_zero_the_wheels(self):
        s = ready(sent=(110, 110))
        s.trip("test", "ESTOP")
        self.assertEqual(s.state, "ESTOP")
        self.assertFalse(s.armed)
        self.assertEqual(ds(s)[-1], "D 0 0")
        self.assertFalse(s.request_drive(110, 110, 300)[0])
        for l, r in ((110, 110), (-80, -80), (90, -90)):
            h = ready(sonar=10, l=l, r=r, hb_age=6.0, sent=(l, r))
            h.drive_tick()
            self.assertEqual(h.state, "SAFE_IDLE")
            self.assertEqual(h.mode, "idle")
            self.assertEqual(ds(h)[-1], "D 0 0")
            self.assertNotIn("D %d %d" % (l, r), ds(h))

    def test_user_stop_is_ready_and_clears_voice_move(self):
        s = ready(sent=(110, 110))
        s.set_voice("back")
        s.trip("stop (test)", "SAFE_IDLE")
        self.assertEqual(s.state, "SAFE_IDLE")
        self.assertFalse(s.armed)
        self.assertEqual(s.mode, "idle")
        self.assertEqual(s.voice_move, "")
        self.assertEqual(ds(s)[-1], "D 0 0")
        s2 = ready()
        s2.set_voice("back")
        s2.trip("estop (test)", "ESTOP")
        self.assertEqual(s2.state, "ESTOP")
        self.assertEqual(s2.mode, "idle")
        self.assertFalse(s2.armed)
        self.assertEqual(s2.voice_move, "")

class Cadence(unittest.TestCase):
    def setUp(self):
        # This fixture models the legacy sonar/head-flow path without Dell movement evidence.
        self.addCleanup(setattr, explorer, "INTELLIGENT_EXPLORE", explorer.INTELLIGENT_EXPLORE)
        explorer.INTELLIGENT_EXPLORE = False
        self.time, self.state, self.call = explorer.time, explorer.state, explorer.call
        self.live, self.rand, self.hint = explorer.live_speeds, explorer.random.random, explorer.DEPTH_HINT
        self.base, self.turn = explorer.BASE, explorer.TURN
        self.drive_s, self.rest_s, self.kick = explorer.DRIVE_S, explorer.REST_S, explorer.KICK_S
        self.back_s = explorer.BACK_S
        self.steer = explorer.STEER
        self.trim = explorer.TRIM
        self.floor_mode, self.floor_hint = explorer.FLOOR_MODE, explorer.FLOOR_HINT
        self.motion_stall, self.motion_fetch = explorer.MOTION_STALL, explorer._MOTION_FETCH
        self.flush = explorer.flush_trace
        explorer.flush_trace = lambda: None
        explorer.live_speeds = lambda: None
        explorer.TRIM = 0
        explorer.FLOOR_MODE = "ignore"
        explorer.FLOOR_HINT = True
        explorer._BLIND["since"] = None; explorer._BLIND["warned"] = False
        explorer._JUST["avoided"] = False
        explorer._STALL.update(t=0.0, fwd=0.0, mark=None, sonar=None, frame=None)
        explorer.MOTION_STALL = True
        explorer._MOTION_FETCH = lambda: None  # no live /motion; keep the 10 s fallback
        explorer._LAST_FLOOR.update(zones=None, t=0.0)
        explorer.BACK_S = self.back_s
        explorer.STEER = self.steer
        explorer._stop_arc()
        explorer._ARC["count"] = 0
        explorer.TRIM_START = None
        explorer.DEPTH_HINT = False
        explorer.random.random = lambda: 1.0
        explorer.log.setLevel(40)
    def tearDown(self):
        explorer.time, explorer.state, explorer.call = self.time, self.state, self.call
        explorer.live_speeds, explorer.random.random, explorer.DEPTH_HINT = self.live, self.rand, self.hint
        explorer.BASE, explorer.TURN = self.base, self.turn
        explorer.DRIVE_S, explorer.REST_S, explorer.KICK_S = self.drive_s, self.rest_s, self.kick
        explorer.BACK_S = self.back_s
        explorer.STEER = self.steer
        explorer._stop_arc()
        explorer.TRIM = self.trim
        explorer.FLOOR_MODE, explorer.FLOOR_HINT = self.floor_mode, self.floor_hint
        explorer.MOTION_STALL, explorer._MOTION_FETCH = self.motion_stall, self.motion_fetch
        explorer.flush_trace = self.flush

    def world(self, state_fn):
        clock = Clock(); cmds = []
        def call(path, body=None):
            if path == "/drive":
                cmds.append((clock.t, dict(body or {})))
            return 200, {"result": "ok"}
        explorer.time, explorer.state, explorer.call = clock, state_fn, call
        return clock, cmds

    def test_cycle_reads_settings_once_and_failure_uses_defaults(self):
        n = {"n": 0}
        def fake_open(url, timeout=None):
            if isinstance(url, str) and url.endswith("/settings"): n["n"] += 1
            class R:
                def read(self):
                    return b'{"explore_speed": 140, "wheel_trim": -5, "explore_drive_s": 0.4, "explore_rest_s": 0, "explore_kick_s": 0}'
            return R()
        orig = explorer.urllib.request.urlopen
        explorer.urllib.request.urlopen = fake_open
        explorer.live_speeds = self.live
        self.world(lambda: dict(ACTIVE, sonar_cm=100))
        try:
            explorer.cycle()
            self.assertEqual(n["n"], 1)
            self.assertEqual(explorer.BASE, 140)
            self.assertEqual(explorer.TRIM, -5)
            explorer.urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(OSError("down"))
            explorer.live_speeds()
            self.assertEqual(explorer.BASE, explorer.BASE0)
            self.assertEqual(explorer.TURN, explorer.TURN0)
            self.assertEqual(explorer.DRIVE_S, explorer.DRIVE0)
            self.assertEqual(explorer.REST_S, explorer.REST0)
            self.assertEqual(explorer.KICK_S, explorer.KICK0)
            self.assertEqual(explorer.TRIM, 0)
        finally:
            explorer.urllib.request.urlopen = orig

    def test_cycle_sends_the_trim_it_read(self):
        def fake_open(url, timeout=None):
            class R:
                def read(self):
                    return b'{"explore_speed": 140, "wheel_trim": -5, "explore_drive_s": 0.4, "explore_rest_s": 0, "explore_kick_s": 0}'
            return R()
        orig = explorer.urllib.request.urlopen
        explorer.urllib.request.urlopen = fake_open
        explorer.live_speeds = self.live
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=100))
        try:
            explorer.cycle()
        finally:
            explorer.urllib.request.urlopen = orig
        self.assertTrue(cmds)
        self.assertTrue(all(c.get("trim") == -5 for _, c in cmds))
        self.assertLess(clock.t, 1.0)

    def test_forward_then_rest_and_boost_cap(self):
        clock, cmds = self.world(lambda: dict(ACTIVE))
        explorer.BASE, explorer.DRIVE_S, explorer.REST_S = 110, 1.75, 0.7
        explorer.cycle()
        pos = [(t, c) for t, c in cmds if c["l"] > 0 and c["r"] > 0]
        zeros = [t for t, c in cmds if c["l"] == 0 and c["r"] == 0]
        self.assertEqual(pos[0][1]["l"], 255)
        self.assertTrue(any(c["l"] == 110 for _, c in pos))
        self.assertTrue(all(abs(c["l"]) <= 255 and abs(c["r"]) <= 255 for _, c in cmds))
        self.assertLessEqual(pos[-1][0], zeros[0])
        self.assertGreater(zeros[-1], pos[0][0])
        self.assertGreaterEqual(zeros[-1] - zeros[0], 0.5)
        self.assertLess(clock.t, 1.75 + 0.7 + 0.5)
        self.assertGreater(clock.t, 2.0)

    def test_high_speed_boost_stays_inside_ceiling(self):
        clock, cmds = self.world(lambda: dict(ACTIVE))
        explorer.BASE, explorer.DRIVE_S, explorer.REST_S = 200, 0.4, 0
        explorer.cycle()
        forwards = [c for _, c in cmds if c["l"] > 0 and c["r"] > 0]
        self.assertTrue(forwards)
        self.assertTrue(all(c["l"] <= 255 and c["r"] <= 255 for c in forwards))
        self.assertGreater(forwards[0]["l"], 200)
        self.assertNotEqual(forwards[0]["l"], 380)

    def test_startup_kick_is_255_then_cruise_and_not_on_reverse(self):
        clock, cmds = self.world(lambda: dict(ACTIVE))
        explorer.BASE, explorer.KICK_S = 110, 0.3
        explorer.DRIVE_S, explorer.REST_S = 1.75, 0
        explorer.cycle()
        pos = [(t, c) for t, c in cmds if c["l"] > 0 and c["r"] > 0]
        kicked = [c for t, c in pos if t < 0.3]
        self.assertTrue(kicked)
        self.assertTrue(all(c["l"] == 255 and c["r"] == 255 for c in kicked))
        self.assertTrue(any(c["l"] == 110 for _, c in pos))
        self.assertLess(clock.t, 1.75 + explorer.TICK + 0.05)
        clock, cmds = self.world(lambda: dict(ACTIVE))
        explorer.BASE, explorer.KICK_S = 150, 0.3
        explorer.DRIVE_S, explorer.REST_S = 1.0, 0
        explorer.cycle()
        pos = [(t, c) for t, c in cmds if c["l"] > 0 and c["r"] > 0]
        self.assertTrue(all(c["l"] == 255 for t, c in pos if t < 0.3))
        self.assertTrue(any(c["l"] == 150 for _, c in pos))
        self.assertTrue(all(abs(c["l"]) <= 255 and abs(c["r"]) <= 255 for _, c in cmds))
        self.assertLess(clock.t, 1.0 + explorer.TICK + 0.05)
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10))
        explorer.BASE, explorer.TURN, explorer.KICK_S = 110, 120, 0.3
        explorer.DRIVE_S, explorer.REST_S = 2.2, 0
        explorer.cycle()
        neg = next(c for _, c in cmds if c["l"] < 0 and c["r"] < 0)
        self.assertEqual(neg["l"], int(-110 * min(255 / 110, explorer.BOOST)))
        self.assertNotEqual(neg["l"], -255)

    def test_close_at_cycle_start_kicks_unless_still_against_it(self):
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
        explorer._JUST["avoided"] = False
        explorer.BASE, explorer.KICK_S = 150, 0.3
        explorer.DRIVE_S, explorer.REST_S = 2.0, 0
        explorer.cycle()
        self.assertEqual(cmds[0][1]["l"], 255)
        self.assertEqual(cmds[0][1]["r"], 255)
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
        explorer._JUST["avoided"] = True
        explorer.cycle()
        self.assertLess(cmds[0][1]["l"], 0)
        self.assertLess(cmds[0][1]["r"], 0)
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=30, sonar_age_ms=0))
        explorer._JUST["avoided"] = True
        explorer.cycle()
        self.assertEqual(cmds[0][1]["l"], 255)
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=None, sonar_age_ms=None))
        explorer._BLIND.update(since=-10, warned=False)
        explorer.KICK_S, explorer.DRIVE_S = 0, 1.0
        explorer.cycle()
        self.assertGreater(cmds[0][1]["l"], 0)

    def test_missing_sonar_backs_up_after_a_few_seconds(self):
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=None, sonar_age_ms=None))
        explorer.KICK_S, explorer.DRIVE_S, explorer.REST_S = 0, 8.0, 0
        explorer.BASE = 110
        with self.assertLogs(explorer.log, level="WARNING") as logs:
            explorer.cycle()
        self.assertTrue(any("sonar missing" in m for m in logs.output))
        neg_t = next(t for t, c in cmds if c["l"] < 0 and c["r"] < 0)
        self.assertGreaterEqual(neg_t, explorer.BLIND_S - 0.05)
        self.assertTrue(any(t > neg_t and c["l"] > 0 and c["r"] > 0 for t, c in cmds))
        explorer._BLIND.update(since=None, warned=True)
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=100, sonar_age_ms=5000))
        explorer.KICK_S, explorer.DRIVE_S, explorer.REST_S = 0, 8.0, 0
        explorer.cycle()
        self.assertFalse(explorer._BLIND["warned"] is False and any(c["l"] < 0 for _, c in cmds[:1]))
        self.assertTrue(any(c["l"] < 0 and c["r"] < 0 for _, c in cmds))

    def test_close_sonar_still_backs_up_then_turns(self):
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10))
        explorer.BASE, explorer.TURN = 110, 120
        explorer.DRIVE_S, explorer.REST_S = 2.0, 0
        explorer.cycle()
        self.assertTrue(any(c["l"] < 0 and c["r"] < 0 for _, c in cmds))
        self.assertTrue(any(c["l"] * c["r"] < 0 for _, c in cmds))
        neg = next(i for i, (_, c) in enumerate(cmds) if c["l"] < 0 and c["r"] < 0)
        self.assertTrue(any(c["l"] == 255 and c["r"] == 255 for _, c in cmds[:neg]))

    def test_mid_range_backs_up_for_the_slider(self):
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=25, sonar_age_ms=0))
        explorer.DRIVE_S, explorer.REST_S, explorer.BACK_S, explorer.KICK_S, explorer.STEER = 0.4, 0, 1.5, 0, 0
        explorer.cycle()
        negs = [t for t, c in cmds if c["l"] < 0 and c["r"] < 0]
        self.assertTrue(negs)
        self.assertGreaterEqual(negs[-1] - negs[0], 1.5 - explorer.TICK)
        self.assertTrue(any(c["l"] * c["r"] < 0 for _, c in cmds))

    def test_zero_reverse_time_only_turns(self):
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=25, sonar_age_ms=0))
        explorer.DRIVE_S, explorer.REST_S, explorer.BACK_S, explorer.KICK_S, explorer.STEER = 2.0, 0, 0, 0, 0
        explorer.cycle()
        self.assertTrue(any(c["l"] * c["r"] < 0 for _, c in cmds))
        self.assertFalse(any(c["l"] < 0 and c["r"] < 0 for _, c in cmds))

    def test_stop_and_heartbeat_during_forward_rest_reverse_and_turn(self):
        cases = (
            ("forward", dict(ACTIVE), 5.0, 0.2, 0.25, None),
            ("rest", dict(ACTIVE), 0.4, 5.0, 0.8, None),
            ("reverse", dict(ACTIVE, sonar_cm=10), 2.0, 0.2, 1.15, "neg"),
            ("turn", dict(ACTIVE, sonar_cm=25), 2.0, 0.2, 1.2, "turn"),
        )
        for name, snap, drive_s, rest_s, flip, kind in cases:
            for how in ("ESTOP", "SAFE_IDLE"):
                def state(snap=snap, flip=flip, how=how, clock=None):
                    if clock.t >= flip:
                        if how == "ESTOP":
                            return {"state": "ESTOP", "armed": False, "mode": "idle", "sonar_cm": snap["sonar_cm"], "drive_blocked": None}
                        return {"state": "SAFE_IDLE", "armed": False, "mode": "idle", "sonar_cm": snap["sonar_cm"], "drive_blocked": None}
                    return dict(snap)
                clock, cmds = self.world(lambda snap=snap, flip=flip, how=how: None)
                clock_box = clock
                def bound(snap=snap, flip=flip, how=how, clock=clock_box):
                    return state(snap, flip, how, clock)
                explorer.state = bound
                explorer.DRIVE_S, explorer.REST_S = drive_s, rest_s
                explorer.STEER = 0
                explorer.BACK_S = 0.25 if kind == "turn" else 1.5
                explorer.BASE, explorer.TURN = 110, 120
                explorer.run_once()
                self.assertLess(clock.t, flip + 0.6, name)
                self.assertEqual(cmds[-1][1], {"l": 0, "r": 0, "ms": explorer.CMD_MS, "trim": 0, "trim_rev": 0})
                if kind == "neg":
                    self.assertTrue(any(c["l"] < 0 and c["r"] < 0 for _, c in cmds), name)
                if kind == "turn":
                    self.assertTrue(any(c["l"] * c["r"] < 0 for _, c in cmds), name)
                self.assertFalse(any(t >= flip and c["l"] and c["r"] and not (c["l"] == 0 and c["r"] == 0) for t, c in cmds))
                self.assertTrue(all(step <= explorer.TICK + 1e-9 for step in clock.steps))

    def test_active_window_includes_avoidance_and_long_waits_stay_ticked(self):
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10))
        explorer.BASE, explorer.TURN = 110, 120
        explorer.DRIVE_S, explorer.REST_S = 2.2, 0
        explorer.cycle()
        motion = [(t, c) for t, c in cmds if c["l"] or c["r"]]
        self.assertTrue(any(c["l"] < 0 and c["r"] < 0 for _, c in motion))
        self.assertTrue(any(c["l"] * c["r"] < 0 for _, c in motion))
        self.assertTrue(all(step <= explorer.TICK + 1e-9 for step in clock.steps))
        self.assertTrue(clock.steps)
        self.assertTrue(all(step <= explorer.TICK + 1e-9 for step in clock.steps))
        # long rest: 60 s must not be one sleep, and STOP ends it on the next tick
        def rest_state():
            if clock.t >= 1.0:
                return {"state": "ESTOP", "armed": False, "mode": "idle", "sonar_cm": 100, "drive_blocked": None}
            return dict(ACTIVE)
        clock, cmds = self.world(rest_state)
        # world() captured rest_state before clock existed; rebind to this clock
        this = clock
        explorer.state = lambda: ({"state": "ESTOP", "armed": False, "mode": "idle", "sonar_cm": 100, "drive_blocked": None}
                                  if this.t >= 1.0 else dict(ACTIVE))
        explorer.DRIVE_S, explorer.REST_S = 0.4, 60
        explorer.run_once()
        self.assertLess(this.t, 1.6)
        self.assertTrue(all(step <= explorer.TICK + 1e-9 for step in this.steps))
        self.assertEqual(cmds[-1][1]["l"], 0)
        # long active window and a mode cap (idle) both end without sleeping the slider value
        cap = {}
        def cap_clock_state():
            if cap["clock"].t >= 1.0:
                return {"state": "SAFE_IDLE", "armed": False, "mode": "idle", "sonar_cm": 100, "drive_blocked": None}
            return dict(ACTIVE)
        clock, cmds = self.world(lambda: dict(ACTIVE))
        cap["clock"] = clock
        explorer.state = cap_clock_state
        explorer.DRIVE_S, explorer.REST_S = 120, 60
        explorer.run_once()
        self.assertLess(clock.t, 1.6)
        self.assertTrue(all(step <= explorer.TICK + 1e-9 for step in clock.steps))
        self.assertFalse(any(step >= 60 for step in clock.steps))

    def test_blind_timer_restarts_and_logs_age(self):
        explorer._BLIND.update(since=-10, warned=False)
        explorer.KICK_S, explorer.DRIVE_S, explorer.REST_S = 0, 5.0, 0
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=None, sonar_age_ms=2500))
        with self.assertLogs(explorer.log, level="WARNING") as logs:
            explorer.cycle()
        self.assertGreater(cmds[0][1]["l"], 0)
        self.assertTrue(any("last age 2500 ms" in m for m in logs.output))
        neg_t = next(t for t, c in cmds if c["l"] < 0 and c["r"] < 0)
        self.assertGreaterEqual(neg_t, 4 - explorer.TICK)

    def test_stall_reverse_after_ten_seconds_forward(self):
        explorer._snap_frame = lambda: None
        explorer.KICK_S, explorer.DRIVE_S, explorer.REST_S, explorer.BACK_S = 0, 14.0, 0, 0.2
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=80, sonar_age_ms=0))
        explorer.cycle()
        negs = [t for t, c in cmds if c["l"] < 0 and c["r"] < 0]
        self.assertTrue(negs)
        self.assertGreaterEqual(negs[0], 10 - explorer.TICK)
        self.assertGreaterEqual(negs[-1] - negs[0], 1.5 - explorer.TICK)

    def test_at_most_three_avoid_loops_then_a_kick_again(self):
        explorer.KICK_S, explorer.DRIVE_S, explorer.REST_S, explorer.BACK_S = 0.3, 8.0, 0, 0.2
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
        explorer.cycle()
        episodes, prev = 0, False
        for _, c in cmds:
            neg = c["l"] < 0 and c["r"] < 0
            if neg and not prev: episodes += 1
            prev = neg
        self.assertLessEqual(episodes, 3)
        kicks = [t for t, c in cmds if c["l"] == 255 and c["r"] == 255]
        self.assertGreaterEqual(len(kicks), 2)

    def test_floor_arc_keeps_moving_and_back_still_avoids(self):
        explorer.STEER, explorer.KICK_S, explorer.DRIVE_S, explorer.REST_S = 100, 0, 1.0, 0
        explorer.BASE = 110
        explorer.FLOOR_MODE = "stay on wood"
        seen = {"n": 0}
        def fake(url, timeout=None):
            seen["n"] += 1
            body = (b'{"left":"wood","center":"carpet","right":"carpet","age_s":0.05}' if seen["n"] <= 2
                    else b'{"left":"wood","center":"wood","right":"wood","age_s":0.05}')
            class R:
                def read(self): return body
            return R()
        orig = explorer.urllib.request.urlopen
        explorer.urllib.request.urlopen = fake
        try:
            clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=100, sonar_age_ms=0))
            with self.assertLogs(explorer.log, level="INFO") as logs:
                explorer.cycle()
        finally:
            explorer.urllib.request.urlopen = orig
        moving = [c for _, c in cmds if c["l"] or c["r"]]
        self.assertTrue(moving)
        self.assertLess(moving[0]["l"], moving[0]["r"])
        self.assertGreaterEqual(moving[0]["r"], 100)
        self.assertGreaterEqual(moving[0]["l"], 0)
        self.assertTrue(any(c["l"] == c["r"] and c["l"] > 0 for c in moving))
        self.assertFalse(any(c["l"] < 0 and c["r"] < 0 for c in moving))
        self.assertEqual(sum("arc start" in m for m in logs.output), 1)
        self.assertTrue(any("arc start left (floor" in m for m in logs.output))
        self.assertTrue(any("arc end left (floor" in m for m in logs.output))
        explorer.urllib.request.urlopen = fake
        try:
            clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=100, sonar_age_ms=0))
            explorer.urllib.request.urlopen = lambda *a, **k: type("R", (), {"read": lambda self: b'{"left":"carpet","center":"carpet","right":"carpet","age_s":0.05}'})()
            explorer.cycle()
        finally:
            explorer.urllib.request.urlopen = orig
        self.assertTrue(any(c["l"] < 0 and c["r"] < 0 for _, c in cmds))

    def test_sonar_arc_scales_and_one_side_per_encounter(self):
        self.assertAlmostEqual(explorer.sonar_inner_frac(explorer.SLOW_CM), 0.6)
        self.assertAlmostEqual(explorer.sonar_inner_frac(explorer.BACK_CM), -0.15)
        self.assertGreater(explorer.sonar_inner_frac(40), explorer.sonar_inner_frac(explorer.BACK_CM + 2))
        explorer.STEER, explorer.KICK_S, explorer.REST_S, explorer.BASE = 100, 0, 0, 110
        picks = {"n": 0}
        def choice(seq):
            picks["n"] += 1
            return "right"
        orig_choice = explorer.random.choice
        orig_hint = explorer.hint_dir
        explorer.random.choice = choice
        try:
            explorer.DRIVE_S = 0.6
            clock, far = self.world(lambda: dict(ACTIVE, sonar_cm=40, sonar_age_ms=0))
            with self.assertLogs(explorer.log, level="INFO") as logs:
                explorer.cycle()
            self.assertEqual(picks["n"], 1)
            explorer._stop_arc()
            explorer.DRIVE_S = 0.6
            clock, near = self.world(lambda: dict(ACTIVE, sonar_cm=explorer.BACK_CM + 2, sonar_age_ms=0))
            explorer.cycle()
            explorer.hint_dir = lambda fetch=None: -1
            explorer._stop_arc()
            explorer.DRIVE_S = 0.4
            clock, hinted = self.world(lambda: dict(ACTIVE, sonar_cm=30, sonar_age_ms=0))
            explorer.cycle()
        finally:
            explorer.random.choice = orig_choice
            explorer.hint_dir = orig_hint
        far_m = next(c for _, c in far if c["l"] > 0 and c["r"] != c["l"])
        near_m = next(c for _, c in near if c["l"] > 0)
        self.assertGreaterEqual(far_m["l"], 100)
        self.assertLess(far_m["r"], far_m["l"])
        self.assertTrue(far_m["r"] == 0 or abs(far_m["r"]) >= explorer.MIN_MOVE)
        self.assertGreaterEqual(near_m["l"], 100)
        self.assertLessEqual(near_m["r"], -explorer.MIN_MOVE)
        self.assertLess(near_m["r"], far_m["r"])
        self.assertEqual(sum("arc start right (sonar, 40 cm)" in m for m in logs.output), 1)
        self.assertFalse(any(c["l"] < 0 and c["r"] < 0 for _, c in far))
        hint_m = next(c for _, c in hinted if c["l"] or c["r"])
        self.assertLess(hint_m["l"], hint_m["r"])
        self.assertGreaterEqual(hint_m["r"], 100)

    def test_under_20_and_steer_zero_still_back_up(self):
        explorer.STEER, explorer.KICK_S, explorer.DRIVE_S, explorer.REST_S, explorer.BACK_S = 100, 0, 2.0, 0, 0.4
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=15, sonar_age_ms=0))
        explorer.cycle()
        self.assertLess(cmds[0][1]["l"], 0)
        self.assertLess(cmds[0][1]["r"], 0)
        explorer.STEER = 0
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=30, sonar_age_ms=0))
        explorer.cycle()
        self.assertTrue(any(c["l"] < 0 and c["r"] < 0 for _, c in cmds))
        self.assertFalse(any(c["l"] != c["r"] and c["l"] > 0 and c["r"] > 0 for _, c in cmds))
        explorer.STEER = 100
        explorer.DRIVE_S = 3.0
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=30, sonar_age_ms=0))
        explorer._ARC["encounter"] = "left"
        explorer.cycle()
        self.assertFalse(any(c["l"] < 0 and c["r"] < 0 for _, c in cmds))
        self.assertGreater(clock.t, 2.5)

    def test_arc_does_not_nudge_trim(self):
        explorer.STEER, explorer.KICK_S, explorer.DRIVE_S, explorer.REST_S = 100, 0, 0.6, 0
        explorer.TRIM_START = 0.0
        explorer._ARC["encounter"] = "left"
        explorer._snap_frame = lambda: object()
        seen = {"n": 0}
        orig = explorer.trim_cal.nudge
        orig_yaw = explorer.trim_cal.yaw_deg
        def nudge(trim, yaw, step=0.5, settle_deg=2.0):
            seen["n"] += 1
            return trim
        explorer.trim_cal.nudge = nudge
        explorer.trim_cal.yaw_deg = lambda a, b: 0.0
        try:
            clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=30, sonar_age_ms=0))
            explorer.cycle()
            self.assertEqual(seen["n"], 0)
            self.assertTrue(any(c["l"] != c["r"] for _, c in cmds))
            clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=100, sonar_age_ms=0))
            explorer.cycle()
            self.assertGreater(seen["n"], 0)
        finally:
            explorer.trim_cal.nudge = orig
            explorer.trim_cal.yaw_deg = orig_yaw
            explorer.TRIM_START = None

    def _hint_body(self, left, center, right):
        raw = '{"left":"%s","center":"%s","right":"%s","age_s":0.05}' % (left, center, right)
        def fake(url, timeout=None):
            class R:
                def read(self): return raw.encode()
            return R()
        return fake

    def test_backup_stops_when_the_preferred_floor_is_ahead(self):
        explorer.FLOOR_MODE, explorer.FLOOR_HINT, explorer.BACK_S = "stay on wood", True, 1.5
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
        def fake(url, timeout=None):
            if clock.t < 0.4:
                return self._hint_body("carpet", "carpet", "carpet")(url, timeout)
            if clock.t < 0.8:
                # Center is preferred but the sides are not; keep backing until the view is clear.
                return self._hint_body("carpet", "wood", "carpet")(url, timeout)
            return self._hint_body("wood", "wood", "wood")(url, timeout)
        orig = explorer.urllib.request.urlopen
        explorer.urllib.request.urlopen = fake
        try:
            explorer.avoid(dict(ACTIVE, sonar_cm=10, sonar_age_ms=0), reason="floor")
        finally:
            explorer.urllib.request.urlopen = orig
        negs = [t for t, c in cmds if c["l"] < 0 and c["r"] < 0]
        self.assertTrue(negs)
        self.assertGreaterEqual(negs[-1], 0.5 - explorer.TICK)
        self.assertLess(negs[-1], 1.0)
        self.assertLess(clock.t, 1.4)

    def test_stall_backup_is_not_skipped_when_the_view_is_wood(self):
        explorer.FLOOR_MODE, explorer.FLOOR_HINT, explorer.BACK_S = "stay on wood", True, 1.5
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=100, sonar_age_ms=0))
        orig = explorer.urllib.request.urlopen
        explorer.urllib.request.urlopen = self._hint_body("wood", "wood", "wood")
        try:
            explorer.avoid(dict(ACTIVE, sonar_cm=100, sonar_age_ms=0), force=True, reason="stall")
        finally:
            explorer.urllib.request.urlopen = orig
        negs = [t for t, c in cmds if c["l"] < 0 and c["r"] < 0]
        self.assertTrue(negs)
        self.assertGreaterEqual(negs[-1] - negs[0], 1.5 - explorer.TICK)

    def test_no_hint_or_ignore_keeps_the_timed_backup(self):
        explorer.BACK_S, explorer.FLOOR_HINT = 1.5, True
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
        orig = explorer.urllib.request.urlopen
        explorer.FLOOR_MODE = "ignore"
        explorer.urllib.request.urlopen = self._hint_body("wood", "wood", "wood")
        try:
            explorer.avoid(dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
            negs = [t for t, c in cmds if c["l"] < 0 and c["r"] < 0]
            self.assertGreaterEqual(negs[-1] - negs[0], 1.5 - explorer.TICK)
            explorer.FLOOR_MODE = "stay on wood"
            clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
            explorer.urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(OSError("down"))
            explorer.avoid(dict(ACTIVE, sonar_cm=15, sonar_age_ms=0))
        finally:
            explorer.urllib.request.urlopen = orig
        negs = [t for t, c in cmds if c["l"] < 0 and c["r"] < 0]
        self.assertGreaterEqual(negs[-1] - negs[0], 1.5 - explorer.TICK)

    def test_turn_follows_the_preferred_side_and_stops_at_center(self):
        explorer.FLOOR_MODE, explorer.FLOOR_HINT, explorer.BACK_S = "stay on wood", True, 0.2
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
        def fake(url, timeout=None):
            if clock.t < 0.6:
                return self._hint_body("wood", "carpet", "carpet")(url, timeout)
            return self._hint_body("wood", "wood", "wood")(url, timeout)
        orig = explorer.urllib.request.urlopen
        explorer.urllib.request.urlopen = fake
        try:
            explorer.avoid(dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
        finally:
            explorer.urllib.request.urlopen = orig
        self.assertTrue(any(c["l"] < 0 and c["r"] > 0 for _, c in cmds))
        self.assertFalse(any(c["l"] > 0 and c["r"] < 0 for _, c in cmds))
        self.assertGreater(clock.t, 0.5)
        self.assertLess(clock.t, 1.4)
        explorer.BACK_S = 0.2
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
        def fake_right(url, timeout=None):
            if clock.t < 0.6:
                return self._hint_body("carpet", "carpet", "wood")(url, timeout)
            return self._hint_body("wood", "wood", "wood")(url, timeout)
        explorer.urllib.request.urlopen = fake_right
        try:
            explorer.avoid(dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
        finally:
            explorer.urllib.request.urlopen = orig
        self.assertTrue(any(c["l"] > 0 and c["r"] < 0 for _, c in cmds))
        self.assertFalse(any(c["l"] < 0 and c["r"] > 0 for _, c in cmds))

    def test_turn_stops_at_the_max_and_a_rug_is_not_wood(self):
        explorer.FLOOR_MODE, explorer.FLOOR_HINT, explorer.BACK_S = "stay on wood", True, 0
        clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
        orig = explorer.urllib.request.urlopen
        explorer.urllib.request.urlopen = self._hint_body("carpet", "carpet", "carpet")
        try:
            explorer.avoid(dict(ACTIVE, sonar_cm=10, sonar_age_ms=0), force=True)
            self.assertGreaterEqual(clock.t, explorer.TURN_MAX - 0.2)
            self.assertLess(clock.t, explorer.TURN_MAX + 0.3)
            self.assertTrue(any(c["l"] * c["r"] < 0 for _, c in cmds))
            explorer.BACK_S = 0.6
            clock, cmds = self.world(lambda: dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
            explorer.urllib.request.urlopen = self._hint_body("carpet", "rug", "carpet")
            explorer.avoid(dict(ACTIVE, sonar_cm=10, sonar_age_ms=0))
        finally:
            explorer.urllib.request.urlopen = orig
        negs = [t for t, c in cmds if c["l"] < 0 and c["r"] < 0]
        self.assertGreaterEqual(negs[-1] - negs[0], 0.4)

class RestartAndWidth(unittest.TestCase):
    def setUp(self):
        self.state, self.call = explorer.state, explorer.call
        self.floor_mode = explorer.FLOOR_MODE
    def tearDown(self):
        explorer.state, explorer.call = self.state, self.call
        explorer.FLOOR_MODE = self.floor_mode

    def test_width_defaults_and_view_clear(self):
        self.assertEqual(explorer.BACK_CM, 28)
        self.assertEqual(explorer.SLOW_CM, 55)
        self.assertAlmostEqual(explorer.BODY_CM / 2.0 + explorer.CLEAR_MARGIN_CM, 28.0)
        self.assertEqual(explorer.TURN_MAX0, 0.9)
        self.assertEqual(explorer.TURN_MAX_MIN, 0.3)
        self.assertEqual(explorer.TURN_MAX_MAX, 2.5)
        self.assertEqual(explorer.TURN_MAX, explorer.TURN_MAX0)
        explorer.FLOOR_MODE = "stay on wood"
        self.assertTrue(explorer._view_clear({"left": "wood", "center": "wood", "right": "wood"}))
        self.assertFalse(explorer._view_clear({"left": "carpet", "center": "wood", "right": "wood"}))
        self.assertFalse(explorer._view_clear(None))

    def test_max_turn_time_is_read_once_and_clamped(self):
        saved = explorer.TURN_MAX
        try:
            explorer._apply_settings({"explore_turn_max_s": 1.4})
            self.assertEqual(explorer.TURN_MAX, 1.4)
            explorer._apply_settings({"explore_turn_max_s": 9})
            self.assertEqual(explorer.TURN_MAX, 2.5)
            explorer._apply_settings({"explore_turn_max_s": 0.1})
            self.assertEqual(explorer.TURN_MAX, 0.3)
            explorer._defaults()
            self.assertEqual(explorer.TURN_MAX, explorer.TURN_MAX0)
        finally:
            explorer.TURN_MAX = saved

    def test_timed_turn_never_runs_past_the_slider(self):
        saved = explorer.TURN_MAX
        seen = []
        orig = explorer.boosted
        try:
            explorer.TURN_MAX = 0.3
            explorer.boosted = lambda l, r, secs, deadline=None, stop=None: seen.append(secs) or "ok"
            explorer._timed_turn()
            self.assertEqual(seen, [0.3])
            seen.clear()
            explorer.TURN_MAX = 2.5
            explorer.random.uniform = lambda a, b: (self.assertEqual(a, 0.8), self.assertEqual(b, 2.5), 2.5)[-1]
            explorer._timed_turn()
            self.assertEqual(seen, [2.5])
        finally:
            explorer.boosted = orig
            explorer.TURN_MAX = saved
            # random.uniform may have been replaced; Cadence/other tests use random.random mostly
            import random as _r
            explorer.random.uniform = _r.uniform

    def test_explore_start_log_includes_max_turn(self):
        import inspect
        src = inspect.getsource(explorer.run_once)
        self.assertIn("max turn", src)
        self.assertIn("TURN_MAX", src)

    def test_wheels_never_command_a_hum_band(self):
        explorer.STEER = 88
        orig = explorer.STEER
        try:
            explorer.STEER = 88
            l, r = explorer._wheels(255, "left", 0.35)
            self.assertGreaterEqual(r, 100)
            self.assertTrue(l == 0 or abs(l) >= explorer.MIN_MOVE)
            l, r = explorer._wheels(255, "right", explorer.sonar_inner_frac(36))
            self.assertGreaterEqual(l, 100)
            self.assertTrue(r == 0 or abs(r) >= explorer.MIN_MOVE)
            self.assertEqual(explorer._min_move(47), 0)
            self.assertEqual(explorer._min_move(-40), -explorer.MIN_MOVE)
            self.assertEqual(explorer._min_move(150), 150)
        finally:
            explorer.STEER = orig

    def test_side_carpet_with_wood_center_still_arcs(self):
        self.assertEqual(explorer.floor_choice("stay on wood", {"left": "wood", "center": "wood", "right": "carpet"}), "left")
        self.assertEqual(explorer.floor_choice("stay on wood", {"left": "carpet", "center": "wood", "right": "wood"}), "right")
        self.assertIsNone(explorer.floor_choice("stay on wood", {"left": "wood", "center": "wood", "right": "wood"}))

    def test_clear_stale_commands_cancels_leftover_mode_and_voice(self):
        calls = []
        explorer.state = lambda: {"mode": "explore", "state": "ACTIVE", "voice_move": "back", "can_drive": True}
        explorer.call = lambda path, body=None: calls.append((path, body))
        explorer.clear_stale_commands()
        self.assertIn(("/voice", {"move": ""}), calls)
        self.assertIn(("/mode", {"mode": "idle", "source": "explorer-start"}), calls)
        calls.clear()
        explorer.state = lambda: {"mode": "idle", "state": "SAFE_IDLE", "voice_move": "", "can_drive": False}
        explorer.clear_stale_commands()
        self.assertEqual(calls, [])

class ViewAndSetup(unittest.TestCase):
    def test_window_fits_logical_retina_and_overrides(self):
        sys.path.insert(0, str(ROOT / "mac"))
        import view3d
        self.assertEqual(view3d.window_size(["view3d.py"], {}), (1600, 1000))
        self.assertEqual(view3d.window_size(["view3d.py", "--width", "1400", "--height", "900"], {}), (1400, 900))
        self.assertEqual(view3d.window_size(["view3d.py"], {"VIEW3D_WIDTH": "1500", "VIEW3D_HEIGHT": "800"}), (1500, 800))
        self.assertEqual(view3d.window_size(["view3d.py", "--width", "1200"], {"VIEW3D_WIDTH": "1500", "VIEW3D_HEIGHT": "800"}), (1200, 800))
        # physical pixel buffer must not be used as the window size
        self.assertEqual(view3d.window_size(["view3d.py", "--width", "3456", "--height", "2234"], {}), (1600, 1000))
        self.assertLessEqual(1600, view3d.LOGICAL_W - view3d.MARGIN_W)
        self.assertLessEqual(1000, view3d.LOGICAL_H - view3d.MARGIN_H)

    def test_number_update_sends_existing_name_not_value(self):
        sys.path.insert(0, str(ROOT / "ha"))
        import settings_setup
        msg = settings_setup.number_range_update(
            {"id": "meccanoid_explore_speed", "name": "Meccanoid explore: Drive speed", "icon": "mdi:robot-mower"},
            "meccanoid_explore_speed", 100, 255, 5, "fallback")
        self.assertEqual(msg["type"], "input_number/update")
        self.assertEqual(msg["input_number_id"], "meccanoid_explore_speed")
        self.assertEqual(msg["name"], "Meccanoid explore: Drive speed")
        self.assertEqual(msg["icon"], "mdi:robot-mower")
        self.assertEqual((msg["min"], msg["max"], msg["step"]), (100, 255, 5))
        self.assertNotIn("value", msg)
        self.assertNotIn("initial", msg)
        bare = settings_setup.number_range_update({}, "meccanoid_explore_drive_s", 0.4, 120.0, 0.05, "Meccanoid explore: Drive duration (s)")
        self.assertEqual(bare["name"], "Meccanoid explore: Drive duration (s)")
        self.assertNotIn("icon", bare)

    def test_helpers_are_created_without_initial(self):
        sys.path.insert(0, str(ROOT / "ha"))
        import settings_setup
        sel = settings_setup.helper_create_payload("select", "meccanoid_floor_mode", "mdi:robot-mower", step=["stay on wood", "stay on carpet", "ignore"])
        self.assertEqual(sel["type"], "input_select/create")
        self.assertEqual(sel["name"], "meccanoid floor mode")
        self.assertEqual(sel["options"], ["stay on wood", "stay on carpet", "ignore"])
        self.assertNotIn("initial", sel)
        boo = settings_setup.helper_create_payload("bool", "meccanoid_explore_jokes", "mdi:robot-mower")
        self.assertEqual(boo["type"], "input_boolean/create")
        self.assertNotIn("initial", boo)
        num = settings_setup.helper_create_payload("number", "meccanoid_explore_speed", "mdi:robot-mower", 100, 255, 5)
        self.assertEqual(num["type"], "input_number/create")
        self.assertEqual((num["min"], num["max"], num["step"]), (100, 255, 5))
        self.assertNotIn("initial", num)
        self.assertTrue(settings_setup.has_stored_initial({"id": "meccanoid_floor_mode", "initial": "ignore"}))
        self.assertTrue(settings_setup.has_stored_initial({"id": "meccanoid_explore_jokes", "initial": False}))
        self.assertFalse(settings_setup.has_stored_initial({"id": "meccanoid_robot_mic", "options": ["Jabra", "Webcam"]}))
        svc = settings_setup.set_helper_service("select", "input_select.meccanoid_floor_mode", "stay on wood")
        self.assertEqual(svc["service"], "select_option")
        self.assertEqual(svc["service_data"]["option"], "stay on wood")
        self.assertNotIn("initial", svc)

    def test_sonar_parse_rejects_zero_and_garbage(self):
        self.assertEqual(safety.parse_sonar("S 40"), 40)
        self.assertIsNone(safety.parse_sonar("S 0"))
        self.assertIsNone(safety.parse_sonar("S -3"))
        self.assertIsNone(safety.parse_sonar("OK"))
        self.assertIsNone(safety.parse_sonar("S 12 extra"))
        s = ready(); s.n.sonar = 0
        s.sonar_cm, s.sonar_t = 40, time.time()
        s.poll_sonar()
        self.assertIsNone(s.sonar_cm)
        self.assertEqual(s.sonar_t, 0.0)

    def test_stream_clean_and_done(self):
        sys.path.insert(0, str(ROOT / "mac"))
        import brain_v2
        orig = brain_v2.llm_chunks
        brain_v2.llm_chunks = lambda msgs, model: iter(["**Hello", "** there"])
        try:
            events = "".join(brain_v2.stream_events("something unrelated please", "cid-test"))
        finally:
            brain_v2.llm_chunks = orig
        self.assertIn("data: [DONE]", events)
        self.assertNotIn("**", events)
        self.assertIn("Hello", events)
        self.assertTrue(events.strip().endswith("data: [DONE]"))

class FloorHint(unittest.TestCase):
    def test_zone_means_and_steering(self):
        sys.path.insert(0, str(ROOT / "mac"))
        import floor_hint
        import cv2, numpy as np
        def paint(h, s, v, hh=480, ww=640):
            hsv = np.zeros((hh, ww, 3), np.uint8)
            hsv[:] = (h, s, v)
            return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        self.assertEqual(set(floor_hint.zone_labels(paint(15, 190, 150)).values()), {"wood"})
        self.assertEqual(set(floor_hint.zone_labels(paint(28, 55, 180)).values()), {"carpet"})
        self.assertEqual(set(floor_hint.zone_labels(paint(110, 180, 140)).values()), {"rug"})
        self.assertEqual(set(floor_hint.zone_labels(paint(18, 25, 220)).values()), {"carpet"})
        self.assertEqual(floor_hint.label_mean(180, 35, 140), "rug")
        self.assertEqual(floor_hint.label_mean(180, 150, 140), "rug")
        self.assertEqual(floor_hint.label_mean(160, 172, 140), "wood")
        self.assertEqual(floor_hint.label_mean(80, 12, 90), "wood")
        self.assertEqual(floor_hint.label_mean(40, 12, 230), "carpet")
        wood = paint(15, 190, 150)
        hsv = cv2.cvtColor(wood, cv2.COLOR_BGR2HSV)
        span = hsv.shape[1] // 3
        center = hsv[240:, span:span * 2]
        center[:max(1, int(center.shape[0] * 0.08))] = (16, 30, 240)
        glare = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        z = cv2.cvtColor(glare[240:], cv2.COLOR_BGR2HSV)[:, span:span * 2]
        self.assertGreaterEqual(float(z[:, :, 1].mean()), 134)
        self.assertLessEqual(float(z[:, :, 0].mean()), 22)
        labs = floor_hint.zone_labels(glare)
        self.assertEqual(labs["center"], "wood")
        self.assertEqual(labs["left"], "wood")
        self.assertIsNone(explorer.floor_choice("ignore", {"left": "wood", "center": "carpet", "right": "carpet"}))
        self.assertEqual(explorer.floor_choice("stay on wood", {"left": "wood", "center": "wood", "right": "carpet"}), "left")
        self.assertEqual(explorer.floor_choice("stay on wood", {"left": "wood", "center": "carpet", "right": "carpet"}), "left")
        self.assertEqual(explorer.floor_choice("stay on wood", {"left": "carpet", "center": "carpet", "right": "wood"}), "right")
        self.assertEqual(explorer.floor_choice("stay on carpet", {"left": "wood", "center": "wood", "right": "wood"}), "back")
        self.assertIsNone(explorer.floor_choice("stay on wood", {"left": "wood", "center": "carpet", "right": "wood"}))
        self.assertEqual(explorer.floor_choice("stay on wood", {"left": "wood", "center": "rug", "right": "rug"}), "left")
        self.assertEqual(explorer.floor_choice("stay on carpet", {"left": "rug", "center": "rug", "right": "rug"}), "back")

    def test_carpet_in_the_far_band_is_not_wood(self):
        sys.path.insert(0, str(ROOT / "mac"))
        import floor_hint
        import cv2, numpy as np
        hh, ww = 480, 640
        hsv = np.zeros((hh, ww, 3), np.uint8)
        hsv[:] = (15, 190, 150)
        top = int(round(hh * floor_hint.FAR_TOP))
        split = int(round(hh * floor_hint.SPLIT))
        span = ww // 3
        hsv[top:split, span:span * 2] = (28, 55, 180)
        labs = floor_hint.zone_labels(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR))
        self.assertEqual(labs["center"], "carpet")
        self.assertEqual(labs["left"], "wood")
        self.assertEqual(labs["right"], "wood")

    def _hint(self, body):
        def fake(url, timeout=None):
            class R:
                def read(self): return body
            return R()
        return fake

    def test_forward_turns_toward_wood_and_ignores_stale(self):
        orig = explorer.urllib.request.urlopen
        orig_live = explorer.live_speeds
        explorer.live_speeds = lambda: None
        explorer.FLOOR_HINT = True
        explorer.FLOOR_MODE = "stay on wood"
        explorer.KICK_S, explorer.DRIVE_S, explorer.REST_S = 0.3, 1.0, 0
        explorer.urllib.request.urlopen = self._hint(b'{"left":"wood","center":"carpet","right":"carpet","age_s":0.05}')
        try:
            clock, cmds = Cadence.world(self, lambda: dict(ACTIVE, sonar_cm=100))
            explorer.cycle()
            self.assertEqual(cmds[0][1]["l"], 255)
            self.assertTrue(any(c["l"] >= 0 and c["r"] > c["l"] for _, c in cmds))
            explorer.urllib.request.urlopen = self._hint(b'{"left":"wood","center":"carpet","right":"carpet","age_s":5}')
            clock, cmds = Cadence.world(self, lambda: dict(ACTIVE, sonar_cm=100))
            explorer.cycle()
            self.assertEqual(cmds[0][1]["l"], 255)
            self.assertEqual(cmds[0][1]["r"], 255)
            explorer.urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(OSError("down"))
            clock, cmds = Cadence.world(self, lambda: dict(ACTIVE, sonar_cm=100))
            explorer.cycle()
            self.assertEqual(cmds[0][1]["l"], 255)
            explorer.FLOOR_HINT = False
            explorer.urllib.request.urlopen = self._hint(b'{"left":"wood","center":"carpet","right":"carpet","age_s":0.05}')
            clock, cmds = Cadence.world(self, lambda: dict(ACTIVE, sonar_cm=100))
            explorer.cycle()
            self.assertEqual(cmds[0][1]["l"], 255)
            explorer.FLOOR_HINT = True
            explorer.urllib.request.urlopen = self._hint(b'{"left":"carpet","center":"carpet","right":"carpet","age_s":0.05}')
            clock, cmds = Cadence.world(self, lambda: dict(ACTIVE, sonar_cm=100))
            explorer.cycle()
            self.assertEqual(cmds[0][1]["l"], 255)
            self.assertTrue(any(c["l"] < 0 and c["r"] < 0 for _, c in cmds))
        finally:
            explorer.urllib.request.urlopen = orig
            explorer.live_speeds = orig_live
            explorer.FLOOR_MODE = "ignore"
            explorer.FLOOR_HINT = True

class ModeSnapshot(unittest.TestCase):
    def test_modes_read_once_and_chat_roast_does_not_reread(self):
        sys.path.insert(0, str(ROOT / "mac"))
        import brain_v2, roast, sentry, settings
        snap = dict(settings.defaults(), sentry_jokes=False, sentry_gestures=False,
                    explore_jokes=False, roast_profanity=True, roast_use_llm=False, voice="af_heart")
        calls = {"n": 0}
        def once():
            calls["n"] += 1
            return dict(snap)
        old_all, old_st, old_look, old_say, old_period = sentry.SET.all_settings, sentry.st, sentry.look, sentry.say, sentry.PERIOD
        old_prof, old_llm = roast.PROFANITY, roast.USE_LLM
        old_settings = settings.all_settings
        old_quips = sentry.QUIPS_ON
        try:
            sentry.SET.all_settings = once
            sentry.say = lambda text, voice: "said"
            sentry.look = lambda **_: (None, 0, None)
            sentry.PERIOD = 0
            sentry.QUIPS_ON = False  # do not warm the real Ollama model from this fixture
            hits = {"n": 0}
            def st_sentry():
                hits["n"] += 1
                if hits["n"] <= 2: return {"state": "ACTIVE", "armed": True, "mode": "sentry"}
                return {"state": "SAFE_IDLE", "armed": False, "mode": "idle"}
            sentry.st = st_sentry
            sentry.session()
            self.assertEqual(calls["n"], 1)
            sentry.st = lambda: {"state": "SAFE_IDLE", "armed": False, "mode": "idle"}
            sentry.roast_session()
            sentry.explore_jokes()
            self.assertEqual(calls["n"], 3)
            self.assertTrue(roast.PROFANITY)
            self.assertFalse(roast.USE_LLM)
            settings.all_settings = lambda: (_ for _ in ()).throw(AssertionError("reread"))
            text, src = roast.roast_for("Sam", use_llm=False)
            self.assertEqual(src, "bank")
            self.assertTrue(text)
            settings.all_settings = lambda: dict(settings.defaults(), roast_profanity=False, roast_use_llm=True)
            got = brain_v2.load_chat_knobs()
            self.assertFalse(got["roast_profanity"])
            self.assertFalse(roast.PROFANITY)
            self.assertTrue(roast.USE_LLM)
            settings.all_settings = lambda: (_ for _ in ()).throw(AssertionError("reread"))
            text, src = roast.roast_for("Sam", use_llm=False)
            self.assertEqual(src, "bank")
        finally:
            sentry.SET.all_settings, sentry.st, sentry.look, sentry.say, sentry.PERIOD = old_all, old_st, old_look, old_say, old_period
            sentry.QUIPS_ON = old_quips
            roast.PROFANITY, roast.USE_LLM = old_prof, old_llm
            settings.all_settings = old_settings

class PatrolTest(unittest.TestCase):
    def test_motion_and_phrase(self):
        sys.path.insert(0, str(ROOT / "mac"))
        import patrol
        import numpy as np
        still = np.zeros((60, 80, 3), np.uint8)
        moved = still.copy(); moved[:] = 200
        self.assertFalse(patrol.changed(still, still))
        self.assertTrue(patrol.changed(still, moved))
        self.assertFalse(patrol.changed(None, still))
        import brain_v2, settings
        self.assertEqual(brain_v2.route("patrol")[0], "start_patrol")
        self.assertEqual(settings.SPEC["patrol_s"][1:5], (120, 30, 600, 30))

class RoomMapTest(unittest.TestCase):
    def test_forward_sonar_and_reset(self):
        sys.path.insert(0, str(ROOT / "mac"))
        import room_map
        m = room_map.RoomMap()
        y0 = m.y
        m.add([{"dt": 1.0, "l": 255, "r": 255, "trim": 0, "sonar": 50, "floor": "wood"}])
        self.assertGreater(m.y, y0)
        occ = sum(cell == 2 for row in m.grid for cell in row)
        wood = sum(cell == 3 for row in m.grid for cell in row)
        self.assertGreater(occ, 0)
        self.assertGreater(wood, 0)
        m.reset()
        self.assertEqual(sum(cell == 2 for row in m.grid for cell in row), 0)
        self.assertTrue(m.png().startswith(b"\x89PNG"))
        import brain_v2
        self.assertEqual(brain_v2.route("reset map")[0], "reset_map")

class Follow(unittest.TestCase):
    def test_steer_and_empty_frame(self):
        sys.path.insert(0, str(ROOT / "pi"))
        sys.path.insert(0, str(ROOT / "mac"))
        import follow_steer, follow
        import numpy as np
        S = follow_steer.follow_steer
        self.assertIsNone(S({"seen": False}, 100, 80, 110))
        self.assertEqual(S({"seen": True, "cx": -0.5, "box_h": 0.3}, 100, 80, 110), (49, 110))
        self.assertEqual(S({"seen": True, "cx": 0.5, "box_h": 0.3}, 100, 80, 110), (110, 49))
        self.assertEqual(S({"seen": True, "cx": 0.0, "box_h": 0.3}, 40, 80, 110), (-110, -110))
        self.assertEqual(S({"seen": True, "cx": 0.0, "box_h": 0.2}, 200, 80, 110), (110, 110))
        self.assertEqual(S({"seen": True, "cx": 0.0, "box_h": 0.3}, 90, 80, 110), (0, 0))
        self.assertFalse(follow.detect(np.zeros((256, 320, 3), np.uint8))["seen"])
        import brain_v2
        self.assertEqual(brain_v2.route("follow me")[0], "follow")

class TrimCal(unittest.TestCase):
    def test_write_only_if_settled_and_close(self):
        sys.path.insert(0, str(ROOT / "pi"))
        import trim_cal
        self.assertEqual(trim_cal.decide(0, -4), (-4, "ok"))
        self.assertIsNone(trim_cal.decide(0, -15)[0])
        self.assertIn("more than 10", trim_cal.decide(0, -15)[1])
        self.assertIsNone(trim_cal.decide(4, 4.2)[0])
        self.assertEqual(trim_cal.decide(4, 4.2)[1], "unchanged")
        self.assertEqual(trim_cal.nudge(0, 3), -0.5)
        self.assertEqual(trim_cal.nudge(0, -3), 0.5)
        self.assertEqual(trim_cal.nudge(0, 1.0), 0.0)
        self.assertEqual(trim_cal.nudge(-19.8, 3), -20.0)
        self.assertIn("left at 0", trim_cal.report(0, -15, None, "too far"))
        self.assertIn("latest -15", trim_cal.report(0, -15, None, "too far"))
        self.assertIn("was 2, now -3", trim_cal.report(2, -3, -3, "ok"))
        import cv2, numpy as np
        img = np.zeros((96, 160, 3), np.uint8)
        img[:, 40:52] = (40, 90, 180)
        img[:, 90:98] = (20, 40, 200)
        moved = np.zeros_like(img)
        moved[:, :-6] = img[:, 6:]
        yaw = trim_cal.yaw_deg(img, moved)
        self.assertIsNotNone(yaw)
        self.assertGreater(yaw, 0)
        s = ready(); s.mode = "calibrate"
        ok, _ = s.request_drive(120, 120, 300)
        self.assertTrue(ok)
        s.drive_tick()
        self.assertTrue(any(c == "D 120 120" for c in ds(s)))

    def test_calibrate_phrase_routes(self):
        sys.path.insert(0, str(ROOT / "mac"))
        import brain_v2
        self.assertEqual(brain_v2.route("calibrate trim")[0], "calibrate_trim")
        self.assertEqual(brain_v2.route("please stop")[0], "stop")
        self.assertEqual(brain_v2.route("mecca stop")[0], "stop")
        self.assertEqual(brain_v2.route("mecca come here")[0], "come")
        self.assertEqual(brain_v2.route("mecca spin")[0], "spin")
        self.assertEqual(brain_v2.route("mecca go back")[0], "go_back")
        self.assertEqual(brain_v2.route("mecca explore")[0], "start_explore")
        self.assertEqual(explorer.voice_pair("forward", 110, 120), (110, 110, 1.5))
        self.assertEqual(explorer.voice_pair("back", 110, 120), (-110, -110, 1.0))
        self.assertEqual(explorer.voice_pair("spin", 110, 120), (120, -120, 1.2))
        self.assertIsNone(explorer.voice_pair("fly", 110, 120))
        s = ready(); self.assertEqual(s.set_voice("spin")["move"], "spin")
        self.assertEqual(s.set_voice("nope")["move"], "")
        self.assertEqual(s.snapshot()["voice_move"], "")

if __name__ == "__main__":
    unittest.main()
