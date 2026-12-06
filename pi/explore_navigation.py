"""Bounded Explore steering and movement evidence. No device or network I/O."""
from collections import Counter
import os

COMMIT_S = max(0.0, float(os.environ.get("EXPLORE_COMMIT_S", "0.65")))
STALL_S = max(0.5, float(os.environ.get("EXPLORE_DELL_STALL_S", "2.0")))
MAX_ATTEMPTS = max(1, min(5, int(os.environ.get("EXPLORE_RECOVERY_ATTEMPTS", "3"))))
PROGRESS_S = max(0.25, float(os.environ.get("EXPLORE_PROGRESS_S", "0.6")))
PROGRESS_TIMEOUT_S = max(2.0, float(os.environ.get("EXPLORE_PROGRESS_TIMEOUT_S", "7")))
SETTLE_S = 0.45
MAX_MOTION_AGE_S = 0.9
DELIVERY_TOLERANCE_S = 0.2


def _drive_kind(pair):
    l, r = pair
    if max(abs(l), abs(r)) < 70:
        return None  # zero, expiry or ramp too early to associate with movement
    if l > 0 and r > 0:
        return "forward"
    if l < 0 and r < 0:
        return "reverse"
    return "right" if l > r else "left"


class MotionWindow:
    """Associate unique frame pairs with a local maneuver and reports of drive_sent."""
    def __init__(self, kind, start):
        self.kind, self.start = kind, start
        self.end = None
        self.first_sent = self.last_sent = None
        self.last_sample = self.last_end = self.last_usable = None
        self.first_echo = self.last_echo = None
        self.observed = False
        self.stationary_s = 0.0
        self.evidence = Counter()
        self.last_command = self.last_wheels = None
        self.sonar_context = (None, None)

    def observe(self, state, command, motion, now, state_at):
        sample = self._observe(state, command, motion, now, state_at)
        if sample is not None:
            self.evidence[sample[0]] += 1
        return sample

    def diagnostics(self):
        return {"command": self.last_command, "drive_sent": self.last_wheels,
                "evidence": dict(self.evidence), "stationary_s": round(self.stationary_s, 2),
                "sonar_cm": self.sonar_context[0], "sonar_age_ms": self.sonar_context[1],
                "sonar_first_cm": self.first_echo, "sonar_last_cm": self.last_echo}

    def _observe(self, state, command, motion, now, state_at):
        sent = state.get("drive_sent")
        desired = _drive_kind(command)
        for_phase = desired == self.kind or (self.kind == "forward" and desired in ("left", "right"))
        if (self.end is None and for_phase and not state.get("drive_blocked")
                and isinstance(sent, (list, tuple)) and len(sent) == 2 and _drive_kind(sent) == desired):
            if self.last_sent is None or state_at - self.last_sent > 0.5:
                self.first_sent = state_at
            self.last_sent = state_at
        sonar, age_ms = state.get("sonar_cm"), state.get("sonar_age_ms")
        if self.end is None and for_phase:
            self.last_command, self.last_wheels = command, sent
            self.sonar_context = (sonar, age_ms)
        if self.end is None and sonar is not None and age_ms is not None and 0 < sonar < 999 and 0 <= age_ms <= 800:
            if state_at - age_ms / 1000 >= self.start:
                if self.first_echo is None:
                    self.first_echo = sonar
                self.last_echo = sonar
        if not motion or motion.get("sample") is None or motion["sample"] == self.last_sample:
            return None
        self.last_sample = motion["sample"]
        kind = motion.get("kind")
        age = motion.get("age_s")
        dt = motion.get("dt_s")
        if (not isinstance(age, (float, int)) or not 0 <= age <= MAX_MOTION_AGE_S
                or kind not in ("translation", "turning", "stationary")
                or not isinstance(dt, (float, int)) or not 0.12 <= dt <= 0.8):
            self.last_usable = None
            return "unknown", 0.0

        end = now - age
        midpoint = end - dt / 2
        if midpoint < self.start or (self.end is not None and midpoint > self.end):
            return None
        if self.last_end is not None and end <= self.last_end + 0.01:
            return None
        elapsed = dt if self.last_end is None else min(dt, end - self.last_end)
        self.last_end = self.last_usable = end
        if (self.first_sent is None or self.last_sent is None
                or midpoint < self.first_sent - DELIVERY_TOLERANCE_S
                or midpoint > self.last_sent + DELIVERY_TOLERANCE_S):
            return "unconfirmed_command", 0.0

        agrees = {
            "forward": motion.get("forward") == 1,
            "reverse": motion.get("forward") == -1,
            "left": motion.get("turn") == -1,
            "right": motion.get("turn") == 1,
        }[self.kind]
        if agrees:
            self.observed = True
            return "observed", elapsed
        if kind == "stationary" and abs(self.sonar_delta or 0) < 4:
            self.stationary_s += elapsed
            return "stationary", elapsed
        return ("conflicting_sonar" if kind == "stationary" else "other_motion"), 0.0

    @property
    def sonar_delta(self):
        return None if self.first_echo is None else self.last_echo - self.first_echo

    @property
    def result(self):
        if self.observed:
            return "observed"
        if self.stationary_s >= 0.25:
            return "stationary_under_command"
        if self.first_sent is None:
            return "command_unconfirmed"
        return "unverified"


