"""Deterministic Stage A fixtures and behavioral evaluation."""
from dataclasses import FrozenInstanceError
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from uuid import UUID

from social_core.shadow import Envelope, QUEUE_CAPACITY, Shadow
from social_core.shadow_adapters import LOG_PRODUCERS, PRODUCERS, ModeSample, PersonTokens, parse_log
from social_core.shadow_replay import DEMO, replay


BOOTS = {producer: str(UUID(int=index)) for index, producer in enumerate(PRODUCERS, 1)}
RESTARTED = str(UUID(int=50))
SOURCE_TIME = "2026-01-01 00:00:00,000"
PRIVATE_NAME = "Synthetic Finch"
PRIVATE_TEXT = "PRIVATE PHRASE IN THE FIXTURE"


def log(message, source_time=SOURCE_TIME):
    return f"{source_time} INFO {message}"


def record(seq, key, value, **metadata):
    return {"seq": seq, key: value, **metadata}


def adapter(producer, *records, boot=None, status="normal"):
    return dict(producer=producer, boot=boot or BOOTS[producer], status=status, records=list(records))


def snapshot(mode="idle", state=None, remaining=0, trip="startup"):
    return dict(mode=mode, state=state or ("SAFE_IDLE" if mode == "idle" else "ACTIVE"),
                run_s_left=remaining, last_trip_reason=trip)


def sim(kind, **data):
    return dict(kind=kind, **data)


class Scenario:
    def __init__(self, **options):
        self.rows = []
        self.shadow = Shadow(self.rows.append, **options)
        self.next_seq = dict.fromkeys(PRODUCERS, 1)

    def records(self, producer, key, values, **metadata):
        for value in values:
            seq = self.next_seq[producer]
            self.next_seq[producer] += 1
            yield record(seq, key, value, **metadata)

    def step(self, at, *reads, sample=None, signals=None, speaker=None):
        reads = list(reads)
        if sample is not None:
            reads.append(adapter("pi_state", *self.records("pi_state", "sample", (sample,))))
        if speaker is not None:
            signals = [sim("speaker", state=speaker), sim("listening", active=False),
                       sim("conversation", active=False), *(signals or ())]
        if signals is not None:
            reads.append(adapter("simulation", *self.records("simulation", "signal", signals)))
        self.shadow.cycle(dict(at=at, reads=reads))

    def lines(self, producer, *lines, status="normal", age=0):
        return adapter(producer, *self.records(producer, "line", lines, age_bound_s=age), status=status)

    def matching(self, **filters):
        return [row for row in self.rows if all(row.get(key) == value for key, value in filters.items())]

    def requests(self):
        return self.matching(record="speech", decision="would_request")


