"""Explore talk (2026-11-19, Stacey: "partner it with some awesome dialogue"). A short line with each Explore
arm move, spoken through Home Assistant tts.speak (Kokoro) on the Pi 5 voice satellite (Jabra or Bluetooth,
whatever Robot speaker is set to). Speech only: never drives, never moves arms. Skips a line while the speaker
is already playing (jokes, assistant replies). Voice is read once when Explore starts. EXPLORE_TALK=0 turns it off."""
import json, os, queue, random, threading, time, urllib.request, logging, uuid
log = logging.getLogger("explore_talk")
ON = os.environ.get("EXPLORE_TALK", "1") == "1"
HA_URL = os.environ.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
PLAYER = os.environ.get("EXPLORE_PLAYER", "media_player.barnett_pi5_voice_media_player")
TTS = os.environ.get("EXPLORE_TTS", "tts.kokoro")
VOICE_ENTITY = "input_select.meccanoid_voice"
VOICES = ("af_heart", "af_bella", "af_nicole", "am_adam", "am_michael", "bm_george")

LINES = {
    "start": [
        "Meccanoid, fully charged and ready to roll!",
        "Eighteen volts of pure attitude. Let's explore!",
        "New battery, who dis?",
        "Ryobi powered. Arms up, wheels down. Let's go!",
        "Out of my way, floor. I'm coming through!",
        "Exploration mode engaged. Try to keep up.",
        "I've got the power! Literally. Four amp hours of it.",
        "Rise and roll. Time to see what's out there.",
    ],
    "phew": [
        "Nice try, obstacle!",
        "Dodged it!",
        "Ha! Too slow!",
        "Obstacle defeated.",
        "Not today, wall.",
        "That was close. Totally meant to do that.",
        "Whoa, who put that there?",
        "Smooth moves, if I do say so myself.",
        "Excuse me, coming through.",
        "Calculated. Completely calculated.",
    ],
    "recovered": [
        "I've got room to move again.",
        "Found a way through.",
    ],
    "edge": [
        "Whoa, carpet! Back to the wood.",
        "Carpet detected. Nope.",
        "Staying on the hardwood like a pro.",
        "The floor is lava. Well, the carpet is.",
        "Not on my watch, carpet.",
        "Steering clear of the fuzzy stuff.",
        "Wheels on wood. That's the rule.",
    ],
    "strut": [
        "Just cruising.",
        "Look at me go!",
        "Strutting my stuff.",
        "Who's got two arms and a Ryobi battery? This bot.",
        "I could do this all day. Seriously, the battery says I can.",
        "Is anybody watching? I look amazing right now.",
        "Patrolling the hardwood. All clear.",
        "Beep boop. That's robot for I'm having a great time.",
        "Somebody cue the theme music.",
        "Roaming the house like I own the place.",
    ],
    "end": [
        "That was awesome. Parking it.",
        "Exploration complete. Same time tomorrow?",
        "Okay, okay, I'll stop. For now.",
        "Mission accomplished. Taking a breather.",
    ],
}

