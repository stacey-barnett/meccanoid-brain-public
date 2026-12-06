"""Offline policy and Sentry integration tests with synthetic inputs."""
import importlib.util
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from social_core.greetings import ArrivalGreetings


ROOT = Path(__file__).resolve().parents[1]
ACTIVE = {"state": "ACTIVE", "mode": "sentry"}
IDLE = {"state": "SAFE_IDLE", "mode": "idle"}


class ArrivalPolicyTests(unittest.TestCase):
    def test_continuously_present_person_is_greeted_once(self):
        policy = ArrivalGreetings()
        self.assertTrue(policy.observe("Test Person", 1, 0))
        policy.attempted("Test Person", 0)
        for now in range(1, 61):
            self.assertFalse(policy.observe("test person", 1, now))

    def test_confirmed_departure_and_thirty_second_cooldown(self):
        policy = ArrivalGreetings()
        self.assertTrue(policy.observe("Person A", 1, 0))
        policy.attempted("Person A", 0)
        for now in range(1, 17):
            policy.observe(None, 0, now)
        self.assertFalse(policy.observe("Person A", 1, 17))  # Away 15s, cooldown still running.
        for now in range(18, 34):
            policy.observe("Person B", 1, now)  # Exactly one confidently identified different face.
        self.assertTrue(policy.observe("Person A", 1, 34))

    def test_early_return_and_interrupted_or_missing_evidence_do_not_rearm(self):
        for evidence in ((None, None), (None, 1), ("Person B", 2), None):
            with self.subTest(evidence=evidence):
                policy = ArrivalGreetings()
                policy.observe("Person A", 1, 0)
                policy.attempted("Person A", 0)
                for now in range(20, 30):
                    policy.observe(None, 0, now)
                if evidence is not None:
                    policy.observe(*evidence, 30)
                resumed = 31 if evidence is not None else 34
                for now in range(resumed, resumed + 14):
                    policy.observe(None, 0, now)
                self.assertFalse(policy.observe("Person A", 1, resumed + 14))
        policy = ArrivalGreetings()
        policy.observe("Person A", 1, 0)
        for now in range(40, 55):
            policy.observe(None, 0, now)
        self.assertFalse(policy.observe("Person A", 1, 55))  # Only 14s between negative samples.

    def test_unknown_faces_share_a_cooldown_independent_of_known_people(self):
        policy = ArrivalGreetings()
        self.assertTrue(policy.observe(None, 1, 0))
        policy.attempted(None, 0)
        self.assertFalse(policy.observe(None, 2, 29))
        self.assertTrue(policy.observe("Person A", 1, 29))
        self.assertTrue(policy.observe(None, 1, 30))


class SentryTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("sentry_under_test", ROOT / "mac" / "sentry.py")
        self.sentry = importlib.util.module_from_spec(spec)
        mocks = {
            "gestures": SimpleNamespace(run_async=Mock()),
            "roast": SimpleNamespace(),
            "quips": SimpleNamespace(),
            "settings": SimpleNamespace(all_settings=Mock()),
            "shadow_log": SimpleNamespace(enabled=lambda _: False, FRAME_MAX_AGE_S=1.5),
            "camstream": SimpleNamespace(MJPEGReader=lambda _: None),
            "httpx": SimpleNamespace(HTTPError=OSError, Client=lambda **kwargs: Mock()),
            "jokes": SimpleNamespace(DAD_JOKES_EXTRA=["A test joke"], ROBOT_JOKES=[]),
        }
        # Keep all imports and environment-file reads within this checkout.
        with patch.dict(sys.modules, mocks), patch.object(sys, "path", list(sys.path)):
            with patch("os.path.exists", return_value=False):
                spec.loader.exec_module(self.sentry)
        self.assertIsNone(self.sentry.ARRIVAL_GREETINGS)
        self.sentry.say = Mock(return_value=False)
        self.sentry.notify = Mock()
        self.now = 0

        def sleep(seconds):
            self.now += seconds

        self.sentry.time = SimpleNamespace(
            time=lambda: 1000 + self.now, monotonic=lambda: self.now, sleep=sleep, strftime=lambda _: "noon",
        )
        self.sentry.SET.all_settings.return_value = dict(
            sentry_greet_cooldown_s=30, sentry_gestures=True, sentry_jokes=False,
            sentry_joke_every_s=1000, voice="fixture-voice",
        )

    def voice_states(self, player="idle", satellite="idle"):
        def get(url, **kwargs):
            entity = url.rsplit("/", 1)[-1]
            response = Mock(headers={})
            response.json.return_value = {
                "entity_id": entity, "state": player if entity == self.sentry.PLAYER else satellite,
            }
            return response

        self.sentry.cli.get.side_effect = get

    def run_session(self, frames, *, enabled):
        self.sentry.ARRIVAL_GREETINGS = ArrivalGreetings() if enabled else None
        self.sentry.look = lambda **kwargs: frames[int(self.now)]
        self.sentry.st = lambda: ACTIVE if self.now < len(frames) else IDLE
        self.sentry.session()

    def test_opt_in_replaces_periodic_speech_with_single_arrival_attempt(self):
        self.voice_states()
        self.sentry.say.return_value = True
        self.run_session([("Person A", 1, 0.5)] * 35, enabled=True)
        self.sentry.say.assert_called_once()
        self.assertIn("Person A", self.sentry.say.call_args.args[0])
        self.sentry.gestures.run_async.assert_called_once_with(
            self.sentry.SAFETY, self.sentry.STOK, "wave", self.sentry.DRY, expected_mode="sentry")
        self.assertEqual({call.args[0].rsplit("/", 1)[-1] for call in self.sentry.cli.get.call_args_list},
                         {self.sentry.PLAYER, self.sentry.SATELLITE})

    def test_flag_off_preserves_legacy_repeated_greetings(self):
        self.run_session([("Person A", 1, 0.5)] * 35, enabled=False)
        self.assertEqual(self.sentry.say.call_count, 2)
        self.assertEqual(self.sentry.gestures.run_async.call_count, 2)
        self.sentry.cli.get.assert_not_called()

    def test_director_waves_only_after_one_accepted_arrival(self):
        self.sentry.DIRECTED = True
        self.sentry.INTERACTION_TOKEN = "fixture"
        response = self.sentry.cli.post.return_value
        response.json.return_value = {"accepted": True}
        self.run_session([("Person A", 1, 0.5)] * 35, enabled=True)
        self.sentry.cli.post.assert_called_once()
        self.sentry.gestures.run_async.assert_called_once_with(
            self.sentry.SAFETY, self.sentry.STOK, "wave", self.sentry.DRY, expected_mode="sentry")
        self.sentry.say.assert_not_called()

    def test_transient_denial_retries_same_fresh_face_and_uses_same_event(self):
        self.sentry.DIRECTED = True
        self.sentry.INTERACTION_TOKEN = "fixture"
        responses = self.sentry.cli.post.return_value.json
        responses.side_effect = [
            {"accepted": False, "outcome": "retry", "reason": "speaker_reserved"},
            {"accepted": True, "outcome": "accepted"},
        ]
        frames = [("Person A", 1, 0.5), (None, 0, None)] + [("Person A", 1, 0.5)] * 34
        self.run_session(frames, enabled=True)
        offers = [call.kwargs["json"] for call in self.sentry.cli.post.call_args_list]
        self.assertEqual(len(offers), 2)
        self.assertEqual(offers[0]["event_id"], offers[1]["event_id"])
        self.assertTrue(all(offer["pending"] for offer in offers))
        self.sentry.gestures.run_async.assert_called_once()

    def test_ambiguous_director_result_is_terminal(self):
        self.sentry.DIRECTED = True
        self.sentry.INTERACTION_TOKEN = "fixture"
        self.sentry.cli.post.side_effect = OSError("lost reply")
        self.run_session([("Person A", 1, 0.5)] * 35, enabled=True)
        self.sentry.cli.post.assert_called_once()
        self.sentry.gestures.run_async.assert_not_called()

    def test_director_rejection_preserves_unknown_alert_without_raising_arms(self):
        self.sentry.DIRECTED = True
        self.sentry.INTERACTION_TOKEN = "fixture"
        self.sentry.cli.post.return_value.json.return_value = {"accepted": False}
        self.run_session([(None, 1, None)], enabled=True)
        self.sentry.cli.post.assert_called_once()
        self.sentry.notify.assert_called_once()
        self.sentry.gestures.run_async.assert_not_called()
        self.sentry.say.assert_not_called()

    def test_busy_conversation_skips_greeting_but_preserves_alert_and_joke(self):
        self.voice_states(satellite="responding")
        self.sentry.SET.all_settings.return_value.update(sentry_jokes=True, sentry_joke_every_s=2)
        self.run_session([(None, 1, None)] * 3, enabled=True)
        self.sentry.notify.assert_called_once()
        self.assertEqual(self.sentry.gestures.run_async.call_args.args[2], "hands")
        self.sentry.say.assert_called_once_with("A test joke", "fixture-voice")

    def test_fresh_idle_pair_and_active_sentry_are_required_before_speaking(self):
        for player, satellite, state in (
                ("playing", "idle", ACTIVE), ("buffering", "idle", ACTIVE),
                ("idle", "listening", ACTIVE), ("idle", "processing", ACTIVE),
                ("idle", "unavailable", ACTIVE), ("unknown", "idle", ACTIVE), ("idle", "idle", IDLE)):
            with self.subTest(player=player, satellite=satellite, state=state):
                self.voice_states(player, satellite)
                self.sentry.st = lambda: state
                self.assertFalse(self.sentry.greeting_available(self.now))
                self.now += 1
        self.voice_states()
        self.sentry.st = lambda: ACTIVE
        self.assertFalse(self.sentry.greeting_available(self.now - 1))
        self.now += 1
        self.assertTrue(self.sentry.greeting_available(self.now))
        self.now += 1
        self.sentry.cli.get.side_effect = OSError("mock HA failure")
        self.assertFalse(self.sentry.greeting_available(self.now))

    def test_strict_look_distinguishes_empty_frame_from_missing_detection(self):
        self.sentry.cli.get.return_value.content = b"synthetic JPEG"
        reply = self.sentry.cli.post.return_value
        reply.json.return_value = {"who": None, "faces": 0}
        self.assertEqual(self.sentry.look(require_detection=True), (None, 0, None))
        reply.json.return_value = {"who": None}
        with self.assertRaises(KeyError):
            self.sentry.look(require_detection=True)
        reply.json.return_value = {"who": None, "faces": 0}
        reply.raise_for_status.side_effect = OSError("mock recognition failure")
        with self.assertRaises(OSError):
            self.sentry.look(require_detection=True)


if __name__ == "__main__":
    unittest.main()
