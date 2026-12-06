"""Explore vision quips (mac/quips.py), offline: fake frame, fake Ollama."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "mac"))
import quips

class Resp:
    def __init__(self, text): self.text = text
    def json(self): return {"message": {"content": self.text}}

def fake(text, calls=None, exc=None):
    def post(url, json=None, timeout=None):
        if calls is not None: calls.append((url, json, timeout))
        if exc: raise exc
        return Resp(text)
    return post

class Quips(unittest.TestCase):
    def test_request_is_local_vision_with_image(self):
        calls = []
        t, dt = quips.quip(b"\xff\xd8fakejpg", fake("A box of Coke on the floor. Bold storage strategy.", calls))
        self.assertEqual(t, "A box of Coke on the floor. Bold storage strategy.")
        url, body, timeout = calls[0]
        self.assertTrue(url.startswith("http://127.0.0.1:11434/"))
        self.assertEqual(body["model"], "qwen2.5vl:7b"); self.assertFalse(body["think"]); self.assertEqual(timeout, 8.0)
        self.assertEqual(len(body["messages"][0]["images"]), 1)
        self.assertIn("No swear words", body["messages"][0]["content"])

    def test_profanity_switch_stays_family_friendly(self):
        self.assertIn("No swear words", quips.prompt(True))
        self.assertIn("No swear words", quips.prompt(False))

    def test_cleans_quotes_emoji_and_label(self):
        self.assertEqual(quips.clean('Mecca: "Nice stairs. Very vertical. \U0001F644"'), "Nice stairs. Very vertical.")

    def test_rejects_meta_long_and_swears(self):
        self.assertIsNone(quips.clean("In this image I see a chair."))
        self.assertIsNone(quips.clean("As an AI I find this rug suspicious."))
        self.assertIsNone(quips.clean(" ".join(["word"] * 30)))
        blocked = "da" "mn"
        line = "This %s rug again." % blocked
        self.assertIsNone(quips.clean(line))
        self.assertEqual(quips.clean(line, profanity=True), line)
        self.assertEqual(quips.clean("A picture frame, hung crooked on purpose, I assume."), "A picture frame, hung crooked on purpose, I assume.")

    def test_errors_and_no_frame_are_silent(self):
        self.assertIsNone(quips.quip(b"x", fake("", exc=TimeoutError()))[0])
        self.assertIsNone(quips.quip(None, fake("hi"))[0])
        self.assertIsNone(quips.quip(b"x", fake(""))[0])

    def test_repeat_is_dropped(self):
        line = "Ah, a staircase. My nemesis, being vertical again."
        self.assertIsNone(quips.quip(b"x", fake(line), recent=[line])[0])

    def test_gap_in_range(self):
        for _ in range(50): self.assertTrue(25 <= quips.next_gap() <= 40)

if __name__ == "__main__": unittest.main()
