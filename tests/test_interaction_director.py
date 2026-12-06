import threading
import unittest
from unittest.mock import Mock

from mac.interaction_director import InteractionDirector, build_director
from social_core.greetings import parse_ha_activity


class InteractionTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.activity = Mock(return_value=parse_ha_activity("idle", "idle"))
        self.mode = Mock(return_value="explore")
        self.speak = Mock(return_value=True)
        self.director = InteractionDirector(self.activity, self.mode, self.speak, clock=lambda: self.now)

    def offer(self, source="quip", text="One line.", event_id="one", ttl=1.0):
        return self.director.offer(source, text, "af_heart", event_id, ttl)

    def test_ha_conversation_and_unknown_activity_hold_optional_speech(self):
        for player, satellite in (("idle", "listening"), ("idle", "processing"), ("idle", "responding"),
                                  ("playing", "idle"), ("buffering", "idle"), ("unknown", "idle"),
                                  ("idle", None)):
            with self.subTest(player=player, satellite=satellite):
                self.activity.return_value = parse_ha_activity(player, satellite)
                self.assertFalse(self.offer())
        self.speak.assert_not_called()

    def test_drop_wrong_mode_and_requests_that_expire_during_preflight(self):
        self.assertFalse(self.offer("greeting"))
        self.mode.return_value = None  # STOP, ESTOP or a lost state read.
        self.assertFalse(self.offer())

        def slow_mode():
            self.now += 1.1
            return "explore"

        self.mode.side_effect = slow_mode
        self.assertFalse(self.offer())
        self.speak.assert_not_called()

    def test_concurrent_sources_have_one_in_flight_request_and_one_reservation(self):
        started, finish = threading.Event(), threading.Event()

        def slow_speak(_):
            started.set()
            return finish.wait(2)

        self.speak.side_effect = slow_speak
        worker = threading.Thread(target=self.offer)
        worker.start()
        try:
            self.assertTrue(started.wait(2))
            self.assertFalse(self.offer("explore_talk", "Another line.", "two"))
        finally:
            finish.set()
            worker.join()
        self.assertFalse(self.offer("explore_talk", "Another line.", "two"))
        self.now += 4
        self.assertFalse(self.offer("explore_talk", "One line.", "three"))
        self.assertTrue(self.offer("explore_talk", "Another line.", "two"))
        self.assertEqual(self.speak.call_count, 2)

    def test_failed_tts_holds_the_reservation_without_replaying(self):
        self.speak.side_effect = TimeoutError
        self.assertFalse(self.offer())
        self.assertFalse(self.offer("explore_talk", "Another line.", "two"))
        self.now += 4
        self.assertFalse(self.offer())
        self.speak.assert_called_once()

    def test_adapter_reuses_the_normal_tts_path_and_selected_voice(self):
        client = Mock()
        responses = {}
        for url, data in (
                ("http://ha/api/states/media_player.test", {"entity_id": "media_player.test", "state": "idle"}),
                ("http://ha/api/states/assist_satellite.barnett_pi5_voice_assist_satellite",
                 {"entity_id": "assist_satellite.barnett_pi5_voice_assist_satellite", "state": "idle"}),
                ("http://safety/state", {"state": "ACTIVE", "mode": "explore"})):
            responses[url] = Mock(headers={})
            responses[url].json.return_value = data
        client.get.side_effect = lambda url, **kwargs: responses[url]
        client.post.return_value.status_code = 200
        director = build_director(client, {
            "HA_URL": "http://ha", "SENTRY_PLAYER": "media_player.test", "HA_PUB_TOKEN": "fixture",
        }, "http://safety")
        self.assertTrue(director.offer("explore_talk", "A line.", "am_adam", "one", 1.0))
        client.post.assert_called_once()
        self.assertEqual(client.post.call_args.args, ("http://ha/api/services/tts/speak",))
        self.assertEqual(client.post.call_args.kwargs["json"], {
            "entity_id": "tts.kokoro", "media_player_entity_id": "media_player.test",
            "message": "A line.", "options": {"voice": "am_adam"},
        })


if __name__ == "__main__":
    unittest.main()
