"""S01/S02/S04 deterministic regression tests. Fake serial, no service startup or hardware."""
from collections import deque
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
import safety


class Clock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    monotonic = time

    def sleep(self, seconds):
        self.now += seconds


class SerialSink:
    def __init__(self, replies=(), *, before_write=None):
        self.timeout = 0.05
        self.writes = []
        self.replies = deque(replies)
        self.before_write = before_write
        self.message = b""

    def reset_input_buffer(self):
        self.message = b""

    def write(self, value):
        command = value.decode().strip()
        self.writes.append(command)
        if self.before_write:
            self.before_write(command)
        default = b"C 11111\n" if command == "C" else b"S 120\n" if command == "S" else b"OK\n"
        self.message = self.replies.popleft() if self.replies else default
        return len(value)

    @property
    def in_waiting(self):
        return len(self.message)

    def read(self, size):
        value, self.message = self.message[:size], self.message[size:]
        return value


class TimedSerial(SerialSink):
    def __init__(self, clock, transactions):
        super().__init__()
        self.clock = clock
        self.transactions = deque(transactions)
        self.incoming = bytearray()
        self.pending = []

    def _deliver(self):
        while self.pending and self.pending[0][0] <= self.clock.now:
            self.incoming.extend(self.pending.pop(0)[1])

    @property
    def in_waiting(self):
        self._deliver()
        return len(self.incoming)

    def reset_input_buffer(self):
        self._deliver()
        self.incoming.clear()

    def write(self, raw):
        command = raw.decode().strip()
        expected, frames = self.transactions.popleft()
        if command != expected:
            raise AssertionError((command, expected))
        self.writes.append(command)
        for delay, data in frames:
            self.pending.append((self.clock.now + delay, data))
        self.pending.sort(key=lambda item: item[0])
        return len(raw)

    def read(self, size):
        self._deliver()
        if len(self.incoming) < size:
            deadline = self.clock.now + self.timeout
            while self.pending and self.pending[0][0] <= deadline and len(self.incoming) < size:
                self.clock.now = self.pending[0][0]
                self._deliver()
            if len(self.incoming) < size:
                self.clock.now = deadline
        value = bytes(self.incoming[:size])
        del self.incoming[:size]
        return value


class PortGate:
    """Pause one selected caller at port admission while other calls can finish."""
    def __init__(self):
        self.lock = threading.Lock()
        self.waiting = threading.Event()
        self.release = threading.Event()

    def __enter__(self):
        if threading.current_thread().name == "selected":
            self.waiting.set()
            if not self.release.wait(2):
                raise AssertionError("test never released the selected caller")
        self.lock.acquire()

    def __exit__(self, *_):
        self.lock.release()


def nano_for(serial, lock=None):
    nano = safety.Nano.__new__(safety.Nano)
    nano.s, nano.lk, nano.events = serial, lock or threading.Lock(), []
    nano._sonar_tail = b""
    return nano