class AdapterTests(unittest.TestCase):
    def test_allowlisted_parsers_remove_raw_names_text_ids_and_trip_details(self):
        people = PersonTokens()
        greet = parse_log("sentry", log(f"greet {PRIVATE_NAME} (score 0.42): True"), people)
        roast = parse_log("sentry", log(f"roast {PRIVATE_NAME} #1 (bank): {PRIVATE_TEXT} -> False"), people)
        unknown = parse_log("sentry", log("greet unknown: True"), people)
        other = parse_log("sentry", log("greet Other Fixture (score None): True"), people)
        flight = parse_log("flight_watch", log(f"announce ~abc123: {PRIVATE_TEXT} -> True"), people)
        assist = parse_log("assist", log(f"cid=private-id {{'route': 'tool', 'tool': 'shutdown', "
                                        f"'args': {{'private': '{PRIVATE_NAME}'}}, 'ms': 12}}"), people)
        self.assertEqual((greet.person_token, roast.person_token, unknown.person_token, other.person_token),
                         ("p1", "p1", "u1", "p2"))
        self.assertEqual(PersonTokens().get("Other Fixture"), "p1")
        self.assertEqual(roast.outcome, "call_failed")
        self.assertEqual(flight.char_count, len(PRIVATE_TEXT))
        self.assertEqual(assist.kind, "assist_shutdown_turn")
        self.assertEqual(assist.outcome, "turn_processed")
        self.assertIsNone(greet.char_count)
        for forbidden in (PRIVATE_NAME, PRIVATE_TEXT, "abc123", "private-id"):
            self.assertNotIn(forbidden, repr((greet, roast, flight, assist)))

    def test_malformed_and_truncated_lines_cannot_be_speech_evidence(self):
        cases = (
            ("sentry", "an incomplete prefix"),
            ("sentry", log(f"greet {PRIVATE_NAME} (score 0.42):")),
            ("sentry", log("explore quip (1.0s): truncated -> Tru")),
            ("explore_talk", log("talk end: truncated")),
            ("flight_watch", log("announce ffffff: truncated ->")),
            ("assist", log("cid=private-id {'route': 'llm', 'ms':")),
            ("sentry", log("joke: missing date -> True", "2026-02-30 00:00:00,000")),
        )
        for producer, line in cases:
            with self.subTest(producer=producer), self.assertRaisesRegex(ValueError, "^malformed_log_line$"):
                parse_log(producer, line, PersonTokens())
        self.assertIsNone(parse_log("sentry", log("sentry started"), PersonTokens()))

    def test_envelope_and_payload_are_immutable(self):
        payload = ModeSample("idle", "SAFE_IDLE", 0, None)
        envelope = Envelope("pi_state", BOOTS["pi_state"], 1, "fixture", 0, payload, None, 0)
        for instance, field, value in ((payload, "mode", "explore"), (envelope, "seq", 2)):
            with self.assertRaises(FrozenInstanceError):
                setattr(instance, field, value)


