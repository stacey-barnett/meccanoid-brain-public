"""Offline tests for the Social Core and its synthetic JSONL replay."""
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest

from social_core.coordinator import HISTORY_SIZE, PERSONALITIES, SocialCoordinator
from social_core.events import Event
from social_core.replay import DEMO, FakeSpeaker, ReplayClock, load_events, replay
from social_core.speech import Priority, SpeakerState, SpeakerStatus, SpeechDirector, SpeechRequest


def actions(updates):
    return [(item.action, item.request.event_id) for item in updates]


class DirectorTests(unittest.TestCase):
    def setUp(self):
        self.clock = ReplayClock()
        self.speaker = FakeSpeaker(self.clock, external=SpeakerState.IDLE)
        self.director = SpeechDirector(self.clock, self.speaker, capacity=2,
                                       min_silence_s=2, spontaneous_interval_s=6)

    def request(self, event_id, priority=Priority.SOCIAL, *, ttl=20, **fields):
        fields.setdefault("text", "speech " + event_id)
        return SpeechRequest(priority=priority, created_at=self.clock(), expires_at=self.clock() + ttl,
                             source="test", event_id=event_id, **fields)

    def test_simultaneous_requests_fit_capacity_and_dispatch_by_priority(self):
        comment = self.request("comment", Priority.COMMENTARY)
        greeting = self.request("greet")
        reply = self.request("reply", Priority.CONVERSATIONAL)
        self.director.submit(comment)
        self.director.submit(greeting)
        self.assertEqual(actions(self.director.submit(reply)), [("discarded", "comment"), ("queued", "reply")])
        self.assertEqual(self.director.pending, (greeting, reply))
        self.assertEqual(actions(self.director.tick()), [("delivered", "reply")])
        self.assertEqual(actions(self.director.tick()), [("deferred", "greet")])

    def test_equal_priority_preserves_first_arrival_and_full_queue_rejects(self):
        self.director.submit(self.request("first"))
        self.director.submit(self.request("second"))
        self.assertEqual(actions(self.director.submit(self.request("third"))), [("discarded", "third")])
        self.assertEqual(actions(self.director.tick()), [("delivered", "first")])

    def test_deduplicates_semantic_key_normalized_text_and_event(self):
        first = self.request("first", key="greet:alex", text="Hello, Alex!")
        self.director.submit(first)
        for duplicate in (
            self.request("same-key", key="greet:alex", text="Hey, Alex!"),
            self.request("same-text", text="  HELLO,  Alex! "),
            self.request("first", Priority.CONVERSATIONAL),
        ):
            self.assertEqual(self.director.submit(duplicate)[-1].action,
                             "queued" if duplicate.priority is Priority.CONVERSATIONAL else "suppressed")
        self.assertEqual(len(self.director.pending), 1)
        self.assertIs(self.director.pending[0].priority, Priority.CONVERSATIONAL)
        self.director.tick()
        self.assertEqual(self.director.submit(first)[-1].action, "suppressed")
        self.clock.now = 2
        self.director.tick()
        self.assertEqual(self.director.submit(first)[-1].action, "suppressed")

    def test_expiry_is_inclusive_and_future_requests_are_rejected(self):
        self.director.submit(self.request("stale", ttl=1))
        future = SpeechRequest("wait", Priority.SOCIAL, 2, 3, "test", "future")
        self.assertEqual(actions(self.director.submit(future)), [("discarded", "future")])
        self.clock.now = 1
        self.assertEqual(actions(self.director.tick()), [("discarded", "stale")])
        self.assertIsNone(self.director.active)

    def test_promotion_removes_all_matching_lower_priority_requests(self):
        self.director.submit(self.request("first", Priority.COMMENTARY, key="obstacle:a", text="First"))
        self.director.submit(self.request("second", Priority.COMMENTARY, key="obstacle:b", text="Second"))
        promoted = self.request("promoted", key="obstacle:a", text="Second")
        self.assertEqual(actions(self.director.submit(promoted)),
                         [("discarded", "first"), ("discarded", "second"), ("queued", "promoted")])
        self.assertEqual(self.director.pending, (promoted,))

    def test_minimum_silence_and_spontaneous_interval(self):
        self.director.submit(self.request("first"))
        self.director.tick()
        self.director.submit(self.request("second"))
        self.clock.now = 2
        self.assertEqual(self.director.tick()[-1].reason, "minimum silence")
        self.clock.now = 4
        self.assertEqual(self.director.tick()[-1].reason, "spontaneous speech interval")
        self.clock.now = 6
        self.assertEqual(actions(self.director.tick()), [("delivered", "second")])

    def test_busy_and_unknown_suppress_comments_and_defer_social(self):
        for state in (SpeakerState.BUSY, SpeakerState.UNKNOWN):
            with self.subTest(state=state):
                self.speaker.external = state
                self.assertEqual(actions(self.director.submit(self.request("comment", Priority.COMMENTARY))),
                                 [("suppressed", "comment")])
                if not self.director.pending:
                    self.director.submit(self.request("greet"))
                self.assertEqual(self.director.tick()[-1].reason, f"speaker {state.value}")
        self.speaker.external = SpeakerState.IDLE
        self.assertEqual(self.director.tick()[-1].reason, "minimum silence")
        self.clock.now = 2
        self.assertEqual(actions(self.director.tick()), [("delivered", "greet")])

    def test_comment_queued_before_busy_update_is_suppressed(self):
        self.director.submit(self.request("comment", Priority.COMMENTARY))
        self.speaker.external = SpeakerState.BUSY
        self.assertEqual(actions(self.director.speaker_changed()), [("suppressed", "comment")])
        self.speaker.external = SpeakerState.IDLE
        self.assertEqual(self.director.tick(), [])

    def test_playback_drops_simultaneous_lower_priority_comment(self):
        self.director.submit(self.request("comment", Priority.COMMENTARY))
        self.director.submit(self.request("greet"))
        self.assertEqual(actions(self.director.tick()), [("delivered", "greet"), ("suppressed", "comment")])

    def test_user_speaking_cancels_optional_playback(self):
        self.director.submit(self.request("comment", Priority.COMMENTARY))
        self.director.tick()
        self.clock.now = 1
        updates = self.director.activity(listening=True, in_conversation=True)
        self.assertEqual(actions(updates), [("cancelled", "comment")])
        self.assertEqual(self.speaker.state().state, SpeakerState.IDLE)
        self.director.submit(self.request("reply", Priority.CONVERSATIONAL))
        self.assertEqual(self.director.tick()[-1].reason, "user speaking")
        self.director.activity(listening=False, in_conversation=True)
        self.assertEqual(actions(self.director.tick()), [("delivered", "reply")])

    def test_reply_can_preempt_optional_playback(self):
        self.director.submit(self.request("comment", Priority.COMMENTARY))
        self.director.tick()
        self.director.submit(self.request("reply", Priority.CONVERSATIONAL))
        self.assertEqual(actions(self.director.tick()), [("cancelled", "comment"), ("delivered", "reply")])

    def test_noncancellable_or_unconfirmed_playback_blocks_overlap(self):
        for cancellable in (True, False):
            with self.subTest(cancellable=cancellable):
                self.setUp()
                self.director.submit(self.request("comment", Priority.COMMENTARY, cancellable=cancellable))
                self.director.tick()
                calls = []
                self.speaker.cancel = lambda playback_id: calls.append(playback_id) or False
                self.director.submit(self.request("reply", Priority.CONVERSATIONAL))
                self.assertEqual(actions(self.director.tick()), [("deferred", "comment"), ("deferred", "reply")])
                self.clock.now = 1
                self.assertEqual(actions(self.director.tick()), [("deferred", "comment"), ("deferred", "reply")])
                self.assertEqual(calls, ["fake:1"] if cancellable else [])
                self.clock.now = 2
                self.assertEqual(actions(self.director.tick()), [("finished", "comment"), ("delivered", "reply")])

    def test_external_audio_blocks_dispatch_and_stop_leaves_it_playing(self):
        self.speaker.external = SpeakerState.BUSY
        calls = []
        self.speaker.cancel = calls.append
        self.director.submit(self.request("reply", Priority.CONVERSATIONAL))
        self.assertEqual(actions(self.director.tick()), [("deferred", "reply")])
        self.assertEqual(actions(self.director.clear("STOP")), [("discarded", "reply")])
        self.assertEqual(calls, [])
        self.assertEqual(self.speaker.state().state, SpeakerState.BUSY)
        self.assertIsNone(self.speaker.state().playback_id)

    def test_takeover_or_unknown_ownership_prevents_cancelling_active_request(self):
        for state in (SpeakerState.BUSY, SpeakerState.UNKNOWN):
            with self.subTest(state=state):
                self.setUp()
                self.director.submit(self.request("comment", Priority.COMMENTARY))
                self.director.tick()
                self.clock.now = 1
                self.speaker.external = state
                calls = []
                self.speaker.cancel = calls.append
                self.director.submit(self.request("reply", Priority.CONVERSATIONAL))
                updates = self.director.tick()
                self.assertEqual(actions(updates), [("deferred", "comment"), ("deferred", "reply")])
                self.assertEqual(updates[0].reason, "playback ownership unconfirmed")
                self.assertEqual(calls, [])
                self.assertEqual(self.director.active.event_id, "comment")

    def test_adapter_rechecks_ownership_when_external_audio_takes_over(self):
        self.director.submit(self.request("comment", Priority.COMMENTARY))
        self.director.tick()
        cancel = self.speaker.cancel

        def take_over(playback_id):
            self.speaker.external = SpeakerState.BUSY
            return cancel(playback_id)

        self.speaker.cancel = take_over
        self.director.submit(self.request("reply", Priority.CONVERSATIONAL))
        updates = self.director.tick()
        self.assertEqual(actions(updates), [("deferred", "comment"), ("deferred", "reply")])
        self.assertEqual(updates[0].reason, "cancellation unconfirmed")
        self.assertEqual(self.speaker.state().state, SpeakerState.BUSY)
        self.assertIsNone(self.speaker.state().playback_id)
        self.clock.now = 2
        self.speaker.external = SpeakerState.IDLE
        self.assertEqual(actions(self.director.tick()), [("finished", "comment"), ("delivered", "reply")])

    def test_foreign_playback_id_does_not_authorize_cancellation(self):
        self.director.submit(self.request("comment", Priority.COMMENTARY))
        self.director.tick()
        self.speaker.state = lambda: SpeakerStatus(SpeakerState.BUSY, "another-owner:1")
        calls = []
        self.speaker.cancel = calls.append
        updates = self.director.activity(listening=True, in_conversation=True)
        self.assertEqual(updates[-1].reason, "playback ownership unconfirmed")
        self.assertEqual(calls, [])

    def test_cancellation_exception_keeps_active_playback_reserved(self):
        self.director.submit(self.request("comment", Priority.COMMENTARY))
        self.director.tick()

        def timeout(playback_id):
            raise OSError("simulated lost cancellation acknowledgement")

        self.speaker.cancel = timeout
        updates = self.director.clear("ESTOP")
        self.assertEqual(actions(updates), [("deferred", "comment")])
        self.assertEqual(updates[0].reason, "cancellation unconfirmed")
        self.assertEqual(self.director.active.event_id, "comment")

    def test_unknown_start_waits_for_speaker_confirmation(self):
        start = self.speaker.start

        def uncertain(request):
            start(request)
            raise OSError("simulated transport error")

        self.speaker.start = uncertain
        self.director.submit(self.request("first"))
        self.assertEqual(self.director.tick()[-1].reason, "playback start unconfirmed")
        calls = []
        self.speaker.cancel = calls.append
        self.assertEqual(self.director.clear("STOP")[-1].reason, "playback ownership unconfirmed")
        self.assertEqual(calls, [])
        self.director.submit(self.request("reply", Priority.CONVERSATIONAL))
        self.assertEqual(self.director.tick()[-1].reason, "speaker busy")
        self.speaker.start = start
        self.clock.now = 2
        self.assertEqual(actions(self.director.tick()), [("discarded", "first"), ("delivered", "reply")])


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.clock = ReplayClock()
        self.speaker = FakeSpeaker(self.clock, external=SpeakerState.IDLE)
        self.director = SpeechDirector(self.clock, self.speaker)
        self.core = SocialCoordinator(self.director)
        self.sequence = 0

    def event(self, at, kind, *, event_id=None, **data):
        self.sequence += 1
        if event_id is None:
            event_id = str(self.sequence)
        self.clock.now = at
        return self.core.handle(Event.parse(dict(at=at, kind=kind, source="demo", id=event_id, **data)))

    def seen(self, at, **overrides):
        return self.event(at, "person_seen", **({"person_id": "alex", "name": "Alex", "confidence": 0.95} | overrides))

    def obstacle(self, at, key="chair", **overrides):
        return self.event(at, "obstacle", **({"obstacle_id": key, "confidence": 0.92} | overrides))

    def test_duplicate_greeting_and_replayed_event(self):
        decision = self.seen(0, event_id="camera1")
        self.assertEqual(decision.action, "greet")
        self.assertEqual(actions(self.core.tick()), [("delivered", "camera1")])
        self.assertEqual(self.seen(1, event_id="camera1").reason, "duplicate event")
        self.assertEqual(self.seen(2).reason, "person already present")
        self.assertEqual(len(self.core.greetings), 1)

    def test_person_leaves_and_can_be_greeted_after_cooldown(self):
        self.seen(0)
        self.core.tick()
        self.event(2, "person_left", person_id="alex")
        self.core.tick()
        self.assertEqual(self.core.context()["people"], [])
        self.assertEqual(self.seen(10).reason, "greeting cooldown")
        self.event(11, "person_left", person_id="alex")
        self.assertEqual(self.seen(61).action, "greet")
        self.assertEqual(self.core.tick()[-1].action, "delivered")

    def test_departure_and_staleness_drop_pending_greetings(self):
        self.speaker.external = SpeakerState.BUSY
        self.seen(0)
        left = self.event(1, "person_left", person_id="alex")
        self.assertEqual(left.speech[-1].reason, "person no longer present")
        self.assertEqual(self.seen(2, observed_at=0.5).reason, "out-of-order person observation")
        self.seen(14, observed_at=4)
        self.clock.now = 19
        self.assertEqual(self.core.tick()[-1].reason, "person no longer present")
        self.assertEqual(self.core.context()["people"], [])

    def test_expired_and_low_confidence_observations_stay_silent(self):
        self.event(0, "mode", mode="explore")
        self.assertEqual(self.obstacle(6, observed_at=0).reason, "expired obstacle observation")
        self.assertEqual(self.seen(16, observed_at=0).reason, "expired person observation")
        self.assertEqual(self.obstacle(17, confidence=0.2).reason, "obstacle confidence too low")
        self.assertEqual(self.seen(18, confidence=0.4).reason, "recognition confidence too low")
        self.assertFalse(self.director.pending)

    def test_repeat_obstacle_does_not_reset_delivered_speech_stats(self):
        self.event(0, "mode", mode="explore")
        self.assertEqual(self.obstacle(1).action, "comment")
        self.core.tick()
        self.assertEqual(self.obstacle(3).reason, "repeated obstacle")
        self.assertEqual(self.obstacle(7, observed_at=2).reason, "duplicate or out-of-order obstacle observation")
        self.assertEqual(len(self.core.remarks), 1)
        self.assertIsNone(self.core.last_interaction)

    def test_mode_changes_flush_queue_and_reject_observations_from_old_mode(self):
        self.speaker.external = SpeakerState.BUSY
        self.event(0, "mode", mode="explore")
        self.seen(1)
        self.assertEqual(self.event(2, "mode", mode="sentry").speech[-1].reason, "mode changed")
        self.assertFalse(self.director.pending)
        self.assertEqual(self.obstacle(3).reason, "observation outside Explore")
        self.event(4, "mode", mode="explore")
        self.assertEqual(self.obstacle(5, observed_at=3).reason, "observation predates current mode")

    def test_stop_cancels_active_and_pending_without_resuming_on_a_tick(self):
        self.event(0, "mode", mode="explore")
        self.obstacle(1)
        self.core.tick()
        self.seen(1.5)
        stop = self.event(2, "stop")
        self.assertEqual([item.action for item in stop.speech], ["discarded", "cancelled"])
        self.assertEqual(self.event(3, "reply", text="Late response").reason, "speech held after stop")
        self.assertEqual(self.core.tick(), [])
        self.event(4, "mode", mode="explore")
        self.assertFalse(self.core.stopped)

    def test_repeated_idle_updates_keep_stop_hold_until_new_non_idle_mode(self):
        for began_in in ("idle", "explore"):
            with self.subTest(began_in=began_in):
                self.setUp()
                self.event(0, "mode", mode=began_in)
                self.event(1, "stop")
                for at in (1, 2, 3):
                    idle = self.event(at, "mode", mode="idle")
                    self.assertEqual(idle.reason, "speech held after stop")
                    self.assertTrue(self.core.stopped)
                    self.assertEqual(self.core.mode_started_at, 1)
                self.assertEqual(self.seen(4).reason, "speech held after stop")
                self.assertEqual(self.event(5, "reply", text="Late reply").reason, "speech held after stop")
                self.assertEqual(self.core.tick(), [])
                self.event(6, "mode", mode="sentry")
                self.assertFalse(self.core.stopped)
                self.assertEqual(self.event(7, "reply", text="New reply").action, "reply")
                self.assertEqual(self.core.tick()[-1].action, "delivered")

    def test_estop_stays_latched_until_explicit_clear_and_mode(self):
        self.seen(0)
        self.core.tick()
        self.assertEqual(self.event(1, "estop").speech[-1].action, "cancelled")
        self.event(2, "stop")
        self.assertEqual(self.event(3, "mode", mode="explore").reason, "ESTOP latched")
        self.event(4, "estop_cleared")
        self.assertTrue(self.core.stopped)
        self.assertEqual(self.event(4.5, "mode", mode="idle").reason, "speech held after stop")
        self.assertTrue(self.core.stopped)
        self.event(5, "mode", mode="explore")
        self.assertFalse(self.core.estopped)
        self.assertFalse(self.core.stopped)
        self.assertFalse(self.director.pending)

    def test_quiet_and_idle_periods_do_not_trigger_commentary(self):
        self.core = SocialCoordinator(self.director, PERSONALITIES["quiet"])
        self.event(0, "mode", mode="explore")
        self.assertEqual(self.obstacle(1).reason, "quiet personality")
        for minute in range(1, 61):
            self.event(minute * 60, "tick")
            self.assertEqual(self.core.tick(), [])
        self.assertIsNone(self.core.last_interaction)
        self.assertEqual(len(self.core.events), HISTORY_SIZE)


