"""The optional trace and offline replay keep gaps and command evidence explicit."""
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "pi"), str(ROOT / "scripts")]
from recovery_trace import RecoveryTrace
from replay_recovery_trace import replay


class RecoveryEvidence(unittest.TestCase):
    def trace(self, capacity=16, bytes_limit=1024):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        trace = RecoveryTrace(Path(tmp.name) / "recovery.jsonl", max_records=capacity,
                              max_bytes=bytes_limit, clock=lambda: 10)
        trace.worker = object()  # Drive side can be exercised without a filesystem worker.
        return trace

    @staticmethod
    def rows(trace):
        return [trace.queue.get_nowait() for _ in range(trace.queue.qsize())]

    def replay(self, rows):
        return replay([StringIO("\n".join(map(json.dumps, rows)))])

    def test_range_and_wheel_provenance(self):
        trace = self.trace()
        trace.begin_session()
        trace.begin_attempt("floor", 1)
        trace.observe("left", {"drive_sent": [100, -100], "sonar_cm": 999, "sonar_age_ms": 30}, (100, -100),
                      {"sample": 1, "age_s": 0.1, "kind": "unknown"}, duplicate=True)
        trace.observe("forward", {"drive_acknowledged": [100, 100], "drive_ack_age_ms": 20,
                                  "sonar_cm": 40, "sonar_age_ms": 901}, (100, 100),
                      {"sample": 2, "age_s": 1.0, "kind": "translation"}, evidence="conflicting_sonar")
        trace.phase_end("left", "unverified")
        trace.finish_attempt("progress_only")
        rows = self.rows(trace)
        self.assertIsNone(rows[2]["acknowledged"])
        self.assertEqual(rows[3]["acknowledged"], (100, 100))
        self.assertEqual(rows[3]["ack_age_ms"], 20)
        report = self.replay(rows)
        counts = report["observation_counts"]
        self.assertEqual(counts["acknowledgement_unknown"], 1)
        self.assertEqual(counts["stale_motion"], 1)
        self.assertEqual(counts["fresh_unknown_motion"], 1)
        self.assertEqual(counts["sonar_no_echo"], 1)
        self.assertEqual(counts["evidence_duplicate"], 1)
        self.assertEqual(counts["evidence_conflicting_sonar"], 1)
        self.assertEqual(report["classified_outcomes"], {"progress_only": 1})

    def test_complete_and_missing_outcomes(self):
        trace = self.trace()
        trace.begin_session()
        trace.begin_attempt("sonar", 1)
        trace.phase_end("reverse", "observed")
        trace.phase_end("left", "observed")
        trace.finish_attempt("verified_recovery")
        trace.end_session()
        rows = self.rows(trace)
        self.assertEqual(self.replay(rows)["classified_outcomes"], {"verified_recovery": 1})
        self.assertEqual(self.replay(rows[:2] + rows[3:])["classified_outcomes"], {"incomplete": 1})
        self.assertEqual(self.replay(rows[:4] + rows[5:])["classified_outcomes"], {"crossed_session_boundary": 1})

    def test_busy_output_drops_without_writing_on_producer(self):
        trace = self.trace(capacity=2)
        trace.begin_session()
        trace.begin_attempt("sonar", 1)
        trace.phase_end("left", "unverified")
        trace.observe("left", {}, (0, 0), None)
        self.assertEqual(trace.dropped, 2)
        self.assertFalse(trace.path.exists())
        old = self.rows(trace)
        trace.finish_attempt("interrupted")
        new = self.rows(trace)
        self.assertEqual(new[0]["dropped"], 2)
        self.assertEqual(self.replay(old + new)["classified_outcomes"], {"incomplete": 1})

    def test_rotation_keeps_only_current_and_one_backup(self):
        trace = self.trace(bytes_limit=130)
        trace.begin_session()
        trace.begin_attempt("sonar", 1)
        for i in range(3):
            trace._write({"sequence": i, "sample": "x" * 70})
        previous = trace.path.with_name("recovery.jsonl.1")
        self.assertEqual({path.name for path in trace.path.parent.iterdir()}, {trace.path.name, previous.name})
        self.assertEqual(json.loads(previous.read_text())["sequence"], 1)
        self.assertEqual(json.loads(trace.path.read_text())["sequence"], 2)
        self.assertEqual(trace.path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
