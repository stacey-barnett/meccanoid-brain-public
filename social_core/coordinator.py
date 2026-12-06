"""Deterministic policy for simulated social and exploration events."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from random import Random

from .events import Event
from .greetings import greeting_block
from .speech import Priority, SpeechDirector, SpeechRequest, SpeechUpdate


@dataclass(frozen=True)
class Personality:
    min_silence_s: float
    spontaneous_interval_s: float
    obstacle_repeat_s: float
    greeting_cooldown_s: float
    commentary: bool
    dry_humor_chance: float


PERSONALITIES = {
    "quiet": Personality(4, 25, 35, 120, False, 0),
    "balanced": Personality(2, 12, 20, 60, True, 0.20),
    "chatty": Personality(1, 6, 10, 40, True, 0.35),
}

GREETINGS = ("Hi, {name}! Good to see you.", "Hey, {name}! Glad you're here.")
OBSTACLE_LINES = ("Something's in the way.", "I wonder what's on the other side.")
DRY_LINES = ("Well, that's a very committed obstacle.", "The floor plan has opinions.")
HISTORY_SIZE = 32
PRESENCE_TTL_S = 15
OBSTACLE_TTL_S = 6
MIN_CONFIDENCE = 0.75


@dataclass(frozen=True)
class Presence:
    name: str
    observed_at: float
    present: bool

    def current(self, now):
        return self.present and now < self.observed_at + PRESENCE_TTL_S


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    speech: tuple[SpeechUpdate, ...] = ()


class SocialCoordinator:
    def __init__(self, director: SpeechDirector, personality=PERSONALITIES["balanced"], *, seed=0):
        self.director = director
        self.personality = personality
        self.rng = Random(seed)
        self.mode = "idle"
        self.mode_started_at = director.clock()
        self.stopped = False
        self.estopped = False
        self.listening = False
        self.in_conversation = False
        self.people: dict[str, Presence] = {}
        self.obstacles: dict[str, float] = {}
        self.events: deque[Event] = deque(maxlen=HISTORY_SIZE)
        self.greetings: deque[tuple[str, float]] = deque(maxlen=HISTORY_SIZE)
        self.remarks: deque[tuple[str, float]] = deque(maxlen=HISTORY_SIZE)
        self.last_interaction: float | None = None

    def context(self):
        now = self.director.clock()
        return {
            "mode": self.mode, "stopped": self.stopped, "estopped": self.estopped,
            "people": [person.name for person in self.people.values() if person.current(now)],
            "listening": self.listening, "in_conversation": self.in_conversation,
            "recent_obstacle": next(reversed(self.obstacles), None),
            "last_interaction_s": self.last_interaction, "history_count": len(self.events),
        }

    def _remember(self, mapping, key, value):
        mapping.pop(key, None)
        mapping[key] = value
        if len(mapping) > HISTORY_SIZE:
            del mapping[next(iter(mapping))]

    def _prune(self, now):
        for obstacle, seen_at in list(self.obstacles.items()):
            if now - seen_at >= self.personality.obstacle_repeat_s:
                del self.obstacles[obstacle]
        current_greetings = {f"greet:{key}" for key, person in self.people.items() if person.current(now)}
        return self.director.discard(
            lambda request: (request.priority is Priority.SOCIAL and request.key is not None
                             and request.key.startswith("greet:") and request.key not in current_greetings),
            "person no longer present",
        )

    def _choose(self, options):
        recent = {text for text, _ in self.remarks}
        available = [text for text in options if text not in recent]
        return self.rng.choice(available or options)

    def _request(self, event, text, priority, expiry, key, action, reason):
        request = SpeechRequest(text, priority, self.director.clock(), expiry,
                                event.source, event.event_id, key)
        updates = tuple(self.director.submit(request))
        if updates[-1].action != "queued":
            return Decision("silent", updates[-1].reason, updates)
        if self.listening or (self.in_conversation and priority is not Priority.CONVERSATIONAL):
            return Decision("defer", "wait for the user's conversation", updates)
        return Decision(action, reason, updates)

    def _mode(self, event):
        if event.kind == "estop_cleared":
            if not self.estopped:
                return Decision("silent", "no simulated ESTOP to clear")
            self.estopped = False
            return Decision("silent", "ESTOP cleared, awaiting a new non-idle mode")
        if event.kind in ("stop", "estop"):
            self.stopped = True
            self.estopped = self.estopped or event.kind == "estop"
            self.mode = "idle"
            reason = event.kind.upper()
        else:
            if self.estopped:
                return Decision("silent", "ESTOP latched")
            mode = event.data["mode"]
            if self.stopped and mode == "idle":
                return Decision("silent", "speech held after stop")
            if mode == self.mode:
                return Decision("silent", "mode unchanged")
            self.mode = mode
            self.stopped = False
            reason = "mode changed"
        self.mode_started_at = self.director.clock()
        self.obstacles.clear()
        return Decision("silent", reason, tuple(self.director.clear(reason)))

    def _person(self, event, now):
        key = event.data["person_id"]
        previous = self.people.get(key)
        observed_at = event.observed_at
        if now - observed_at >= PRESENCE_TTL_S:
            return Decision("silent", "expired person observation")
        if previous and observed_at < previous.observed_at:
            return Decision("silent", "out-of-order person observation")
        if event.kind == "person_left":
            name = previous.name if previous else ""
            self._remember(self.people, key, Presence(name, observed_at, False))
            return Decision("silent", "person left", tuple(self._prune(now)))
        if event.data["confidence"] < MIN_CONFIDENCE:
            return Decision("silent", "recognition confidence too low")
        # Same-time leave wins over a recognition update for that person.
        if previous and not previous.present and observed_at == previous.observed_at:
            return Decision("silent", "person departure already observed")
        name = event.data["name"]
        self._remember(self.people, key, Presence(name, observed_at, True))
        if self.stopped:
            return Decision("silent", "speech held after stop")
        last_greeting = next((at for person, at in reversed(self.greetings) if person == key), None)
        block = greeting_block(previous is not None and previous.current(now), last_greeting, now,
                               self.personality.greeting_cooldown_s)
        if block:
            return Decision("silent", block)
        text = self.rng.choice(GREETINGS).format(name=name)
        expiry = min(now + 8, observed_at + PRESENCE_TTL_S)
        return self._request(event, text, Priority.SOCIAL, expiry, f"greet:{key}",
                             "greet", "recognized person arrived")

    def _obstacle(self, event, now):
        if self.mode != "explore" or self.stopped:
            return Decision("silent", "observation outside Explore")
        observed_at = event.observed_at
        if now - observed_at >= OBSTACLE_TTL_S:
            return Decision("silent", "expired obstacle observation")
        if observed_at < self.mode_started_at:
            return Decision("silent", "observation predates current mode")
        if event.data["confidence"] < MIN_CONFIDENCE:
            return Decision("silent", "obstacle confidence too low")
        key = event.data["obstacle_id"]
        repeated = key in self.obstacles
        if repeated and observed_at <= self.obstacles[key]:
            return Decision("silent", "duplicate or out-of-order obstacle observation")
        self._remember(self.obstacles, key, observed_at)
        if repeated:
            return Decision("silent", "repeated obstacle")
        if not self.personality.commentary:
            return Decision("silent", "quiet personality")
        options = DRY_LINES if self.rng.random() < self.personality.dry_humor_chance else OBSTACLE_LINES
        text = self._choose(options)
        return self._request(event, text, Priority.COMMENTARY, observed_at + OBSTACLE_TTL_S,
                             f"obstacle:{key}", "comment", "new obstacle observed")

    def _decide(self, event, now):
        kind = event.kind
        if kind in ("mode", "stop", "estop", "estop_cleared"):
            return self._mode(event)
        if kind in ("person_seen", "person_left"):
            return self._person(event, now)
        if kind == "obstacle":
            return self._obstacle(event, now)
        if kind in ("listening", "conversation"):
            if kind == "listening":
                self.listening = event.data["active"]
            else:
                if self.in_conversation and not event.data["active"]:
                    self.last_interaction = now
                self.in_conversation = event.data["active"]
            updates = self.director.activity(listening=self.listening, in_conversation=self.in_conversation)
            return Decision("silent", f"{kind} state updated", tuple(updates))
        if kind == "reply":
            if self.stopped:
                return Decision("silent", "speech held after stop")
            return self._request(event, event.data["text"], Priority.CONVERSATIONAL,
                                 now + 8, None, "reply", "synthetic conversation reply")
        if kind == "speaker":
            return Decision("update speaker", "speaker state updated")
        return Decision("silent", "no new observation")

    def handle(self, event: Event):
        now = self.director.clock()
        updates = self._prune(now)
        if any((previous.source, previous.event_id) == (event.source, event.event_id)
               for previous in self.events):
            return Decision("silent", "duplicate event", tuple(updates))
        self.events.append(event)
        decision = self._decide(event, now)
        return Decision(decision.action, decision.reason, tuple(updates) + decision.speech)

    def tick(self):
        now = self.director.clock()
        updates = self._prune(now) + self.director.tick()
        for update in updates:
            if update.action != "delivered":
                continue
            request = update.request
            if request.priority is Priority.COMMENTARY:
                self.remarks.append((request.text, now))
            else:
                self.last_interaction = now
                if request.key and request.key.startswith("greet:"):
                    self.greetings.append((request.key[len("greet:"):], now))
        return updates
