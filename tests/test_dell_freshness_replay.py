"""Offline tests for the timing model, with no camera or service imports."""

import json
import unittest

from scripts import replay_dell_freshness as replay


class DellFreshnessReplay(unittest.TestCase):
    def test_reprocessing_the_same_capture_does_not_renew_it(self):
        frame = replay.Frame(5, 0, 0)
        offers = [replay.Offer(t, frame) for t in (0, 340, 680, 1_020)]
        counts = replay.Counter()
        hints = replay.produce(offers, 0, 1_500, 0, "B", False, counts)
        self.assertEqual(counts["duplicates_ignored"], 3)
        self.assertEqual([hint.published for hint in hints], [51])
        reads = list(replay.explorer_reads(hints, 0, 1_500, False))
        self.assertEqual(reads[-1][1], "stale")

    def test_unknown_age_and_exact_one_second_limit(self):
        known = replay.Hint(replay.Frame(1, 40, 0), 60, 75, 81, 81)
        unknown = replay.Hint(replay.Frame(2, 40, None), 60, 75, 81, 81)
        # Server handles the normal 22 ms request 11 ms after it starts.
        boundary = list(replay.explorer_reads([known], 967, 991, False))
        expired = list(replay.explorer_reads([known], 968, 992, False))
        unverified = list(replay.explorer_reads([unknown], 967, 991, False))
        self.assertEqual(boundary, [(967, "usable", 989, True)])
        self.assertEqual(expired, [(968, "stale", 990, True)])
        self.assertEqual(unverified, [(967, "unknown_capture", None, True)])

    def test_historical_spacing_excludes_mode_breaks_and_large_gaps(self):
        rows = [dict(mode="explore", ts=i * 0.34) for i in range(1_800)]
        rows += [
            dict(mode="idle", ts=1_000.0), dict(mode="explore", ts=1_100.0),
            dict(mode="explore", ts=1_101.7), dict(mode="explore", ts=1_200.0),
            dict(mode="explore", ts=1_200.34),
        ]
        offsets = replay.historical_offers(map(json.dumps, rows))
        gaps = [b - a for a, b in zip(offsets, offsets[1:])]
        self.assertEqual(set(gaps), {340, 1_700})
        self.assertTrue(all(0 <= offset < replay.DURATION for offset in offsets))

    def test_nominal_and_stress_have_the_expected_tradeoff(self):
        nominal = replay.compare(replay.NORMAL_OFFERS, False)
        self.assertEqual(set(nominal), {"A", "B"})
        self.assertEqual(nominal["A"]["usable_pct"], nominal["B"]["usable_pct"])
        self.assertLess(nominal["B"]["usable_observation_age_ms"]["p95"],
                        nominal["A"]["usable_observation_age_ms"]["p95"])
        stress = replay.compare(replay.NORMAL_OFFERS, True)
        for policy in stress.values():
            self.assertGreater(policy["counts"]["duplicates_ignored"], 0)
            self.assertGreater(policy["counts"]["missing_samples"], 0)
            self.assertGreater(policy["counts"]["missing_updates"], 0)
            self.assertGreater(policy["reads"]["timeout"], 0)
            self.assertGreater(policy["reads"]["unknown_capture"], 0)
            self.assertEqual(len(policy["first_after_activation"]), 2)
        self.assertLess(stress["A"]["usable_pct"], stress["B"]["usable_pct"])
        self.assertLess(stress["B"]["usable_pct"], stress["C"]["usable_pct"])
        self.assertGreater(stress["C"]["counts"]["diagnostics_coalesced"], 0)
        self.assertEqual(stress["B"]["episode_usable"]["missing_frames"],
                         stress["C"]["episode_usable"]["missing_frames"])
        usable, total = stress["C"]["episode_usable"]["failed_state"]
        self.assertEqual(usable, total)


if __name__ == "__main__":
    unittest.main()
