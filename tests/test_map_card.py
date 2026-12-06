"""Rerunning the HA settings setup must leave a single map picture card."""
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ha"))
import settings_setup


def map_cards(cards):
    return [card for card in cards if settings_setup.is_map_picture(card)]


class MapCard(unittest.TestCase):
    def test_rerun_keeps_exactly_one_map_picture(self):
        cards = [{"type": "picture", "image": "http://meccy-mac.local:8775/map.png"} for _ in range(5)]
        cards.append({"type": "picture", "image": "http://meccy-mac.local:8775/map.png?cache=2"})
        cards.append({"type": "picture", "image": "http://meccy-pi.local:8770/snap.jpg"})
        cards.append({"type": "entities", "title": "Settings: Explore"})
        cards.append({"type": "markdown", "content": "see map.png in the docs"})
        settings_setup.place_action_cards(cards)
        settings_setup.place_action_cards(cards)
        self.assertEqual(len(map_cards(cards)), 1)
        self.assertEqual(map_cards(cards)[0]["image"], "http://meccy-mac.local:8775/map.png")
        self.assertEqual(sum(1 for card in cards if card.get("title") == "Meccanoid actions"), 1)
        self.assertEqual(sum(1 for card in cards if card.get("image") == "http://meccy-pi.local:8770/snap.jpg"), 1)
        self.assertTrue(any(card.get("title") == "Settings: Explore" for card in cards))
        self.assertTrue(any(card.get("type") == "markdown" for card in cards))

    def test_installer_uses_the_dedupe(self):
        import inspect
        self.assertIn("place_action_cards", inspect.getsource(settings_setup.install_action_buttons))

    def test_reboot_button_sits_next_to_shutdown_with_confirmation(self):
        grid = {"type": "grid", "columns": 3, "square": False, "cards": [
            {"type": "button", "name": "STOP", "tap_action": {"action": "perform-action", "perform_action": "script.meccanoid_stop"}},
            {"type": "button", "name": "Shut down robot", "icon": "mdi:power",
             "tap_action": {"action": "perform-action", "perform_action": "script.meccanoid_shutdown"}},
        ]}
        cards = [grid, {"type": "entities", "title": "Settings: Explore"}]
        settings_setup.place_reboot_button(cards)
        settings_setup.place_reboot_button(cards)
        buttons = cards[0]["cards"]
        names = [b.get("name") for b in buttons]
        self.assertEqual(names, ["STOP", "Shut down robot", "Reboot"])
        self.assertEqual(sum(1 for b in buttons if settings_setup.is_reboot_button(b)), 1)
        conf = buttons[2]["tap_action"]["confirmation"]["text"]
        self.assertIn("Reboot the robot's Pi 5", conf)
        self.assertEqual(buttons[2]["tap_action"]["perform_action"], "script.meccanoid_reboot")
        self.assertEqual(cards[1]["title"], "Settings: Explore")


class StopScripts(unittest.TestCase):
    def test_stop_scripts_post_to_pi_first(self):
        import inspect
        say = settings_setup.stop_script_body("Stop", "mdi:stop", notify=False)
        main = settings_setup.stop_script_body("Meccanoid stop", "mdi:hand-back-left", notify=True)
        for body in (say, main):
            self.assertEqual(body["sequence"][0]["action"], "rest_command.meccanoid_stop")
            brain = body["sequence"][1]
            self.assertEqual(brain["action"], "conversation.process")
            self.assertTrue(brain["continue_on_error"])
            self.assertEqual(brain["data"]["text"], "stop")
            self.assertEqual(brain["data"]["agent_id"], "conversation.extended_openai_conversation")
        self.assertEqual(len(say["sequence"]), 2)
        self.assertEqual(main["sequence"][2]["action"], "persistent_notification.create")
        self.assertTrue(main["sequence"][2]["continue_on_error"])
        src = inspect.getsource(settings_setup.install_action_buttons)
        self.assertIn("stop_script_body", src)
        self.assertIn("meccanoid_stop", src)
        self.assertIn("meccanoid_say_stop", src)

    def test_voice_drive_rest_command_is_pi_stop(self):
        blob = (ROOT / "ha" / "voice_drive.yaml").read_text()
        self.assertIn('url: "http://meccy-pi.local:8780/stop"', blob)
        self.assertIn("meccanoid_stop:", blob)
        self.assertNotIn("/estop", blob)


class PowerCmd(unittest.TestCase):

    def test_shutdown_and_reboot_commands(self):
        sys.path.insert(0, str(ROOT / "pi"))
        import safety
        self.assertEqual(safety.power_cmd(False), ["sudo", "-n", "/sbin/shutdown", "-h", "now"])
        self.assertEqual(safety.power_cmd(True), ["sudo", "-n", "/sbin/shutdown", "-r", "now"])


class ChatConfirm(unittest.TestCase):
    def test_chat_script_requires_confirm_reboot(self):
        blob = (ROOT / "ha" / "chat_setup.py").read_text()
        self.assertIn("confirm reboot", blob)
        self.assertIn("reboot the robot", blob)
        self.assertIn("confirm shutdown", blob)
        self.assertIn('if __name__ == "__main__":', blob)


if __name__ == "__main__":
    unittest.main()
