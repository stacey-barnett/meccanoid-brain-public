"""Expiring observations and a display-safe expression derived from them."""
from dataclasses import dataclass
from threading import RLock
import time


@dataclass(frozen=True)
class Observation:
    value: dict
    at: float
    expires: float
    available: bool

    def fresh(self, now):
        return self.available and now < self.expires

    def status(self, now):
        return {"state": "unavailable" if not self.available else "fresh" if self.fresh(now) else "stale",
                "age_s": round(now - self.at, 2)}


SOURCE_TTL = {"sentry_camera": 4, "safety": 2.5, "assist": 2.5,
              "player": 2.5, "sonar": 0.8, "explorer": 12, "follow_camera": 1.5}
REACTIONS = {
    "arrival": ("happy", 0.6, 4), "return": ("happy", 0.75, 4),
    "scene_change": ("surprised", 0.45, 3), "recovery_started": ("curious", 0.45, 5),
    "recovered": ("happy", 0.6, 4), "recovery_exhausted": ("frustrated", 0.55, 6),
    "approach": ("curious", 0.65, 3),
}


class WorldState:
    def __init__(self, *, clock=time.monotonic, wall=time.time):
        self.clock, self.wall = clock, wall
        self.lock = RLock()
        self.sources = {}
        self.started = clock()
        self.last_interaction = None
        self.turns = 0
        self.turn_at = None
        self.reaction = None

    def update(self, source, value, age=0):
        """Copy allowlisted producer data on ingress. Keep the last observation for freshness status."""
        with self.lock:
            if value is None and source in self.sources:
                old = self.sources[source]
                self.sources[source] = Observation(old.value, old.at, old.expires, False)
                return
            at = self.clock() - age
            self.sources[source] = Observation(dict(value or {}), at, at + SOURCE_TTL[source], value is not None)

    def snapshot(self):
        """The caller owns these copies. Unavailable and stale values are withheld."""
        with self.lock:
            now = self.clock()
            return {source: self.sources[source].value.copy()
                    if source in self.sources and self.sources[source].fresh(now) else {}
                    for source in SOURCE_TTL}

    def freshness(self):
        with self.lock:
            now = self.clock()
            return {source: self.sources[source].status(now) if source in self.sources
                    else {"state": "unknown", "age_s": None} for source in SOURCE_TTL}

    def turn(self, begin):
        with self.lock:
            self.turns += 1 if begin else -1
            self.turn_at = self.last_interaction = self.clock()
            self.reaction = None

    def mark_interaction(self):
        with self.lock:
            self.last_interaction = self.clock()
            self.reaction = None

    def react(self, kind, source):
        with self.lock:
            if kind in REACTIONS and not self.user_active(grace=2):
                emotion, intensity, duration = REACTIONS[kind]
                now = self.clock()
                self.reaction = emotion, intensity, now, now + duration, source

    def user_active(self, *, grace=0):
        with self.lock:
            state = self.snapshot()
            return (self.turns > 0 or state["assist"].get("state") in ("listening", "processing", "responding")
                    or (grace > 0 and self.last_interaction is not None
                        and self.clock() - self.last_interaction < grace))

    def interaction_age(self):
        with self.lock:
            return None if self.last_interaction is None else round(self.clock() - self.last_interaction, 2)

    def quiet(self, after):
        with self.lock:
            last = self.started if self.last_interaction is None else self.last_interaction
            return self.clock() - last >= after

    def expression(self, quiet_after):
        with self.lock:
            now, wall = self.clock(), self.wall()
            state = self.snapshot()
            activity, target, gaze = "idle", None, None
            emotion, intensity, at, expires = "neutral", 0.0, now, now + 1
            assist = state["assist"].get("state")
            player = state["player"].get("state")
            motion = state["safety"]
            mode = motion.get("mode") if motion.get("state") == "ACTIVE" else None
            focus_source = None
            if assist == "listening":
                activity, target, focus_source = "listening", "voice", "assist"
            elif player == "playing":
                activity, focus_source = "speaking", "player"
            elif assist == "processing":
                activity, target, focus_source = "thinking", "voice", "assist"
            elif self.turns:
                activity, at = "thinking", self.turn_at
            elif assist == "responding":
                # Await actual playback evidence during the handoff from Assist.
                focus_source = "assist"
            elif mode == "explore":
                navigation = state["explorer"].get("kind")
                activity = "recovering" if navigation in ("stall", "recovery_started") else "exploring"
                focus_source = "explorer" if activity == "recovering" else "safety"
            elif mode == "follow" and state["follow_camera"].get("seen"):
                activity, target, focus_source = "attending", "person", "follow_camera"
                gaze = {"x": state["follow_camera"]["x"], "y": None}
            elif mode == "sentry" and state["sentry_camera"].get("faces") == 1:
                activity, target, focus_source = "attending", "person", "sentry_camera"
            if focus_source:
                observation = self.sources[focus_source]
                at, expires = observation.at, observation.expires
                if mode and self.sources["safety"].fresh(now) and focus_source not in ("assist", "player"):
                    expires = min(expires, self.sources["safety"].expires)

            if not self.user_active() and player not in ("playing", "buffering"):
                if self.reaction is not None:
                    e, strength, since, until, source = self.reaction
                    if now < until and state[source]:
                        emotion, intensity, at = e, strength, since
                        expires = min(expires, until, self.sources[source].expires)
                if (activity == "idle" and emotion == "neutral" and self.quiet(quiet_after)
                        and player in ("idle", "paused", "off", "standby") and assist == "idle"
                        and motion.get("mode") == "idle" and motion.get("state") != "ESTOP"):
                    emotion, intensity = "sleepy", 0.35

            return {"schema_version": 1, "activity": activity, "expression": emotion,
                    "intensity": intensity, "attention_target": target, "gaze": gaze,
                    "observed_at": round(wall - (now - at), 3),
                    "expires_at": round(wall + (expires - now), 3)}
