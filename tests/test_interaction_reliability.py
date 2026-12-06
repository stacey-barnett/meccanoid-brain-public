"""Offline regressions for the arm worker, retry guards and local diagnostics."""

from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
for directory in ("mac", "pi", "pi/voice"):
    sys.path.insert(0, str(ROOT / directory))

import brain_v2
import limits
import safety
from audio_metrics import metrics
from patches.extended_openai_conversation.meccanoid_assist_retry import ROBOT_SATELLITE, RepeatBudget


class ArmWorkerTests(unittest.TestCase):
    def setUp(self):
        tune = patch.dict(safety.CFG, {"ARM_HZ": "1000", "ARM_STEP": "200", "ARM_MIN_S": "0"})
        tune.start()
        self.addCleanup(tune.stop)
        self.nano = safety.FakeNano()
        self.service = safety.Safety(self.nano)
        s = self.service
        s.state, s.armed, s.mode = "ACTIVE", True, "sentry"
        s.hb_last, s.hb_streak, s.mode_until = time.time(), 3, time.time() + 60
        s.servos = "11111"
        s.pos.update(limits.ARM_REST)

    def outcome(self, report, timeout=1):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = self.service.arm_report(report["id"])
            if result["outcome"] != "requested":
                return result
            time.sleep(0.005)
        self.fail("arm fixture did not finish")

    @contextmanager
    def http(self):
        with patch.object(safety, "S", self.service), patch.object(safety, "TOKEN", "fixture"):
            with ThreadingHTTPServer(("127.0.0.1", 0), safety.H) as server:
                thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
                thread.start()

                def post(path, body):
                    request = Request(
                        f"http://127.0.0.1:{server.server_port}{path}",
                        data=json.dumps(body).encode(),
                        headers={"Authorization": "Bearer fixture", "Content-Type": "application/json"},
                    )
                    try:
                        response = urlopen(request, timeout=1)
                    except HTTPError as error:
                        response = error
                    with response:
                        return response.status, json.load(response)

                try:
                    yield post
                finally:
                    server.shutdown()
                    thread.join(timeout=1)

    def test_routes_are_deterministic_and_stop_gesturing_is_not_stop(self):
        commands = {
            "Raise your arms.": "raise_both", "Lower your arms": "lower_both", "arms down": "lower_both",
            "Put your arms up.": "raise_both", "Please put your arms down!": "lower_both",
            "raise your left arm": "raise_left", "raise your right arm": "raise_right",
            "lower your left arm": "lower_left", "lower your right arm": "lower_right",
            "Stop gesturing.": "pause", "Resume gesturing": "resume",
        }
        for utterance, action in commands.items():
            self.assertEqual(brain_v2.route(utterance), ("arm_position", {"action": action}))
        self.assertEqual(brain_v2.route("stop"), ("stop", {}))
        with patch.object(brain_v2, "DRY", True), patch.object(brain_v2, "safety") as command:
            reply, trace = brain_v2.answer("Raise your left arm.", "arm-offline")
            self.assertEqual(trace["tool"], "arm_position")
            self.assertIn("Dry run", reply)
            command.assert_not_called()

    def test_position_changes_do_not_arm_or_overwrite_manual_pose(self):
        s = self.service
        for state in ("SAFE_IDLE", "ESTOP"):
            s.state, s.armed = state, False
            self.assertEqual(s.arm_action("raise_left")[0], 409)
            self.assertEqual(s.state, state)
        s.state, s.armed = "ACTIVE", True
        status, job = s.arm_action("raise_left")
        self.assertEqual(status, 202)
        self.assertEqual(self.outcome(job)["outcome"], "acknowledged")
        self.assertEqual((s.pos["ls"], s.pos["rs"], s.mode), (limits.ARM_RAISED["ls"], 10, "sentry"))
        self.assertEqual(s.arm_sequence([{"rs": 130}], "sentry", automatic=True)[0], 409)
        self.assertFalse(s.set_mode("explore", 30, "test")[0])
        _, lower = s.arm_action("lower_left")
        self.assertEqual(self.outcome(lower)["outcome"], "acknowledged")
        self.assertTrue(s.set_mode("explore", 30, "test")[0])
        _, compact = s.arm_action("raise_both")
        self.assertEqual(self.outcome(compact)["outcome"], "acknowledged")
        self.assertTrue(limits.arms_compact(s.pos))
        self.assertEqual(s.mode, "explore")
        self.assertTrue(s.request_drive(140, 140, 300)[0])
        s.arm_action("resume")
        self.assertFalse(s.arm_hold)

    def test_wide_pose_interlock_survives_service_restart(self):
        s = self.service
        with TemporaryDirectory() as folder:
            flag = s.arm_interlock = Path(folder) / "interlock"
            _, wide = s.arm_action("raise_right")
            self.assertEqual(self.outcome(wide)["outcome"], "acknowledged")
            restarted = self.service = safety.Safety(safety.FakeNano(), arm_interlock=flag)
            self.assertTrue(restarted.arm_travel_blocked)
            self.assertFalse(restarted.set_mode("explore", 30, "test")[0])
            restarted.state, restarted.armed, restarted.mode = "ACTIVE", True, "sentry"
            restarted.hb_last, restarted.hb_streak, restarted.servos = time.time(), 3, "11111"
            _, lower = restarted.arm_action("lower_both")
            self.assertEqual(self.outcome(lower)["outcome"], "acknowledged")
            self.assertFalse(flag.exists())
            self.assertTrue(restarted.set_mode("explore", 30, "test")[0])

    def test_active_automatic_job_yields_to_manual_without_overlap(self):
        s = self.service
        entered, release = threading.Event(), threading.Event()
        active = []
        real = s._arm_step

        def step(job, *args, **kwargs):
            active.append(job.owner)
            if job.owner == "automatic":
                entered.set()
                self.assertTrue(release.wait(1))
            return real(job, *args, **kwargs)

        with patch.object(s, "_arm_step", side_effect=step):
            _, auto = s.arm_sequence([{"rs": 100}], "sentry", automatic=True)
            self.assertTrue(entered.wait(1))
            try:
                self.assertEqual(s.arm_report(auto["id"])["outcome"], "requested")
                self.assertEqual(s.arm_sequence([{"rs": 130}], "sentry", automatic=True)[0], 409)
                status, manual = s.arm_action("raise_right")
                self.assertEqual(status, 202)
                self.assertEqual(s.arm_action("lower_right")[0], 409)
                self.assertEqual(active, ["automatic"])
            finally:
                release.set()
            self.assertEqual(self.outcome(auto)["outcome"], "manual_override")
            self.assertEqual(self.outcome(manual)["outcome"], "acknowledged")
        self.assertEqual(active, ["automatic", "manual"])
        self.assertEqual(s.pos["rs"], limits.ARM_RAISED["rs"])
        self.assertTrue(s.arm_travel_blocked)

    def test_http_drive_inhibits_gestures_during_avoidance_and_releases_on_travel(self):
        s = self.service
        s.mode = "explore"
        entered, release = threading.Event(), threading.Event()
        real = s._arm_step
        cue = {"frames": [{"re": 130}], "mode": "explore", "automatic": True}

        def step(job, *args, **kwargs):
            if not kwargs.get("cleanup"):
                entered.set()
                self.assertTrue(release.wait(1))
            return real(job, *args, **kwargs)

        with self.http() as post, patch.object(s, "_arm_step", side_effect=step):
            status, accepted = post("/arm", cue)
            self.assertEqual(status, 202)
            self.assertTrue(entered.wait(1))
            try:
                status, _ = post("/drive", {"l": -120, "r": -120, "arm_inhibit": True})
                self.assertEqual(status, 200)
                status, blocked = post("/arm", cue)
                self.assertEqual((status, blocked["result"]), (409, "automatic gestures held"))
            finally:
                release.set()
            status, _ = post("/drive", {"l": 120, "r": 120})
            self.assertEqual(status, 200)
            result = self.outcome(accepted["result"])
            self.assertEqual((result["outcome"], result["rest"]), ("avoidance", "acknowledged"))
            status, resumed = post("/arm", cue)
            self.assertEqual(status, 202)
            self.assertEqual(self.outcome(resumed["result"])["outcome"], "acknowledged")
        self.assertEqual(s.pos, limits.ARM_REST)

    def test_arm_request_recovers_after_servos_power_on_without_a_restart(self):
        s = self.service
        s.servos = "00100"  # startup result with the arm rail off
        s.pos.clear()
        real = self.nano.cmd
        probes = []

        def cmd(command, **kwargs):
            if command == "C":
                probes.append(command)
                if len(probes) <= 3:
                    return "C 00100"
            return real(command, **kwargs)

        with self.http() as post, patch.object(self.nano, "cmd", side_effect=cmd):
            status, first = post("/arm", {"action": "raise_right"})
            self.assertEqual(status, 202)
            self.assertEqual(self.outcome(first["result"], timeout=4)["outcome"], "servos_unavailable")
            self.assertEqual(len(probes), 3)
            self.assertFalse(s.arm_travel_blocked)
            self.assertEqual(s.pos, {})
            self.assertFalse(any(command.startswith("A ") for _, command in self.nano.sent))

            status, second = post("/arm", {"action": "raise_right"})
            self.assertEqual(status, 202)
            self.assertEqual(self.outcome(second["result"])["outcome"], "acknowledged")
        self.assertEqual(len(probes), 4)
        self.assertEqual(s.servos, "11111")
        self.assertEqual(s.pos, {"rs": limits.ARM_RAISED["rs"]})
        self.assertEqual(s.mode, "sentry")

    def test_stop_cancels_servo_discovery_and_drive_remains_responsive(self):
        s = self.service
        s.mode, s.servos = "explore", "00100"
        real = self.nano.cmd
        reading, release = threading.Event(), threading.Event()

        def cmd(command, **kwargs):
            if command == "C":
                reading.set()
                self.assertTrue(release.wait(2))
                return "C 11111"  # an in-flight probe finishes after STOP
            return real(command, **kwargs)

        with self.http() as post, patch.object(self.nano, "cmd", side_effect=cmd):
            status, response = post("/arm", {"action": "raise_right"})
            self.assertEqual(status, 202)
            self.assertTrue(reading.wait(1))
            try:
                self.assertEqual(post("/drive", {"l": 120, "r": 120})[0], 200)
                self.assertEqual(post("/stop", {})[0], 200)
            finally:
                release.set()
            result = self.outcome(response["result"])
            self.assertEqual((result["outcome"], result["rest"]), ("interrupted", "not_requested"))
        self.assertFalse(any(command.startswith("A ") for _, command in self.nano.sent))
        self.assertEqual(s.state, "SAFE_IDLE")

    def test_timeout_runs_bounded_rest_and_failed_ack_is_unknown(self):
        s = self.service
        real = s._arm_step

        def expire_partial(job, targets, deadline, **kwargs):
            if kwargs.get("cleanup"):
                return real(job, targets, deadline, **kwargs)
            s.pos["rs"] = 50
            time.sleep(0.02)
            return False

        with patch.object(safety, "ARM_JOB_S", 0.01), patch.object(s, "_arm_step", side_effect=expire_partial):
            _, requested = s.arm_action("raise_right")
            self.assertEqual(self.outcome(requested)["outcome"], "timeout")
            self.assertEqual(s.arm_report(requested["id"])["rest"], "acknowledged")
            self.assertEqual(s.pos["rs"], limits.ARM_REST["rs"])

        with patch.object(self.nano, "cmd", return_value=""):
            _, requested = s.arm_action("raise_right")
            self.assertEqual(self.outcome(requested)["outcome"], "unconfirmed")
        self.assertNotIn("rs", s.snapshot()["arms"])
        self.assertFalse(s.snapshot()["arms_known"])
        self.assertFalse(s.set_mode("explore", 30, "test")[0])

    def test_stop_cancels_without_restarting_arm_or_changing_wheel_latch(self):
        s = self.service
        entered, release = threading.Event(), threading.Event()
        real = s._arm_step

        def step(job, *args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(1))
            return real(job, *args, **kwargs)

        with patch.object(s, "_arm_step", side_effect=step):
            _, requested = s.arm_sequence([{"rs": 120}], "sentry", automatic=True)
            self.assertTrue(entered.wait(1))
            try:
                s.trip("test", "ESTOP")
            finally:
                release.set()
            self.assertEqual(self.outcome(requested)["rest"], "deferred")
        self.assertFalse(any(command.startswith("A ") for _, command in self.nano.sent))
        self.assertIn("D 0 0", [command for _, command in self.nano.sent])
        self.assertEqual(s.state, "ESTOP")


