"""Queue and arbitrate speech on a single event loop."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum, IntEnum
from math import isfinite
from typing import Callable, Protocol


class Priority(IntEnum):
    CONVERSATIONAL = 0
    SOCIAL = 1
    COMMENTARY = 2


class SpeakerState(str, Enum):
    IDLE = "idle"
    BUSY = "busy"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class SpeakerStatus:
    """Idle excludes unresolved starts. Busy carries an ID only for attributed playback."""

    state: SpeakerState
    playback_id: str | None = None

    def __post_init__(self):
        if not isinstance(self.state, SpeakerState):
            raise ValueError("invalid speaker state")
        if self.playback_id is not None and (
            self.state is not SpeakerState.BUSY
            or not isinstance(self.playback_id, str)
            or not self.playback_id
        ):
            raise ValueError("invalid speaker playback ID")


def valid_time(value):
    try:
        return type(value) in (int, float) and isfinite(value) and value >= 0
    except OverflowError:
        return False


@dataclass(frozen=True)
class SpeechRequest:
    text: str
    priority: Priority
    created_at: float
    expires_at: float
    source: str
    event_id: str
    key: str | None = None
    cancellable: bool = True
    voice: str | None = None

    def __post_init__(self):
        for field, limit in (("text", 500), ("source", 100), ("event_id", 100),
                             ("key", 200), ("voice", 100)):
            value = getattr(self, field)
            if value is None and field in ("key", "voice"):
                continue
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError(f"invalid speech {field}")
        if not isinstance(self.priority, Priority) or type(self.cancellable) is not bool:
            raise ValueError("invalid speech priority or cancellation flag")
        if not valid_time(self.created_at) or not valid_time(self.expires_at) or self.expires_at <= self.created_at:
            raise ValueError("speech needs an expiry after creation")


@dataclass(frozen=True)
class SpeechUpdate:
    action: str
    request: SpeechRequest
    reason: str


def same_utterance(left, right):
    if (left.source, left.event_id) == (right.source, right.event_id):
        return True
    if Priority.CONVERSATIONAL in (left.priority, right.priority):
        return False
    return ((left.key is not None and left.key == right.key)
            or left.text.casefold().split() == right.text.casefold().split())


class Speaker(Protocol):
    """Adapter arbitrates the whole speaker and targets individual owned playbacks.

    Start rechecks availability as part of taking ownership. It returns a
    unique, never-reused playback ID for an accepted request, or None for a
    definitive refusal without playback. A transport exception means the
    result is unknown until the adapter reconciles the request.
    Cancel must recheck that this exact playback still owns the output at the
    time of cancellation. True confirms that playback ended. If the adapter
    cannot safely target it or confirm the result, it returns False.
    """

    def state(self) -> SpeakerStatus: ...
    def start(self, request: SpeechRequest) -> str | None: ...
    def cancel(self, playback_id: str) -> bool: ...


class SpeechDirector:
    def __init__(self, clock: Callable[[], float], speaker: Speaker, *, capacity=8,
                 min_silence_s=2, spontaneous_interval_s=12, duplicate_window_s=30):
        if type(capacity) is not int or capacity < 1:
            raise ValueError("speech capacity must be a positive integer")
        if not all(valid_time(value) for value in (min_silence_s, spontaneous_interval_s, duplicate_window_s)):
            raise ValueError("invalid speech timing policy")
        self.clock = clock
        self.speaker = speaker
        self.capacity = capacity
        self.min_silence_s = min_silence_s
        self.spontaneous_interval_s = spontaneous_interval_s
        self.duplicate_window_s = duplicate_window_s
        self.listening = False
        self.in_conversation = False
        self._queue: list[SpeechRequest] = []
        self._recent: deque[tuple[float, SpeechRequest]] = deque(maxlen=64)
        self._active: SpeechRequest | None = None
        self._playback_id: str | None = None
        self._cancellation_attempted = False
        self._last_state: SpeakerState | None = None
        self._quiet_since = float("-inf")
        self._last_spontaneous = float("-inf")

    @property
    def pending(self):
        return tuple(self._queue)

    @property
    def active(self):
        return self._active

    def prune_history(self, cutoff):
        """Forget prior starts at or before the supplied clock time."""
        while self._recent and self._recent[0][0] <= cutoff:
            self._recent.popleft()

    def _status(self):
        try:
            status = self.speaker.state()
        except (OSError, RuntimeError):
            return SpeakerStatus(SpeakerState.UNKNOWN)
        return status if isinstance(status, SpeakerStatus) else SpeakerStatus(SpeakerState.UNKNOWN)

    def _poll(self):
        status = self._status()
        state = status.state
        updates = []
        if state is SpeakerState.IDLE:
            if self._last_state in (SpeakerState.BUSY, SpeakerState.UNKNOWN) or self._active is not None:
                self._quiet_since = self.clock()
            if self._active is not None:
                action = "finished" if self._playback_id else "discarded"
                reason = "playback ended" if self._playback_id else "playback unconfirmed"
                updates.append(SpeechUpdate(action, self._active, reason))
                self._active = None
                self._playback_id = None
        self._last_state = state
        return status, updates

    def _cancel(self, reason, status):
        request = self._active
        if request is None:
            return []
        if not request.cancellable:
            return [SpeechUpdate("deferred", request, "active speech cannot be cancelled")]
        if not self._playback_id or status.playback_id != self._playback_id:
            return [SpeechUpdate("deferred", request, "playback ownership unconfirmed")]
        if self._cancellation_attempted:
            return [SpeechUpdate("deferred", request, "cancellation unconfirmed")]
        self._cancellation_attempted = True
        try:
            stopped = self.speaker.cancel(self._playback_id)
        except (OSError, RuntimeError):
            stopped = False
        if stopped is not True:
            return [SpeechUpdate("deferred", request, "cancellation unconfirmed")]
        self._active = None
        self._playback_id = None
        self._last_state = self._status().state
        self._quiet_since = self.clock()
        return [SpeechUpdate("cancelled", request, reason)]

    def discard(self, predicate, reason, *, action="discarded"):
        kept, updates = [], []
        for item in self._queue:
            if predicate(item):
                updates.append(SpeechUpdate(action, item, reason))
            else:
                kept.append(item)
        self._queue = kept
        return updates

    def clear(self, reason):
        """Apply a mode change, STOP or ESTOP to pending and active speech."""
        status, updates = self._poll()
        return updates + self.discard(lambda _: True, reason) + self._cancel(reason, status)

    def speaker_changed(self):
        """Record a speaker update without dispatching another request."""
        status, updates = self._poll()
        state = status.state
        if state is not SpeakerState.IDLE:
            updates += self.discard(lambda item: item.priority is Priority.COMMENTARY,
                                    f"speaker {state.value}", action="suppressed")
        return updates

    def activity(self, *, listening: bool, in_conversation: bool):
        self.listening = listening
        self.in_conversation = in_conversation
        status, updates = self._poll()
        if listening or in_conversation:
            reason = "user speaking" if listening else "conversation active"
            updates += self.discard(lambda item: item.priority is Priority.COMMENTARY,
                                    reason, action="suppressed")
            if self._active and (self._active.priority is Priority.COMMENTARY
                                 or (listening and self._active.priority is Priority.SOCIAL)):
                updates += self._cancel(reason, status)
        return updates

    def _expire(self, now):
        return self.discard(lambda item: item.expires_at <= now, "request expired")

    def _commentary_block(self, state):
        if self.listening:
            return "user speaking"
        if self.in_conversation:
            return "conversation active"
        if state is not SpeakerState.IDLE:
            return f"speaker {state.value}"
        return None

    def submit(self, request):
        """Enqueue without dispatching so simultaneous requests can compete."""
        now = self.clock()
        status, updates = self._poll()
        updates += self._expire(now)
        if not request.created_at <= now < request.expires_at:
            return updates + [SpeechUpdate("discarded", request, "request expired or from the future")]
        if request.priority is Priority.COMMENTARY and (reason := self._commentary_block(status.state)):
            return updates + [SpeechUpdate("suppressed", request, reason)]

        recent = [item for started, item in self._recent if now - started < self.duplicate_window_s]
        if self._active:
            recent.append(self._active)
        if any(same_utterance(item, request) for item in recent):
            return updates + [SpeechUpdate("suppressed", request, "duplicate of active or recent speech")]
        duplicates = [item for item in self._queue if same_utterance(item, request)]
        if any(item.priority <= request.priority for item in duplicates):
            return updates + [SpeechUpdate("suppressed", request, "duplicate of queued speech")]
        if duplicates:
            updates += self.discard(lambda item: item in duplicates, "superseded by higher priority duplicate")
        if len(self._queue) == self.capacity:
            worst = max(reversed(self._queue), key=lambda item: item.priority)
            if request.priority >= worst.priority:
                return updates + [SpeechUpdate("discarded", request, "speech queue full")]
            self._queue.remove(worst)
            updates.append(SpeechUpdate("discarded", worst, "displaced by higher priority speech"))
        self._queue.append(request)
        return updates + [SpeechUpdate("queued", request, "accepted for scheduling")]

    def tick(self):
        now = self.clock()
        status, updates = self._poll()
        state = status.state
        updates += self._expire(now)
        if reason := self._commentary_block(state):
            updates += self.discard(lambda item: item.priority is Priority.COMMENTARY,
                                    reason, action="suppressed")
        if not self._queue:
            return updates

        request = min(self._queue, key=lambda item: item.priority)
        if (not self.listening and request.priority is Priority.CONVERSATIONAL
                and self._active and self._active.priority is Priority.COMMENTARY):
            updates += self._cancel("conversation took priority", status)
            state = self._status().state

        reason = None
        if self.listening:
            reason = "user speaking"
        elif state is not SpeakerState.IDLE or self._active is not None:
            reason = f"speaker {state.value}" if state is not SpeakerState.IDLE else "playback unconfirmed"
        elif request.priority is not Priority.CONVERSATIONAL:
            if self.in_conversation:
                reason = "conversation active"
            elif now - self._quiet_since < self.min_silence_s:
                reason = "minimum silence"
            elif now - self._last_spontaneous < self.spontaneous_interval_s:
                reason = "spontaneous speech interval"
        if reason:
            return updates + [SpeechUpdate("deferred", request, reason)]

        self._queue.remove(request)
        self._cancellation_attempted = False
        try:
            playback_id = self.speaker.start(request)
            if playback_id is not None and (not isinstance(playback_id, str) or not playback_id):
                raise RuntimeError("invalid playback ID")
        except (OSError, RuntimeError):
            self._active = request
            self._playback_id = None
            self._last_state = SpeakerState.UNKNOWN
            updates.append(SpeechUpdate("deferred", request, "playback start unconfirmed"))
            return updates + self.discard(lambda item: item.priority is Priority.COMMENTARY,
                                          "speaker unknown", action="suppressed")
        if playback_id is None:
            return updates + [SpeechUpdate("discarded", request, "speaker refused playback")]
        self._active = request
        self._playback_id = playback_id
        self._last_state = SpeakerState.BUSY
        self._recent.append((now, request))
        if request.priority is not Priority.CONVERSATIONAL:
            self._last_spontaneous = now
        updates.append(SpeechUpdate("delivered", request, "speaker accepted playback"))
        return updates + self.discard(lambda item: item.priority is Priority.COMMENTARY,
                                      "speaker busy", action="suppressed")
