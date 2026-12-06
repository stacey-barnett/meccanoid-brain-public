import os, re, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "mac"))
import shadow_log  # noqa: E402

LINE = re.compile(r"seen (\S.*?) faces=(\d+) cos_sim=(-?\d+\.\d{3}|None) obs_age_max_s=(\d+\.\d{2})")


class Gate(unittest.TestCase):
    def test_default_off(self):
        self.assertFalse(shadow_log.enabled({}))
        self.assertFalse(shadow_log.enabled({"SENTRY_SHADOW_LOG": "0"}))
        self.assertTrue(shadow_log.enabled({"SENTRY_SHADOW_LOG": "1"}))

    def test_sentry_only_logs_when_enabled(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "mac", "sentry.py")).read()
        self.assertEqual(src.count("shadow_log.seen_line("), 1)
        self.assertRegex(src, r"if SHADOW_LOG:\n\s+line = shadow_log\.seen_line\(")
        # The line is written before the greet decision.
        self.assertLess(src.index("shadow_log.seen_line("), src.index('log.info("greet %s (score %s)'))


class Format(unittest.TestCase):
    def test_known(self):
        line = shadow_log.seen_line("Ann", 1, 0.6123, t_before_look=10.0, now=12.25)
        self.assertEqual(line, "seen Ann faces=1 cos_sim=0.612 obs_age_max_s=3.75")
        self.assertRegex(line, LINE)

    def test_unknown_and_missing_score(self):
        self.assertEqual(shadow_log.seen_line(None, 2, None, 5.0, now=5.5),
                         "seen unknown faces=2 cos_sim=None obs_age_max_s=2.00")

    def test_no_face_no_line(self):
        self.assertIsNone(shadow_log.seen_line(None, 0, None, 1.0, now=2.0))

    def test_age_is_upper_bound(self):
        line = shadow_log.seen_line("Ann", 1, 0.5, 0.0, now=0.0)
        self.assertTrue(line.endswith("obs_age_max_s=%.2f" % shadow_log.FRAME_MAX_AGE_S))


if __name__ == "__main__":
    unittest.main()
