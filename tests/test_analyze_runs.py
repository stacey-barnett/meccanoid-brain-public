"""Offline analyzer understands the retained formats and emits only approved aggregates."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from analyze_runs import analyze, markdown, timestamp


ZONE = ZoneInfo("America/Chicago")
START = "2026-11-24 18:24:"


class RunAnalyzer(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write(self, key, contents):
        path = self.root / key
        path.write_text(contents)
        return path

    def log(self, *messages):
        return "".join(f"{START}{i:02d},000 INFO {message}\n" for i, message in enumerate(messages))

    def test_legacy_navigation_and_motion_age_are_distinct(self):
        explorer = self.write("explorer", self.log(
            "explore started: base 110, floor stay on wood (dell cam), steer 65, max turn 0.9s, "
            "boost x1.9 for 0.3s, corridor on, motion stall on, cam early 80 back 30 cm",
            "arc start left (camera, 38 cm)",
            "obstacle (sonar None cm, blocked None, reason camera): avoiding",
            "Explore recovery attempt 1/3 (camera)",
            "obstacle (sonar 19 cm, blocked None, reason sonar): avoiding",
            "Explore forward progress restored (confirmed)",
            "explore ended: private-name"
        ))
        epoch = timestamp(START + "00", ZONE)
        rows = [
            {"ts": epoch + 0.3, "mode": "explore", "drive": [110, 110],
             "motion": {"kind": "translation", "age_s": 0.9, "sample": 1, "tracks": 24}},
            {"ts": epoch + 1.5, "mode": "explore", "drive": [110, 110],
             "motion": {"kind": "translation", "age_s": 0.901, "sample": 2}},
            {"ts": epoch + 2.0, "mode": "explore", "drive": None},
        ]
        floor = self.write("floor", "\n".join(map(json.dumps, rows)))
        result = analyze({"explorer": explorer, "floor": floor}, ZONE, ZONE)
        self.assertEqual(result["event_counts"]["camera"]["motion_translation"], 1)
        self.assertEqual(result["event_counts"]["camera"]["motion_age_unusable"], 1)
        self.assertEqual(result["event_counts"]["camera"]["wheel_command_unknown"], 1)
        self.assertEqual(result["event_counts"]["navigation"]["adjacent_avoids_within_8s"], 1)
        self.assertEqual(result["recent_sessions"][0]["events"]["recovery_confirmed"], 1)
        self.assertEqual(result["navigation_cadence"]["floor_recording"]["intervals_over_limit"], 1)
        self.assertEqual(result["settings"]["last_explore_start"]["base_pwm"], 110)
        self.assertNotIn("private-name", markdown(result))

    def test_operational_formats_and_privacy_whitelist(self):
        captures = {
            "safety": self.log("mode follow for 60s (asked 60s, cap 90s) source=private",
                               "arm id=secret-job owner=automatic mode=explore joints=le outcome=acknowledged rest=deferred elapsed_ms=1300",
                               "drive tick: serial write failed secret-path", "TRIP stop (private-ip) -> SAFE_IDLE (was ACTIVE)"),
            "sentry": self.log("sentry started", "greeting id=private-id outcome=retry reason=conversation_active attempt=1",
                               "greeting id=private-id outcome=accepted reason=accepted attempt=2",
                               "face diagnostic faces=1 score=0.8 source=stream receipt_age_ms=55 recognition_ms=114 "
                               "quality={'frame_px': [640, 480], 'box_px': [64, 96], 'luma': 60.5}",
                               "greet Private Name (score 0.8): True", "sentry ended: idle", "roast started"),
            "assist": self.log("assist_retry=suppressed user=Private Name", "continue_conversation=true"),
            "audio": "2026-11-24T18:24:00-0600 host app[1]: audio gain baseline "
                     "{'playback': [{'device': 'jabra', 'gain': [['71%', '-9.0 dB']], 'raw': 'secret-id'}]}\n",
            "depth": self.log("dell timing ms receipt_at=4 classified_at=10 published_at=12 inference=5.0 interval=230.0"),
            "mac_marker": "sha aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\nstamp 20261124-1823\nsecret private\n",
        }
        paths = {key: self.write(key, value) for key, value in captures.items()}
        result = analyze(paths, ZONE, ZONE)
        self.assertEqual(result["session_counts"]["sentry"], {"sentry": 1, "roast": 1})
        self.assertEqual(result["session_counts"]["safety"], {"follow": 1})
        self.assertEqual(result["greeting_request_count"], 1)
        self.assertEqual(result["event_counts"]["safety"]["serial_fault_evidence"], 1)
        self.assertEqual(result["event_counts"]["arms"]["cleanup_deferred"], 1)
        self.assertEqual(result["event_counts"]["assist"]["suppressed"], 1)
        self.assertEqual(result["measurements"]["playback_jabra_percent"]["median"], 71)
        self.assertEqual(result["measurements"]["face_box_width_frac"]["median"], 0.1)
        self.assertEqual(result["measurements"]["dell_interval_ms"]["median"], 230)
        self.assertEqual(result["coverage"]["brain"]["status"], "not provided")
        self.assertEqual(result["deployed_markers"]["mac_marker"]["deploy_stamp"], "20261124-1823")
        for value in ("private", "Private Name", "secret", "joints", "host app"):
            self.assertNotIn(value, markdown(result))

    def test_invalid_events_and_missing_windows_do_not_become_zero_evidence(self):
        invalid = self.write("explorer", "2026-99-24 18:24:00,000 INFO not a session\n")
        floor = self.write("floor", "{bad json\n")
        result = analyze({"explorer": invalid, "floor": floor}, ZONE, ZONE)
        self.assertEqual(result["coverage"]["explorer"]["status"], "no matching records")
        self.assertEqual(result["event_counts"]["camera"]["invalid_floor_row"], 1)
        self.assertEqual(result["recent_sessions"], [])


if __name__ == "__main__":
    unittest.main()