class ModeAndIngressTests(unittest.TestCase):
    def test_provisional_session_changes_with_mode_state_and_countdown_increase(self):
        s = Scenario()
        samples = (snapshot("sentry", remaining=10), snapshot("sentry", remaining=9),
                   snapshot("sentry", remaining=20), snapshot("explore", remaining=19),
                   snapshot("idle", "ACTIVE"), snapshot("idle", "SAFE_IDLE"))
        for at, sample in enumerate(samples):
            signals = [sim("reply", text=PRIVATE_TEXT)] if at == 1 else None
            s.step(at, sample=sample, speaker="idle", signals=signals)
        events = s.matching(record="event", kind="mode_sample")
        self.assertEqual([row["mode_session"] for row in events], [1, 1, 2, 3, 4, 5])
        self.assertEqual([row["certainty"] for row in events], ["uncertain"] * 2 + ["observed"] * 4)
        self.assertEqual(len(s.matching(decision="would_suppress", reason="session_uncertain")), 1)
        self.assertEqual(s.requests(), [])

    def test_queue_overflow_drops_oldest_invalidates_mode_and_does_not_reuse_same_cycle(self):
        s = Scenario()
        reply = sim("reply", text=PRIVATE_TEXT)
        s.step(0, sample=snapshot())
        s.step(1, sample=snapshot("sentry", remaining=20), speaker="busy", signals=[reply])
        self.assertEqual(len(s.shadow.director.pending), 1)
        # A mode change at the front of the overloaded cycle is lost.
        dropped_mode = adapter("pi_state", *s.records("pi_state", "sample", (snapshot("explore"),)))
        s.step(2, dropped_mode, speaker="idle", signals=[reply] * QUEUE_CAPACITY)
        overflow, = s.matching(record="health", reason="queue_overflow")
        self.assertEqual(overflow["dropped"], 4)
        self.assertEqual(overflow["producers"], ["pi_state", "simulation"])
        self.assertEqual(s.matching(reason="queue_drop_oldest")[0]["producer"], "pi_state")
        self.assertEqual(len(s.matching(record="event", freshness="stale", reason="queue_overflow")),
                         QUEUE_CAPACITY)
        self.assertFalse(s.shadow.director.pending)
        self.assertEqual(s.shadow.session.certainty, "invalid")
        s.step(3, speaker="idle", signals=[reply])
        self.assertEqual(s.requests(), [])
        s.step(4, sample=snapshot("explore"), speaker="idle", signals=[reply])
        requested, = s.requests()
        self.assertEqual((requested["at"], requested["mode_session"]), (4, 3))

    def test_overflow_cannot_recover_using_mode_sample_retained_in_same_cycle(self):
        s = Scenario(capacity=4)
        s.step(0, sample=snapshot())
        s.step(1, sample=snapshot())
        s.step(2, s.lines("sentry", log(f"joke: {PRIVATE_TEXT} -> True")),
               sample=snapshot("explore"), speaker="idle")
        self.assertEqual(s.shadow.session.certainty, "invalid")
        retained, = s.matching(record="event", at=2, kind="mode_sample")
        self.assertEqual(retained["freshness"], "stale")
        self.assertEqual(s.requests(), [])

    def test_failed_poll_drops_pending_until_a_clean_recovery_sample(self):
        s = Scenario()
        reply = sim("reply", text=PRIVATE_TEXT)
        s.step(0, sample=snapshot())
        s.step(1, sample=snapshot("sentry"), speaker="busy", signals=[reply])
        s.step(2, adapter("pi_state", status="failed"), speaker="idle", signals=[reply])
        self.assertEqual(s.shadow.session.certainty, "invalid")
        self.assertTrue(s.matching(decision="would_suppress", reason="failed"))
        self.assertFalse(s.shadow.director.pending)
        s.step(3, sample=snapshot("explore"), speaker="idle", signals=[reply])
        self.assertTrue(s.matching(record="event", reason="after_backoff", freshness="stale"))
        self.assertEqual(s.requests(), [])
        s.step(4, sample=snapshot("explore"), speaker="idle", signals=[reply])
        self.assertEqual([row["at"] for row in s.requests()], [4])

    def test_poll_gap_and_sequence_gap_prevent_use_of_missed_mode_change(self):
        for mode_loss in ("receipt_gap", "sequence_gap", "malformed", "backoff", "missing"):
            with self.subTest(mode_loss=mode_loss):
                s = Scenario()
                reply = sim("reply", text=PRIVATE_TEXT)
                s.step(0, sample=snapshot())
                s.step(1, sample=snapshot("sentry"), speaker="busy", signals=[reply])
                when = 4 if mode_loss == "receipt_gap" else 2
                if mode_loss == "sequence_gap":
                    s.next_seq["pi_state"] += 1
                if mode_loss in ("backoff", "missing"):
                    s.step(when, adapter("pi_state", status="backoff" if mode_loss == "backoff" else "normal"),
                           speaker="idle", signals=[reply])
                else:
                    s.step(when, sample={} if mode_loss == "malformed" else snapshot("explore"),
                           speaker="idle", signals=[reply])
                self.assertFalse(s.shadow.director.pending)
                self.assertEqual(s.shadow.session.certainty, "invalid")
                if mode_loss == "backoff":
                    when += 1
                    s.step(when, sample=snapshot("explore"), speaker="idle", signals=[reply])
                self.assertEqual(s.requests(), [])
                s.step(when + 1, sample=snapshot("explore"), speaker="idle", signals=[reply])
                self.assertEqual([row["at"] for row in s.requests()], [when + 1])

    def test_no_mode_sample_for_over_two_seconds_invalidates_without_new_poll_record(self):
        s = Scenario()
        s.step(0, sample=snapshot())
        s.step(1, sample=snapshot("sentry"))
        s.step(3, speaker="idle")
        self.assertEqual(s.shadow.session.certainty, "observed")
        s.step(3.01, speaker="idle", signals=[sim("reply", text=PRIVATE_TEXT)])
        self.assertTrue(s.matching(reason="mode_session_invalid", cause="missed_mode_observation"))
        self.assertEqual(s.requests(), [])

    def test_adapter_reset_deduplicates_by_boot_and_rejects_old_sessions(self):
        s = Scenario()
        greet = log(f"greet {PRIVATE_NAME} (score 0.42): True")
        s.step(0, s.lines("sentry", status="startup"), sample=snapshot())
        s.step(1, adapter("sentry", record(1, "line", greet, age_bound_s=0),
                          record(2, "line", greet, age_bound_s=0), record(2, "line", greet),
                          record(1, "line", greet)), sample=snapshot("sentry"), speaker="busy")
        self.assertEqual(len(s.matching(reason="duplicate_sequence")), 1)
        self.assertEqual(len(s.matching(reason="out_of_order_sequence")), 1)
        self.assertEqual(len(s.shadow.director.pending), 1)
        s.step(2, adapter("sentry", record(1, "line", greet, age_bound_s=0), boot=RESTARTED,
                          status="restart"), sample=snapshot("sentry"), speaker="idle")
        self.assertTrue(s.matching(reason="adapter_restarted", decision="would_suppress"))
        s.step(3, adapter("sentry", record(3, "line", greet)), sample=snapshot("sentry"), speaker="idle")
        self.assertTrue(s.matching(reason="inactive_boot"))
        s.step(4, adapter("sentry", record(2, "line", greet, age_bound_s=0), boot=RESTARTED),
               sample=snapshot("sentry"), speaker="idle")
        self.assertEqual({row["seq"] for row in s.matching(record="event", producer_session=RESTARTED)}, {1, 2})
        self.assertEqual([row["at"] for row in s.requests()], [4])
        self.assertEqual({row["person_token"] for row in s.matching(kind="greet_known")}, {"p1"})

    def test_failed_speech_adapter_does_not_block_other_fixtures(self):
        s = Scenario()
        s.step(0, s.lines("sentry", status="startup"), sample=snapshot())
        s.step(1, s.lines("sentry", log(f"greet {PRIVATE_NAME} (score 0.42): True")),
               sample=snapshot("sentry"), speaker="busy")
        self.assertEqual(len(s.shadow.director.pending), 1)
        s.step(2, adapter("sentry", status="failed"), sample=snapshot("sentry"), speaker="idle",
               signals=[sim("reply", text=PRIVATE_TEXT)])
        requested, = s.requests()
        self.assertEqual(requested["kind"], "reply")
        self.assertTrue(s.matching(kind="greet_known", decision="would_suppress", reason="failed"))
        self.assertEqual(s.shadow.session.certainty, "observed")

    def test_same_mode_restart_discards_speech_from_previous_session(self):
        s = Scenario()
        s.step(0, sample=snapshot())
        s.step(1, sample=snapshot("explore", remaining=10), speaker="busy",
               signals=[sim("reply", text=PRIVATE_TEXT)])
        self.assertEqual(len(s.shadow.director.pending), 1)
        s.step(2, sample=snapshot("explore", remaining=30), speaker="idle")
        self.assertTrue(s.matching(record="speech", decision="would_suppress",
                                   reason="mode_session_changed", mode_session=2))
        self.assertEqual(s.requests(), [])

    def test_hypothetical_speech_history_ages_out_after_ten_minutes(self):
        s = Scenario()
        s.step(0, sample=snapshot(), speaker="idle")
        s.step(2, sample=snapshot("sentry"), speaker="idle",
               signals=[sim("person_seen", name=PRIVATE_NAME, confidence=1)])
        self.assertEqual(len(s.requests()), 1)
        for at in range(4, 603, 2):
            s.step(at, sample=snapshot("sentry"), speaker="idle")
        self.assertEqual(len(s.shadow.director._recent), 0)
        self.assertEqual(list(s.shadow.core.greetings), [])
        self.assertEqual(s.shadow.core.people, {})


