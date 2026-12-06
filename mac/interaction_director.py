"""Single admission point for unsolicited speech. HA owns actual playback."""
from collections import deque
import logging
import threading
import time

from social_core.greetings import Admission, SATELLITE, parse_ha_activity
from social_core.speech import Priority, SpeechRequest, same_utterance, valid_time


log = logging.getLogger(__name__)
SOURCE_MODE = {
    "greeting": "sentry", "sentry_joke": "sentry", "roast": "roast",
    "explore_joke": "explore", "quip": "explore", "explore_talk": "explore",
    "sentry_scene": "sentry", "recovery_help": "idle", "recovery_success": "explore",
}
MAX_TTL_S = 2.0
DUPLICATE_S = 30.0


class InteractionDirector:
    """Try now or drop. Reserve the output across TTS request and playback startup."""

    def __init__(self, activity, mode, speak, *, clock=time.monotonic):
        self.activity, self.mode, self.speak = activity, mode, speak
        self.clock = clock
        self.lock = threading.Lock()
        self.busy_until = 0.0
        self.recent = deque(maxlen=32)

    def offer(self, *args, **kwargs):
        return self.admit(*args, **kwargs).accepted

    def admit(self, source, text, voice, event_id, ttl_s, *, guard=None):
        if (not isinstance(source, str) or source not in SOURCE_MODE or not isinstance(voice, str)
                or not valid_time(ttl_s) or not 0 < ttl_s <= MAX_TTL_S):
            return Admission("denied", "invalid_request")
        now = self.clock()
        try:
            priority = Priority.SOCIAL if source in ("greeting", "roast") else Priority.COMMENTARY
            request = SpeechRequest(text, priority, now, now + ttl_s, source, event_id,
                                    voice=voice, cancellable=False)
        except ValueError:
            return Admission("denied", "invalid_request")
        if not self.lock.acquire(blocking=False):
            return Admission("retry", "director_busy")
        try:
            if now < self.busy_until:
                return Admission("retry", "speaker_reserved")
            while self.recent and now - self.recent[0].created_at >= DUPLICATE_S:
                self.recent.popleft()
            if any(request.event_id == previous.event_id or same_utterance(request, previous)
                   for previous in self.recent):
                return Admission("denied", "duplicate")
            activity = self.activity()
            if activity.speaker != "idle" or activity.listening is not False or activity.conversation is not False:
                return Admission("retry", "voice_unavailable_or_busy")
            if self.mode() != SOURCE_MODE[source]:
                return Admission("denied", "mode_unavailable_or_changed")
            if self.clock() >= request.expires_at:
                return Admission("denied", "expired")
            if guard is not None and not guard():
                return Admission("retry", "conversation_active")
            self.recent.append(request)
            try:
                result = self.speak(request)
                if isinstance(result, Admission):
                    return result
                return Admission("accepted", "accepted") if result is True else Admission("denied", "tts_declined")
            except Exception as error:
                log.warning("interaction dispatch unconfirmed (%s)", type(error).__name__)
                return Admission("unknown", "tts_unconfirmed")
            finally:
                self.busy_until = self.clock() + 1.5 + 0.075 * len(request.text)
        except Exception as error:
            log.warning("interaction unavailable (%s)", type(error).__name__)
            return Admission("retry", "admission_unavailable")
        finally:
            self.lock.release()


def build_observation_readers(client, env, safety):
    """The Director and Cognitive Core share the same read-only HA entities and safety URL."""
    ha = env.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
    player = env.get("SENTRY_PLAYER", "media_player.barnett_pi5_voice_media_player")
    headers = {"Authorization": "Bearer " + env.get("HA_PUB_TOKEN", ""), "Cache-Control": "no-cache"}

    def entity_state(entity):
        if not env.get("HA_PUB_TOKEN"):
            return None
        try:
            response = client.get(f"{ha}/api/states/{entity}", headers=headers, timeout=0.25)
            response.raise_for_status()
            if response.headers.get("Age", "0") != "0":
                return None
            data = response.json()
            return data.get("state") if data.get("entity_id") == entity else None
        except Exception:
            return None

    def voices():
        return entity_state(player), entity_state(SATELLITE)

    def motion_state():
        response = client.get(safety + "/state", timeout=0.25)
        response.raise_for_status()
        return response.json()

    return voices, motion_state


def build_director(client, env, safety, *, dry=False, readers=None):
    ha = env.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
    player = env.get("SENTRY_PLAYER", "media_player.barnett_pi5_voice_media_player")
    tts = env.get("SENTRY_TTS", "tts.kokoro")
    headers = {"Authorization": "Bearer " + env.get("HA_PUB_TOKEN", ""), "Cache-Control": "no-cache"}
    voices, motion_state = readers if readers is not None else build_observation_readers(client, env, safety)

    def activity():
        return parse_ha_activity(*voices())

    def mode():
        data = motion_state()
        if data.get("state") != "ACTIVE":
            return None
        if data.get("mode") == "idle" and (data.get("armed") is not True
                or data.get("hb_warn") is not False or data.get("drive_sent") != [0, 0]):
            return None
        return data.get("mode")

    def speak(request):
        if dry:
            return False
        response = client.post(f"{ha}/api/services/tts/speak", headers=headers, timeout=0.6, json={
            "entity_id": tts, "media_player_entity_id": player, "message": request.text,
            "options": {"voice": request.voice},
        })
        if 200 <= response.status_code < 300:
            return Admission("accepted", "accepted")
        if response.status_code >= 500:
            return Admission("unknown", "tts_unconfirmed")
        return Admission("denied", "tts_declined")

    return InteractionDirector(activity, mode, speak)
