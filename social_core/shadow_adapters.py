"""Parse explicit offline records into allowlisted, text-free observations."""
from __future__ import annotations

import ast
from dataclasses import dataclass, replace
from datetime import datetime
import re

from .events import MODES
from .greetings import (PLAYER_BUSY, PLAYER_IDLE, SATELLITE_ACTIVE, VoiceActivity,
                        parse_ha_activity)
from .speech import SpeakerState, valid_time


LOG_PRODUCERS = ("sentry", "assist", "explore_talk", "flight_watch")
PRODUCERS = ("pi_state", "simulation", *LOG_PRODUCERS)
MAX_RECORD_CHARS = 4096
LOG_LINE = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) (?:INFO|WARNING|ERROR|DEBUG|CRITICAL) (.+)")
SENTRY_SEEN = re.compile(
    r"seen (.+?) faces=([0-9]+) cos_sim=(-?[0-9]+(?:\.[0-9]+)?|None) "
    r"obs_age_max_s=([0-9]+(?:\.[0-9]+)?)"
)
ATTEMPTS = {
    "sentry": (
        (r"greet (?P<person>.+?) \(score (?:[0-9.eE+-]+|None)\): (?P<ok>True|False)", "greet_known"),
        (r"greet (?P<person>unknown): (?P<ok>True|False)", "greet_unknown"),
        (r"joke: (?P<text>.+) -> (?P<ok>True|False)", "sentry_joke"),
        (r"roast opener: (?P<text>.+) -> (?P<ok>True|False)", "roast_opener"),
        (r"roast heckle: (?P<text>.+) -> (?P<ok>True|False)", "roast_heckle"),
        (r"roast (?P<person>.+?) #\d+ \([^()]+\): (?P<text>.+) -> (?P<ok>True|False)", "roast"),
        (r"explore joke: (?P<text>.+) -> (?P<ok>True|False)", "explore_joke"),
        (r"explore quip \(\d+\.\d+s\): (?P<text>.+) -> (?P<ok>True|False)", "explore_quip"),
        (r"explore quip skipped \(\d+\.\d+s, (?:no line|busy or mode ended)\)", "explore_quip"),
    ),
    "explore_talk": (
        (r"talk (?P<cue>start|phew|edge|strut|end): (?P<text>.+) -> (?P<ok>True|False)", "explore_talk"),
        (r"talk (?P<cue>start|phew|edge|strut|end) skipped: speaker busy", "explore_talk"),
        (r"talk (?P<cue>start|phew|edge|strut|end) failed \([A-Za-z_][A-Za-z_0-9]*\)", "explore_talk_failure"),
    ),
    "flight_watch": (
        (r"announce ~?[0-9a-fA-F]{6}: (?P<text>.+) -> (?P<ok>True|False)", "flight_announcement"),
    ),
}
ATTEMPTS = {producer: tuple((re.compile(pattern), kind) for pattern, kind in patterns)
            for producer, patterns in ATTEMPTS.items()}
SPEECH_PREFIXES = {
    "sentry": ("greet ", "joke:", "roast opener:", "roast heckle:", "explore joke:",
               "explore quip (", "explore quip skipped"),
    "assist": ("cid=",),
    "explore_talk": ("talk ",),
    "flight_watch": ("announce ",),
}


@dataclass(frozen=True)
class Signal:
    kind: str
    source_time: str | None = None
    char_count: int | None = None
    person_token: str | None = None
    outcome: str | None = None
    cue: str | None = None
    value: str | bool | None = None
    confidence: float | None = None
    faces: int | None = None
    cos_sim: float | None = None
    obs_age_max_s: float | None = None


@dataclass(frozen=True)
class ModeSample:
    mode: str
    state: str
    run_s_left: float
    trip: str | None


class PersonTokens:
    """Names are held only by this run's adapter and never enter an event."""

    def __init__(self):
        self._known = {}
        self._unknown = 0

    def get(self, name):
        if name is None:
            self._unknown += 1
            return f"u{self._unknown}"
        return self._known.setdefault(name.strip().casefold(), f"p{len(self._known) + 1}")


