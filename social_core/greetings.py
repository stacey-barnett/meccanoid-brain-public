"""Greeting policy and voice-state mapping shared by Sentry and Social Core."""
from __future__ import annotations

from dataclasses import dataclass, field
from uuid import uuid4


ABSENCE_S = 15
GREETING_COOLDOWN_S = 30
MAX_FRAME_GAP_S = 2
PLAYER_IDLE = ("idle", "paused", "off", "standby")
PLAYER_BUSY = ("playing", "buffering")
SATELLITE_ACTIVE = ("listening", "processing", "responding")
SATELLITE = "assist_satellite.barnett_pi5_voice_assist_satellite"


GREETING_RETRY_S = 8.0
GREETING_RETRY_INTERVAL_S = 1.0
GREETING_MAX_ATTEMPTS = 4


@dataclass(frozen=True)
class Admission:
    outcome: str
    reason: str

    @property
    def accepted(self):
        return self.outcome == "accepted"

    def response(self):
        return {"accepted": self.accepted, "outcome": self.outcome, "reason": self.reason}


@dataclass
class PendingGreeting:
    event: str
    started: float
    id: str = field(default_factory=lambda: uuid4().hex)
    attempts: int = 0
    next_attempt: float = 0.0
    last_frame: bytes | None = None

    def expired(self, now):
        return now - self.started >= GREETING_RETRY_S or self.attempts >= GREETING_MAX_ATTEMPTS

    def record(self, decision, now, frame=None):
        self.attempts += 1
        self.last_frame = frame
        self.next_attempt = now + GREETING_RETRY_INTERVAL_S
        return decision.outcome == "retry" and not self.expired(now)


def greeting_block(already_present, last_attempt, now, cooldown):
    if already_present:
        return "person already present"
    if last_attempt is not None and now - last_attempt < cooldown:
        return "greeting cooldown"
    return None


class ArrivalGreetings:
    """Track sightings by accepted identity for the lifetime of Sentry."""

    def __init__(self):
        self.present = {}
        self.attempts = {}
        self.last_frame = None
        self.seen = {}
        self.presence_event = None
        self.departures = []

    @staticmethod
    def _key(who):
        return who.strip().casefold() if who is not None else None

    def observe(self, who, faces, now):
        """Return whether this frame is a greeting opportunity. None faces means no evidence."""
        self.presence_event = None
        self.departures = []
        if faces is None or (self.last_frame is not None and now - self.last_frame > MAX_FRAME_GAP_S):
            self.present = dict.fromkeys(self.present)
        self.last_frame = now if faces is not None else None
        if faces is None:
            return False

        key = self._key(who)
        # The recognizer identifies only the largest face. Unknown and multi-face
        # frames cannot confirm that another person is missing.
        for person, absent_since in list(self.present.items()):
            if person == key or not (faces == 0 or (faces == 1 and key is not None)):
                self.present[person] = None
            elif absent_since is None:
                self.present[person] = now
            elif now - absent_since >= ABSENCE_S:
                self.departures.append(person)
                del self.present[person]

        already_present = key in self.present
        if key is not None:
            self.present[key] = None
            if not already_present:
                self.presence_event = "return" if key in self.seen else "arrival"
            self.seen.pop(key, None)
            self.seen[key] = None
            if len(self.seen) > 64:
                self.seen.pop(next(iter(self.seen)))
        return faces > 0 and greeting_block(already_present, self.attempts.get(key), now,
                                            GREETING_COOLDOWN_S) is None

    def attempted(self, who, now):
        # A timed-out TTS call may have reached HA. Count attempts to avoid repeats.
        self.attempts[self._key(who)] = now


@dataclass(frozen=True)
class VoiceActivity:
    speaker: str
    listening: bool | None
    conversation: bool | None


def parse_ha_activity(player, satellite):
    """Combine fresh entity reads. Missing or unrecognized fields stay unknown."""
    listening = conversation = None
    if satellite in ("idle", *SATELLITE_ACTIVE):
        listening = satellite == "listening"
        conversation = satellite in SATELLITE_ACTIVE
    speaker = "unknown"
    if player in PLAYER_BUSY or satellite == "responding":
        speaker = "busy"
    elif player in PLAYER_IDLE and satellite == "idle":
        speaker = "idle"
    return VoiceActivity(speaker, listening, conversation)
