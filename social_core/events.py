"""Validation for synthetic replay events."""
from __future__ import annotations

from dataclasses import dataclass

from .speech import SpeakerState, valid_time


MODES = ("idle", "explore", "sentry", "follow", "patrol", "roast", "gamepad")
FIELDS = {
    "mode": {"mode"},
    "speaker": {"state"},
    "listening": {"active"},
    "conversation": {"active"},
    "reply": {"text"},
    "obstacle": {"obstacle_id", "confidence", "observed_at"},
    "person_seen": {"person_id", "name", "confidence", "observed_at"},
    "person_left": {"person_id", "observed_at"},
    "stop": set(),
    "estop": set(),
    "estop_cleared": set(),
    "tick": set(),
}


@dataclass(frozen=True)
class Event:
    at: float
    kind: str
    source: str
    event_id: str
    data: dict

    @property
    def observed_at(self):
        return self.data.get("observed_at", self.at)

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict):
            raise ValueError("event must be an object")
        if any(not isinstance(key, str) for key in raw):
            raise ValueError("event field names must be strings")
        kind = raw.get("kind")
        if not isinstance(kind, str) or kind not in FIELDS:
            raise ValueError("unknown or missing event kind")
        at = raw.get("at")
        if not valid_time(at):
            raise ValueError("at must be a finite nonnegative number")
        common = {"at", "kind", "source", "id"}
        extra = raw.keys() - common - FIELDS[kind]
        if extra:
            raise ValueError(f"unexpected fields: {', '.join(sorted(extra))}")
        data = {key: raw[key] for key in FIELDS[kind] if key in raw}

        for field in sorted({"source", "id"} | (FIELDS[kind] & {"obstacle_id", "person_id", "name", "text"})):
            value = raw.get(field)
            limit = 500 if field == "text" else 100
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError(f"{field} must be a nonempty string of at most {limit} characters")
            if field in data:
                data[field] = value.strip()
        if "mode" in FIELDS[kind] and data.get("mode") not in MODES:
            raise ValueError("unknown or missing mode")
        if "state" in FIELDS[kind] and data.get("state") not in tuple(state.value for state in SpeakerState):
            raise ValueError("speaker state must be idle, busy or unknown")
        if "active" in FIELDS[kind] and type(data.get("active")) is not bool:
            raise ValueError("active must be a boolean")
        if "confidence" in FIELDS[kind]:
            confidence = data.get("confidence")
            if not valid_time(confidence) or confidence > 1:
                raise ValueError("confidence must be a number between zero and one")
        observed_at = data.get("observed_at", at)
        if not valid_time(observed_at) or observed_at > at:
            raise ValueError("observed_at must be a finite timestamp at or before at")
        return cls(at, kind, raw["source"].strip(), raw["id"].strip(), data)
