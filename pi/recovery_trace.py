"""Opt-in, bounded recovery diagnostics. The producer only offers sanitized records."""
import json
import logging
import math
import os
from pathlib import Path
from queue import Full, Queue
from threading import Thread
import time
import uuid

LOG = logging.getLogger(__name__)
CAUSES = ("camera", "floor", "stall", "blind", "sonar", "unverified")
PHASES = ("reverse", "left", "right", "forward")
PHASE_RESULTS = ("observed", "unverified", "stationary_under_command", "command_unconfirmed",
                 "conflicting_hazards", "interrupted")
OUTCOMES = ("verified_recovery", "progress_only", "exhausted", "interrupted", "control_unavailable", "superseded")


def scalar(value):
    try:
        return value if type(value) in (float, int) and math.isfinite(value) else None
    except OverflowError:
        return None


def pair(value):
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(scalar(wheel) is not None for wheel in value):
        return tuple(value)
    return None


class RecoveryTrace:
    def __init__(self, path, *, enabled=False, max_records=64, max_bytes=1024 * 1024, clock=time.monotonic):
        self.path = Path(path)
        self.clock = clock
        self.enabled = enabled
        self.max_bytes = max_bytes
        self.queue = Queue(maxsize=max_records)
        self.worker = None
        self.session = self.attempt = None
        self.sequence = self.dropped = self.write_errors = 0

    def start(self):
        if self.enabled and self.worker is None:
            self.worker = Thread(target=self._run, name="recovery-trace", daemon=True)
            self.worker.start()

    def begin_session(self):
        if self.worker is not None:
            self.session = uuid.uuid4().hex
            self.attempt = None
            self._record("session_start")

    def begin_attempt(self, cause, number):
        if self.session is None:
            return
        self.finish_attempt("superseded")
        self.attempt = uuid.uuid4().hex
        self._record("attempt_start", cause=cause if cause in CAUSES else "unknown", attempt_number=number)

    def observe(self, phase, state, commanded, motion, *, evidence=None, duplicate=False):
        if self.attempt is None:
            return
        motion = motion or {}
        sonar, age_ms = scalar(state.get("sonar_cm")), scalar(state.get("sonar_age_ms"))
        if sonar is None or sonar <= 0 or age_ms is None:
            sonar_status = "unknown"
        elif not 0 <= age_ms <= 800:
            sonar_status = "stale"
        else:
            sonar_status = "no_echo" if sonar >= 999 else "valid"
        acknowledgement = pair(state.get("drive_acknowledged"))
        self._record(
            "observation", phase=phase if phase in PHASES else "unknown",
            requested=pair(state.get("drive_requested")) or pair(commanded),
            acknowledged=acknowledgement,
            ack_age_ms=scalar(state.get("drive_ack_age_ms")) if acknowledgement is not None else None,
            legacy_wheel_command=pair(state.get("drive_sent")) if "drive_acknowledged" not in state else None,
            motion_sample=scalar(motion.get("sample")), motion_age_s=scalar(motion.get("age_s")),
            motion_kind=motion["kind"] if motion.get("kind") in ("translation", "turning", "stationary") else "unknown",
            tracks=scalar(motion.get("tracks")),
            evidence="duplicate" if duplicate else evidence if evidence in (
                "observed", "unknown", "stationary", "unconfirmed_command", "conflicting_sonar", "other_motion") else None,
            sonar_cm=sonar, sonar_age_ms=age_ms, sonar_status=sonar_status,
            arm_travel_blocked=state.get("arm_travel_blocked") if type(state.get("arm_travel_blocked")) is bool else None,
        )

    def phase_end(self, phase, outcome):
        if self.attempt is not None:
            self._record("phase_end", phase=phase if phase in PHASES else "unknown",
                         outcome=outcome if outcome in PHASE_RESULTS else "interrupted")

    def finish_attempt(self, outcome):
        if self.attempt is not None:
            self._record("attempt_end", outcome=outcome if outcome in OUTCOMES else "interrupted")
            self.attempt = None

    def end_session(self, outcome="interrupted"):
        if self.session is None:
            return
        self.finish_attempt(outcome)
        self._record("session_end")
        self.session = None

    def _record(self, kind, **fields):
        self.sequence += 1
        row = {"schema": 1, "session": self.session, "attempt": self.attempt, "seq": self.sequence,
               "monotonic_s": round(self.clock(), 6), "kind": kind, "dropped": self.dropped, **fields}
        try:
            self.queue.put_nowait(row)
        except Full:
            self.dropped += 1

    def _run(self):
        while True:
            row = self.queue.get()
            try:
                self._write({**row, "write_errors": self.write_errors})
            except OSError:
                if self.write_errors == 0:
                    LOG.warning("Recovery trace write failed")
                self.write_errors += 1

    def _write(self, row):
        payload = (json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n").encode()
        if len(payload) > self.max_bytes:
            raise OSError("record exceeds recovery trace bound")
        if self.path.exists() and self.path.stat().st_size + len(payload) > self.max_bytes:
            self.path.replace(self.path.with_name(self.path.name + ".1"))
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "ab") as output:
            output.write(payload)