class SpeechTests(unittest.TestCase):
    def test_unknown_speaker_suppresses_unsolicited_requests_and_defers_replies(self):
        s = Scenario()
        s.step(0, s.lines("sentry", status="startup"), sample=snapshot())
        s.step(1, s.lines("sentry", log(f"greet {PRIVATE_NAME} (score 0.42): True")),
               sample=snapshot("sentry"), speaker="unknown", signals=[sim("reply", text=PRIVATE_TEXT)])
        self.assertTrue(s.matching(decision="would_suppress", kind="greet_known", reason="speaker_unknown"))
        self.assertTrue(s.matching(decision="would_defer", kind="reply", reason="speaker unknown"))
        self.assertEqual(s.requests(), [])

    def test_expired_idle_and_activity_do_not_authorize_new_speech(self):
        s = Scenario()
        s.step(0, sample=snapshot(), speaker="idle")
        s.step(1.5, adapter("simulation"), sample=snapshot("sentry"))
        s.step(2.1, sample=snapshot("sentry"),
               signals=[sim("person_seen", name=PRIVATE_NAME, confidence=1), sim("reply", text=PRIVATE_TEXT)])
        self.assertTrue(s.matching(decision="would_suppress", reason="speaker_unknown"))
        self.assertTrue(s.matching(decision="would_defer", reason="listening_unknown"))
        self.assertEqual(s.requests(), [])

    def test_freshness_rejects_startup_rotation_truncation_gaps_backoff_and_unbounded_age(self):
        s = Scenario()
        line = log(f"joke: {PRIVATE_TEXT} -> True")
        s.step(0, s.lines("sentry", line, status="startup"), sample=snapshot())
        s.step(1, s.lines("sentry", line, status="rotated"), sample=snapshot("sentry"), speaker="idle")
        s.step(2, s.lines("sentry", line, status="truncated"), sample=snapshot("sentry"), speaker="idle")
        s.step(3, adapter("sentry", status="failed"), sample=snapshot("sentry"), speaker="idle")
        s.step(4, s.lines("sentry", line), sample=snapshot("sentry"), speaker="idle")
        s.step(5, s.lines("sentry", line, age=None), sample=snapshot("sentry"), speaker="idle")
        s.step(7, sample=snapshot("sentry"), speaker="idle")
        s.step(8, s.lines("sentry", line), sample=snapshot("sentry"), speaker="idle")
        s.step(9, s.lines("sentry", line, age=2.01), sample=snapshot("sentry"), speaker="idle")
        self.assertEqual([row["reason"] for row in s.matching(record="event", kind="sentry_joke")],
                         ["startup_backlog", "rotated", "truncated", "after_backoff",
                          "unbounded_or_old", "read_gap", "unbounded_or_old"])
        self.assertFalse(s.shadow.director.pending)
        self.assertEqual(s.requests(), [])

    def test_expiry_uses_receipt_time_even_with_reversed_source_clocks(self):
        s = Scenario()
        s.step(0, s.lines("sentry", status="startup"), sample=snapshot())
        future = log(f"greet {PRIVATE_NAME} (score 0.42): True", "2099-12-01 00:00:00,000")
        past = log("greet Other Fixture (score 0.42): True", "1999-02-01 00:00:00,000")
        s.step(1, s.lines("sentry", future, past), sample=snapshot("sentry"), speaker="busy")
        for at in range(2, 10):
            s.step(at, sample=snapshot("sentry"), speaker="idle" if at == 9 else "busy")
        expired = s.matching(record="speech", decision="expired")
        self.assertEqual([(row["at"], row["received_at"], row["expires_at"]) for row in expired], [(9, 1, 9)] * 2)
        self.assertEqual([row["source_time"][:4] for row in expired], ["2099", "1999"])
        self.assertEqual(s.requests(), [])

    def test_age_bound_blocks_candidate_that_may_predate_mode_session(self):
        s = Scenario()
        s.step(0, s.lines("sentry", status="startup"), sample=snapshot())
        s.step(1, s.lines("sentry", log(f"explore quip (1.0s): {PRIVATE_TEXT} -> True"), age=0.1),
               sample=snapshot("explore"), speaker="idle")
        self.assertTrue(s.matching(decision="would_suppress", reason="observation_may_predate_session"))
        self.assertEqual(s.requests(), [])

    def test_same_time_controls_then_priority_then_fixture_order(self):
        s = Scenario()
        s.step(0, s.lines("sentry", status="startup"), sample=snapshot())
        s.step(1, s.lines("sentry", log(f"explore joke: {PRIVATE_TEXT} -> True")),
               sample=snapshot("explore"), speaker="idle",
               signals=[sim("person_seen", name=PRIVATE_NAME, confidence=1),
                        sim("reply", text=PRIVATE_TEXT), sim("reply", text="Second fixture reply")])
        first, = s.requests()
        replies = s.matching(record="event", kind="reply")
        self.assertEqual(first["event_id"], replies[0]["event_id"])
        self.assertTrue(s.matching(decision="would_suppress", event_id=s.matching(kind="explore_joke")[0]["event_id"]))
        s.step(3, sample=snapshot("explore"), speaker="idle")
        self.assertEqual([row["event_id"] for row in s.requests()], [row["event_id"] for row in replies])

    def test_user_activity_wins_over_same_time_commentary(self):
        s = Scenario()
        s.step(0, s.lines("sentry", status="startup"), sample=snapshot())
        s.step(1, s.lines("sentry", log(f"explore joke: {PRIVATE_TEXT} -> True")),
               sample=snapshot("explore"), speaker="idle",
               signals=[sim("reply", text=PRIVATE_TEXT), sim("listening", active=True)])
        self.assertTrue(s.matching(decision="would_suppress", kind="explore_joke", reason="user speaking"))
        self.assertTrue(s.matching(decision="would_defer", kind="reply", reason="user speaking"))
        s.step(2, sample=snapshot("explore"), speaker="idle")
        self.assertEqual([row["kind"] for row in s.requests()], ["reply"])

    def test_stop_estop_clear_and_resume_are_simulated_and_scoped(self):
        s = Scenario()
        reply = sim("reply", text=PRIVATE_TEXT)
        s.step(0, sample=snapshot())
        s.step(1, sample=snapshot("sentry"), speaker="idle", signals=[reply, reply])
        s.step(2, sample=snapshot(trip="stop (fixture)"), speaker="idle", signals=[reply])
        stop = s.matching(record="speech", decision="would_suppress", reason="STOP")
        self.assertEqual(len(stop), 2)  # Pending request and hypothetical active speech.
        self.assertEqual({row["mode_session"] for row in stop}, {2})
        self.assertEqual({row["effect"] for row in stop}, {"cancel", "discard"})
        s.step(3, sample=snapshot(trip="stop (fixture)"), speaker="idle", signals=[reply])
        s.step(4, sample=snapshot("explore"), speaker="idle", signals=[reply, reply])
        s.step(5, sample=snapshot(state="ESTOP", trip="estop (fixture)"), speaker="idle", signals=[reply])
        s.step(6, sample=snapshot(), speaker="idle", signals=[reply])
        s.step(7, sample=snapshot("explore"), speaker="idle", signals=[reply])
        self.assertEqual([row["at"] for row in s.requests()], [1, 4, 7])
        self.assertEqual(len(s.matching(decision="would_suppress", reason="ESTOP")), 2)
        self.assertTrue(s.matching(at=5, decision="would_suppress", reason="simulated_estop_hold"))
        self.assertTrue(s.matching(at=6, reason="simulated_estop_cleared"))
        self.assertTrue(s.matching(at=6, decision="would_suppress", reason="simulated_stop_hold"))
        self.assertNotIn("fixture)", json.dumps(s.rows))

    def test_heartbeat_trip_holds_speech_without_claiming_estop(self):
        s = Scenario()
        s.step(0, sample=snapshot())
        s.step(1, sample=snapshot("explore"), speaker="idle")
        s.step(2, sample=snapshot(trip="heartbeat"), speaker="idle", signals=[sim("reply", text=PRIVATE_TEXT)])
        self.assertTrue(s.matching(reason="simulated_heartbeat_trip"))
        self.assertTrue(s.matching(decision="would_suppress", reason="simulated_stop_hold"))
        self.assertEqual(s.requests(), [])

    def test_assist_turns_do_not_assert_listening_playback_or_a_reply(self):
        s = Scenario()
        s.step(0, s.lines("assist", status="startup"), sample=snapshot())
        s.step(1, s.lines("assist", log("cid=private-turn {'route': 'llm', 'ms': 12}")),
               sample=snapshot("sentry"))
        self.assertEqual(len(s.matching(kind="assist_turn")), 1)
        self.assertEqual(s.shadow.activity, {})
        self.assertEqual(s.matching(record="speech"), [])