class ReplayTests(unittest.TestCase):
    def test_demo_is_deterministic_and_exercises_social_paths(self):
        with DEMO.open() as file:
            events = load_events(file)
        first, second = [], []
        replay(events, write=first.append)
        replay(events, write=second.append)
        self.assertEqual(first, second)
        trace = "\n".join(first)
        for marker in ("repeated obstacle", "speech cancelled [commentary]", "speech suppressed [commentary]",
                       "speech delivered [conversational]", "speech discarded [social]",
                       "speech delivered [social]", "presence-expired", "decision silent (no new observation)"):
            self.assertIn(marker, trace)

    def test_duplicate_speaker_update_cannot_change_state(self):
        events = [
            Event.parse({"at": 0, "kind": "speaker", "source": "fake", "id": "status", "state": "idle"}),
            Event.parse({"at": 0, "kind": "speaker", "source": "fake", "id": "status", "state": "busy"}),
            Event.parse({"at": 0, "kind": "reply", "source": "fake", "id": "reply", "text": "Hello."}),
        ]
        output = []
        replay(events, write=output.append)
        self.assertIn("duplicate event", "\n".join(output))
        self.assertIn("speech delivered [conversational]", "\n".join(output))

    def test_missing_or_malformed_events_fail_with_line_number(self):
        valid = {"at": 1, "kind": "tick", "source": "clock", "id": "tick"}
        cases = [
            "{bad json", "[]", json.dumps(dict(valid, at=True)), json.dumps(dict(valid, at=float("nan"))),
            json.dumps(dict(valid, kind=[])), json.dumps(dict(valid, id="")),
            json.dumps(dict(valid, kind="speaker", state="maybe")),
            json.dumps(dict(valid, kind="listening", active="true")),
            json.dumps(dict(valid, kind="person_seen", person_id="alex", confidence=0.9)),
            json.dumps(dict(valid, kind="obstacle", obstacle_id="chair", confidence=2)),
            json.dumps(dict(valid, kind="obstacle", obstacle_id="chair", confidence=1, observed_at=2)),
            json.dumps(dict(valid, at=0, id="older")),
        ]
        for malformed in cases:
            with self.subTest(malformed=malformed), self.assertRaisesRegex(ValueError, r"line 2:"):
                load_events(io.StringIO(json.dumps(valid) + "\n" + malformed))
        with self.assertRaisesRegex(ValueError, "no events"):
            load_events(io.StringIO("\n"))

    def test_cli_accepts_stdin_and_reports_errors_without_playback(self):
        root = Path(__file__).resolve().parents[1]
        cmd = [sys.executable, "-m", "social_core.replay", "-", "--personality", "chatty", "--seed", "3"]
        valid = '{"at":0,"kind":"tick","source":"clock","id":"quiet"}'
        good = subprocess.run(cmd, input=valid, cwd=root, text=True, capture_output=True, check=True)
        self.assertIn("personality=chatty seed=3", good.stdout)
        bad = subprocess.run(cmd, input=valid + "\nnot JSON", cwd=root, text=True, capture_output=True)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("line 2:", bad.stderr)
        self.assertEqual(bad.stdout, "")


if __name__ == "__main__":
    unittest.main()