class AssistAndAudioTests(unittest.TestCase):
    def test_repeat_budget_is_scoped_and_resets_after_success(self):
        budget = RepeatBudget()
        retry = "Sorry, I didn't quite catch that. Could you say that again?"
        self.assertTrue(budget.allow(ROBOT_SATELLITE, "one", retry, True))
        self.assertFalse(budget.allow(ROBOT_SATELLITE, "one", retry, True))
        self.assertTrue(budget.allow("assist_satellite.other", "one", retry, True))
        self.assertTrue(budget.allow(ROBOT_SATELLITE, "one", "Which room?", True))
        self.assertTrue(budget.allow(ROBOT_SATELLITE, "one", retry, True))
        self.assertTrue(budget.allow(ROBOT_SATELLITE, "two", retry, True))
        self.assertFalse(budget.allow(ROBOT_SATELLITE, "two", "Thanks.", False))

    def test_audio_diagnostics_distinguish_mixer_sink_and_stream_without_metadata(self):
        level = lambda percent, db: {"front-left": {"value_percent": percent, "db": db}}
        sinks = [{"name": "alsa_Jabra_private_serial", "index": 58, "volume": level("74%", "-8.00 dB"),
                  "base_volume": {"db": "-8.00 dB"}, "mute": False}]
        streams = [
            {"sink": 58, "volume": level("100%", "0.00 dB"), "mute": False,
             "properties": {"application.name": "mpv", "media.name": "private-trace.mp3"}},
            {"sink": 58, "volume": level("50%", "-18.00 dB"), "corked": True,
             "properties": {"application.name": "mpv"}},
        ]
        report = metrics(sinks, streams, "Mono: Playback 9 [82%] [0.00dB] [on]")
        self.assertEqual(report["jabra_pcm"]["percent"], 82)
        self.assertEqual(report["sinks"][0]["gain"], [["74%", "-8.00 dB"]])
        self.assertEqual(report["playback"][0]["gain"], [["100%", "0.00 dB"]])
        self.assertEqual(len(report["playback"]), 1)
        self.assertNotIn("private", str(report))
