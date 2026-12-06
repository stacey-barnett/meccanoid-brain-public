"""Explore arm moves (pi/explore_arms.py). Offline: a fake motion-safety, a fake clock, no threads started."""
import pathlib, sys, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi"))
import explore_arms, limits

class Fake:
    def __init__(self, status=202):
        self.calls, self.status = [], status

    def __call__(self, path, body=None):
        self.calls.append((path, body))
        return self.status, {"result": {"id": "gesture-fixture"}}


class Clock:
    t = 100.0
    def __call__(self): return self.t

def arms(fake, clock):
    a = explore_arms.Arms(fake, clock=clock, on=True)
    a.active = True; a.last = clock()
    return a

class ExploreArms(unittest.TestCase):
    def test_moves_stay_inside_joint_limits(self):
        for name, kfs in explore_arms.MOVES.items():
            for kf in kfs:
                for j, v in kf.items():
                    lo, hi = limits.ARMS[j][2], limits.ARMS[j][3]
                    self.assertTrue(lo <= v <= hi, "%s %s=%s" % (name, j, v))

    def test_complete_compact_sequence_is_submitted_once(self):
        fake = Fake()
        self.assertTrue(arms(fake, Clock()).run("phew"))
        self.assertEqual(fake.calls, [("/arm", {
            "frames": explore_arms.MOVES["phew"], "mode": "explore", "automatic": True,
        })])
        for frames in explore_arms.MOVES.values():
            self.assertTrue(all(limits.arms_compact(frame) for frame in frames))
            self.assertTrue(all(not {"ls", "rs"}.intersection(frame) for frame in frames))

    def test_refused_or_timed_out_submission_is_never_repeated(self):
        for status in (409, 0):
            fake = Fake(status)
            self.assertFalse(arms(fake, Clock()).run("strut"))
            self.assertEqual([path for path, _ in fake.calls], ["/arm"])

    def test_cooldown_and_one_slot(self):
        c = Clock(); a = arms(Fake(), c)
        self.assertFalse(a.cue("phew"))                  # just ran (last = now)
        c.t += explore_arms.COOLDOWN_S
        self.assertTrue(a.cue("phew"))
        self.assertFalse(a.cue("edge"))                  # one already waiting
        self.assertEqual(a.next_move(), "phew")

    def test_strut_after_quiet_and_nothing_when_idle(self):
        c = Clock(); a = arms(Fake(), c)
        self.assertIsNone(a.next_move())
        c.t += explore_arms.STRUT_S
        self.assertEqual(a.next_move(), "strut")
        a.active = False
        self.assertIsNone(a.next_move())
        self.assertFalse(a.cue("phew"))

    def test_off_switch(self):
        a = explore_arms.Arms(Fake(), clock=Clock(), on=False)
        a.begin()
        self.assertFalse(a.active)
        self.assertFalse(a.cue("phew"))

if __name__ == "__main__":
    unittest.main()
