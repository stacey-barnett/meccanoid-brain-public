#!/usr/bin/env python3
"""Meccanoid v2 sentry behavior (Mac, 2026-10-30, Stacey t183u).
Idles until motion-safety reports state=ACTIVE and mode=sentry. Then, about once a second, pulls one frame from the
Pi's cam_server, runs the existing v1 face pipeline on this Mac (/people/identify, faces.py; embeddings never leave
the Mac), greets known people by name through the Pi 5 voice satellite (HA tts.speak, Kokoro af_heart), and sends
an HA notification (text only, no image) for an unknown face. Frames stay in memory only. Never moves the wheels;
sentry mode in motion-safety refuses drive commands anyway. Stops on STOP/ESTOP, heartbeat trip, cap or mode change.
2026-10-30 sentry2 (Stacey t186u): reacts to EVERY face (known: greet by name + wave; unknown: generic greeting +
lift arms + text-only alert), 30 s cooldown per person / for unknowns; a random joke (jokes.py) every 60 s;
arm gestures via motion-safety /arm (gestures.py), which refuses them if servos are unpowered."""
import hashlib, json, os, sys, time, random, logging, threading, uuid, httpx
import gestures, roast, quips, settings as SET
import shadow_log
from social_core.greetings import Admission, ArrivalGreetings, PendingGreeting, SATELLITE, parse_ha_activity
D = os.path.dirname(os.path.abspath(__file__))
def env(p): return dict(l.strip().split("=", 1) for l in open(p) if "=" in l and not l.startswith("#")) if os.path.exists(p) else {}
E = env(os.path.join(D, "ha_pub.env")); E.update(env(os.path.join(D, "sentry.env")))
B = env(os.path.join(D, "brain.env"))
STOK = B.get("SAFETY_BEARER_TOKEN", "")   # for /arm only; never logged
DIRECTED = B.get("INTERACTION_DIRECTOR", "0") == "1"
INTERACTION_TOKEN = B.get("INTERACTION_TOKEN", "")
COGNITIVE_TOKEN = INTERACTION_TOKEN or B.get("BRAIN_TOKEN", "")
COGNITIVE_OBSERVER = (os.environ.get("COGNITIVE_CORE", B.get("COGNITIVE_CORE", "0")) == "1"
                      and bool(COGNITIVE_TOKEN))
SCENE = None
if COGNITIVE_OBSERVER:
    try:
        from cognitive_scene import SceneSampler
        SCENE = SceneSampler()
    except ImportError:
        pass
FACE_DIAGNOSTICS = None
if E.get("SENTRY_FACE_DIAGNOSTICS", "1") == "1":
    from cognitive_scene import FaceDiagnostics
    FACE_DIAGNOSTICS = FaceDiagnostics()
