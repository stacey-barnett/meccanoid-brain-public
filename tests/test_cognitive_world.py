"""Offline behavior, expression and producer integration checks."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mac"))
sys.path.insert(0, str(ROOT / "pi"))

import brain_v2 as brain
from cognitive_core import build_core, poll_world
from cognitive_scene import SceneSampler
from cognitive_world import WorldState
from fastapi import HTTPException, Request
from mac.interaction_director import InteractionDirector
from social_core.greetings import ArrivalGreetings, parse_ha_activity
import explore_talk
import sentry


class CognitiveRuntime(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.core = build_core({"COGNITIVE_CORE": "1", "COGNITIVE_MEMORY": "0"})
        self.world = self.core.world = WorldState(clock=lambda: self.now, wall=lambda: 1000 + self.now)
        self.voice = ("idle", "idle")
        self.safety = {"state": "ACTIVE", "mode": "sentry", "armed": True, "hb_warn": False}
        self.speak = Mock(return_value=True)
        self.director = InteractionDirector(lambda: parse_ha_activity(*self.voice), lambda: self.safety["mode"],
                                            self.speak, clock=lambda: self.now)
        self.poll()

    def poll(self, follow=None):
        poll_world(self.world, lambda: self.voice, lambda: self.safety, lambda: follow)

    def camera(self, **evidence):
        return self.core.observe_camera({"age_s": 1.5, "mode": "sentry", "faces": 1, **evidence})

    def navigation(self, kind, **evidence):
        return self.core.observe_navigation({"kind": kind, "age_s": 0.1, "attempts": 3,
                                             "event_id": kind, **evidence})

    def test_sources_age_and_recent_recognition_is_not_a_speaker(self):
        self.camera(name="Private Name", confidence=0.78, presence_event="arrival", brightness=0.25)
        view = self.world.snapshot()
        self.assertEqual(view["sentry_camera"]["confidence"], 0.78)
        view["sentry_camera"]["name"] = "Changed"
        self.assertEqual(self.world.snapshot()["sentry_camera"]["name"], "Private Name")
        self.assertIn("Speaker identity is unknown", self.core.prompt("Who is speaking?"))
        self.assertNotIn("Private Name", self.core.prompt("Who is speaking?"))
        self.assertEqual(self.world.freshness()["sentry_camera"], {"state": "fresh", "age_s": 1.5})
        self.now += 3
        self.assertEqual(self.world.freshness()["sentry_camera"]["state"], "stale")
        self.assertEqual(self.world.snapshot()["sentry_camera"], {})
        self.poll()
        self.core.observe_camera({"age_s": 1.5, "available": False})
        self.assertEqual(self.world.freshness()["sentry_camera"]["state"], "unavailable")

    def test_arrival_tracker_exports_confirmation_without_changing_greeting_policy(self):
        tracker = ArrivalGreetings()
        self.assertTrue(tracker.observe("Sam", 1, 0))
        self.assertEqual(tracker.presence_event, "arrival")
        for t in range(1, 20):
            tracker.observe(None, 2, t)
            self.assertEqual(tracker.departures, [])
        for t in range(20, 36):
            tracker.observe(None, 0, t)
        self.assertEqual(tracker.departures, ["sam"])
        self.assertTrue(tracker.observe("Sam", 1, 36))
        self.assertEqual(tracker.presence_event, "return")

    def test_greeting_and_return_reuse_director_and_initiative_budget(self):
        self.camera(name="Sam", presence_event="arrival")
        self.assertTrue(self.core.offer(self.director, "greeting", "Hi Sam!", "af_heart", "arrival", 1))
        self.now += 35
        self.poll()
        self.camera(name="Sam", presence_event="return")
        self.assertTrue(self.core.offer(self.director, "greeting", "Hi Sam!", "af_heart", "return", 1))
        self.assertEqual(self.speak.call_args.args[0].text, "Welcome back, Sam.")
        self.now += 10
        self.poll()
        self.assertFalse(self.core.offer(self.director, "sentry_joke", "Joke", "af_heart", "joke", 1))
        self.assertEqual(self.core.decisions[-1]["reason"], "initiative_budget")

    def test_pending_named_greeting_survives_pre_dispatch_deferral_only(self):
        event = "a" * 32
        args = ("greeting", "Hi Sam!", "af_heart", event, 1)
        self.voice = ("playing", "idle")
        self.poll()
        self.camera(name="Sam", presence_event="arrival", greeting_id=event)
        decision = self.core.admit(self.director, *args, pending=True)
        self.assertEqual(decision.outcome, "retry")
        self.speak.assert_not_called()

        self.now += 3
        self.voice = ("idle", "idle")
        self.poll()
        self.camera(name="Someone else", greeting_id=event)
        self.assertFalse(self.core.admit(self.director, *args, pending=True).accepted)
        self.camera(name="Sam", greeting_id=event)  # no new arrival event
        self.assertTrue(self.core.admit(self.director, *args, pending=True).accepted)
        self.assertFalse(self.core.admit(self.director, *args, pending=True).accepted)
        self.speak.assert_called_once()

    def test_pending_greeting_does_not_repeat_after_ambiguous_dispatch(self):
        event = "b" * 32
        args = ("greeting", "Hi Sam!", "af_heart", event, 1)
        self.camera(name="Sam", presence_event="arrival", greeting_id=event)
        self.speak.side_effect = TimeoutError
        self.assertEqual(self.core.admit(self.director, *args, pending=True).outcome, "unknown")
        self.assertNotIn(event, self.core.arrivals)
        self.now += 3
        self.poll()
        self.camera(name="Sam", greeting_id=event)
        self.assertNotEqual(self.core.admit(self.director, *args, pending=True).outcome, "retry")
        self.speak.assert_called_once()

    def test_suppression_on_assist_loss_quiet_and_emerging_user_turn(self):
        self.camera(name="Sam", presence_event="arrival")
        self.voice = ("idle", "listening")
        self.poll()
        self.assertFalse(self.core.offer(self.director, "greeting", "Hi Sam", "af_heart", "a", 1))
        self.assertEqual(self.core.decisions[-1]["reason"], "conversation_active")
        self.now += 3
        self.voice = (None, "idle")
        self.poll()
        self.assertFalse(self.core.offer(self.director, "sentry_joke", "Joke", "af_heart", "b", 1))
        self.assertEqual(self.core.decisions[-1]["reason"], "voice_unavailable_or_busy")
        self.now += 301
        self.voice = ("idle", "idle")
        self.poll()
        self.assertFalse(self.core.offer(self.director, "sentry_joke", "Joke", "af_heart", "c", 1))
        self.assertEqual(self.core.decisions[-1]["reason"], "quiet_period")
        self.world.mark_interaction()
        self.now += 3
        self.poll()
        self.director.mode = lambda: self.world.turn(True) or "sentry"
        self.assertFalse(self.core.offer(self.director, "sentry_joke", "Joke", "af_heart", "d", 1))
        self.speak.assert_not_called()

    def test_context_comment_and_quip_use_significant_scene_evidence(self):
        self.camera(scene_change=True, brightness=0.6, light_shift="brighter", voice="af_bella")
        self.assertTrue(self.core.allow_vision_quip())
        self.core.tick(self.director)
        request = self.speak.call_args.args[0]
        self.assertEqual((request.text, request.voice), ("It looks a little brighter in here.", "af_bella"))
        self.camera(brightness=0.6, scene_change=False)
        self.assertFalse(self.core.allow_vision_quip())

    def test_display_uses_evidence_and_reactions_expire(self):
        self.camera(name="Private Name", presence_event="arrival")
        display = self.world.expression(300)
        self.assertEqual((display["activity"], display["expression"]), ("attending", "happy"))
        self.assertNotIn("Private Name", json.dumps(display))
        self.assertEqual(display["observed_at"], 1100)
        self.now += 4
        self.voice = ("buffering", "responding")
        self.poll()
        self.assertEqual(self.world.expression(300)["activity"], "idle")
        self.voice = ("playing", "responding")
        self.poll()
        self.assertEqual(self.world.expression(300)["activity"], "speaking")
        self.voice = ("idle", "processing")
        self.poll()
        self.assertEqual(self.world.expression(300)["activity"], "thinking")
        self.voice = ("idle", "listening")
        self.poll()
        self.assertEqual(self.world.expression(300)["activity"], "listening")
        self.now += 5
        self.assertEqual(self.world.expression(300)["expression"], "neutral")

    def test_no_speaking_claim_from_director_acceptance(self):
        self.camera(name="Sam", presence_event="arrival")
        self.assertTrue(self.core.offer(self.director, "greeting", "Hi Sam!", "af_heart", "a", 1))
        self.assertEqual(self.world.expression(300)["activity"], "attending")

    def test_follow_gaze_relative_approach_sonar_and_sleepy_idle(self):
        self.safety.update(mode="follow", sonar_cm=38, sonar_age_ms=100)
        self.poll({"age_s": 0.3, "seen": True, "cx": -0.5, "box_h": 0.35})
        self.now += 1
        self.poll({"age_s": 0.2, "seen": True, "cx": -0.4, "box_h": 0.5})
        display = self.world.expression(300)
        self.assertEqual((display["activity"], display["expression"]), ("attending", "curious"))
        self.assertEqual(display["gaze"], {"x": 0.3, "y": None})
        self.assertEqual(self.world.snapshot()["sonar"]["front_range_cm"], 38)
        self.now += 1
        self.assertEqual(self.world.freshness()["sonar"]["state"], "stale")
        self.now += 310
        self.safety["mode"] = "idle"
        self.poll()
        self.assertEqual(self.world.expression(300)["expression"], "sleepy")

    def test_navigation_recovery_and_help_are_mode_gated_and_deduplicated(self):
        self.safety["mode"] = "explore"
        self.poll()
        self.navigation("recovery_started")
        self.assertEqual(self.world.expression(300)["activity"], "recovering")
        self.navigation("recovered", speech_paired=True, talk_enabled=True)
        self.core.tick(self.director)
        self.speak.assert_not_called()  # Existing arm worker owns the paired request.
        self.assertTrue(self.core.offer(self.director, "explore_talk", "Found a way through.",
                                        "af_heart", "paired", 1, kind="recovered"))
        self.assertFalse(self.navigation("recovered"))
        self.now += 5
        self.safety["mode"] = "idle"
        self.poll()
        self.navigation("recovery_exhausted", idle_confirmed=True, talk_enabled=True)
        self.navigation("ended", attempts=0)
        self.core.tick(self.director)
        self.assertEqual(self.world.expression(300)["expression"], "frustrated")
        self.assertEqual(self.speak.call_args.args[0].source, "recovery_help")

    def test_standalone_recovery_line_can_be_superseded_without_affecting_existing_gestures(self):
        self.safety["mode"] = "explore"
        self.poll()
        self.navigation("recovered", talk_enabled=True, speech_paired=False)
        self.navigation("recovery_started")
        self.core.tick(self.director)
        self.speak.assert_not_called()
        self.assertEqual(self.core.decisions[-1]["reason"], "superseded")
        self.navigation("recovered", event_id="next-success", talk_enabled=True, speech_paired=False)
        self.core.tick(self.director)
        self.assertEqual(self.speak.call_args.args[0].source, "recovery_success")

    def test_no_assistance_for_unconfirmed_idle_stop_or_disabled_talk(self):
        self.safety["mode"] = "idle"
        self.poll()
        for payload in (
                {"event_id": "unconfirmed", "idle_confirmed": False, "talk_enabled": True},
                {"event_id": "muted", "idle_confirmed": True, "talk_enabled": False},
                {"event_id": "single", "idle_confirmed": True, "talk_enabled": True, "attempts": 1}):
            self.core.observe_navigation({"kind": "recovery_exhausted", "age_s": 0.1, "attempts": 3, **payload})
            self.core.tick(self.director)
        self.safety["state"] = "ESTOP"
        self.poll()
        self.navigation("recovery_exhausted", idle_confirmed=True, talk_enabled=True)
        self.core.tick(self.director)
        self.speak.assert_not_called()

    def test_http_authentication_and_display_privacy(self):
        def request(host, token):
            return Request({"type": "http", "client": (host, 1),
                            "headers": [(b"authorization", f"Bearer {token}".encode())]})

        local = request("127.0.0.1", "observer-fixture")
        lan = request("192.0.2.13", "observer-fixture")
        with patch.multiple(brain, COGNITION=self.core, INTERACTIONS=self.director,
                            INTERACTION_TOKEN="observer-fixture", BRAIN_TOKEN="brain-fixture"):
            body = {"age_s": 1.5, "faces": 1, "name": "Private Name"}
            with self.assertRaises(HTTPException) as error:
                brain.observe_sentry(lan, body)
            self.assertEqual(error.exception.status_code, 403)
            self.assertTrue(brain.observe_sentry(local, body)["observed"])
            with self.assertRaises(HTTPException) as error:
                brain.interaction_offer(local, {"source": "recovery_help"})
            self.assertEqual(error.exception.status_code, 403)
            with self.assertRaises(HTTPException) as error:
                brain.cognitive_status(local)
            self.assertEqual(error.exception.status_code, 401)
            self.assertNotIn(b"Private Name", brain.expression().body)
            status = brain.cognitive_status(request("192.0.2.13", "brain-fixture"))
            self.assertNotIn(b"Private Name", status.body)
            self.assertIn("working", json.loads(status.body)["memory_counts"])
        with patch.object(brain, "COGNITION", None):
            self.assertEqual(json.loads(brain.expression().body)["expression"], "neutral")


class ProducerChecks(unittest.TestCase):
    def test_sentry_vision_passes_only_derived_scene_and_skips_unapproved_inference(self):
        sample = Mock(return_value={"brightness": 0.3, "scene_change": False})
        vision = Mock()
        sent = Mock(return_value={"observed": True, "allow_quip": False})
        with patch.multiple(sentry, COGNITIVE_OBSERVER=True, SCENE=Mock(sample=sample),
                            cognitive_seen=sent, grab=Mock(return_value=b"frame fixture")):
            with patch.object(sentry.quips, "quip", vision):
                self.assertIsNone(sentry.explore_quip(False)[0])
        self.assertEqual(sent.call_args.kwargs, {"available": True, "brightness": 0.3, "scene_change": False})
        vision.assert_not_called()

    def test_sentry_falls_back_to_legacy_vision_when_core_is_unavailable(self):
        sample = Mock(return_value={"brightness": 0.3, "scene_change": False})
        with patch.multiple(sentry, COGNITIVE_OBSERVER=True, SCENE=Mock(sample=sample),
                            cognitive_seen=Mock(return_value=None), grab=Mock(return_value=b"frame fixture")):
            with patch.object(sentry.quips, "quip", return_value=("Fixture quip.", 0.1)) as quip:
                self.assertEqual(sentry.explore_quip(False), ("Fixture quip.", 0.1))
        quip.assert_called_once()

    def test_brain_advertises_navigation_only_when_core_and_token_are_available(self):
        with patch("settings.all_settings", return_value={"explore_speed": 110}):
            with patch.multiple(brain, COGNITION=None, INTERACTION_TOKEN="fixture"):
                self.assertEqual(brain.get_settings(), {"explore_speed": 110})
            with patch.multiple(brain, COGNITION=object(), INTERACTION_TOKEN="fixture"):
                self.assertEqual(brain.get_settings(), {"explore_speed": 110, "cognitive_navigation_events": True})

    def test_scene_sampler_computes_only_brightness_and_change(self):
        import cv2
        import numpy as np
        sampler = SceneSampler()
        first = cv2.imencode(".jpg", np.full((64, 64), 32, dtype=np.uint8))[1].tobytes()
        second = cv2.imencode(".jpg", np.full((64, 64), 200, dtype=np.uint8))[1].tobytes()
        self.assertIsNone(sampler.sample(first)["scene_change"])
        self.assertEqual(sampler.sample(second), {"scene_change": True, "light_shift": "brighter", "brightness": 0.784})
        self.assertEqual(sampler.sample(b"invalid jpeg"), {})

    def test_navigation_queue_is_nonblocking_and_stale_events_never_post(self):
        observer = explore_talk.NavigationObserver(explore_talk.Talker(on=True, token="fixture"))
        observer.enabled = True
        observer.worker = object()  # Drive-side publish has no network or thread startup.
        with patch.object(explore_talk, "_brain_post") as post:
            for _ in range(30):
                observer.publish("recovered", 2, speech_paired=True)
            self.assertEqual(observer.events.qsize(), 12)
            post.assert_not_called()
            entry = observer.events.get_nowait()
            observer._send((entry[0] - 4, *entry[1:]))
            post.assert_not_called()
            observer._send(entry)
        data = post.call_args.args[2]
        self.assertEqual((data["kind"], data["attempts"], data["speech_paired"]), ("recovered", 2, True))


if __name__ == "__main__":
    unittest.main()
