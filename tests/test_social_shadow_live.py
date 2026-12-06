"""Stage B tests. HTTP is mocked and Sentry input is synthetic."""
from io import BytesIO, StringIO
import json
import logging
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from social_core import shadow_live as live
from social_core.shadow import Shadow
from social_core.shadow_adapters import PersonTokens, VoiceActivity, parse_ha_activity, parse_log


PREFIX = "2026-11-23 12:00:00,000 INFO "
NAME = "Synthetic Demo Name"
SEEN = PREFIX + f"seen {NAME} faces=1 cos_sim=0.460 obs_age_max_s=1.60"
GREET = PREFIX + f"greet {NAME} (score 0.46): False"
IDLE = dict(mode="idle", state="SAFE_IDLE", run_s_left=0, last_trip_reason="startup")
SENTRY = dict(mode="sentry", state="ACTIVE", run_s_left=99, last_trip_reason="requested")
PI = "http://mock-pi/state"
HA = "http://mock-ha"


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.console = []
        self.report = live.Report(self.events.append, self.console.append)
        self.shadow = Shadow(self.report.write, sentry_trial=True)
        self.reads = [live.Read(name) for name in ("pi_state", "ha_state", "sentry")]
        self.cycle(0, mode=IDLE)
        self.cycle(1)

    def cycle(self, now, *lines, mode=SENTRY, player="idle", satellite="idle", write_age=0.25,
              sentry_status="normal", ha_age=0, pi_status="normal"):
        pi, ha, sentry = self.reads
        self.shadow.cycle(dict(at=now, reads=[
            pi.cycle(pi_status, records=() if mode is None else [dict(sample=mode)]),
            ha.cycle(records=[dict(player=player, satellite=satellite, age_bound_s=ha_age)]),
            sentry.cycle(sentry_status, (dict(line=line, write_age_s=write_age) for line in lines)),
        ]))
        self.report.close_windows(now)

    def speech(self):
        return [row for row in self.events if row["record"] == "speech"]

    def test_accepted_cosine_match_and_attempt_are_separate_and_private(self):
        self.cycle(3, SEEN, GREET)
        self.report.close_windows(13)
        request, = self.speech()
        self.assertEqual(request["decision"], "would_request")
        self.assertEqual(request["kind"], "person_seen")
        self.assertEqual(request["person_token"], "p1")
        self.assertEqual(request["received_at"], 3)
        self.assertAlmostEqual(request["age_bound_s"], 1.85)
        self.assertEqual((request["obs_age_max_s"], request["write_age_s"]), (1.60, 0.25))
        comparison, = [row for row in self.events if row["record"] == "comparison"]
        self.assertEqual((comparison["result"], comparison["call_outcome"]), ("agree", "call_failed"))
        self.assertNotIn(NAME, str(self.events) + str(self.console))
        self.assertNotIn("delivered", str(self.events) + str(self.console))

    def test_only_recognition_is_a_trigger(self):
        self.cycle(3, GREET, PREFIX + f"roast {NAME} #1 (local): private text -> True",
                   PREFIX + "greet unknown: True", PREFIX + "joke: private text -> True")
        self.assertFalse(self.speech())
        self.assertEqual(self.report.counts["greeting_attempts"], 2)
        self.assertEqual(self.report.counts["ambiguous"], 2)
        self.assertNotIn("private text", str(self.events))

    def test_stale_recognition_and_unbounded_age_do_not_refresh_presence(self):
        self.cycle(3, SEEN, write_age=0.41)
        self.cycle(4, SEEN, write_age=None)
        self.assertEqual(self.report.counts["stale_recognitions"], 2)
        self.assertFalse(self.speech())
        self.cycle(5, SEEN, write_age=0.40)
        self.assertEqual(self.speech()[0]["decision"], "would_request")
        self.assertEqual(self.speech()[0]["age_bound_s"], 2.0)

    def test_log_wall_clock_changes_do_not_supply_freshness(self):
        older = SEEN.replace("2026-11-23", "2000-01-01")
        newer = SEEN.replace("2026-11-23", "2050-01-01")
        self.cycle(3, newer, write_age=0.45)
        self.cycle(4, older, write_age=0.25)
        readings = [row for row in self.events
                    if row["record"] == "event" and row["kind"] == "person_seen"]
        self.assertEqual([row["freshness"] for row in readings], ["stale", "fresh"])
        self.assertEqual(self.speech()[0]["received_at"], 4)

    def test_long_tail_gap_is_stale_even_with_a_small_supplied_age(self):
        self.cycle(4, SEEN)
        reading, = [row for row in self.events
                    if row["record"] == "event" and row["kind"] == "person_seen"]
        self.assertEqual((reading["freshness"], reading["reason"]), ("stale", "read_gap"))
        self.assertFalse(self.speech())

    def test_old_context_is_replaced_in_same_cycle_on_failure(self):
        self.cycle(3, SEEN, player=None)
        self.assertEqual(self.speech()[-1]["reason"], "speaker_unknown")
        self.cycle(4, SEEN, satellite="unavailable")
        self.assertEqual(self.speech()[-1]["reason"], "speaker_unknown")
        self.cycle(5, SEEN)
        self.cycle(6)
        self.cycle(7)
        self.assertEqual(self.speech()[-1]["decision"], "would_request")

    def test_active_conversation_blocks_dispatch_and_missing_clears_pending(self):
        self.cycle(3, SEEN, player="playing", satellite="listening")
        self.assertEqual(self.speech()[-1]["reason"], "user speaking")
        self.cycle(4, player="playing", satellite=None)
        self.cycle(5)
        self.assertTrue(any(row["reason"] == "activity_unknown" for row in self.speech()))
        self.assertNotIn("would_request", [row["decision"] for row in self.speech()])

    def test_stale_idle_pair_cannot_clear_unknown_context(self):
        self.cycle(3, SEEN, ha_age=2.1)
        self.assertEqual(self.speech()[-1]["reason"], "speaker_unknown")
        self.assertEqual(self.report.voice, live.UNKNOWN_VOICE)
        self.cycle(4, SEEN, satellite="responding")
        self.assertEqual(self.speech()[-1]["reason"], "speaker busy")
        self.assertEqual(self.report.voice, ("busy", False, True))

    def test_ambiguous_on_repeated_identities_unknown_faces_and_early_exit(self):
        self.cycle(3, SEEN)
        self.cycle(4, SEEN, GREET)
        self.cycle(5, PREFIX + "seen unknown faces=2 cos_sim=-0.100 obs_age_max_s=1.60",
                   PREFIX + "greet unknown: True")
        self.cycle(6, SEEN.replace(NAME, "Second Synthetic Person"))
        self.report.finish(15, "interrupted")
        self.assertEqual(self.report.counts["ambiguous"], 4)
        self.assertEqual(self.report.counts["agree"], 0)

    def test_complete_windows_distinguish_shadow_only_and_sentry_only(self):
        self.cycle(3, SEEN)
        self.cycle(4)
        self.cycle(5)
        second = "Second Synthetic Person"
        self.cycle(6, SEEN.replace(NAME, second), GREET.replace(NAME, second), player=None)
        for now in range(7, 17):
            self.cycle(now)
        self.assertEqual(self.report.counts["shadow_only"], 1)
        self.assertEqual(self.report.counts["sentry_only"], 1)

    def test_failed_pi_poll_invalidates_comparison_with_an_attempt_already_matched(self):
        self.cycle(3, SEEN, GREET)
        self.cycle(4, mode=None, pi_status="failed")
        self.assertFalse(any(row.get("kind") == "mode_sample" and row["at"] == 4 for row in self.events))
        self.report.close_windows(13)
        comparison, = [row for row in self.events if row["record"] == "comparison"]
        self.assertEqual(comparison["result"], "ambiguous")
        self.assertEqual(comparison["detail"], "mode session invalidated")

    def test_busy_speaker_sample_and_later_sentry_attempt_make_comparison_ambiguous(self):
        self.cycle(3, SEEN, player="playing")
        self.assertEqual(self.speech()[-1]["reason"], "speaker busy")
        self.cycle(4, GREET.removesuffix("False") + "True", player="playing")
        self.report.close_windows(13)
        comparison, = [row for row in self.events if row["record"] == "comparison"]
        self.assertEqual(comparison["result"], "ambiguous")
        self.assertIn("may have affected the sampled speaker state", comparison["detail"])
        self.assertEqual(comparison["call_outcome"], "call_ok")
        self.assertEqual(self.report.counts["sentry_only"], 0)

    def test_busy_speaker_without_matching_attempt_stays_unattributed(self):
        self.cycle(3, SEEN, player="buffering")
        self.report.close_windows(13)
        comparison, = [row for row in self.events if row["record"] == "comparison"]
        self.assertEqual(comparison["result"], "agree")
        self.assertEqual(comparison["detail"], "neither logged")

    def test_sentry_only_mode_and_log_overflow(self):
        self.cycle(3, SEEN, mode=dict(SENTRY, mode="roast"))
        self.assertEqual(self.speech()[-1]["reason"], "outside_producer_mode")
        self.cycle(4, sentry_status="overflow")
        self.assertEqual(self.shadow.session.certainty, "invalid")
        self.assertTrue(any(row.get("reason") == "queue_overflow" for row in self.events))

    def test_conservative_activity_mapping(self):
        for player in ("idle", "paused", "off", "standby"):
            with self.subTest(player=player):
                self.assertEqual(parse_ha_activity(player, "idle"), VoiceActivity("idle", False, False))
        for player, satellite, expected in (
                ("idle", "listening", VoiceActivity("unknown", True, True)),
                ("idle", "processing", VoiceActivity("unknown", False, True)),
                ("idle", "responding", VoiceActivity("busy", False, True)),
                (None, "responding", VoiceActivity("busy", False, True)),
                ("playing", "idle", VoiceActivity("busy", False, False)),
                ("buffering", None, VoiceActivity("busy", None, None)),
                ("unexpected", "idle", VoiceActivity("unknown", False, False)),
                ("idle", "unexpected", VoiceActivity("unknown", None, None)),
                ("unavailable", "unknown", VoiceActivity("unknown", None, None)),
        ):
            with self.subTest(player=player, satellite=satellite):
                self.assertEqual(parse_ha_activity(player, satellite), expected)

    def test_recognition_parser_validates_format_without_using_score_as_confidence(self):
        people = PersonTokens()
        seen = parse_log("sentry", SEEN, people, sentry_trial=True)
        self.assertEqual((seen.cos_sim, seen.confidence), (0.46, None))
        for score in ("1.000", "None"):
            unknown = SEEN.replace(NAME, "unknown").replace("0.460", score)
            signal = parse_log("sentry", unknown, people, sentry_trial=True)
            self.assertEqual(signal.kind, "sentry_unknown_seen")
            self.assertTrue(signal.person_token.startswith("u"))
        for old, new in (("1.60", "nan"), ("1.60", "-1"), ("1.60", "None"),
                         ("0.460", "inf"), ("0.460", "1.001"), ("faces=1", "faces=0"),
                         ("cos_sim=", "score="), ("obs_age_max_s=", "obs_age_s=")):
            with self.subTest(bad=new):
                with self.assertRaisesRegex(ValueError, "^malformed_recognition$"):
                    parse_log("sentry", SEEN.replace(old, new), people, sentry_trial=True)


class LiveLoopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = self.root / "sentry.log"
        self.now = 0
        self.rows = []
        self.console = []
        self.requests = []
        worker = patch.object(live, "Thread", side_effect=lambda target, daemon: Mock(start=target))
        worker.start()
        self.addCleanup(worker.stop)

    def clock(self):
        return self.now

    def append(self, line):
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(line)

    def get(self, url, token):
        self.requests.append((self.now, url, token))
        if url == PI:
            return dict(IDLE if self.now < 1 else SENTRY, private="ignored")
        entity = url.rsplit("/", 1)[-1]
        if self.now == 4.75 and entity == live.SATELLITE:
            raise OSError("private error")
        return dict(entity_id=entity, state="idle", attributes={"private": "ignored"})

    def test_live_loop_accepts_fresh_recognition_during_http_poll_and_rejects_delays(self):
        self.log.write_text(GREET + "\n", encoding="utf-8")
        delayed_workers = []
        old, partial, unknown_context = ("Second Synthetic Person", "Third Synthetic Person",
                                         "Fourth Synthetic Person")

        def worker(target, daemon):
            if self.now == 3:
                return Mock(start=lambda: delayed_workers.append(target))
            return Mock(start=target)

        def sleep(seconds):
            self.now += seconds
            if self.now == 3.25:
                self.append(SEEN + "\n" + GREET + "\n")
            if self.now == 3.5:
                self.append(SEEN.replace(NAME, old).replace("1.60", "1.80") + "\n")
            if self.now == 3.75:
                self.assertEqual(len(delayed_workers), 3)
                for fetch in delayed_workers:
                    fetch()
                self.append(SEEN.replace(NAME, partial))
            if self.now == 4.5:
                self.append("\n")
            if self.now == 4.75:
                self.append(SEEN.replace(NAME, unknown_context) + "\n")

        with patch.object(live, "Thread", side_effect=worker):
            live.run_trial(state_url=PI, ha_url=HA, token="synthetic", sentry_log=self.log,
                           duration_s=16, personality="balanced", trace=self.rows.append,
                           console=self.console.append, get=self.get, clock=self.clock, sleep=sleep)
        self.assertEqual({(url, token) for _, url, token in self.requests},
                         {(PI, None), (f"{HA}/api/states/{live.PLAYER}", "synthetic"),
                          (f"{HA}/api/states/{live.SATELLITE}", "synthetic")})
        self.assertEqual(len(self.requests), len(set(self.requests)))
        for url in (PI, HA + live.PLAYER_PATH, HA + live.SATELLITE_PATH):
            times = [at for at, requested, _ in self.requests if requested == url]
            self.assertTrue(all(later - earlier >= 1 for earlier, later in zip(times, times[1:])))
        summary = self.rows[-1]
        self.assertEqual((summary["reason"], summary["at"]), ("time limit", 16))
        self.assertEqual(summary["counts"]["greeting_attempts"], 1)
        request, = [row for row in self.rows if row.get("decision") == "would_request"]
        self.assertEqual(request["received_at"], 3.25)
        self.assertAlmostEqual(request["age_bound_s"], 1.85)
        stale = [row for row in self.rows if row["record"] == "event" and row.get("kind") == "person_seen"
                 and row["freshness"] == "stale"]
        self.assertEqual([row["received_at"] for row in stale], [3.5, 4.5])
        self.assertEqual(summary["counts"]["stale_recognitions"], 2)
        self.assertEqual(summary["counts"]["agree"], 2)
        self.assertEqual(summary["counts"]["ha_context_unknown"], 1)
        self.assertEqual(summary["coverage"]["assist"], "unknown")
        for private in (NAME, old, partial, unknown_context, "private", "synthetic"):
            self.assertNotIn(private, str(self.rows) + str(self.console))

    def test_tail_skips_backlog_partial_start_rotation_and_truncation(self):
        self.log.write_bytes(b"backlog\npartial")
        tail = live.SentryTail(self.log, self.clock)
        self.assertEqual(tail.scan(), ("startup", ()))
        self.now = 1
        self.append(" remainder\nnew\nkeep")
        self.assertEqual(tail.scan(), ("normal", [(b"new", 0)]))
        self.now = 2
        self.append(" waiting")
        self.assertEqual(tail.scan(), ("normal", []))
        self.now = 3
        self.append("\nfresh\n")
        self.assertEqual(tail.scan(), ("normal", [(b"keep waiting", 0), (b"fresh", 2)]))
        self.log.rename(self.root / "old.log")
        self.log.write_bytes(b"rotated backlog\n")
        self.assertEqual(tail.scan(), ("rotated", ()))
        self.log.write_bytes(b"new file content despite growing beyond the old offset\n")
        self.assertEqual(tail.scan(), ("truncated", ()))
        self.append("x\n" * (live.QUEUE_CAPACITY + 1))
        self.assertEqual(tail.scan(), ("overflow", ()))

    def test_poll_backoff_and_late_sample_invalidation(self):
        poll = live.Poll(PI, None, live._mode_sample, self.get, self.clock)
        workers = []
        with patch.object(live, "Thread", side_effect=lambda target, daemon: Mock(
                start=lambda: workers.append(target))):
            self.assertIsNone(poll.update())
            self.now = 0.75
            self.assertIsNone(poll.update())
            self.now = 1
            self.assertEqual(poll.update(), ("failed", None))
            workers.pop()()
            self.now = 2
            self.assertIsNone(poll.update())
            self.now = 3
            self.assertEqual(poll.update(), ("failed", None))
            workers.pop()()
            self.now = 4
            self.assertIsNone(poll.update())
            self.now = 5
            self.assertEqual(poll.update(), ("failed", None))
            workers.pop()()
            self.assertFalse(self.requests)
        self.now = 9.75
        self.assertIsNone(poll.update())
        self.now = 10
        self.assertEqual(poll.update(), ("normal", (10, SENTRY)))
        self.assertEqual(poll.failures, 0)
        self.assertIsNone(poll.update())

    def test_poll_rejects_response_completed_after_its_deadline(self):
        def slow_get(url, token):
            self.now += 1.25
            return self.get(url, token)

        poll = live.Poll(PI, None, live._mode_sample, slow_get, self.clock)
        self.assertEqual(poll.update(), ("failed", None))
        self.assertEqual(len(self.requests), 1)

    def test_get_uses_get_with_no_pi_auth_and_no_proxy_or_redirect(self):
        class Response(BytesIO):
            headers = {}

        opener = Mock()
        opener.open.return_value = Response(json.dumps(IDLE).encode())
        with patch.object(live, "build_opener", return_value=opener) as build:
            self.assertEqual(live.get_json(PI, None), IDLE)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertFalse(request.has_header("Authorization"))
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 1)
        proxy, redirect = build.call_args.args
        self.assertEqual(proxy.proxies, {})
        self.assertIsNone(redirect.redirect_request(None, None, 302, "", {}, HA))
        cached = Response(b"{}")
        cached.headers = {"Age": "3"}
        opener.open.return_value = cached
        self.assertIsNone(live.get_json(f"{HA}/api/states/{live.PLAYER}", "synthetic", opener=opener))
        self.assertEqual(opener.open.call_args.args[0].get_header("Authorization"), "Bearer synthetic")
        with self.assertRaises(ValueError):
            live._origin("http://mock-pi/different", "/state")
        self.assertIsNone(live._entity_state({"entity_id": live.SATELLITE, "state": "idle"},
                                             live.PLAYER, ("idle",)))

    def test_transport_rejects_unapproved_routes_and_pi_auth(self):
        opener = Mock()
        for url, token in (
                (PI, "synthetic"), (HA + live.PLAYER_PATH, None),
                (HA + live.SATELLITE_PATH + "?more=1", "synthetic"),
                (HA + "/api/states/media_player.barnett_pi_voice_media_player", "synthetic"),
                (HA + "/api/services", "synthetic")):
            with self.subTest(url=url):
                with self.assertRaisesRegex(ValueError, "^invalid read endpoint$"):
                    live.get_json(url, token, opener=opener)
        opener.open.assert_not_called()

    def test_cli_is_off_and_rejects_more_than_60_minutes_before_io(self):
        for args, env in (([], {}), (["--minutes", "61"], {"SOCIAL_SHADOW": "1"})):
            with patch.dict(os.environ, env, clear=True), patch("sys.stderr", new=StringIO()):
                with patch.object(live, "run_trial") as run, self.assertRaises(SystemExit):
                    live.main(args)
                run.assert_not_called()

    def test_cli_reads_only_the_local_ha_token_and_keeps_it_out_of_output(self):
        config = self.root / "ha_pub.env"
        config.write_text(f"HA_URL={HA}\nHA_PUB_TOKEN=fixture-only\n", encoding="utf-8")
        output = StringIO()
        with patch.dict(os.environ, {"SOCIAL_SHADOW": "1", "HA_PUB_TOKEN": "unused"}, clear=True):
            with patch.object(live, "run_trial") as run, patch("sys.stdout", new=output):
                live.main(["--ha-env", str(config), "--out", str(self.root / "trace")])
        self.assertEqual(run.call_args.kwargs["ha_url"], HA)
        self.assertEqual(run.call_args.kwargs["token"], "fixture-only")
        self.assertNotIn("fixture-only", output.getvalue())

    def test_session_cap_and_interrupt_summary(self):
        self.log.touch()

        def skip_to_deadline(_):
            self.now += 3600

        def interrupt(_):
            raise KeyboardInterrupt

        for sleep, expected in ((skip_to_deadline, "time limit"), (interrupt, "interrupted")):
            self.now = 0
            live.run_trial(state_url=PI, ha_url=HA, token="synthetic", sentry_log=self.log,
                           duration_s=7200, personality="balanced", trace=self.rows.append,
                           console=self.console.append, get=self.get, clock=self.clock, sleep=sleep)
            self.assertEqual(self.rows[-1]["reason"], expected)
            self.assertEqual(self.rows[-1]["at"], self.now)

    def test_trace_rotates_with_size_count_and_age_caps(self):
        directory = self.root / "trace"
        directory.mkdir()
        old = directory / "trace.jsonl.1"
        old.write_text("old and expired")
        os.utime(old, (0, 0))
        with patch.object(live, "TRACE_BYTES", 100):
            handler = live._open_trace(directory, 60, self.log)
            self.addCleanup(handler.close)
            self.assertFalse(old.exists())
            for _ in range(12):
                handler.handle(logging.LogRecord("test", logging.INFO, "", 0, "x" * 45, (), None))
        files = list(directory.iterdir())
        self.assertEqual(len(files), 4)
        for file in files:
            self.assertLessEqual(file.stat().st_size, 100)


if __name__ == "__main__":
    unittest.main()