class SafetyTransport(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        for mock in (patch.object(safety, "time", self.clock),
                     patch.dict(safety.CFG, {"RAMP_UP_S": "0.25", "RAMP_DOWN_S": "0.10",
                                            "RAMP_STEP_S": "0.025", "RAMP_START": "90"})):
            mock.start()
            self.addCleanup(mock.stop)

    def active(self, nano, **kwargs):
        state = safety.Safety(nano, **kwargs)
        state.state, state.armed, state.mode = "ACTIVE", True, "explore"
        state.mode_until = self.clock.now + 30
        state.hb_last, state.hb_streak = self.clock.now, 3
        self.assertTrue(state.request_drive(150, 150, 400)[0])
        state.voice_move = "forward"
        return state

    def worker(self, fn, name="selected"):
        failures = []

        def run():
            try:
                fn()
            except BaseException as error:
                failures.append(error)

        thread = threading.Thread(target=run, name=name, daemon=True)
        thread.start()
        return thread, failures

    def join(self, worker):
        thread, failures = worker
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [])

    def test_s01_each_injected_serial_failure_finalizes_requested_stop(self):
        for target in ("SAFE_IDLE", "ESTOP"):
            for failed_write in (1, 2, 3, 4):  # ramp, first zero, second zero and X
                with self.subTest(target=target, failed_write=failed_write):
                    def fail_one(_):
                        if len(serial.writes) == failed_write:
                            raise OSError("fixture failure")

                    serial = SerialSink(before_write=fail_one)
                    state = self.active(nano_for(serial))
                    state.sent_drive = (255, 255)
                    # One successful ramp sample before the zero writes.
                    original = self.clock.sleep
                    self.clock.sleep = lambda _: original(0.11)
                    try:
                        state.trip("test stop", target)
                    finally:
                        self.clock.sleep = original
                    self.assertEqual((state.state, state.armed, state.mode, state.voice_move),
                                     (target, False, "idle", ""))
                    self.assertFalse(state.stopping)
                    self.assertEqual(serial.writes[-3:], ["D 0 0", "X", "L 7 0 0"])
                    self.assertEqual(state.snapshot()["wheel_state"], "unknown")
                    self.assertFalse(state.stop_result()["ok"])

    def test_s02_pending_wheel_write_is_rejected_after_stop(self):
        serial, gate = SerialSink(), PortGate()
        state = self.active(nano_for(serial, gate))
        selected = self.worker(state.drive_tick)
        try:
            self.assertTrue(gate.waiting.wait(2))
            state.trip("operator STOP")
            self.assertEqual((state.state, state.armed, state.mode), ("SAFE_IDLE", False, "idle"))
            completed = list(serial.writes)
        finally:
            gate.release.set()
            self.join(selected)
        self.assertEqual(serial.writes, completed)
        self.assertEqual(state.snapshot()["drive_acknowledged"], (0, 0))

    def test_mode_target_floor_heartbeat_and_expiration_invalidate_waiting_drive(self):
        def expire_drive(_):
            self.clock.sleep(0.4)

        def expire_heartbeat(state):
            state.hb_last -= 6

        for change in (lambda s: s.set_mode("follow", 10, "fixture"),
                       lambda s: s.request_drive(-150, -150, 400),
                       lambda s: s.set_floor(0.01),
                       expire_drive, expire_heartbeat):
            with self.subTest(change=change):
                serial, gate = SerialSink(), PortGate()
                state = self.active(nano_for(serial, gate))
                selected = self.worker(state.drive_tick)
                try:
                    self.assertTrue(gate.waiting.wait(2))
                    change(state)
                finally:
                    gate.release.set()
                    self.join(selected)
                self.assertEqual(serial.writes, [])

    def test_estop_wins_over_an_overlapping_stop_in_either_order(self):
        for first, second in (("SAFE_IDLE", "ESTOP"), ("ESTOP", "SAFE_IDLE")):
            with self.subTest(first=first, second=second):
                serial, gate = SerialSink(), PortGate()
                state = self.active(nano_for(serial, gate))
                state.sent_drive = (255, 255)
                selected = self.worker(lambda: state.trip("first stop", first))
                try:
                    self.assertTrue(gate.waiting.wait(2))
                    self.assertFalse(state.go()[0])
                    self.assertFalse(state.set_mode("explore", 20, "fixture")[0])
                    state.trip("second stop", second)
                    self.assertEqual(state.state, "ESTOP")
                    self.assertTrue(state.stopping)
                finally:
                    gate.release.set()
                    self.join(selected)
                self.assertEqual(state.state, "ESTOP")
                self.assertFalse(state.stopping)
                self.assertTrue(all(not cmd.startswith("D ") or cmd == "D 0 0" for cmd in serial.writes))
                # Historical healthy-heartbeat mode re-arm still exists after the trips.
                self.assertTrue(state.set_mode("sentry", 10, "fixture")[0])

    def test_late_heartbeat_trip_cannot_override_estop(self):
        state = self.active(nano_for(SerialSink()))
        state.trip("operator ESTOP", "ESTOP")
        state.trip("heartbeat", preserve_estop=True)
        self.assertEqual(state.state, "ESTOP")

    def test_unexpected_wheel_reply_latches_and_only_explicit_recovery_unlocks(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "fault"
            serial = SerialSink([b"ERR\n"])
            state = self.active(nano_for(serial), transport_marker=marker)
            self.assertEqual(state.snapshot()["drive_requested"], (150, 150))
            state.drive_tick()
            self.assertTrue(marker.exists())
            self.assertEqual(state.snapshot()["transport_fault"], "D:unexpected_reply")
            self.assertIsNone(state.snapshot()["drive_acknowledged"])
            self.assertIsNone(state.snapshot()["drive_sent"])
            self.assertFalse(state.request_drive(150, 150, 200)[0])
            self.assertFalse(state.set_mode("explore", 20, "fixture")[0])
            self.assertFalse(state.go()[0])
            self.assertFalse(state.arm_allowed())
            self.assertTrue(safety.Safety(nano_for(SerialSink()), transport_marker=marker).transport_fault)
            state.hb_streak = 2
            self.assertFalse(state.recover_transport()[0])
            state.hb_streak = 3
            serial.replies.append(b"OK\n")  # A late generic reply cannot stand in for the typed probe.
            self.assertFalse(state.recover_transport()[0])
            self.assertTrue(marker.exists())
            self.assertTrue(state.recover_transport()[0])
            self.assertEqual(serial.writes[-3:], ["C", "D 0 0", "X"])
            self.assertFalse(marker.exists())
            self.assertEqual((state.state, state.armed, state.mode), ("SAFE_IDLE", False, "idle"))
            self.assertEqual(state.snapshot()["drive_acknowledged"], (0, 0))
            self.assertFalse(state.request_drive(150, 150, 200)[0])

    def test_missing_reply_is_fault_even_when_later_stop_replies_ok(self):
        serial = SerialSink([b""])
        nano = nano_for(serial)
        original_read = serial.read

        def read(size):
            if not serial.in_waiting:
                self.clock.sleep(serial.timeout)
            return original_read(size)

        serial.read = read
        state = self.active(nano)
        state.drive_tick()
        self.assertEqual(state.transport_fault, "D:missing_reply")
        self.assertEqual(state.snapshot()["wheel_state"], "unknown")
        self.assertIn("X", serial.writes)

    def test_valid_no_echo_and_missing_range_do_not_latch_transport(self):
        serial = TimedSerial(self.clock, [
            ("S", [(0.055, b"S 999\n")]), ("S", [(0.04, b"S 0\n")]),
            ("S", [(0.12, b"S 1"), (0.18, b"2\n")]), ("C", [(0.06, b"C 11111\n")]),
        ])
        state = self.active(nano_for(serial))
        state.poll_sonar()
        self.assertEqual(state.sonar_cm, 999)  # Preserve the firmware's existing no-echo sentinel.
        state.poll_sonar()
        self.assertIsNone(state.sonar_cm)
        state.poll_sonar()
        self.assertIsNone(state.sonar_cm)
        self.assertIsNone(state.transport_fault)
        self.assertTrue(state.armed)
        self.assertEqual(serial.writes, ["S", "S", "S", "C"])
        self.assertEqual(serial.timeout, 0.05)

    def test_silent_sonar_and_probe_latch_genuine_transport_loss(self):
        serial = TimedSerial(self.clock, [("S", []), ("C", [])])
        state = self.active(nano_for(serial))
        state.poll_sonar()
        self.assertEqual(state.transport_fault, "C:missing_reply")
        self.assertFalse(state.armed)

    def test_stop_accepts_split_ramp_reply_delayed_by_sonar_work(self):
        serial = TimedSerial(self.clock, [
            ("D 191 191", [(0.054, b"O"), (0.060, b"K\n")]),
            ("D 0 0", [(0.04, b"OK\n")]), ("D 0 0", [(0.035, b"OK\n")]),
            ("X", [(0.03, b"OK\n")]), ("L 7 0 0", [(0.02, b"OK\n")]),
        ])
        state = self.active(nano_for(serial))
        state.sent_drive = (255, 255)
        self.assertTrue(state.trip("operator STOP")["wheel_stop_acknowledged"])
        self.assertEqual(serial.writes[1:], ["D 0 0", "D 0 0", "X", "L 7 0 0"])
        self.assertIsNone(state.transport_fault)
        self.assertEqual(serial.timeout, 0.05)

    def test_timed_out_ramp_ack_cannot_confirm_subsequent_zero(self):
        serial = TimedSerial(self.clock, [
            ("D 191 191", [(0.095, b"OK\n")]),
            ("D 0 0", []), ("D 0 0", [(0.038, b"OK\n")]),
            ("X", [(0.035, b"OK\n")]), ("L 7 0 0", [(0.032, b"OK\n")]),
        ])
        state = self.active(nano_for(serial))
        state.sent_drive = (255, 255)
        result = state.trip("operator STOP")
        self.assertEqual(result["state"], "SAFE_IDLE")
        self.assertFalse(result["wheel_stop_acknowledged"])
        self.assertEqual(state.transport_fault, "D:missing_reply")
        self.assertEqual(serial.writes[1:], ["D 0 0", "D 0 0", "X", "L 7 0 0"])
        self.assertIsNone(state.snapshot()["drive_acknowledged"])

    def test_unsolicited_events_cannot_count_as_acknowledgement(self):
        serial = SerialSink([b"SONARSTOP\nS 20\nOK\n"])
        state = self.active(nano_for(serial))
        state.drive_tick()
        self.assertIsNone(state.transport_fault)
        self.assertEqual(state.snapshot()["drive_acknowledged"], (90, 90))
        self.assertEqual(state.n.events[0][1], "SONARSTOP")

    def test_http_stop_reports_unknown_and_recovery_requires_authentication(self):
        state = self.active(nano_for(SerialSink([b"ERR\n"])))
        request = Mock(path="/stop", client_address=("127.0.0.1", 1))
        request.authed.return_value = False
        with patch.object(safety, "S", state):
            safety.H._post(request)
            status, body = request.reply.call_args.args
            self.assertEqual(status, 503)
            self.assertTrue(body["logical_stop"])
            self.assertFalse(body["wheel_stop_acknowledged"])
            request.authed.assert_not_called()
            request.path = "/transport/recover"
            safety.H._post(request)
            self.assertEqual(request.reply.call_args.args[0], 401)
            self.assertTrue(state.transport_fault)
            request.authed.return_value = True
            request.body.return_value = {}
            safety.H._post(request)
            self.assertEqual(request.reply.call_args.args[0], 200)
            self.assertFalse(state.armed)

    def test_stale_ramp_is_skipped_after_serial_contention(self):
        serial, gate = SerialSink(), PortGate()
        state = self.active(nano_for(serial, gate))
        state.sent_drive = (255, 255)
        selected = self.worker(lambda: state.trip("contended stop"))
        try:
            self.assertTrue(gate.waiting.wait(2))
            self.clock.sleep(0.3)
        finally:
            gate.release.set()
            self.join(selected)
        self.assertEqual(serial.writes, ["D 0 0", "D 0 0", "X", "L 7 0 0"])

    def test_ack_time_does_not_delay_keepalive_schedule(self):
        serial = SerialSink()
        read = serial.read

        def delayed_read(size):
            self.clock.sleep(0.05)
            return read(size)

        serial.read = delayed_read
        state = self.active(nano_for(serial))
        state.sent_drive = (150, 150)
        state.drive_tick()
        self.assertAlmostEqual(state.drive_ack_t - state.sent_t, 0.05)
        self.clock.sleep(0.15)
        state.drive_tick()
        self.assertEqual(serial.writes, ["D 150 150", "D 150 150"])

    def test_trip_logical_state_is_visible_while_in_flight_port_io_blocks(self):
        entered, release = threading.Event(), threading.Event()

        def pause_io(command):
            if command == "S":
                entered.set()
                if not release.wait(2):
                    raise AssertionError("test never released sonar I/O")

        serial = SerialSink(before_write=pause_io)
        state = self.active(nano_for(serial))
        sonar = self.worker(state.poll_sonar, "sonar")
        stopped = threading.Event()
        original = state._disarm

        def observe(*args):
            original(*args)
            stopped.set()

        with patch.object(state, "_disarm", side_effect=observe):
            trip = None
            try:
                self.assertTrue(entered.wait(2))
                trip = self.worker(lambda: state.trip("operator STOP"), "stop")
                self.assertTrue(stopped.wait(2))
                self.assertEqual(state.snapshot()["state"], "SAFE_IDLE")
                self.assertTrue(state.stopping)
                self.assertEqual(serial.writes, ["S"])
            finally:
                release.set()
                self.join(sonar)
                if trip is not None:
                    self.join(trip)
        self.assertTrue(state.stop_result()["wheel_stop_acknowledged"])


if __name__ == "__main__":
    unittest.main()
