"""Explore talk (pi/explore_talk.py) and its hookup to the arm moves. Offline: fake speaker, no HA, no threads."""
import pathlib, random, sys, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
import explore_talk, explore_arms

class Spk:
    def __init__(self, busy=False): self.said, self.is_busy = [], busy
    def speak(self, text, voice): self.said.append((text, voice)); return True
    def busy(self): return self.is_busy

def talker(spk, on=True):
    return explore_talk.Talker(speak=spk.speak, busy=spk.busy, voice=lambda: "am_adam", on=on, rng=random.Random(1), background=False)

class Talk(unittest.TestCase):
    def test_every_arm_move_has_lines(self):
        for name in explore_arms.MOVES: self.assertTrue(explore_talk.LINES.get(name), name)
        self.assertTrue(explore_talk.LINES["end"])

    def test_no_repeat_until_pool_used(self):
        t = talker(Spk()); pool = explore_talk.LINES["phew"]
        got = [t.line("phew") for _ in pool]
        self.assertEqual(sorted(got), sorted(pool))

    def test_speaks_in_the_picked_voice(self):
        s = Spk(); t = talker(s); t.begin(); t.say("start")
        self.assertEqual(len(s.said), 1)
        self.assertIn(s.said[0][0], explore_talk.LINES["start"])
        self.assertEqual(s.said[0][1], "am_adam")

    def test_busy_speaker_skips(self):
        s = Spk(busy=True); talker(s).say("edge")
        self.assertEqual(s.said, [])

    def test_off_switch(self):
        s = Spk(); self.assertIsNone(talker(s, on=False).say("start")); self.assertEqual(s.said, [])

class Hookup(unittest.TestCase):
    def fake_call(self, path, body=None):
        if path == "/arm":
            return 202, {"result": {"id": "fixture"}}
        return 200, {}

    def test_gesture_speaks_and_end_says_goodbye(self):
        s = Spk(); t = talker(s)
        a = explore_arms.Arms(self.fake_call, on=True, talk=t)
        a.active = True
        a.run("phew")
        self.assertIn(s.said[-1][0], explore_talk.LINES["phew"])
        a.end()
        self.assertIn(s.said[-1][0], explore_talk.LINES["end"])
        a.end()                                       # already ended: no second goodbye
        self.assertEqual(len(s.said), 2)

    def test_line_plays_even_if_servos_missing(self):
        s = Spk(); a = explore_arms.Arms(lambda p, b=None: (200, {"servos": "10111"}), on=True, talk=talker(s))
        self.assertFalse(a.run("strut"))
        self.assertEqual(len(s.said), 1)

    def test_directed_gesture_requires_acceptance_and_live_explore_mode(self):
        for decision, mode, expected_gesture in ((False, "explore", False), (True, "sentry", False),
                                                  (True, "explore", True)):
            events = []
            spk = Spk()

            def offer(token, text, voice):
                events.append("speech")
                return decision

            def safecall(path, body=None):
                events.append(path)
                self.assertEqual(path, "/arm")
                self.assertEqual(body["mode"], "explore")
                return self.fake_call(path, body) if body["mode"] == mode else (409, {})

            talk = explore_talk.Talker(speak=spk.speak, on=True, offer=offer, token="fixture", background=False)
            arms = explore_arms.Arms(safecall, on=True, talk=talk)
            arms.active = True
            self.assertEqual(arms.run("phew"), expected_gesture)
            self.assertEqual(events[0], "speech")
            self.assertEqual("/arm" in events, decision)
            self.assertEqual(spk.said, [])
            arms.end()
            self.assertEqual(events.count("speech"), 1)

    def test_late_acceptance_after_explore_ends_cannot_start_the_gesture(self):
        spk = Spk()

        def offer(*_):
            arms.end()
            return True

        talk = explore_talk.Talker(speak=spk.speak, on=True, offer=offer, token="fixture")
        arms = explore_arms.Arms(lambda *_: self.fail("late gesture reached motion-safety"), on=True, talk=talk)
        arms.active = True
        self.assertFalse(arms.run("phew"))
        self.assertEqual(spk.said, [])

if __name__ == "__main__":
    unittest.main()