class ReplayTests(unittest.TestCase):
    def test_fixture_covers_all_producers_and_is_privacy_safe_and_deterministic(self):
        first, second = [], []
        for target in (first, second):
            with DEMO.open() as stream:
                replay(stream, target.append)
        self.assertEqual(first, second)
        self.assertEqual({row["producer"] for row in first if row["record"] == "event"}, set(PRODUCERS))
        kinds = {row.get("kind") for row in first}
        self.assertTrue({"greet_known", "greet_unknown", "sentry_joke", "roast", "roast_heckle", "roast_opener",
                         "explore_joke", "explore_quip", "explore_talk", "flight_announcement",
                         "assist_turn", "assist_shutdown_turn"} <= kinds)
        records = json.dumps(first)
        for value in (PRIVATE_NAME, "A synthetic answer", "A fictional flight", "synthetic-shutdown",
                      "Truncated at the end", "delivered"):
            self.assertNotIn(value, records)
        self.assertEqual({row["schema_version"] for row in first}, {1})

    def test_invalid_cycle_error_does_not_echo_raw_input(self):
        for fixture in (f"{PRIVATE_NAME}\n", '[]\n', '{"at":1}\n{"at":0}\n'):
            with self.subTest(fixture=fixture):
                with self.assertRaisesRegex(ValueError, r"^line [12]:") as raised:
                    replay(StringIO(fixture), lambda row: None)
                self.assertNotIn(PRIVATE_NAME, str(raised.exception))

    def test_cli_requires_manual_enable_and_replays_generic_stdin(self):
        command = [sys.executable, "-m", "social_core.shadow_replay", "-"]
        options = dict(input='{"at":0}\n', text=True, capture_output=True, cwd=DEMO.parents[1])
        disabled = subprocess.run(command, env=dict(os.environ, SOCIAL_SHADOW="0"), **options)
        self.assertEqual(disabled.returncode, 2)
        self.assertIn("SOCIAL_SHADOW=1", disabled.stderr)
        enabled = subprocess.run(command, env=dict(os.environ, SOCIAL_SHADOW="1"), **options)
        self.assertEqual(enabled.returncode, 0)
        coverage = [json.loads(line) for line in enabled.stdout.splitlines()]
        self.assertEqual({row["producer"] for row in coverage}, set(PRODUCERS))
        self.assertTrue(all(row["record"] == "coverage" and row["visibility"] == "unknown"
                            for row in coverage))

    def test_shadow_has_no_network_service_deploy_or_hardware_interfaces(self):
        root = DEMO.parents[1]
        modules = ("shadow", "shadow_adapters", "shadow_replay")
        sources = "\n".join((root / "social_core" / (name + ".py")).read_text() for name in modules)
        for forbidden in ("http://", "https://", "/api/services", "/stop", "/estop", "/drive",
                          "/mode", "/arm", "/go", "urlopen", "subprocess", "import socket", "import serial"):
            self.assertNotIn(forbidden, sources)
        for path in ("scripts/deploy_plan.py", "scripts/mac/deploy.sh", "scripts/win/deploy.ps1"):
            self.assertNotIn("social_core/shadow", (root / path).read_text())
        self.assertEqual(set(LOG_PRODUCERS), {"sentry", "assist", "explore_talk", "flight_watch"})


if __name__ == "__main__":
    unittest.main()
