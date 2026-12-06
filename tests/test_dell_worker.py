"""Exercise the Dell worker with local mocks and no camera or Pi requests."""
from contextlib import ExitStack
import io
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
import depth_steer as ds


class EndLoop(BaseException):
    """Stop the worker at its next sleep without exercising its error handler."""


class Clock:
    localtime = staticmethod(time.localtime)
    strftime = staticmethod(time.strftime)
    epoch = 1_800_000_000

    def __init__(self):
        self.elapsed = 0.0
        self.sleeps = []
        self.cycles = 1

    def time(self):
        return self.epoch + self.elapsed

    def monotonic(self):
        return 100 + self.elapsed

    def sleep(self, delay):
        self.sleeps.append(delay)
        if len(self.sleeps) == self.cycles:
            raise EndLoop
        self.elapsed += delay


class DellWorker(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.patch = lambda target, name, **kwargs: stack.enter_context(mock.patch.object(target, name, **kwargs))
        self.clock = Clock()
        self.patch(ds, "time", new=self.clock)
        self.patch(ds, "ACTIVE", new=[True])
        self.patch(ds, "FLOOR", new={"left": None, "center": None, "right": None, "ts": 0.0})
        self.patch(ds, "H", new={"dir": "right", "hz": 5.0})
        self.patch(ds, "VIEW", new={"jpg": None, "ts": 0.0})
        self.patch(ds, "DELL_VIEW", new={"jpg": None, "ts": 0.0})
        self.patch(ds, "VIEW_ON", new=True)
        self.patch(ds, "DELL_TIMING", new=False)
        self.patch(ds, "DELL_MOTION", new=[None])
        self.patch(ds, "DELL_MOTION_FRAMES", new=ds.deque(maxlen=1))
        self.patch(ds, "DELL_MOTION_READY", new=mock.Mock())
        self.patch(ds.dm, "ENABLED", new=True)
        self.patch(ds, "DELL_HZ", new=4)
        self.patch(ds, "DELL_SAVE_S", new=3)
        self.patch(ds, "DELL_LOG", new="dell_floor.jsonl")
        self.patch(ds, "DELL_SNAPS", new="dell_floor")
        self.logger = self.patch(ds, "log")
        self.model = mock.Mock(dev="mock", return_value="inverse depth")
        self.patch(ds, "load_model", return_value=self.model)
        self.read_dell_frame = ds._dell_frame
        self.frame = self.patch(ds, "_dell_frame", return_value=(mock.sentinel.frame, None))
        self.state = self.patch(ds, "_state", return_value={"mode": "explore", "sonar_cm": 70, "drive_sent": [110, 110]})
        self.classify = self.patch(ds.df, "hint", side_effect=lambda *_: self.hint())
        self.overlay = self.patch(ds.df, "overlay", return_value=mock.sentinel.overlay)
        self.patch(ds.cv2, "imencode", return_value=(True, SimpleNamespace(tobytes=lambda: b"jpeg")))
        self.patch(ds.os, "makedirs")
        self.prune = self.patch(ds, "_keep_snaps")
        self.files = self.patch(ds, "open", create=True, new=mock.mock_open())

    @staticmethod
    def hint(**values):
        return {
            "left": "wood", "center": "wood", "right": "carpet",
            "wood_frac": {"right": 0.15}, "conf": {"right": 0.9}, "glare_frac": {"right": 0.1},
            "near": {"right": "carpet"}, "clear": {"center": 0.5},
            "near_cm": {"center": 40.0}, "blocked": {"center": True},
            "range_state": {"left": "unknown", "center": "edge", "right": "open"},
            "blind_cm": 26.7, "wheel_floor": {"right": {"label": "carpet", "conf": 0.9}},
            "_free": mock.sentinel.free_profile, **values,
        }

    def read_hint(self, path="/floor_hint"):
        handler = SimpleNamespace(
            path=path, send_response=mock.Mock(), send_header=mock.Mock(),
            end_headers=mock.Mock(), wfile=io.BytesIO(),
        )
        ds.Hd.do_GET(handler)
        handler.send_response.assert_called_once_with(200)
        return json.loads(handler.wfile.getvalue())

    def run_worker(self):
        with self.assertRaises(EndLoop):
            ds.dell_worker()

    def test_completed_hint_is_visible_during_slow_state_read(self):
        expected = self.hint()
        del expected["_free"]
        expected.update(raw={"left": "wood", "center": "wood", "right": "carpet"},
                        source="dell", floor_v=2, ts=self.clock.epoch)

        def slow_state():
            self.assertEqual(self.read_hint(), dict(expected, age_s=0.0))
            self.clock.elapsed += 0.7
            self.assertEqual(self.read_hint("/floor_hint_dell"), dict(expected, age_s=0.7))
            return {"mode": "explore", "sonar_cm": 70, "drive_sent": [110, 110]}

        self.state.side_effect = slow_state
        self.run_worker()
        self.model.assert_called_once_with(mock.sentinel.frame)
        self.classify.assert_called_once_with(mock.sentinel.frame, "inverse depth")
        overlay_frame, overlay_hint = self.overlay.call_args.args
        self.assertIs(overlay_frame, mock.sentinel.frame)
        self.assertIs(overlay_hint["_free"], mock.sentinel.free_profile)
        self.assertEqual(ds.VIEW, {"jpg": b"jpeg", "ts": self.clock.epoch})
        self.prune.assert_called_once_with("dell_floor", ds.DELL_KEEP)
        row, image = [call.args[0] for call in self.files().write.call_args_list]
        self.assertEqual(json.loads(row), ds.dell_row(overlay_hint, ds.H,
                         {"mode": "explore", "sonar_cm": 70, "drive_sent": [110, 110]}, self.clock.epoch))
        self.assertEqual(image, b"jpeg")
        self.assertFalse(any(call.args[0].startswith("dell timing") for call in self.logger.info.call_args_list))

    def test_motion_mailbox_follows_publication_and_has_independent_age(self):
        self.frame.return_value = (mock.sentinel.frame, self.clock.monotonic())
        received = self.clock.monotonic()

        def published_during_enqueue():
            hint = self.read_hint()
            self.assertEqual(hint["ts"], self.clock.epoch)
            self.assertNotIn("motion", hint)
            self.assertEqual(ds.DELL_MOTION_FRAMES[-1], (mock.sentinel.frame, mock.sentinel.free_profile, received))

        ds.DELL_MOTION_READY.set.side_effect = published_during_enqueue
        self.run_worker()
        ds.DELL_MOTION[0] = (received, {"kind": "turning", "turn": 1})
        self.clock.elapsed += 0.2
        hint = self.read_hint()
        self.assertGreater(hint["motion"]["age_s"], 0)
        self.assertEqual(hint["motion"]["sample"], received)

    def test_diagnostic_failures_leave_the_completed_hint_available(self):
        for diagnostic in (self.state, self.files, self.overlay):
            with self.subTest(diagnostic=diagnostic):
                ds.FLOOR["ts"] = 0.0
                self.clock.sleeps.clear()
                diagnostic.side_effect = OSError("diagnostic failed")
                try:
                    self.run_worker()
                finally:
                    diagnostic.side_effect = None
                hint = self.read_hint()
                self.assertEqual(hint["ts"], self.clock.epoch)
                self.assertEqual(hint["near_cm"], {"center": 40.0})
                self.assertEqual(self.clock.sleeps, [1.0])

    def test_failed_inference_leaves_previous_timestamp_and_fields(self):
        ds.FLOOR.update(left="rug", ts=self.clock.epoch - 2)
        old = self.read_hint()
        self.model.side_effect = RuntimeError("inference failed")
        self.run_worker()
        self.assertEqual(self.read_hint(), old)
        self.classify.assert_not_called()
        self.state.assert_not_called()
        self.files.assert_not_called()

    def test_timing_keeps_receipt_classification_publication_and_interval_distinct(self):
        ds.DELL_TIMING = True
        self.clock.cycles = 2

        def advance(seconds, result):
            self.clock.elapsed += seconds
            return result

        fetch = self.patch(ds.urllib.request, "urlopen", return_value=SimpleNamespace(
            read=lambda: advance(0.010, b"jpeg")))
        self.patch(ds.cv2, "imdecode", side_effect=lambda *_: advance(0.005, mock.sentinel.frame))
        self.frame.side_effect = self.read_dell_frame
        self.model.side_effect = lambda *_: advance(0.020, "inverse depth")
        self.classify.side_effect = lambda *_: advance(0.010, self.hint())
        vote = ds.fh.Vote()
        voted_at = []
        def timed_vote(hint, timestamp):
            voted_at.append(timestamp)
            self.clock.elapsed += 0.005
            return vote.update(hint, timestamp)
        self.patch(ds.fh, "Vote", return_value=SimpleNamespace(update=timed_vote))
        floor_lock = mock.MagicMock()
        floor_lock.__enter__.side_effect = lambda: advance(0.002, None)
        self.patch(ds, "FL", new=floor_lock)
        self.state.side_effect = lambda: advance(0.090, {})
        self.run_worker()

        self.assertEqual(fetch.call_args_list, [mock.call(ds.DELL_URL, timeout=2)] * 2)
        self.assertEqual(voted_at, [self.clock.epoch + 0.045, self.clock.epoch + 0.295])
        self.assertEqual(ds.FLOOR["ts"], voted_at[-1])
        timing = [call.args for call in self.logger.info.call_args_list if call.args[0].startswith("dell timing")]
        self.assertEqual(len(timing), 2)
        first, second = [fmt % tuple(args) for fmt, *args in timing]
        self.assertIn("receipt_at=10.0 classified_at=50.0 published_at=52.0", first)
        self.assertIn("retrieve_decode=15.0 inference=20.0 classify_vote=15.0 publish=2.0", first)
        self.assertIn("state=90.0 jsonl=0.0 overlay_files=0.0 cycle=142.0 interval=-", first)
        self.assertIn("interval=250.0", second)


if __name__ == "__main__":
    unittest.main()