def parse_log(producer, line, people, *, sentry_trial=False):
    if not isinstance(line, str) or len(line) > MAX_RECORD_CHARS:
        raise ValueError("malformed_log_line")
    match = LOG_LINE.fullmatch(line)
    if match is None:
        raise ValueError("malformed_log_line")
    source_time, message = match.groups()
    try:
        datetime.strptime(source_time, "%Y-%m-%d %H:%M:%S,%f")
    except ValueError:
        raise ValueError("malformed_log_line") from None
    if producer == "assist":
        if not message.startswith("cid="):
            return None
        return _assist_turn(message, source_time)
    if producer == "sentry" and sentry_trial:
        if message.startswith("seen "):
            return _sentry_recognition(message, source_time, people)
        if not message.startswith(("greet ", "roast ")):
            return None
    for pattern, kind in ATTEMPTS[producer]:
        match = pattern.fullmatch(message)
        if match is None:
            continue
        parts = match.groupdict()
        name = parts.get("person")
        person = people.get(None if kind == "greet_unknown" or name == "?" else name) if name else None
        outcome = {"True": "call_ok", "False": "call_failed"}.get(parts.get("ok"), "skipped")
        if kind == "explore_talk_failure":
            kind, outcome = "explore_talk", "failed"
        signal = Signal(kind, source_time, len(parts["text"]) if "text" in parts else None,
                        person, outcome, parts.get("cue"))
        return replace(signal, kind="producer_outcome", cue=kind) if sentry_trial else signal
    if message.startswith(SPEECH_PREFIXES[producer]) or re.match(r"roast .+ #\d+", message):
        raise ValueError("malformed_log_line")
    return None


def _sentry_recognition(message, source_time, people):
    match = SENTRY_SEEN.fullmatch(message)
    if match is None or not 0 < len(match[1].strip()) <= 100 or len(match[2]) > 9:
        raise ValueError("malformed_recognition")
    cosine = None if match[3] == "None" else float(match[3])
    age = float(match[4])
    faces = int(match[2])
    if not faces or not valid_time(age) or (cosine is not None and not -1 <= cosine <= 1):
        raise ValueError("malformed_recognition")
    unknown = match[1].strip().casefold() == "unknown"
    return Signal("sentry_unknown_seen" if unknown else "person_seen", source_time,
                  person_token=people.get(None if unknown else match[1]),
                  faces=faces, cos_sim=cosine, obs_age_max_s=age)


def _assist_turn(message, source_time):
    match = re.fullmatch(r"cid=\S+ (\{.*\})", message)
    if match is None:
        raise ValueError("malformed_log_line")
    try:
        meta = ast.literal_eval(match[1])
    except (ValueError, SyntaxError, RecursionError):
        raise ValueError("malformed_log_line") from None
    if type(meta) is not dict or meta.get("route") not in ("llm", "tool") or not valid_time(meta.get("ms")):
        raise ValueError("malformed_log_line")
    kind = "assist_shutdown_turn" if meta.get("tool") == "shutdown" else "assist_turn"
    return Signal(kind, source_time, outcome="turn_processed")


def parse_mode(raw):
    if not isinstance(raw, dict):
        raise ValueError("malformed_mode_sample")
    mode, state, remaining = (raw.get(key) for key in ("mode", "state", "run_s_left"))
    reason = raw.get("last_trip_reason")
    if (mode not in (*MODES, "calibrate") or state not in ("ACTIVE", "SAFE_IDLE", "ESTOP")
            or not valid_time(remaining) or not isinstance(reason, str)
            or (state != "ACTIVE" and mode != "idle")):
        raise ValueError("malformed_mode_sample")
    trip = None
    if state == "ESTOP":
        trip = "estop"
    elif state == "SAFE_IDLE" and (reason == "stop" or reason.startswith("stop (")):
        trip = "stop"
    elif state == "SAFE_IDLE" and reason == "heartbeat":
        trip = "heartbeat_trip"
    return ModeSample(mode, state, remaining, trip)


def parse_simulation(raw, people):
    if not isinstance(raw, dict):
        raise ValueError("malformed_simulation")
    kind = raw.get("kind")
    if kind == "speaker" and raw.get("state") in tuple(state.value for state in SpeakerState):
        return Signal(kind, value=raw["state"])
    if kind in ("listening", "conversation") and type(raw.get("active")) is bool:
        return Signal(kind, value=raw["active"])
    if kind == "reply":
        text = raw.get("text")
        if isinstance(text, str) and text.strip() and len(text) <= 500:
            return Signal(kind, char_count=len(text))
    if kind in ("person_seen", "person_left"):
        name = raw.get("name")
        confidence = raw.get("confidence")
        if (isinstance(name, str) and 0 < len(name.strip()) <= 100
                and (kind == "person_left" or (valid_time(confidence) and confidence <= 1))):
            return Signal(kind, person_token=people.get(name),
                          confidence=confidence if kind == "person_seen" else None)
    raise ValueError("malformed_simulation")
