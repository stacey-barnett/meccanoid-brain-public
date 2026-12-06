"""Robot mic / speaker selection: device pick, fallback, env file, dashboard card. No devices touched."""
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi" / "voice"))
sys.path.insert(0, str(ROOT / "ha"))
import audio_select as A
import audio_setup

WEBCAM = "alsa_input.usb-046d_Logitech_Webcam_C930e_3B18C8DE-02.analog-stereo"
JABRA_IN = "alsa_input.usb-0b0e_Jabra_SPEAK_510_USB_50C2ED23CFED022000-00.mono-fallback"
JABRA_OUT = "alsa_output.usb-0b0e_Jabra_SPEAK_510_USB_50C2ED23CFED022000-00.analog-stereo"
BT = "bluez_output.AA_BB_CC_DD_EE_FF.1"


class Pick(unittest.TestCase):
    def test_wanted_device_wins(self):
        self.assertEqual(A.pick("Jabra", A.MIC_PREFIX, [WEBCAM, JABRA_IN]), ("Jabra", JABRA_IN))
        self.assertEqual(A.pick("Webcam", A.MIC_PREFIX, [JABRA_IN, WEBCAM]), ("Webcam", WEBCAM))

    def test_missing_jabra_falls_back(self):
        self.assertEqual(A.pick("Jabra", A.MIC_PREFIX, [WEBCAM]), ("Webcam", WEBCAM))
        self.assertEqual(A.pick("Jabra", A.SPK_PREFIX, [BT, BT + ".monitor"]), ("Bluetooth", BT))

    def test_monitor_is_never_a_mic(self):
        self.assertEqual(A.pick("Bluetooth", A.SPK_PREFIX, [BT + ".monitor"]), ("Bluetooth", None))

    def test_unknown_option_uses_default(self):
        self.assertEqual(A.option("unknown", A.MIC_PREFIX, A.DEFAULT_MIC), "Webcam")
        self.assertEqual(A.option("Jabra", A.SPK_PREFIX, A.DEFAULT_SPK), "Jabra")


class EnvAndStatus(unittest.TestCase):
    def test_env_lines(self):
        body = A.render_env(WEBCAM, BT)
        self.assertIn("AUDIO_INPUT_DEVICE=" + WEBCAM + "\n", body)
        self.assertIn("AUDIO_OUTPUT_DEVICE=pulse/" + BT + "\n", body)
        self.assertNotIn("AUDIO_INPUT_DEVICE", A.render_env(None, JABRA_OUT))

    def test_status_names_the_fallback(self):
        self.assertEqual(A.status_text("Webcam", "Webcam", WEBCAM, "Bluetooth", "Bluetooth", BT), "mic Webcam, speaker Bluetooth")
        self.assertEqual(A.status_text("Jabra", "Webcam", WEBCAM, "Bluetooth", "Bluetooth", BT),
                         "mic Webcam, speaker Bluetooth (Jabra mic missing)")


class Card(unittest.TestCase):
    def test_one_card_before_settings(self):
        cards = [{"title": "Meccanoid actions"}, {"title": "Settings: Explore"}, {"title": "Robot audio"}]
        audio_setup.place_audio_card(cards)
        audio_setup.place_audio_card(cards)
        titles = [c.get("title") for c in cards]
        self.assertEqual(titles.count("Robot audio"), 1)
        self.assertEqual(titles.index("Robot audio") + 1, titles.index("Settings: Explore"))


if __name__ == "__main__":
    unittest.main()