def _secret(name):
    try:
        with open(os.path.expanduser("~/safety/secrets.env")) as secrets:
            for line in secrets:
                if line.startswith(name + "="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""

def _ha(path, body=None, timeout=3.0):
    tok = _secret("HA_TOKEN")
    if not tok: return None
    req = urllib.request.Request(HA_URL + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read() or b"null")

def ha_voice():
    try:
        v = (_ha("/api/states/" + VOICE_ENTITY, timeout=2.0) or {}).get("state")
        return v if v in VOICES else VOICES[0]
    except Exception:
        return VOICES[0]

def ha_busy():
    try: return (_ha("/api/states/" + PLAYER, timeout=2.0) or {}).get("state") in ("playing", "buffering")
    except Exception: return False

def ha_speak(text, voice):
    try:
        _ha("/api/services/tts/speak", {"entity_id": TTS, "media_player_entity_id": PLAYER, "message": text,
                                        "options": {"voice": voice}}, timeout=8.0)
        return True
    except Exception as e:
        log.info("tts.speak failed (%s)", type(e).__name__); return False


def _brain_post(path, token, data, *, timeout):
    base = os.environ.get("BRAIN_SETTINGS_URL", "http://meccy-mac.local:8775/settings").rsplit("/", 1)[0]
    req = urllib.request.Request(base + path, data=json.dumps(data).encode(),
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def director_offer(token, text, voice, *, kind=None):
    data = {"source": "explore_talk", "text": text, "voice": voice,
            "event_id": uuid.uuid4().hex, "ttl_s": 0.75}
    if kind:
        data["kind"] = kind
    return _brain_post("/interaction/offer", token, data, timeout=1.5).get("accepted") is True


class NavigationObserver:
    """A bounded best-effort handoff. The Explore loop never waits on telemetry or retries it."""
    def __init__(self, talk):
        self.talk = talk
        self.enabled = False
        self.events = queue.Queue(maxsize=12)
        self.worker = None

    def start(self):
        if self.talk.token and self.worker is None:
            self.worker = threading.Thread(target=self._run, name="explore-observer", daemon=True)
            self.worker.start()

    def publish(self, kind, attempts=0, *, idle_confirmed=False, speech_paired=None):
        if not self.enabled or self.worker is None:
            return
        try:
            self.events.put_nowait((time.monotonic(), kind, attempts, idle_confirmed, speech_paired))
        except queue.Full:
            pass

    def _run(self):
        while True:
            self._send(self.events.get())

    def _send(self, event):
        at, kind, attempts, idle_confirmed, speech_paired = event
        age = time.monotonic() - at
        if not self.enabled or age >= 2:
            return
        data = {"event_id": uuid.uuid4().hex, "age_s": age, "kind": kind,
                "attempts": attempts, "idle_confirmed": idle_confirmed, "speech_paired": speech_paired,
                "talk_enabled": self.talk.on}
        if self.talk.on:
            data["voice"] = self.talk.voice
        try:
            _brain_post("/cognitive/observations/explorer", self.talk.token, data, timeout=0.3)
        except (OSError, ValueError):
            pass


class Talker:
    def __init__(self, speak=ha_speak, busy=ha_busy, voice=ha_voice, on=None, rng=random, background=True,
                 offer=director_offer, token=None):
        self.speak, self.busy, self.voice_fn = speak, busy, voice
        self.on = ON if on is None else on
        self.token = _secret("INTERACTION_TOKEN") if token is None else token
        self.directed = bool(self.token)
        self.offer = offer
        self.rng, self.background = rng, background
        self.voice = VOICES[0]
        self.bags = {}

    def begin(self):
        if self.on: self.voice = self.voice_fn()

    def line(self, event):
        """Next line for this event, shuffled with no repeat until the pool is used up."""
        pool = LINES.get(event)
        if not pool: return None
        bag = self.bags.get(event)
        if not bag:
            bag = self.rng.sample(pool, len(pool)); self.bags[event] = bag
        return bag.pop()

    def say(self, event):
        """Speak one line for this event unless off or the speaker is busy. Never raises, never blocks the caller."""
        if not self.on or event not in LINES: return None
        if self.directed:
            return None  # Directed Explore uses offer_line from its existing arm worker.
        def go():
            try:
                if self.busy(): log.info("talk %s skipped: speaker busy", event); return
                text = self.line(event)
                log.info("talk %s: %s -> %s", event, text, self.speak(text, self.voice))
            except Exception as e:
                log.info("talk %s failed (%s)", event, type(e).__name__)
        if self.background: threading.Thread(target=go, daemon=True).start()
        else: go()
        return True

    def offer_line(self, event):
        """Worker only. An unavailable Director holds the entire interaction."""
        if not self.on or event not in LINES or event == "end":
            return False
        try:
            text = self.line(event)
            if event == "recovered" and self.offer is director_offer:
                return self.offer(self.token, text, self.voice, kind="recovered")
            return self.offer(self.token, text, self.voice)
        except Exception as error:
            log.info("talk %s unavailable (%s)", event, type(error).__name__)
            return False