class Navigation:
    def __init__(self):
        self.side = self.last_turn = None
        self.commit_until = 0.0
        self.command = (0, 0)
        self.forward = self.phase = None
        self.stationary_s = self.progress_s = 0.0
        self.last_forward_sample = None
        self.forward_tick = None
        self.pending_forward_s = 0.0
        self.fallback_forward_s = 0.0
        self.attempts = 0
        self.awaiting_since = None
        self.maneuvers_observed = False
        self.backup_result = None

    def choose_side(self, proposed, now, urgent=False):
        if self.side is None or urgent or now >= self.commit_until:
            if proposed != self.side or now >= self.commit_until:
                self.commit_until = now + COMMIT_S
            self.side = proposed
        return self.side

    def observe_forward(self, state, motion, now, clear, state_at):
        if not clear:
            self.progress_s = 0.0
        if self.forward is None:
            return None
        previous = max(self.forward.start, self.forward_tick or self.forward.start)
        elapsed = max(0.0, min(0.4, now - previous))
        if self.awaiting_since is not None:
            self.pending_forward_s += elapsed
        self.forward_tick = now
        if self.last_forward_sample is not None and now - self.last_forward_sample > 2.0:
            self.stationary_s = self.progress_s = 0.0
        sample = self.forward.observe(state, self.command, motion, now, state_at)
        if self.has_dell_motion(now):
            self.fallback_forward_s = 0.0
        elif self.forward.last_sent == state_at:
            self.fallback_forward_s += elapsed
        if sample is None:
            return None
        kind, dt = sample
        self.last_forward_sample = now
        self.stationary_s = self.stationary_s + dt if kind == "stationary" else 0.0
        self.progress_s = self.progress_s + dt if kind == "observed" and clear else 0.0
        if self.awaiting_since is not None and self.progress_s >= PROGRESS_S:
            result = "confirmed" if self.maneuvers_observed else "progress_only"
            self.attempts = 0
            self.awaiting_since = None
            self.last_turn = None
            self.backup_result = None
            return result
        return None

    def has_dell_motion(self, now):
        end = self.forward.last_usable if self.forward is not None else None
        return end is not None and 0 <= now - end <= MAX_MOTION_AGE_S

    def start_attempt(self, now):
        self.attempts += 1
        self.forward = None
        self.stationary_s = self.progress_s = self.pending_forward_s = self.fallback_forward_s = 0.0
        self.awaiting_since = None
        self.side = None
        self.commit_until = now

    def finish_attempt(self, now, results):
        self.maneuvers_observed = bool(results) and all(result == "observed" for result in results)
        self.awaiting_since = now