HA, HTOK = E.get("HA_URL", "http://homeassistant.local:8123"), E.get("HA_PUB_TOKEN", "")
SAFETY = E.get("SAFETY_URL", "http://meccy-pi.local:8780"); SNAP = E.get("SNAP_URL", "http://meccy-pi.local:8770/snap.jpg")
V1 = E.get("V1_URL", "http://127.0.0.1:8765")
PLAYER = E.get("SENTRY_PLAYER", "media_player.barnett_pi5_voice_media_player")
TTS = E.get("SENTRY_TTS", "tts.kokoro"); VOICE = E.get("SENTRY_VOICE", "af_heart")
NOTIFY = [s for s in E.get("SENTRY_NOTIFY", "persistent_notification,mobile_app_pixel_10_pro").split(",") if s]
GREET_CD = float(E.get("SENTRY_GREET_COOLDOWN_S", "30")); UNKNOWN_CD = float(E.get("SENTRY_UNKNOWN_COOLDOWN_S", "30"))
UNKNOWN_HITS = int(E.get("SENTRY_UNKNOWN_HITS", "1"))   # need N unknown-face frames in a row (avoids one bad frame)
JOKE_EVERY = float(E.get("SENTRY_JOKE_EVERY_S", "60")); GESTURES = E.get("SENTRY_GESTURES", "1") == "1"
PERIOD = float(E.get("SENTRY_PERIOD_S", "1.0")); DRY = E.get("SENTRY_DRY", "0") == "1"
SHADOW_LOG = shadow_log.enabled(E)   # SENTRY_SHADOW_LOG=1 in sentry.env adds one "seen ..." line per recognition (ADR 0002); default off
ARRIVAL_GREETINGS = ArrivalGreetings() if DIRECTED or E.get("SENTRY_SOCIAL_GREETINGS", "0").strip() == "1" else None
OBSERVED_ARRIVALS = (ARRIVAL_GREETINGS or ArrivalGreetings()) if COGNITIVE_OBSERVER else None
NEXT_VOICE_READ = 0.0
MAX_GREETING_AGE_S = 2.0
def _load_call():
    """Spoken-name overrides (full name -> what to call them). Lives in a gitignored local file; see call_names.example.json."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "call_names.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}
CALL = _load_call()
UNK_GREETS = ["Hello there! I don't think we've met.", "Hi! Welcome. I'm Meccanoid, on sentry duty.", "Hello, stranger. Nice to see you."]
sys.path.insert(0, os.path.expanduser("~/meccanoid-brain"))
try:
    import jokes as J; JOKES = list(J.DAD_JOKES_EXTRA) + list(J.ROBOT_JOKES)
except Exception:
    JOKES = ["I'd tell you a robot joke, but my sense of humor is still in beta."]
GREETS = ["Hi {n}! Sentry Meccanoid on duty.", "Hello {n}, all quiet here.", "Hey {n}, good to see you."]
log = logging.getLogger("sentry"); cli = httpx.Client(timeout=5.0)

def st():
    try: return cli.get(SAFETY + "/state", timeout=2.0).json()
    except Exception: return None
def active(s): return bool(s) and s.get("state") == "ACTIVE" and s.get("mode") in ("sentry", "roast", "explore", "patrol")
ROAST_GAP = float(E.get("ROAST_GAP_S", "1.75")); ROAST_STREAK = int(E.get("ROAST_STREAK", "5")); ROAST_LOST_S = float(E.get("ROAST_LOST_S", "6"))
ROAST_OPEN = ["Roast mode is on. Step up and get destroyed.", "Alright, roast mode. Who wants to get humbled first?"]
ROAST_IDLE = ["Nobody? Cowards. Step in front of the camera.", "I can't roast what I can't see. Get over here.", "Come on, I didn't charge my battery for nothing."]

def roast_session():
    """2026-10-30 (Stacey t190u, tuned t193u): adult roast mode. Streaks: once a face is picked, at least ROAST_STREAK roasts
    in a row on that person (no per-person cooldown inside a streak) before switching; if they leave the frame for
    ROAST_LOST_S it moves on. ~ROAST_GAP s between roasts. Wheels stay locked (motion-safety refuses drive outside explore).
    Dashboard knobs are read once here and kept until roast mode ends."""
    cfg = SET.all_settings()
    roast.begin(cfg["roast_profanity"], cfg["roast_use_llm"])
    voice, gap = cfg["voice"], cfg["roast_gap_s"]
    streak_max, name_first = cfg["roast_streak"], cfg["roast_name_first"]
    gestures_on = cfg["sentry_gestures"]
    log.info("roast started"); quiet_since = time.time(); moves = ["dab", "hit", "hands"]; k = 0
    if not DIRECTED: moves.append("wave")
    target = None; streak = 0; seen = {}
    o = random.choice(ROAST_OPEN); log.info("roast opener: %s -> %s", o, interact(o, voice, "roast"))
    while True:
        t0 = time.time(); s = st()
        if not (bool(s) and s.get("state") == "ACTIVE" and s.get("mode") == "roast"):
            log.info("roast ended: state=%s mode=%s", s and s.get("state"), s and s.get("mode")); return
        t_seen = time.monotonic()
        scene = {}
        try:
            who, faces, score = look(require_detection=True, scene=scene) if COGNITIVE_OBSERVER else look()
        except Exception as e:
            log.warning("look failed: %s", type(e).__name__)
            who, faces, score = None, 0, None
            cognitive_seen(t_seen, "roast", available=bool(scene), **scene)
        else:
            cognitive_seen(t_seen, "roast", faces=faces, name=who, confidence=score, **scene)
        now = time.time(); key = who or ("?" if faces else None)
        if key: seen[key] = now; quiet_since = now
        if target and now - seen.get(target, 0) > ROAST_LOST_S:
            log.info("roast target %s left after %d roasts", target, streak); target = None
        if key and (target is None or (streak >= streak_max and key != target)):
            if target: log.info("roast switching %s -> %s after %d roasts", target, key, streak)
            target, streak = key, 0
        if target and now >= BUSY_UNTIL[0] + gap:
            if DIRECTED and not voice_idle():
                time.sleep(max(0.0, PERIOD - (time.time() - t0)))
                continue
            text, src = roast.roast_for(None if target == "?" else target, say_name=(streak == 0 and name_first))  # t196u: name on first roast of a streak only
            s = st()
            if not (s and s.get("mode") == "roast" and s.get("state") == "ACTIVE"): continue
            move = moves[k % len(moves)] if gestures_on else None
            accepted = interact(text, voice, "roast", move, deadline=t_seen + ROAST_LOST_S)
            if DIRECTED and not accepted:
                BUSY_UNTIL[0] = time.time() + 1.5 + 0.075 * len(text)
            log.info("roast %s #%d (%s): %s -> %s", target, streak + 1, src, text, accepted)
            if accepted or not DIRECTED:
                streak += 1
                if move:
                    if not DIRECTED: gestures.run_async(SAFETY, STOK, move, DRY, expected_mode="roast")
                    k += 1
        elif not target and now - quiet_since > 45 and now >= BUSY_UNTIL[0]:
            quiet_since = now; o = random.choice(ROAST_IDLE); log.info("roast heckle: %s -> %s", o, interact(o, voice, "roast"))
        time.sleep(max(0.0, PERIOD - (time.time() - t0)))

def ha(domain, service, data):
    if DRY: log.info("DRY HA %s.%s %s", domain, service, data); return True
    try:
        r = cli.post(f"{HA}/api/services/{domain}/{service}", json=data, headers={"Authorization": "Bearer " + HTOK}, timeout=8.0)
        return r.status_code < 300
    except Exception as e: log.warning("HA %s.%s failed: %s", domain, service, type(e).__name__); return False
BUSY_UNTIL = [0.0]
def say(text, voice):
    BUSY_UNTIL[0] = time.time() + 1.5 + 0.075 * len(text)   # rough speaking time, so jokes don't cut greetings off
    return ha("tts", "speak", {"entity_id": TTS, "media_player_entity_id": PLAYER, "message": text, "options": {"voice": voice}})

def interact(text, voice, source, gesture=None, *, deadline=None):
    return offer_interaction(text, voice, source, gesture, deadline=deadline).accepted


def offer_interaction(text, voice, source, gesture=None, *, deadline=None, pending=None):
    if not DIRECTED:
        if pending is not None and not greeting_available(deadline - (MAX_GREETING_AGE_S - shadow_log.FRAME_MAX_AGE_S)):
            return Admission("retry", "voice_unavailable_or_busy")
        if not say(text, voice):
            return Admission("unknown", "tts_unconfirmed")
        if pending is not None and gesture and time.monotonic() < deadline:
            gestures.run_async(SAFETY, STOK, gesture, DRY, expected_mode="sentry")
        return Admission("accepted", "accepted")

    now = time.monotonic()
    ttl = 1.0 if deadline is None else min(1.0, deadline - now)
    if DRY or not INTERACTION_TOKEN or ttl <= 0:
        return Admission("denied", "expired_or_disabled")
    body = {"source": source, "text": text, "voice": voice,
            "event_id": pending.id if pending is not None else uuid.uuid4().hex, "ttl_s": ttl}
    if pending is not None:
        body["pending"] = True
    try:
        response = cli.post("http://127.0.0.1:8775/interaction/offer", timeout=1.5,
                            headers={"Authorization": "Bearer " + INTERACTION_TOKEN}, json=body)
        response.raise_for_status()
        result = response.json()
        if result.get("accepted") is not True:
            outcome = result.get("outcome")
            return Admission(outcome if outcome in ("retry", "denied", "unknown") else "unknown",
                             result.get("reason", "admission_unconfirmed"))
    except (httpx.HTTPError, ValueError, AttributeError):
        # A lost response may follow a successful TTS dispatch.
        return Admission("unknown", "admission_unconfirmed")
    BUSY_UNTIL[0] = time.time() + 1.5 + 0.075 * len(text)
    if gesture and (deadline is None or time.monotonic() < deadline):
        mode = "sentry" if source == "greeting" else "roast"
        gestures.run_async(SAFETY, STOK, gesture, DRY, expected_mode=mode)
    return Admission("accepted", "accepted")


def notify(title, msg, image=None):
    for n in NOTIFY:
        if n == "persistent_notification": ha("persistent_notification", "create", {"title": title, "message": msg, "notification_id": "meccanoid_sentry"})
        else:
            data = {"title": title, "message": msg}
            if image: data["data"] = {"image": image}
            ha("notify", n, data)

import camstream                                               # v2.1: MJPEG stream, /snap.jpg fallback
STREAM = E.get("STREAM_URL", "http://meccy-pi.local:8770/stream.mjpg")
CAM = camstream.MJPEGReader(STREAM) if E.get("USE_STREAM", "1") == "1" else None
def cognitive_seen(t_start, mode, *, available=True, voice=None, **evidence):
    if not COGNITIVE_OBSERVER or DRY:
        return
    try:
        response = cli.post("http://127.0.0.1:8775/cognitive/observations/sentry", timeout=0.25,
                 headers={"Authorization": "Bearer " + COGNITIVE_TOKEN}, json={
                     "age_s": time.monotonic() - t_start + shadow_log.FRAME_MAX_AGE_S,
                     "mode": mode, "available": available, "voice": voice, **evidence,
                 })
        response.raise_for_status()
        result = response.json()
        return result if isinstance(result, dict) else None
    except (httpx.HTTPError, ValueError):
        return None


def look(*, require_detection=False, scene=None, frame=None):
    started = time.monotonic()
    sample = CAM.latest_sample(max_age=1.0) if CAM else None
    if sample is not None:
        jpg, age = sample
        source = "stream"
    else:
        snap = cli.get(SNAP, timeout=3.0)
        if require_detection:
            snap.raise_for_status()
        jpg, age, source = snap.content, None, "snapshot"
    if require_detection and not jpg:
        raise ValueError("missing camera frame")
    if frame is not None:
        frame.update(source=source, receipt_age_ms=round(age * 1000) if age is not None else None,
                     digest=hashlib.blake2s(jpg, digest_size=8).digest())
    if scene is not None and SCENE is not None:
        scene.update(SCENE.sample(jpg))
    response = cli.post(V1 + "/people/identify?speak=0", content=jpg, timeout=8.0)
    if require_detection:
        response.raise_for_status()
    r = response.json()
    if require_detection:
        who, faces = r["who"], r["faces"]
        if (type(faces) is not int or faces < 0 or
                (who is not None and (not isinstance(who, str) or not who.strip() or faces == 0))):
            raise ValueError("invalid recognition response")
    else:
        who, faces = r.get("who"), int(r.get("faces") or 0)
    score = r.get("score")
    score = score if type(score) in (int, float) else None
    if frame is not None and FACE_DIAGNOSTICS is not None and not DRY:
        FACE_DIAGNOSTICS.submit(jpg, source, frame["receipt_age_ms"], faces, score,
                                round(1000 * (time.monotonic() - started)))
    return who, faces, score


def fresh_greeting_frame(t_look):
    return time.monotonic() - t_look + shadow_log.FRAME_MAX_AGE_S <= MAX_GREETING_AGE_S


def voice_idle():
    def entity_state(entity):
        try:
            response = cli.get(f"{HA}/api/states/{entity}", timeout=0.5,
                               headers={"Authorization": "Bearer " + HTOK, "Cache-Control": "no-cache"})
            response.raise_for_status()
            if response.headers.get("Age", "0") != "0":
                return None
            result = response.json()
            return result.get("state") if result.get("entity_id") == entity else None
        except (httpx.HTTPError, ValueError, AttributeError):
            return None

    return parse_ha_activity(entity_state(PLAYER), entity_state(SATELLITE)).speaker == "idle"


def greeting_available(t_look):
    """Gate the standalone arrival policy when the Director is disabled."""
    global NEXT_VOICE_READ
    now = time.monotonic()
    if time.time() < BUSY_UNTIL[0] or now < NEXT_VOICE_READ:
        return False
    NEXT_VOICE_READ = now + 1.0
    if not voice_idle():
        return False
    state = st()  # Recheck Sentry mode after the network reads, just before speech.
    return active(state) and state.get("mode") == "sentry" and fresh_greeting_frame(t_look)


def session():
    """Dashboard knobs are read once here and kept until sentry mode ends."""
    cfg = SET.all_settings()
    greet_cd, gestures_on = cfg["sentry_greet_cooldown_s"], cfg["sentry_gestures"]
    jokes_on, joke_every, voice = cfg["sentry_jokes"], cfg["sentry_joke_every_s"], cfg["voice"]
    log.info("sentry started"); last = {}; unk = 0; n = 0; next_joke = time.time() + joke_every; jbag = []
    pending = {}
    while True:
        t0 = time.time(); s = st()
        if not (active(s) and s.get("mode") == "sentry"):
            log.info("sentry ended: state=%s mode=%s", s and s.get("state"), s and s.get("mode")); return
        t_look = time.monotonic()
        scene, frame = {}, {}
        try:
            kwargs = {"require_detection": ARRIVAL_GREETINGS is not None or COGNITIVE_OBSERVER, "frame": frame}
            if COGNITIVE_OBSERVER:
                kwargs["scene"] = scene
            who, faces, score = look(**kwargs)
            observed = True
        except Exception as e:
            log.warning("look failed: %s", type(e).__name__)
            who, faces, score, observed = None, 0, None, False
        if SHADOW_LOG:
            line = shadow_log.seen_line(who, faces, score, t_look)
            if line: log.info("%s", line)
        now = time.time()
        unk = unk + 1 if faces and not who else 0
        legacy_due = (now - last.get(who, 0) >= greet_cd if who else
                      bool(faces) and unk >= UNKNOWN_HITS and now - last.get("?", 0) >= UNKNOWN_CD)
        speak = legacy_due
        tracker = ARRIVAL_GREETINGS or OBSERVED_ARRIVALS
        greeting = None
        if tracker is not None:
            tick = time.monotonic()
            fresh = observed and fresh_greeting_frame(t_look)
            due = tracker.observe(who, faces if fresh else None, tick)
            for key, item in list(pending.items()):
                if item.expired(tick) or key in tracker.departures:
                    log.info("greeting id=%s outcome=closed reason=%s", item.id,
                             "departed" if key in tracker.departures else "expired")
                    del pending[key]
            if ARRIVAL_GREETINGS is not None:
                if who is not None and due and tracker.presence_event:
                    if len(pending) >= 8:
                        pending.pop(next(iter(pending)))
                    pending[who.casefold()] = PendingGreeting(tracker.presence_event, tick)
                if who is not None:
                    greeting = pending.get(who.casefold()) if fresh else None
                    speak = (greeting is not None and tick >= greeting.next_attempt and
                             (greeting.attempts == 0 or frame.get("digest") is None or
                              frame["digest"] != greeting.last_frame))
                else:
                    speak = due and unk >= UNKNOWN_HITS and (DIRECTED or greeting_available(t_look))
                    if speak:
                        tracker.attempted(None, tick)
        if COGNITIVE_OBSERVER:
            evidence = {"faces": faces, "name": CALL.get(who, who), "confidence": score} if observed else {}
            if observed and tracker is not None:
                evidence.update(presence_event=tracker.presence_event, departures=tracker.departures)
            if greeting is not None:
                evidence["greeting_id"] = greeting.id
            cognitive_seen(t_look, "sentry", available=observed or bool(scene), voice=voice, **scene, **evidence)
        if speak:
            deadline = t_look + MAX_GREETING_AGE_S - shadow_log.FRAME_MAX_AGE_S
            move = ("wave" if who else "hands") if gestures_on else None
            if who:
                text = GREETS[n % len(GREETS)].format(n=CALL.get(who, who))
                if greeting is None:
                    accepted = interact(text, voice, "greeting", move, deadline=deadline)
                    n += 1
                else:
                    if greeting.attempts == 0:
                        tracker.attempted(who, time.monotonic())
                    decision = offer_interaction(text, voice, "greeting", move, deadline=deadline, pending=greeting)
                    accepted = decision.accepted
                    keep = greeting.record(decision, time.monotonic(), frame.get("digest"))
                    log.info("greeting id=%s outcome=%s reason=%s attempt=%d",
                             greeting.id, decision.outcome, decision.reason, greeting.attempts)
                    if not keep:
                        pending.pop(who.casefold(), None)
                        n += 1
                log.info("greet %s (score %s): %s", who, score, accepted)
            else:
                log.info("greet unknown: %s", interact(random.choice(UNK_GREETS), voice, "greeting", move, deadline=deadline))
        # Recognition alerts keep their own cooldown, even when speech is held.
        if legacy_due:
            last[who or "?"] = now
            if not DIRECTED and gestures_on and (ARRIVAL_GREETINGS is None or who is None):
                gestures.run_async(SAFETY, STOK, "wave" if who else "hands", DRY, expected_mode="sentry")
            if not who:
                notify("Meccanoid sentry", "Someone I don't recognize is in front of Meccanoid (%s). Camera: %s" % (time.strftime("%-I:%M %p"), SNAP.rsplit("/", 1)[0] + "/"))
                log.info("unknown face alert sent")
        if now >= next_joke and now >= BUSY_UNTIL[0] and not jokes_on: next_joke = now + joke_every
        if now >= next_joke and now >= BUSY_UNTIL[0]:
            if not jbag: jbag = random.sample(JOKES, len(JOKES))   # no repeats until all have been told
            j = jbag.pop(); next_joke = now + joke_every
            log.info("joke: %s -> %s", j[:60], interact(j, voice, "sentry_joke"))
        time.sleep(max(0.0, PERIOD - (time.time() - t0)))

def patrol_watch():
    """Motion only. The JPEG is the camera frame for the alert, not a face crop, and it is not sent to a recognizer."""
    import patrol
    cfg = SET.all_settings()
    log.info("patrol watch, duration %ss", cfg.get("patrol_s"))
    prev = None; last_note = 0.0
    while True:
        s = st()
        if not (s and s.get("state") == "ACTIVE" and s.get("mode") == "patrol"):
            log.info("patrol watch ended"); return
        frame = _patrol_frame()
        if patrol.changed(prev, frame) and time.time() - last_note > 30 and _PATROL_JPG:
            try: open(os.path.join(D, "patrol-latest.jpg"), "wb").write(_PATROL_JPG)
            except Exception: pass
            url = "http://%s:8775/patrol/latest.jpg" % E.get("MAC_HOST", "meccy-mac.local")
            notify("Meccanoid patrol", "Motion. " + url, image=url)
            last_note = time.time()
        prev = frame
        time.sleep(0.5)
_PATROL_JPG = b""
def _patrol_frame():
    global _PATROL_JPG
    try:
        import cv2, numpy as np
        jpg = CAM.latest(max_age=1.0) if CAM else None
        if jpg is None: jpg = cli.get(SNAP, timeout=3.0).content
        _PATROL_JPG = jpg
        return cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None

QUIPS_ON = E.get("EXPLORE_QUIPS", "1") == "1"                  # t481u vision quips; EXPLORE_QUIPS=0 in sentry.env turns them off
QUIP_MIN_S, QUIP_MAX_S = float(E.get("EXPLORE_QUIP_MIN_S", "25")), float(E.get("EXPLORE_QUIP_MAX_S", "40"))
QUIP_TIMEOUT = float(E.get("EXPLORE_QUIP_TIMEOUT_S", "8"))
def player_busy():
    """True while the Pi voice player is playing (e.g. the Pi's Explore gesture talk). Read only; any error counts as free."""
    if DRY or not HTOK: return False
    try:
        r = cli.get(f"{HA}/api/states/{PLAYER}", headers={"Authorization": "Bearer " + HTOK}, timeout=1.5)
        return r.status_code == 200 and r.json().get("state") == "playing"
    except Exception: return False
def grab():
    """One head-cam JPEG, in memory only (never written to disk)."""
    try:
        jpg = CAM.latest(max_age=1.0) if CAM else None
        return jpg if jpg is not None else cli.get(SNAP, timeout=3.0).content
    except Exception: return None
def explore_quip(profanity, recent=()):
    """One vision quip: frame -> local Ollama qwen2.5vl on this Mac -> (line or None, seconds). The frame never leaves the Mac."""
    t_start = time.monotonic()
    jpg = grab()
    if COGNITIVE_OBSERVER and SCENE is not None:
        scene = SCENE.sample(jpg, comparison_s=max(4, QUIP_MAX_S + 8)) if jpg else {}
        result = cognitive_seen(t_start, "explore", available=bool(scene), **scene)
        if result is not None and result.get("allow_quip") is False:
            return None, time.monotonic() - t_start
    try: return quips.quip(jpg, cli.post, profanity, QUIP_TIMEOUT, recent)
    finally: del jpg

def explore_jokes():
    """t236u: optional jokes while exploring (speech only; driving stays with the Pi explorer + motion-safety). Off by default.
    t481u: plus a sarcastic line about what the head cam sees every 25-40 s (EXPLORE_QUIPS, on by default).
    Joke knobs are read once when explore mode starts, not on each short drive cycle."""
    cfg = SET.all_settings()
    every, jokes_on, voice = cfg["explore_joke_every_s"], cfg["explore_jokes"], cfg["voice"]
    profanity = bool(cfg.get("roast_profanity", False))
    log.info("explore jokes watcher started (quips=%s)", QUIPS_ON); jbag = []; next_joke = time.time() + every
    next_quip = time.time() + 12.0; recent = []
    if QUIPS_ON and not (COGNITIVE_OBSERVER and DIRECTED):
        threading.Thread(target=quips.warm, args=(cli.post,), daemon=True).start()
    while True:
        s = st()
        if not (active(s) and s.get("mode") == "explore"): log.info("explore jokes ended"); return
        now = time.time()
        if now >= next_joke and now >= BUSY_UNTIL[0]:
            next_joke = now + every
            if jokes_on:
                if not jbag: jbag = random.sample(JOKES, len(JOKES))
                j = jbag.pop(); log.info("explore joke: %s -> %s", j[:60], interact(j, voice, "explore_joke"))
        if QUIPS_ON and now >= next_quip and now >= BUSY_UNTIL[0]:
            busy = not voice_idle() if DIRECTED else player_busy()
            if busy: next_quip = now + 4.0
            else:
                next_quip = now + quips.next_gap(QUIP_MIN_S, QUIP_MAX_S)
                t_quip = time.monotonic()
                line, dt = explore_quip(profanity, recent)
                s = st()
                if (line and active(s) and s.get("mode") == "explore" and time.time() >= BUSY_UNTIL[0]
                        and (DIRECTED or not player_busy())):
                    accepted = interact(line, voice, "quip", deadline=t_quip + QUIP_TIMEOUT)
                    if accepted or not DIRECTED: recent = (recent + [line])[-6:]
                    log.info("explore quip (%.1fs): %s -> %s", dt, line, accepted)
                else: log.info("explore quip skipped (%.1fs, %s)", dt, "no line" if not line else "busy or mode ended")
        time.sleep(1.0)

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    log.info("sentry idle, watching %s (dry=%s)", SAFETY, DRY)
    while True:
        s = st()
        if active(s):
            fn = {"roast": roast_session, "sentry": session, "explore": explore_jokes, "patrol": patrol_watch}.get(s.get("mode"))
            if fn: fn()
        time.sleep(1.0)

if __name__ == "__main__": main()
