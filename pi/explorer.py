#!/usr/bin/env python3
"""Meccanoid v2 explore behavior (2026-10-30, Stacey approved option 1).
Idles until motion-safety reports state=ACTIVE, armed, mode=explore. Then wanders with short forward
bursts at >= BASE speed (with a short start kick), and backs up when sonar is close or a forward drive
is refused. It only drives via POST /drive on localhost (<= 400 ms per command), so STOP/ESTOP, heartbeat
trip, floor veto and run caps in motion-safety always win. Sonar is a movement aid, not a brake. Never opens the serial port."""
import json, os, random, sys, time, urllib.request, logging
import trim_cal, follow_steer, explore_arms, explore_talk
import explore_navigation as nav
from recovery_trace import RecoveryTrace
HERE = os.path.expanduser("~/safety")
TOK = ""
def bearer():
    global TOK
    if not TOK:
        sec = dict(l.strip().split("=", 1) for l in open(os.path.join(HERE, "secrets.env")) if "=" in l)
        TOK = sec["SAFETY_BEARER_TOKEN"]
    return TOK
URL = os.environ.get("SAFETY_URL", "http://127.0.0.1:8780")
HARD_MAX = 255                                            # existing motion-safety ceiling; not raised
BASE = int(os.environ.get("EXPLORE_SPEED", "110"))        # stall threshold on the 5 V bank is about 110
BOOST = float(os.environ.get("EXPLORE_BOOST", "1.9"))     # recovery only: 1.9x, still capped at 255
BOOST_S = float(os.environ.get("EXPLORE_BOOST_S", "0.3"))
KICK_S = float(os.environ.get("EXPLORE_KICK_S", "0.3"))    # forward launch from a stop, exactly HARD_MAX
TURN = int(os.environ.get("EXPLORE_TURN_SPEED", "120"))
DRIVE_S = float(os.environ.get("EXPLORE_DRIVE_S", "1.75"))  # midpoint of the old 1.0–2.5 s random burst
REST_S = float(os.environ.get("EXPLORE_REST_S", "0.7"))     # midpoint of the old 0.4–1.0 s pause; 0 allowed
DRIVE_MIN, DRIVE_MAX = 0.4, 120.0   # slider max 2 min; the whole active window, not forward only
REST_MIN, REST_MAX = 0.0, 60.0
KICK_MIN, KICK_MAX = 0.0, 1.5       # startup kick only; 0.3 matches the old boost pulse
# The robot is about 13 in / 33 cm wide. Sonar is one forward beam, so a
# shoulder can clip a corner while the front still looks clear. Defaults
# are half-width plus a front margin, then a 27 cm arc band (old 20–45).
BODY_CM = 33.0
CLEAR_MARGIN_CM = 11.5  # half-width + this ≈ 28 cm in front of the body
BACK_CM = int(os.environ.get("EXPLORE_BACK_CM", "%.0f" % (BODY_CM / 2.0 + CLEAR_MARGIN_CM)))
SLOW_CM = int(os.environ.get("EXPLORE_TURN_CM", "%.0f" % (BODY_CM / 2.0 + CLEAR_MARGIN_CM + 27.0)))
BACK_S = float(os.environ.get("EXPLORE_BACK_S", "1.5"))   # maximum obstacle backup; 0 skips it
BACK_S_MIN, BACK_S_MAX = 0.0, 5.0
TURN_MAX = float(os.environ.get("EXPLORE_TURN_MAX_S", "0.9"))  # cap for guided and timer-fallback turns
TURN_MAX_MIN, TURN_MAX_MAX = 0.3, 2.5
def _env_steer():
    try: return max(0, min(100, int(round(float(os.environ.get("EXPLORE_STEER", "65"))))))
    except Exception: return 65
STEER = _env_steer()                                     # 0 keeps stop, backup, and spin
# Floor-edge arcs use at least this strength (60 at full speed: inner 156 vs outer 255); the Steer slider
# still wins when it is higher. Steer 0 still means no arcs at all.
FLOOR_ARC_STEER = max(0, min(100, int(os.environ.get("FLOOR_ARC_STEER", "60"))))
MIN_MOVE = 110                                           # below this, a wheel only hums (same floor as safety trim)
BLIND_S = 4.0                                            # forward without a fresh sonar reading, then recover
STALL_S = 10.0                                           # commanded forward with no detected movement
# Fix B (2026-11-16): MOTION_STALL=1 (default) uses Mac /motion stall_suspect
# to recover in about 2 s, and always turns after a sonar/stall/blind avoid
# even when the floor looks all wood. MOTION_STALL=0 restores the 10 s rule
# and the old "no turn if the view is already preferred" skip.
def _env_flag(name, default="1"):
    return os.environ.get(name, default).strip().lower() not in ("0", "false", "no", "off")
MOTION_STALL = _env_flag("MOTION_STALL")
INTELLIGENT_EXPLORE = _env_flag("INTELLIGENT_EXPLORE")
_NAV = None  # one Navigation per Explore session
_EXPLORE_HALTED = False
def _default_motion_url():
    u = os.environ.get("MOTION_HINT_URL")
    if u: return u
    hint = os.environ.get("DEPTH_HINT_URL", "http://meccy-mac.local:8790/hint")
    return hint[:-5] + "/motion" if hint.endswith("/hint") else "http://meccy-mac.local:8790/motion"
MOTION_URL = _default_motion_url()
MOTION_TIMEOUT = 0.3
MOTION_MAX_AGE = 2.0
STALL_MOTION_S = 2.0
AVOID_TURN_MIN_S = 0.4
_MOTION_FETCH = None   # tests inject a callable; None means HTTP GET /motion
TICK = 0.2; CMD_MS = 300
_BLIND = {"since": None, "warned": False}
_STALL = {"t": 0.0, "fwd": 0.0, "mark": None, "sonar": None, "frame": None}
_JUST = {"avoided": False}
_ARC = {"side": None, "why": None, "cm": None, "count": 0, "encounter": None}
def _end_arc():
    """One line when an arc finishes. The side chosen for this obstacle is kept."""
    if not _ARC["side"]: return
    log.info("arc end %s (%s, %s cm)", _ARC["side"], _ARC["why"], "none" if _ARC["cm"] is None else _ARC["cm"])
    if _NAV is None:
        ARMS.cue("edge" if _ARC["why"] == "floor" else "phew")
    _ARC["side"] = None
    _ARC["why"] = None
    _ARC["cm"] = None
def _stop_arc():
    _end_arc()
    _ARC["encounter"] = None
def _note_arc(side, why, cm):
    shown = "none" if cm is None else cm
    if _ARC["side"] == side and _ARC["why"] == why:
        _ARC["cm"] = cm
        _ARC["count"] += 1
        return
    if _ARC["side"]: _end_arc()
    _ARC["side"], _ARC["why"], _ARC["cm"] = side, why, cm
    _ARC["count"] += 1
    log.info("arc start %s (%s, %s cm)", side, why, shown)
    if why == "floor":
        _log_hint("arc")
def _reset_blind():
    """The 4 s timer counts the next forward stretch only."""
    _BLIND["since"] = None
    _BLIND["warned"] = False
    _LAST_SONAR[0] = None
def _reset_stall():
    _STALL.update(t=0.0, fwd=0.0, mark=None, sonar=None, frame=None)

def _reset_sense():
    """A recovery or a new session also drops the 10 s no-movement clock."""
    _reset_blind()
    _reset_stall()
    _LAST_FLOOR.update(zones=None, t=0.0)
    _FAR_SINCE.clear()
    _TICK[0] += 1
def _new_session():
    _reset_sense()
    _CAM_NEAR.clear()
    _CAMSIDE[0] = None
    _JUST["avoided"] = False
    _stop_arc()
# v2.1 (2026-10-31): advisory turn hint from the Mac depth service. Used only to pick the turn side at an
# obstacle, and only if fresher than HINT_MAX_AGE; otherwise the old random choice. Safety is unchanged.
DEPTH_HINT = os.environ.get("DEPTH_HINT", "1") == "1"
HINT_URL = os.environ.get("DEPTH_HINT_URL", "http://meccy-mac.local:8790/hint")
HINT_MAX_AGE = float(os.environ.get("DEPTH_HINT_MAX_AGE", "1.0"))
FLOOR_HINT = os.environ.get("FLOOR_HINT", "1") == "1"
FLOOR_URL = os.environ.get("FLOOR_HINT_URL", "http://meccy-mac.local:8790/floor_hint")   # Dell chest cam since 2026-11-19
# Dell range is measured ahead of the wheels on the geometry-aware producer.
# The existing sonar priority and motion-safety checks still apply.
CAM_EARLY_CM = float(os.environ.get("CAM_EARLY_CM", "80"))
CAM_BACK_CM = float(os.environ.get("CAM_BACK_CM", "30"))
CAM_SIDE_CM = float(os.environ.get("CAM_SIDE_CM", "45"))    # a side this close: arc gently away from it
CAM_OPEN_CM = float(os.environ.get("CAM_OPEN_CM", "999"))   # "open" (floor reaches the horizon) counts as this
CAM_HOLD_S = float(os.environ.get("CAM_HOLD_S", "0.8"))      # brief carryover of close camera cues
CAM_DIFF = float(os.environ.get("CAM_DIFF", "1.3"))         # one side must be this much more open to choose it
FLOOR_MODES = ("stay on wood", "stay on carpet", "ignore")
FLOOR_MODE = "ignore"
FOLLOW_URL = os.environ.get("FOLLOW_HINT_URL", "http://meccy-mac.local:8790/follow_hint")
FOLLOW_SPEED, FOLLOW_CM = 110, 80.0
FOLLOW_LOST_S = 5.0
PATROL_S = 120.0
log = logging.getLogger("explorer")

def call(path, body=None, timeout=1.0):
    h = {"Authorization": "Bearer " + bearer(), "Content-Type": "application/json"}
    req = urllib.request.Request(URL + path, data=None if body is None else json.dumps(body).encode(), headers=h)
    try:
        r = urllib.request.urlopen(req, timeout=timeout); return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"{}")
        except Exception: return e.code, {}
    except Exception as e: return 0, {"error": type(e).__name__}

def state():
    st, s = call("/state"); return s if st == 200 else None
ARMS = explore_arms.Arms(lambda *a: call(*a), talk=explore_talk.Talker())

RECOVERY_TRACE = RecoveryTrace(os.path.join(HERE, "recovery-evidence.jsonl"),
                               enabled=os.environ.get("EXPLORE_RECOVERY_TRACE", "0") == "1")
NAV_EVENTS = explore_talk.NavigationObserver(ARMS.talk)
_NAV_PROGRESS_AFTER = 0.0


def can_drive(s):
    return bool(s) and s.get("state") == "ACTIVE" and s.get("armed") and s.get("mode") in ("explore", "calibrate", "follow", "patrol")
def allowed(s): return can_drive(s) and s.get("mode") == "explore"

class Stop(Exception): pass


class NavigationHalt(Stop):
    """End the current Explore mode after exhausted recovery or unavailable control."""

class RecoveryExhausted(NavigationHalt):
    """Intelligent Exploration reached its configured recovery limit."""


def _sonar_kind(s):
    """'close' = fresh obstacle, 'blocked' = floor or other non-sonar stop, 'missing' = no fresh range, 'clear' = fresh and open."""
    if not s: return "missing"
    blocked = s.get("drive_blocked") or ""
    if blocked and not str(blocked).startswith("sonar"): return "blocked"
    cm = s.get("sonar_cm")
    age = s.get("sonar_age_ms")
    if cm is None or (age is not None and age > 800): return "missing"
    return "close" if cm < SLOW_CM else "clear"
_UNREAD = object()

def _watch_forward(s, now, h=_UNREAD):
    """Track how long forward has gone without a fresh range. One warning per missing episode."""
    kind = _sonar_kind(s)
    if kind == "missing" and _cm(_cam_hint() if h is _UNREAD else h, "center") is not None:
        _BLIND["since"] = None; _BLIND["warned"] = False   # the Dell still sees ahead: not blind
        return "missing"
    if kind == "missing":
        if _BLIND["since"] is None: _BLIND["since"] = now
        if now - _BLIND["since"] >= BLIND_S:
            if not _BLIND["warned"]:
                age = None if not s else s.get("sonar_age_ms")
                log.warning("sonar missing or stale for %.0fs (last age %s ms); backing up", BLIND_S, "none" if age is None else age)
                _BLIND["warned"] = True
            return "blind"
        return "missing"
    if kind in ("clear", "close"):
        _BLIND["since"] = None; _BLIND["warned"] = False
    return kind

TRACE = []
MAP_URL = os.environ.get("MAP_URL", "http://meccy-mac.local:8775/map/segments")
def note_drive(l, r, dt, sonar):
    if dt <= 0: return
    floor = "wood" if FLOOR_MODE == "stay on wood" else "carpet" if FLOOR_MODE == "stay on carpet" else None
    TRACE.append({"dt": round(dt, 2), "l": int(l), "r": int(r), "trim": trim_cal.as_int(TRIM), "sonar": sonar, "floor": floor})
    del TRACE[:-80]
    if len(TRACE) >= 8: flush_trace()
def flush_trace():
    if not TRACE: return
    body = json.dumps({"segments": list(TRACE)}).encode(); TRACE.clear()
    try:
        req = urllib.request.Request(MAP_URL, data=body, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=0.5)
    except Exception:
        pass
def drive(l, r, secs, deadline=None, hold=False, stop=None):
    """Hold (l, r) for secs, re-sending every TICK and re-checking state; raise Stop the moment explore ends.
    deadline is the active-window end. No new motion command is sent at or after it. Sleep is one TICK, never secs.
    A straight segment may nudge the in-memory trim. That does not read Home Assistant."""
    t0 = time.time()
    before = _snap_frame() if _straight(l, r) and TRIM_START is not None else None
    arcs = _ARC["count"]
    try:
        return _drive_hold(l, r, secs, deadline, hold, stop)
    finally:
        note_drive(l, r, time.time() - t0, _LAST_SONAR[0])
        if before is not None and _ARC["count"] == arcs: _nudge_trim(before)
        _end_arc()

def _straight(l, r):
    return l > 0 and r > 0 and abs(l - r) <= 1

def _nudge_trim(before):
    global TRIM
    TRIM = trim_cal.nudge(TRIM, trim_cal.yaw_deg(before, _snap_frame()))

_LAST_SONAR = [None]
def _fresh_sonar(s):
    if not s or s.get("sonar_cm") is None: return False
    age = s.get("sonar_age_ms")
    return age is None or age <= 800
def _frame_moved(a, b, check_quality=False):
    try:
        import cv2, numpy as np
        def g(im):
            return cv2.resize(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), (80, 60)).astype("int16")
        a, b = g(a), g(b)
        if check_quality and (np.array_equal(a, b) or min(a.std(), b.std()) < 5):
            return None   # duplicate or low-contrast head frames are unavailable evidence
        return float(np.mean(np.abs(a - b))) > 12
    except Exception:
        return None if check_quality else False
def motion_status(fetch=None):
    """'stall' if Mac /motion reports a fresh stall_suspect, 'moving' if it
    reports motion, or None if the endpoint is off, stale, unknown, or unreachable.
    Short HTTP timeout; never raises."""
    if not MOTION_STALL: return None
    try:
        t = time.time()
        get = fetch if fetch is not None else _MOTION_FETCH
        if get is not None:
            h = get()
        else:
            h = json.loads(urllib.request.urlopen(MOTION_URL, timeout=MOTION_TIMEOUT).read())
        if not h or h.get("enabled") is False: return None
        age = h.get("age_s")
        if age is None or age + (time.time() - t) > MOTION_MAX_AGE: return None
        if h.get("stall_suspect"): return "stall"
        if h.get("moving") is True: return "moving"
        return None
    except Exception:
        return None

def _stall_due(s, now, motion_fetch=None, slow_only=False):
    """True after ~2 s of commanded forward when /motion reports stall_suspect
    (MOTION_STALL=1), or after 10 s with a sonar or camera signal that does not
    move. If /motion is unreachable, stale, off, or unknown, only the 10 s rule
    applies. slow_only uses seconds of locally matched forward drive commands,
    and excludes the fast head-flow trigger."""
    if _STALL["mark"] is not None and now - _STALL["mark"] < 1.0:
        return False
    sonar = s.get("sonar_cm") if _fresh_sonar(s) else None
    if slow_only and sonar is not None and not 0 < sonar < 999:
        sonar = None  # the no-echo sentinel cannot show that distance stayed constant
    frame = _snap_frame(timeout=0.12) if slow_only else _snap_frame()
    if _STALL["mark"] is None:
        _STALL.update(mark=now, sonar=sonar, frame=frame)
        return False
    dt = now - _STALL["mark"]
    echo_pair = _STALL["sonar"] is not None and sonar is not None
    frame_pair = _STALL["frame"] is not None and frame is not None
    head_moved = None
    if frame_pair:
        if slow_only:
            head_moved = _frame_moved(_STALL["frame"], frame, check_quality=True)
        else:
            head_moved = _frame_moved(_STALL["frame"], frame)
    had = echo_pair or head_moved is not None
    moved = bool(head_moved) or (echo_pair and abs(sonar - _STALL["sonar"]) > 2)
    _STALL["mark"] = now
    _STALL["sonar"] = sonar
    _STALL["frame"] = frame
    _STALL["fwd"] += dt
    mot = None if slow_only else motion_status(fetch=motion_fetch)
    if mot == "moving" or moved:
        _STALL["t"] = 0.0
        _STALL["fwd"] = 0.0
        return False
    if mot == "stall" and _STALL["fwd"] >= STALL_MOTION_S:
        log.warning("no movement for %.1fs of forward (stall_suspect); backing up", _STALL["fwd"])
        _STALL["t"] = 0.0
        _STALL["fwd"] = 0.0
        return True
    if not had:
        if slow_only:
            _STALL["t"] = 0.0
        return False
    _STALL["t"] += dt
    if _STALL["t"] < STALL_S: return False
    if slow_only:
        log.warning("no verified progress for %.0fs under forward command; trying bounded recovery", STALL_S)
    else:
        log.warning("no movement for %.0fs of forward; backing up", STALL_S)
    _STALL["t"] = 0.0
    _STALL["fwd"] = 0.0
    return True
def sonar_inner_frac(cm):
    """Full-strength inner/outer ratio. About 0.6 at 45 cm, a small reverse at 20 cm."""
    span = float(SLOW_CM - BACK_CM) or 1.0
    t = (float(SLOW_CM) - float(cm)) / span
    if t < 0: t = 0.0
    if t > 1: t = 1.0
    return 0.6 * (1.0 - t) + (-0.15) * t
def _min_move(v):
    """Drop a sub-stall PWM (it only hums) to a pivot or a real reverse."""
    if v == 0:
        return 0
    if abs(v) < MIN_MOVE:
        return 0 if v > 0 else -MIN_MOVE
    return int(v)

def _wheels(speed, side, inner_frac, strength=None):
    """Arc. Outer stays at speed and at least 100. Inner may be 0 (pivot) or a reverse.
    Steer strength 100 is this ratio. Lower strength stays closer to straight.
    A non-zero inner is never in 1..109, which only hums and does not roll."""
    speed = int(speed)
    outer = min(HARD_MAX, max(MIN_MOVE, speed))
    p = max(0.0, min(100.0, float(STEER if strength is None else strength))) / 100.0
    inner = _min_move(int(round(speed + p * (speed * inner_frac - speed))))
    inner = max(-HARD_MAX, min(HARD_MAX, inner))
    if side == "right": return outer, inner
    return inner, outer
def _sonar_side():
    """Turn away. Corridor: a fresh floor hint with exactly one bad side wins (arc away from it),
    so sonar and floor arcs cannot fight. Else depth hint, else the side already chosen, else random."""
    f = _floor_away()
    if f is not None:
        if _ARC["encounter"] != f: log.info("corridor sonar side %s (floor: other side is off)", f)
        _ARC["encounter"] = f; return f
    d, _why = pick_dir()
    if d == 1:
        _ARC["encounter"] = "right"; return "right"
    if d == -1:
        _ARC["encounter"] = "left"; return "left"
    if _ARC["encounter"] in ("left", "right"): return _ARC["encounter"]
    side = random.choice(("left", "right"))
    _ARC["encounter"] = side
    return side
def _urgent_floor(h, choice):
    if choice not in ("left", "right"):
        return None
    if h and _wheel_choice(h) == choice:
        return choice
    near = _zget(h, "near", "center")
    conf = _zget(h, "conf", "center")
    if near in ("wood", "carpet", "rug") and near != _want_floor() and conf is not None and conf >= CORRIDOR_CONF:
        return choice
    return None


def _urgent_camera(h, camera):
    if not camera:
        return None
    side, _, distance = camera
    other = "left" if side == "right" else "right"
    side_range = _cm(h, other, include_held=True)
    chosen_range = _cm(h, side, include_held=True)
    if side_range is not None and chosen_range is not None and side_range < CAM_SIDE_CM <= chosen_range:
        return side
    if distance < CAM_BACK_CM + 10 and open_dir(h) == (1 if side == "right" else -1):
        return side
    return None


def _forward_advice(s, now, h):
    """One decision per tick. Recoveries and imminent hazards outrank side commitment."""
    kind = _watch_forward(s, now, h)
    cm = s.get("sonar_cm")
    if kind == "blocked" or (kind == "close" and (cm < BACK_CM or STEER <= 0)):
        return s, None
    if kind == "blind":
        return "blind", None
    camera = cam_steer(h) if h else None
    if camera == "back":
        return "cam_back", None
    floor = floor_steer(h)
    if floor == "back":
        return "floor_back", None

    floor_urgent = _urgent_floor(h, floor)
    camera_urgent = _urgent_camera(h, camera)
    if floor_urgent and camera_urgent and floor_urgent != camera_urgent:
        return "cam_back", None
    urgent = floor_urgent or camera_urgent
    if floor and (floor_urgent or not camera_urgent):
        if STEER <= 0:
            return "floor_" + floor, None
        proposal = floor, 0.35, "floor", None
    elif camera_urgent and STEER > 0:
        proposal = camera[0], camera[1], "camera", camera[2]
    elif kind == "close":
        direction = open_dir(h) if h else None
        side = {1: "right", -1: "left"}.get(direction) or _NAV.side or random.choice(("left", "right"))
        proposal = side, sonar_inner_frac(cm), "sonar", cm
    elif camera and STEER > 0:
        proposal = camera[0], camera[1], "camera", camera[2]
    else:
        return None, None
    side, fraction, why, distance = proposal
    side = _NAV.choose_side(urgent or side, now, urgent=urgent is not None)
    return None, (side, fraction, why, distance)


def _track_forward(s, now, state_at, motion, result, arc):
    global _NAV_PROGRESS_AFTER
    clear = result is None and arc is None
    attempts = _NAV.attempts
    if RECOVERY_TRACE.attempt is not None:
        prior = _NAV.forward.last_sample if _NAV.forward is not None else None
        duplicate = bool(motion and prior is not None and motion.get("sample") == prior)
        RECOVERY_TRACE.observe("forward", s, _NAV.command, motion, duplicate=duplicate)
    progress = _NAV.observe_forward(s, motion, now, clear, state_at)
    if progress:
        RECOVERY_TRACE.finish_attempt("verified_recovery" if progress == "confirmed" else "progress_only")
        _NAV_PROGRESS_AFTER = now + 5
        log.info("Explore forward progress restored (%s)", progress)
        if progress == "confirmed":
            paired = ARMS.cue("recovered")
            NAV_EVENTS.publish("recovered", attempts, speech_paired=paired is True)
        else:
            NAV_EVENTS.publish("progress_only", attempts)
    elif not attempts and _NAV.progress_s >= nav.PROGRESS_S and now >= _NAV_PROGRESS_AFTER:
        _NAV_PROGRESS_AFTER = now + 5
        NAV_EVENTS.publish("progress")
    has_dell = _NAV.has_dell_motion(now)
    if has_dell:
        _reset_stall()
    if result is not None:
        return result
    if MOTION_STALL:
        if has_dell:
            if _NAV.stationary_s >= nav.STALL_S:
                log.warning("Dell sees %.1fs stationary under forward command; Nano delivery health unavailable", _NAV.stationary_s)
                NAV_EVENTS.publish("stall", attempts)
                return "stall"
        elif (_NAV.awaiting_since is None and _NAV.fallback_forward_s > 0
              and _stall_due(s, _NAV.fallback_forward_s, slow_only=True)):
            return "unverified"
    if _NAV.awaiting_since is not None and _NAV.pending_forward_s >= nav.PROGRESS_TIMEOUT_S:
        return "unverified"
    return None


def _drive_hold(l, r, secs, deadline, hold=False, stop=None):
    t0 = time.time(); end = t0 + secs
    while True:
        tick_started = time.time()
        _TICK[0] += 1
        s = state()
        if s and s.get("sonar_cm") is not None and (s.get("sonar_age_ms") or 0) <= 800:
            _LAST_SONAR[0] = s.get("sonar_cm")
        if _NAV is not None and s is None:
            raise NavigationHalt("motion-safety state unavailable")
        if not can_drive(s): raise Stop("state=%s mode=%s" % (s and s.get("state"), s and s.get("mode")))
        now = state_at = time.time()
        if deadline is not None and now >= deadline: return "budget"
        motion = None
        if _NAV is not None and (_NAV.phase is not None or l > 0 and r > 0):
            hint = _cam_hint()
            motion = hint.get("motion") if hint else None
            now = time.time()
            if _NAV.phase is not None:
                phase = _NAV.phase
                prior = phase.last_sample
                evidence = phase.observe(s, _NAV.command, motion, now, state_at)
                if RECOVERY_TRACE.attempt is not None:
                    duplicate = bool(motion and prior is not None and motion.get("sample") == prior)
                    RECOVERY_TRACE.observe(phase.kind, s, _NAV.command, motion,
                                           evidence=evidence[0] if evidence is not None else None, duplicate=duplicate)
            if deadline is not None and now >= deadline:
                return "budget"
        if stop is not None and stop(): return "seen"
        cmd_l, cmd_r = l, r
        if _NAV is not None and l > 0 and r > 0:
            result, arc = _forward_advice(s, now, hint)
            result = _track_forward(s, now, state_at, motion, result, arc)
            if result is not None:
                _stop_arc()
                return result
            if arc is not None:
                side, ratio, why, cm = arc
                strength = max(STEER, FLOOR_ARC_STEER) if why == "floor" else None
                cmd_l, cmd_r = _wheels(max(l, r), side, ratio, strength)
                _note_arc(side, why, None if cm is None else int(cm))
            else:
                _end_arc()
        elif l > 0 and r > 0 and not hold:
            if _stall_due(s, now):
                _stop_arc(); return "stall"
            kind = _watch_forward(s, now)
            if kind == "blocked":
                _stop_arc(); return s
            if kind == "blind":
                _stop_arc(); return "blind"
            if kind == "close":
                cm = s.get("sonar_cm")
                if cm is None or cm < BACK_CM or STEER <= 0:
                    _stop_arc(); return s
                side = _sonar_side()
                cmd_l, cmd_r = _wheels(max(l, r), side, sonar_inner_frac(cm))
                _note_arc(side, "sonar", cm)
            else:
                if kind == "clear": _ARC["encounter"] = None
                cam = cam_steer()
                if cam == "back":
                    _stop_arc(); return "cam_back"
                # 2026-11-19: the floor edge is checked on every tick and beats a camera arc (a 12 s camera arc
                # left once drove onto the carpet because the floor was skipped while it ran).
                turn = floor_steer()
                if turn is None and cam is not None and STEER > 0:
                    side, frac, cm = cam
                    cmd_l, cmd_r = _wheels(max(l, r), side, frac)
                    _note_arc(side, "camera", int(cm))
                if turn == "back":
                    _stop_arc(); return "floor_back"
                if turn in ("left", "right"):
                    if STEER <= 0:
                        _stop_arc(); return "floor_" + turn
                    cmd_l, cmd_r = _wheels(max(l, r), turn, 0.35, max(STEER, FLOOR_ARC_STEER))
                    _note_arc(turn, "floor", None)
                elif cam is None:
                    _end_arc()
        if _NAV is not None and deadline is not None and time.time() >= deadline:
            return "budget"
        data = {"l": int(cmd_l), "r": int(cmd_r), "ms": CMD_MS, "trim": trim_cal.as_int(TRIM), "trim_rev": REV_TRIM}
        if _ARC["side"] or l < 0 or r < 0 or (_NAV is not None and (_NAV.phase or _NAV.awaiting_since is not None)):
            data["arm_inhibit"] = True
        st, res = call("/drive", data)
        if st != 200:
            if _NAV is not None:
                raise NavigationHalt("motion-safety drive request %s" % ("unavailable" if st == 0 else "refused (%s)" % st))
            raise Stop("drive refused %s %s" % (st, res.get("result")))
        now = time.time()
        if _NAV is not None:
            _NAV.command = (cmd_l, cmd_r)
            if l > 0 and r > 0:
                if _NAV.forward is None:
                    _NAV.forward = nav.MotionWindow("forward", now)
            else:
                _NAV.forward = None
        if deadline is not None and now >= deadline: return "budget"
        if now >= end: return None
        if _NAV is not None:
            time.sleep(max(0.0, TICK - (now - tick_started)))
        else:
            time.sleep(TICK)

def boosted(l, r, secs, deadline=None, stop=None):
    if deadline is not None and time.time() >= deadline: return "budget"
    k = min(255 / max(abs(l), abs(r), 1), BOOST)
    first = min(BOOST_S, secs)
    if deadline is not None: first = min(first, max(0.0, deadline - time.time()))
    s = drive(int(l * k), int(r * k), first, deadline, stop=stop) if first > 0 else None
    if s is not None: return s
    rest = max(0.0, secs - BOOST_S)
    if deadline is not None: rest = min(rest, max(0.0, deadline - time.time()))
    if rest <= 0: return "budget" if deadline is not None else None
    return drive(l, r, rest, deadline, stop=stop)

def launch_forward(speed, secs, deadline, break_free=False):
    """From rest: HARD_MAX for KICK_S, then the selected speed.
    break_free keeps the kick commanded even if sonar is already close, so a restart actually moves."""
    if deadline is not None and time.time() >= deadline: return "budget"
    kick = min(max(0.0, KICK_S), max(0.0, secs))
    if deadline is not None: kick = min(kick, max(0.0, deadline - time.time()))
    if kick > 0:
        s = drive(HARD_MAX, HARD_MAX, kick, deadline, hold=break_free)
        if s is not None: return s
    if deadline is not None and time.time() >= deadline: return "budget"
    remain = (deadline - time.time()) if deadline is not None else max(0.0, secs - kick)
    if remain <= 0: return "budget" if deadline is not None else None
    return drive(int(speed), int(speed), remain, deadline)

_LAST_FLOOR = {"zones": None, "t": 0.0}

# 2026-11-16 corridor fix (FLOOR_CORRIDOR=1, default on; 0 restores the old calls exactly).
# In a narrow wood strip the far band sees the wall and the carpet even when the robot is centered.
CORRIDOR = os.environ.get("FLOOR_CORRIDOR", "1") == "1"
CORRIDOR_CONF = 0.6      # a far-band side call under this uses the near band instead
CORRIDOR_FRAC = 0.15     # both sides off: arc only if one side's wood_frac is this much higher
CORRIDOR_MIN_TURN_S = 0.25  # a corridor turn runs at least this long before "lined up" can end it
# 2026-11-19: an unsure far-band side that keeps saying the wrong floor this long is believed anyway
# (10:20 PM run: far left said carpet at conf 0.1-0.4 for 5 s while the near band still said wood).
FAR_PERSIST_S = float(os.environ.get("FLOOR_FAR_PERSIST_S", "1.0"))   # 0 turns this off
_FAR_SINCE = {}          # side -> time the far band started saying a non-preferred floor
def _far_persist(side, lab, want):
    """True once the far label for this side has been a non-preferred floor for FAR_PERSIST_S."""
    if FAR_PERSIST_S <= 0 or lab not in ("wood", "carpet", "rug") or lab == want:
        _FAR_SINCE.pop(side, None); return False
    now = time.time()
    t0, last = _FAR_SINCE.get(side, (now, now))
    if now - last > 0.6: t0 = now          # a gap in hints restarts the count
    _FAR_SINCE[side] = (t0, now)
    return now - t0 >= FAR_PERSIST_S
def _zget(zones, key, side):
    v = zones.get(key) if isinstance(zones, dict) else None
    return v.get(side) if isinstance(v, dict) else None
def _side_label(zones, side):
    """The far-band side label, or the near band when the far call is unsure (corridor only,
    and only while the center itself is preferred)."""
    lab = zones.get(side)
    if not CORRIDOR: return lab
    want = _want_floor() or "wood"
    if not _center_ok(zones, want): return lab   # wall or carpet ahead: no near-band rescue for the sides
    conf, near = _zget(zones, "conf", side), _zget(zones, "near", side)
    persisted = _far_persist(side, lab, want)
    if conf is not None and conf < CORRIDOR_CONF and near in ("wood", "carpet", "rug") and not persisted:
        return near
    return lab
def _center_near(zones):
    """The center's near band (the floor right in front), else the center label."""
    near = _zget(zones, "near", "center")
    return near if near in ("wood", "carpet", "rug") else zones.get("center")
def _center_ok(zones, want):
    """Center counts as preferred: its label is, or its near band is with conf >= 0.6.
    A near-wood center with an unsure (< 0.6) far call is not enough: nose-to-wall
    (2026-11-16 17:13:20) read near wood, center carpet, conf 0.50, sonar missing."""
    if zones.get("center") == want: return True
    conf = _zget(zones, "conf", "center")
    return _center_near(zones) == want and conf is not None and conf >= CORRIDOR_CONF
def _frac_pref(zones, side, want):
    f = _zget(zones, "wood_frac", side)
    if f is None: return None
    return float(f) if want == "wood" else 1.0 - float(f)
def floor_choice(pref, zones):
    """Steering from a fresh floor hint. None means keep going. Never a hard stop.
    'left' or 'right' toward the side that is still preferred, even if the center
    is already preferred (a shoulder can be on carpet while the center looks like wood).
    'back' when none of the three zones is the preferred floor. A rug is neither.
    Corridor (default): side calls use the near band when the far call is unsure, and
    'back' only when the center is not preferred (see _center_ok). With both sides
    off and the center fine, keep straight, or (Steer > 0) arc gently toward a clearly better side."""
    want = {"stay on wood": "wood", "stay on carpet": "carpet"}.get(pref)
    if not want or not zones: return None
    labs = [zones.get(k) for k in ("left", "center", "right")]
    if any(z not in ("wood", "carpet", "rug") for z in labs): return None
    wheel_turn = _wheel_choice(zones)
    if wheel_turn:
        return wheel_turn
    left, right = _side_label(zones, "left") == want, _side_label(zones, "right") == want
    if left and not right: return "left"
    if right and not left: return "right"
    if not left and not right:
        if CORRIDOR and _center_ok(zones, want):
            fl, fr = _frac_pref(zones, "left", want), _frac_pref(zones, "right", want)
            if fl is not None and fr is not None and STEER > 0:  # Steer 0 never arcs; keep straight
                if fl - fr >= CORRIDOR_FRAC: _CORR["why"] = "arc left"; return "left"
                if fr - fl >= CORRIDOR_FRAC: _CORR["why"] = "arc right"; return "right"
            _CORR["why"] = "straight"
            return None
        return "back"
    return None
_CORR = {"why": None, "logged": None, "lined": False}
def _corridor_log(zones):
    """One line when the corridor rule overrides a 'back' (both sides off, center fine), not every tick."""
    why = _CORR["why"]; _CORR["why"] = None
    if why != _CORR["logged"]:
        if why:
            log.info("corridor %s: sides off, center near %s (L=%s/%s C=%s R=%s/%s), no backup", why,
                     _center_near(zones), zones.get("left"), _zget(zones, "near", "left"), zones.get("center"),
                     zones.get("right"), _zget(zones, "near", "right"))
        _CORR["logged"] = why
def _lined_up(zones):
    """Corridor stop for a turn or backup: center preferred with conf >= 0.6 and at least one side preferred."""
    want = _want_floor()
    if not (CORRIDOR and zones and want) or _wheel_choice(zones) or not _floor_clearance_known(zones):
        return False
    conf = _zget(zones, "conf", "center")
    if conf is None or conf < CORRIDOR_CONF: return False
    if not _center_ok(zones, want): return False
    return _side_label(zones, "left") == want or _side_label(zones, "right") == want
def _turn_done(t0, min_s=CORRIDOR_MIN_TURN_S):
    """Stop a turn or backup: whole view preferred, or (corridor, after min_s) lined up in a strip."""
    zones = _floor_zones()
    if _view_clear(zones): return True
    if (time.time() - t0) >= min_s and _lined_up(zones):
        _CORR["lined"] = True
        return True
    return False
def _floor_away():
    """Corridor: the side to arc toward when exactly one side is not the preferred floor, else None."""
    if not CORRIDOR: return None
    want = _want_floor()
    if not want: return None
    zones = _LAST_FLOOR.get("zones")
    if not zones or (time.time() - _LAST_FLOOR.get("t", 0)) > HINT_MAX_AGE:
        zones = _floor_zones()
        if zones is not None: _LAST_FLOOR.update(zones=zones, t=time.time())
    if not zones: return None
    left, right = _side_label(zones, "left") == want, _side_label(zones, "right") == want
    if left and not right: return "left"
    if right and not left: return "right"
    return None
CALIBRATING = False
def _want_floor():
    return {"stay on wood": "wood", "stay on carpet": "carpet"}.get(FLOOR_MODE)
_CAM = {"tick": -1, "t": 0.0, "h": None}
_CAM_NEAR = {}  # zone -> (observation time, close range or surface)
_TICK = [0]   # _drive_hold advances it each loop, so floor and obstacle checks in one tick share one request
_CAM_FETCH = None   # tests inject a callable; None means HTTP GET FLOOR_URL
def _cam_hint():
    """The fresh Dell /floor_hint (words plus near_cm), or None. Cached within one drive tick so floor
    and obstacle checks share one request. Never raises."""
    if CALIBRATING or not FLOOR_HINT: return None
    request_at = time.time()
    if _CAM["tick"] == _TICK[0] and request_at - _CAM["t"] < 0.25:
        return _CAM["h"]
    h = None
    try:
        h = _CAM_FETCH() if _CAM_FETCH is not None else json.loads(urllib.request.urlopen(FLOOR_URL, timeout=0.3).read())
        now = time.time()
        age = float(h["age_s"]) + (now - request_at)
        if not 0 <= age <= HINT_MAX_AGE:
            h = None
        else:
            if isinstance(h.get("range_state"), dict):
                h = _with_close_cues(h, now, age)
            motion = h.get("motion")
            if isinstance(motion, dict) and isinstance(motion.get("age_s"), (int, float)):
                h = dict(h, motion=dict(motion, age_s=motion["age_s"] + (now - request_at)))
    except Exception:
        h = None
    _CAM.update(tick=_TICK[0], t=request_at, h=h)
    return h
def _wheel_edge(h, side, want):
    patch = _zget(h, "wheel_floor", side) or {}
    label = patch.get("label")
    return (want is not None and label in ("wood", "carpet", "rug")
            and label != want and patch.get("conf", 0) >= CORRIDOR_CONF)

def _with_close_cues(h, now, age):
    """Carry forward a recently observed hazard when it drops below the image."""
    stamp = now - age
    sides = ("left", "right")
    want = _want_floor()
    wheel_edges = {side for side in sides if _wheel_edge(h, side, want)}
    # A repeated HTTP read of the same observation cannot refresh its hold.
    sample = h.get("ts")
    if sample is None or sample != _CAM_NEAR.get("sample"):
        _CAM_NEAR["sample"] = sample
        blind_limit = float(h.get("blind_cm", 0.0)) + 5
        for side in ("left", "center", "right"):
            cm = _cm(h, side)
            limit = min(CAM_EARLY_CM if side == "center" else CAM_SIDE_CM, blind_limit)
            if cm is not None and cm <= limit and _zget(h, "range_state", side) in ("edge", "occluded"):
                _CAM_NEAR[side] = (stamp, cm)
        for side in wheel_edges:
            _CAM_NEAR["wheel_" + side] = (stamp, want)

    held_cm = {}
    for side in ("left", "center", "right"):
        seen, cm = _CAM_NEAR.get(side, (0, None))
        if cm is not None and 0 <= now - seen < CAM_HOLD_S:
            held_cm[side] = cm
    if want:
        for side in sides:
            seen, pref = _CAM_NEAR.get("wheel_" + side, (0, None))
            if pref == want and 0 <= now - seen < CAM_HOLD_S:
                wheel_edges.add(side)
    return dict(h, _held_cm=held_cm, _wheel_edges=wheel_edges)

def _wheel_choice(zones):
    edges = zones.get("_wheel_edges", ())
    if len(edges) == 2:
        return "back"
    if edges:
        return "right" if "left" in edges else "left"
    return None

def _floor_clearance_known(zones):
    return _zget(zones, "range_state", "center") not in ("unknown", "occluded")

def _floor_zones(h=_UNREAD):
    """Fresh left/center/right labels, or None when the camera hint cannot guide."""
    if _want_floor() is None: return None
    h = _cam_hint() if h is _UNREAD else h
    if not h or any(h.get(k) not in ("wood", "carpet", "rug") for k in ("left", "center", "right")): return None
    return h
def _cm(h, side, include_held=False):
    """Read wheel-relative range or the legacy Dell payload. Only explicit open counts as clear."""
    if not isinstance(h, dict):
        return None
    ranges = h.get("near_cm")
    ranges = ranges if isinstance(ranges, dict) else {}
    status = _zget(h, "range_state", side)
    cm = ranges.get(side)
    legacy_open = not isinstance(h.get("range_state"), dict) and side in ranges and cm is None
    if status == "open" or legacy_open:
        cm = CAM_OPEN_CM
    elif status not in (None, "edge", "occluded"):
        cm = None
    held = _zget(h, "_held_cm", side) if include_held else None
    if held is not None:
        return held if cm is None else min(float(cm), held)
    return None if cm is None else float(cm)

def open_dir(h=None):
    """+1 right / -1 left toward the clearly more open side from the Dell, else None."""
    h = _cam_hint() if h is None else h
    l, r = _cm(h, "left", include_held=True), _cm(h, "right", include_held=True)
    if l is None or r is None: return None
    if r >= l * CAM_DIFF: return 1
    if l >= r * CAM_DIFF: return -1
    return None
def pick_dir():
    """Turn side: Dell more-open side, else head depth hint, else None. Returns (dir, why)."""
    d = open_dir()
    if d is not None: return d, "camera open side"
    d = hint_dir()
    return (d, "depth hint") if d is not None else (None, None)
def cam_inner_frac(cm):
    """Like sonar_inner_frac but over CAM_EARLY_CM..CAM_BACK_CM: gentle arc far out, pivot-ish close in."""
    span = float(CAM_EARLY_CM - CAM_BACK_CM) or 1.0
    t = max(0.0, min(1.0, (CAM_EARLY_CM - float(cm)) / span))
    return 0.6 * (1.0 - t) + (-0.15) * t
_CAMSIDE = [None]   # side picked for the current close-in; kept while the center stays near (no left/right flip-flop)
def cam_steer(h=None):
    """Turn-early cue from the Dell. None (keep going), "back" (something within CAM_BACK_CM ahead),
    or (side, inner_frac, cm). Advisory only: motion-safety still decides every /drive."""
    h = _cam_hint() if h is None else h
    c = _cm(h, "center", include_held=True)
    if c is None: return None
    l, r = _cm(h, "left", include_held=True), _cm(h, "right", include_held=True)
    if c < CAM_BACK_CM: return "back"
    if c < CAM_EARLY_CM:
        d = open_dir(h)
        if d is not None: side = "right" if d == 1 else "left"
        elif _CAMSIDE[0]: side = _CAMSIDE[0]
        else: side = "right" if (r or 0) >= (l or 0) else "left"
        _CAMSIDE[0] = side
        return side, cam_inner_frac(c), c
    _CAMSIDE[0] = None
    legacy = not h.get("range_state")
    if l is not None and l < CAM_SIDE_CM and (r is None and legacy or r is not None and r >= CAM_SIDE_CM):
        return "right", 0.6, l
    if r is not None and r < CAM_SIDE_CM and (l is None and legacy or l is not None and l >= CAM_SIDE_CM):
        return "left", 0.6, r
    return None
def _center_preferred(zones):
    want = _want_floor()
    return bool(zones and want and zones.get("center") == want)
def _view_clear(zones=None):
    """True when left, center, and right all show the preferred floor."""
    if zones is None:
        zones = _floor_zones()
    want = _want_floor()
    return bool(zones and want and not _wheel_choice(zones) and _floor_clearance_known(zones)
                and all(zones.get(z) == want for z in ("left", "center", "right")))
def _best_turn(zones):
    """-1 turn left, +1 turn right, 0 the whole view is already preferred, None if the sides tie."""
    if not zones or _want_floor() is None: return None
    wheel_turn = _wheel_choice(zones)
    if wheel_turn in ("left", "right"):
        return -1 if wheel_turn == "left" else 1
    if _view_clear(zones): return 0
    want = _want_floor()
    left, right = _side_label(zones, "left") == want, _side_label(zones, "right") == want
    if left and not right: return -1
    if right and not left: return 1
    return None
def floor_steer(h=_UNREAD):
    """One hint. A stale or missing hint that last saw a bad edge keeps that cue for 2 s."""
    zones = _floor_zones() if h is _UNREAD else _floor_zones(h)
    if zones is not None:
        _LAST_FLOOR.update(zones=zones, t=time.time())
        choice = floor_choice(FLOOR_MODE, zones)
        _corridor_log(zones)
        return choice
    prev = _LAST_FLOOR.get("zones")
    if prev and (time.time() - _LAST_FLOOR.get("t", 0)) < 2.0:
        choice = floor_choice(FLOOR_MODE, dict(prev, _wheel_edges=()))
        if choice:
            return choice
    return None
def hint_dir(fetch=None):
    """Return +1 (spin right), -1 (spin left) or None. Never raises. Rejects stale hints (Mac clock skew
    is avoided by trusting the server-computed age_s plus our own request time)."""
    if not DEPTH_HINT: return None
    try:
        t = time.time()
        h = fetch() if fetch else json.loads(urllib.request.urlopen(HINT_URL, timeout=0.3).read())
        age = h.get("age_s")
        if age is None or age + (time.time() - t) > HINT_MAX_AGE: return None
        return {"right": 1, "left": -1}.get(h.get("dir"))
    except Exception:
        return None

def _avoid_turn_dur(min_s=None):
    """A turn lasts at least min_s (default 0.4 s after a forced avoid) and
    never past the Max turn time slider."""
    need = AVOID_TURN_MIN_S if min_s is None else float(min_s)
    if need < 0: need = 0.0
    return min(TURN_MAX, need) if need else TURN_MAX

def _timed_turn(min_s=None):
    h, why = pick_dir(); d = h if h is not None else random.choice((-1, 1))
    log.info("turn %s (%s)", "right" if d > 0 else "left", why or "random")
    if min_s is not None:
        dur = _avoid_turn_dur(min_s)
    else:
        dur = random.uniform(min(0.8, TURN_MAX), TURN_MAX)
    if dur > 0: boosted(TURN * d, -TURN * d, dur, None)
def _log_hint(prefix):
    zones = _LAST_FLOOR.get("zones") or _floor_zones() or {}
    cm = (_cam_hint() or {}).get("near_cm")
    log.info("%s floor L=%s C=%s R=%s cam near_cm %s", prefix, zones.get("left"), zones.get("center"), zones.get("right"), cm)

def _guided_backup(secs, early_stop=False):
    """Back up for secs. Floor-edge recovery can stop once the whole view is preferred,
    but only after a short minimum so the body is off the rug. Stall, blind, and a close
    sonar reading always use the full timer — wood ahead is not a reason to skip the backup."""
    if secs <= 0:
        return
    if (not early_stop) or _floor_zones() is None:
        log.info("backup for %.1fs", secs)
        boosted(-BASE, -BASE, secs, None)
        return
    min_s = min(0.5, secs)
    log.info("backup until the view is preferred floor, min %.1fs max %.1fs", min_s, secs)
    t0 = time.time(); _CORR["lined"] = False
    def done():
        return (time.time() - t0) >= min_s and _turn_done(t0, min_s)
    if boosted(-BASE, -BASE, secs, None, stop=done) == "seen":
        log.info("corridor lined up (center + one side), backup done" if _CORR["lined"] else "view is the preferred floor, backup done")
def _guided_turn(force_min_s=None):
    """Turn toward the side with the preferred floor. Stop when left, center, and
    right are all that floor, so a shoulder has cleared carpet or a corner.
    No camera hint keeps the timed turn. The turn never runs past the Max turn time slider.
    force_min_s: after a sonar, stall, or blind avoid, still turn at least this
    long (capped by the slider) even when the view is already preferred."""
    zones = _floor_zones()
    if zones is None:
        _timed_turn(min_s=force_min_s)
        return
    side = _best_turn(zones)
    if side == 0:
        if MOTION_STALL and force_min_s:
            dur = _avoid_turn_dur(force_min_s)
            log.info("view is already the preferred floor, turning %.1fs anyway", dur)
            _timed_turn(min_s=force_min_s)
            return
        log.info("view is already the preferred floor, no turn")
        return
    if side is None:
        h, why = pick_dir(); d = h if h is not None else random.choice((-1, 1))
        why = why or "random"
    else:
        d = side
        why = "floor"
    log.info("turn %s (%s) until the view is preferred floor, max %.1fs", "right" if d > 0 else "left", why, TURN_MAX)
    t0 = time.time(); _CORR["lined"] = False
    if boosted(TURN * d, -TURN * d, TURN_MAX, None, stop=lambda: _turn_done(t0)) == "seen":
        log.info("corridor lined up (center + one side), turn done" if _CORR["lined"] else "view is the preferred floor, turn done")
def avoid(s, deadline=None, force=False, backup_s=None, reason=None):
    """Back up, then turn. A floor-edge recovery can stop when the whole view is preferred.
    Stall, blind, and close sonar always use the Reverse time timer. STOP, heartbeat, and
    the mode cap still abort. force=True backs up even with no fresh range. 0 skips the backup."""
    cm = None if not s else s.get("sonar_cm")
    log.info("obstacle (sonar %s cm, blocked %s, reason %s): avoiding", cm, None if not s else s.get("drive_blocked"), reason or "sonar")
    _TICK[0] += 1   # fresh camera read for this recovery
    _log_hint("avoid")
    if _NAV is not None:
        try: _navigate_recovery(s, reason or "sonar")
        finally: _reset_sense()
        return
    if reason == "camera":
        try: _camera_avoid()
        finally: _reset_sense()
        return
    try:
        secs = BACK_S if backup_s is None else backup_s
        if secs > 0 and (force or _sonar_kind(s) == "close"):
            _guided_backup(secs, early_stop=(reason == "floor"))
        # Sonar, stall, and blind avoids always turn (Fix B). A floor-edge
        # recovery still skips the turn when the view is already preferred.
        force_turn = MOTION_STALL and reason != "floor"
        _guided_turn(force_min_s=AVOID_TURN_MIN_S if force_turn else None)
    finally:
        _reset_sense()

CAM_BACKUP_S = float(os.environ.get("CAM_BACKUP_S", "0.8"))
def _run_nav_phase(kind, left, right, seconds, clear=None):
    """Watch the maneuver and allow already captured evidence to arrive while stopped."""
    start = time.time()
    phase = nav.MotionWindow(kind, start)
    _NAV.phase = phase
    outcome = "interrupted"
    try:
        def done():
            return phase.observed and time.time() - start >= 0.25 and clear()
        boosted(left, right, seconds, start + seconds, stop=done if clear is not None else None)
        phase.end = time.time()
        drive(0, 0, nav.SETTLE_S)
        log.info("Explore recovery %s: %s (front sonar delta %s cm)", kind, phase.result, phase.sonar_delta)
        if phase.result != "observed":
            log.info("Explore recovery evidence phase=%s %s", kind, phase.diagnostics())
        outcome = phase.result
        return outcome
    finally:
        RECOVERY_TRACE.phase_end(kind, outcome)
        _NAV.phase = None


def _recovery_side(h, preferred):
    camera = cam_steer(h) if h else None
    camera_side = _urgent_camera(h, camera) if isinstance(camera, tuple) else None
    floor_side = _urgent_floor(h, preferred)
    if floor_side and camera_side and floor_side != camera_side:
        return None  # neither direction has clearance from both hazards
    urgent = floor_side or camera_side
    if urgent:
        return urgent

    if _NAV.last_turn is not None:
        alternate = "right" if _NAV.last_turn == "left" else "left"
        distance = _cm(h, alternate, include_held=True)
        if distance is None or distance >= CAM_SIDE_CM:
            return alternate
    direction = open_dir(h) if h else None
    return preferred or {1: "right", -1: "left"}.get(direction) or random.choice(("left", "right"))


def _navigate_recovery(s, reason, preferred=None):
    if _NAV.attempts >= nav.MAX_ATTEMPTS:
        raise RecoveryExhausted("recovery limit reached without confirmed forward progress")
    retry = _NAV.attempts > 0
    prior_backup = _NAV.backup_result
    _NAV.start_attempt(time.time())
    RECOVERY_TRACE.begin_attempt(reason, _NAV.attempts)
    NAV_EVENTS.publish("recovery_started", _NAV.attempts)
    log.info("Explore recovery attempt %d/%d (%s)", _NAV.attempts, nav.MAX_ATTEMPTS, reason)
    close = _sonar_kind(s) == "close"
    reverse = (reason in ("camera", "floor", "stall", "blind") or close) and preferred is None
    if retry and prior_backup == "stationary_under_command" and reason in ("stall", "blind", "unverified") and not close:
        reverse = False  # try a pivot when the previous reverse did not move and there is room
    seconds = BACK_S
    if reason == "camera":
        seconds = min(seconds, CAM_BACKUP_S)
    results = []
    if reverse and seconds > 0:
        clear = _view_clear if reason == "floor" else None
        _NAV.backup_result = _run_nav_phase("reverse", -BASE, -BASE, seconds, clear)
        results.append(_NAV.backup_result)
    _TICK[0] += 1
    h = _cam_hint()
    floor = floor_steer(h)
    if floor in ("left", "right"):
        preferred = floor
    side = _recovery_side(h, preferred)
    if side is None:
        results.append("conflicting_hazards")
        RECOVERY_TRACE.phase_end("unknown", "conflicting_hazards")
        _NAV.last_turn = None
    else:
        _NAV.last_turn = side
        d = 1 if side == "right" else -1
        def camera_clear():
            distance = _cm(_cam_hint(), "center", include_held=True)
            return distance is not None and distance >= CAM_EARLY_CM
        clear = _view_clear if reason == "floor" else camera_clear if reason == "camera" else None
        results.append(_run_nav_phase(side, TURN * d, -TURN * d, TURN_MAX, clear))
    _NAV.finish_attempt(time.time(), results)
    if _NAV.attempts >= nav.MAX_ATTEMPTS and not _NAV.maneuvers_observed:
        raise RecoveryExhausted("recovery limit reached: " + ", ".join(results))


def _camera_avoid():
    """Dell sees something within CAM_BACK_CM ahead: short backup, then turn toward the open side
    until the center reads past CAM_EARLY_CM (at least 0.25 s, never past the Max turn time slider)."""
    secs = min(BACK_S, CAM_BACKUP_S) if BACK_S > 0 else 0.0
    if secs > 0:
        log.info("camera backup for %.1fs", secs)
        boosted(-BASE, -BASE, secs, None)
    h, why = pick_dir()
    if h is None and _CAMSIDE[0]: h, why = (1 if _CAMSIDE[0] == "right" else -1), "camera, same side"
    d = h if h is not None else random.choice((-1, 1))
    log.info("turn %s (%s) until the camera sees open floor, max %.1fs", "right" if d > 0 else "left", why or "random", TURN_MAX)
    t0 = time.time()
    def clear():
        c = _cm(_cam_hint(), "center", include_held=True)
        return time.time() - t0 >= 0.25 and c is not None and c >= CAM_EARLY_CM
    if boosted(TURN * d, -TURN * d, TURN_MAX, None, stop=clear) == "seen":
        log.info("camera sees open floor, turn done")
        ARMS.cue("phew")
def floor_recover(kind, deadline):
    """Turn toward the preferred floor, or back up when the edge fills the view."""
    try:
        if kind == "floor_back":
            avoid(state() or {}, deadline, force=True, reason="floor"); return
        if kind not in ("floor_left", "floor_right"):
            return
        if _NAV is not None:
            _navigate_recovery(state() or {}, "floor", preferred=kind.removeprefix("floor_"))
        else:
            log.info("floor turn until the view is preferred floor")
            _guided_turn()
    finally:
        _reset_sense()

# Dashboard settings are test knobs, read once at the start of each cycle.
# Speeds clamp to 100..HARD_MAX (the existing ±255 ceiling).
# DRIVE_S is the whole active window: forward, backup, turn, and wander share it and are not added after it.
# REST_S is the pause after that window. Motion-safety run caps still end the mode (allowed() fails).
SETTINGS_URL = os.environ.get("BRAIN_SETTINGS_URL", "http://meccy-mac.local:8775/settings")
BASE0, TURN0, DRIVE0, REST0, KICK0, STEER0 = BASE, TURN, DRIVE_S, REST_S, KICK_S, STEER
REV_TRIM = 0   # reverse trim, read with the other sliders at mode start
TRIM = 0.0   # in-memory percent. The slider is only the value at session start.
TRIM_START = None   # set while a drive session is open; blocks another settings read of trim
FLOOR0 = "ignore"
def clamp_speed(v, fallback):
    try: return max(100, min(HARD_MAX, int(float(v))))
    except Exception: return fallback
def clamp_secs(v, lo, hi, fallback):
    try: return max(lo, min(hi, float(v)))
    except Exception: return fallback
def clamp_trim(v):
    try: n = int(round(float(v)))
    except Exception: return 0
    return max(-20, min(20, n))
BACK0, TURN_MAX0 = BACK_S, TURN_MAX
def _defaults():
    global BASE, TURN, DRIVE_S, REST_S, KICK_S, TRIM, FLOOR_MODE, FOLLOW_SPEED, FOLLOW_CM, PATROL_S, BACK_S, STEER, TURN_MAX, REV_TRIM
    REV_TRIM = 0
    NAV_EVENTS.enabled = False
    BASE, TURN, DRIVE_S, REST_S, KICK_S, TRIM = BASE0, TURN0, DRIVE0, REST0, KICK0, 0
    FLOOR_MODE = FLOOR0
    FOLLOW_SPEED, FOLLOW_CM = 110, 80.0
    PATROL_S = 120.0
    BACK_S = BACK0
    STEER = STEER0
    TURN_MAX = TURN_MAX0
def _apply_settings(d):
    global BASE, TURN, DRIVE_S, REST_S, KICK_S, TRIM, FLOOR_MODE, FOLLOW_SPEED, FOLLOW_CM, PATROL_S, BACK_S, STEER, TURN_MAX, REV_TRIM
    BASE = clamp_speed(d.get("explore_speed", BASE0), BASE0)
    TURN = clamp_speed(d.get("explore_turn_speed", TURN0), TURN0)
    DRIVE_S = clamp_secs(d.get("explore_drive_s", DRIVE0), DRIVE_MIN, DRIVE_MAX, DRIVE0)
    REST_S = clamp_secs(d.get("explore_rest_s", REST0), REST_MIN, REST_MAX, REST0)
    KICK_S = clamp_secs(d.get("explore_kick_s", KICK0), KICK_MIN, KICK_MAX, KICK0)
    if TRIM_START is None: TRIM = trim_cal.clamp_trim(d.get("wheel_trim", 0))
    REV_TRIM = trim_cal.as_int(d.get("reverse_trim", 0))
    fm = d.get("floor_mode", FLOOR0)
    FLOOR_MODE = fm if fm in FLOOR_MODES else FLOOR0
    FOLLOW_SPEED = clamp_speed(d.get("follow_speed", 110), 110)
    FOLLOW_CM = clamp_secs(d.get("follow_distance", 80), 40, 200, 80)
    PATROL_S = clamp_secs(d.get("patrol_s", 120), 30, 600, 120)
    BACK_S = clamp_secs(d.get("explore_back_s", BACK0), BACK_S_MIN, BACK_S_MAX, BACK0)
    TURN_MAX = clamp_secs(d.get("explore_turn_max_s", TURN_MAX0), TURN_MAX_MIN, TURN_MAX_MAX, TURN_MAX0)
    STEER = int(round(clamp_secs(d.get("explore_steer", STEER0), 0, 100, STEER0)))
    started = not NAV_EVENTS.enabled and d.get("cognitive_navigation_events") is True
    NAV_EVENTS.enabled = d.get("cognitive_navigation_events") is True
    if started and _NAV is not None:
        NAV_EVENTS.publish("exploring")


def live_speeds():
    """One settings read for this cycle (1.5 s). A failure uses the env defaults for the whole cycle."""
    try:
        d = json.loads(urllib.request.urlopen(SETTINGS_URL, timeout=1.5).read())
    except Exception as e:
        _defaults(); log.info("settings unavailable (%s), defaults for this cycle", type(e).__name__); return
    if not isinstance(d, dict):
        _defaults(); return
    _apply_settings(d)

def _under_back(s):
    if not s or s.get("sonar_cm") is None: return False
    age = s.get("sonar_age_ms")
    if age is not None and age > 800: return False
    return s.get("sonar_cm") < BACK_CM
def _recover(s, deadline):
    if s == "blind":
        avoid(state() or {}, deadline, force=True, reason="blind")
    elif s == "unverified" and _NAV is not None:
        avoid(state() or {}, deadline, reason="unverified")
    elif s == "stall":
        secs = BACK_S if _NAV is not None else max(BACK_S, 1.5)
        avoid(state() or {}, deadline, force=True, backup_s=secs, reason="stall")
    elif isinstance(s, dict):
        avoid(s, deadline, reason="sonar")
    elif s == "cam_back":
        avoid(state() or {}, deadline, reason="camera")
    elif isinstance(s, str) and s.startswith("floor_"):
        floor_recover(s, deadline)
    else:
        return False
    _JUST["avoided"] = True
    return True
def cycle(read_settings=True):
    """Active window, then rest. After a backup and turn, keep going until the window ends.
    A missing reading at the start does not reverse. A close reading reverses first only
    when the previous cycle already avoided and the range is still under BACK_CM."""
    if read_settings and TRIM_START is None: live_speeds()
    deadline = time.time() + DRIVE_S
    s0 = state()
    if s0 is None and _NAV is not None:
        raise NavigationHalt("motion-safety state unavailable")
    if not allowed(s0): raise Stop("state=%s mode=%s" % (s0 and s0.get("state"), s0 and s0.get("mode")))
    if _sonar_kind(s0) == "close" and _JUST["avoided"] and _under_back(s0):
        avoid(s0, deadline)
        _JUST["avoided"] = True
    loops = 0
    while time.time() < deadline and loops < 3:
        remain = deadline - time.time()
        if remain <= 0: break
        _reset_blind()
        s = launch_forward(BASE, remain, deadline, break_free=True)
        if s in (None, "budget"):
            if s is None and time.time() < deadline and random.random() < 0.35:
                d = random.choice((-1, 1))
                span = min(random.uniform(0.3, 0.8), max(0.0, deadline - time.time()))
                if span > 0: boosted(TURN * d, -TURN * d, span, deadline)
            _JUST["avoided"] = False
            break
        if not _recover(s, deadline): break
        loops += 1
    _reset_blind()
    drive(0, 0, REST_S)
    _reset_blind()
    flush_trace()

def run_once():
    """One explore session. Returns when explore ends (normally via Stop)."""
    global _NAV, _EXPLORE_HALTED, _NAV_PROGRESS_AFTER
    _NAV_PROGRESS_AFTER = 0.0
    NAV_EVENTS.enabled = False
    _NAV = nav.Navigation() if INTELLIGENT_EXPLORE else None
    _new_session()
    begin_trim_session()
    if _NAV is not None:
        log.info("Intelligent Exploration active (Dell motion, up to %d recovery attempts)", nav.MAX_ATTEMPTS)
    log.info("explore started: base %d, floor %s (dell cam), steer %d, max turn %.1fs, boost x%.1f for %.1fs, corridor %s, motion stall %s, cam early %.0f back %.0f cm",
             BASE, FLOOR_MODE, STEER, TURN_MAX, BOOST, BOOST_S, "on" if CORRIDOR else "off", "on" if MOTION_STALL else "off", CAM_EARLY_CM, CAM_BACK_CM)
    if _NAV is None:
        ARMS.begin()
    else:
        ARMS.begin(allow_strut=False)
        RECOVERY_TRACE.begin_session()
    trace_end = "interrupted"
    try:
        while True: cycle()
    except Stop as e:
        call("/drive", {"l": 0, "r": 0, "ms": CMD_MS, "trim": trim_cal.as_int(TRIM), "trim_rev": REV_TRIM})
        log.info("explore ended: %s", e)
        if isinstance(e, NavigationHalt):
            trace_end = "exhausted" if isinstance(e, RecoveryExhausted) else "control_unavailable"
            _EXPLORE_HALTED = True
            idle_confirmed = False
            if allowed(state()):
                status, result = call("/mode", {"mode": "idle", "source": "explorer-recovery"})
                idle_confirmed = status == 200 and isinstance(result, dict) and result.get("ok") is True
            if isinstance(e, RecoveryExhausted):
                NAV_EVENTS.publish("recovery_exhausted", _NAV.attempts, idle_confirmed=idle_confirmed)
    finally:
        if _NAV is None:
            ARMS.end()
        else:
            ARMS.end(announce=False)
            NAV_EVENTS.publish("ended")
        RECOVERY_TRACE.end_session(trace_end)
        _NAV = None
        end_trim_session()

def ha_token():
    """HA_TOKEN from ~/safety/secrets.env. Never log the value."""
    try:
        for ln in open(os.path.join(HERE, "secrets.env")):
            ln = ln.strip()
            if ln.startswith("HA_TOKEN=") and not ln.startswith("#"):
                return ln.split("=", 1)[1].strip()
    except Exception:
        pass
    return ""
def ha_service(domain, service, data):
    """One Home Assistant call from the Pi. No token means the call is skipped."""
    token = ha_token()
    if not token: return False
    url = os.environ.get("HA_URL", "http://homeassistant.local:8123").rstrip("/") + "/api/services/%s/%s" % (domain, service)
    req = urllib.request.Request(url, data=json.dumps(data).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=3); return True
    except Exception as e:
        log.info("HA %s/%s failed (%s)", domain, service, type(e).__name__); return False

def read_ha_trim():
    """One read of the slider. None if the token or Home Assistant is missing."""
    token = ha_token()
    if not token: return None
    url = os.environ.get("HA_URL", "http://homeassistant.local:8123").rstrip("/") + "/api/states/input_number.meccanoid_wheel_trim"
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        body = json.loads(urllib.request.urlopen(req, timeout=1.5).read().decode())
        return trim_cal.clamp_trim(body.get("state"))
    except Exception:
        return None

def begin_trim_session():
    """Starting trim once. Later straight segments only change memory."""
    global TRIM, TRIM_START
    TRIM_START = None
    live_speeds()
    direct = read_ha_trim()
    if direct is not None: TRIM = direct
    TRIM_START = float(TRIM)

def voice_pair(move, base, turn):
    """One short move. forward is 'come here' (no mic direction). None if unknown."""
    if move == "forward": return int(base), int(base), 1.5
    if move == "back": return -int(base), -int(base), 1.0
    if move == "spin": return int(turn), -int(turn), 1.2
    return None
def _follow_hint():
    try:
        t = time.time()
        h = json.loads(urllib.request.urlopen(FOLLOW_URL, timeout=0.3).read())
        age = h.get("age_s")
        if age is None: return None
        h["age_s"] = age + (time.time() - t)
        return h
    except Exception:
        return None
def run_patrol():
    """Explore on wood for the patrol duration read once here, then go idle."""
    global FLOOR_MODE, DRIVE_S
    _new_session()
    begin_trim_session()
    end = time.time() + PATROL_S
    FLOOR_MODE = "stay on wood"
    saved = DRIVE_S
    try:
        while time.time() < end:
            s = state()
            if not (can_drive(s) and s and s.get("mode") == "patrol"): return
            remain = end - time.time()
            if remain < 0.4: break
            DRIVE_S = min(saved, remain)
            cycle(read_settings=False)
        log.info("patrol finished")
        call("/mode", {"mode": "idle", "source": "patrol"})
    finally:
        DRIVE_S = saved
        end_trim_session()

def run_follow():
    """Keep a person in frame. Settings and trim once at the start. Idle if they are gone for 5 s."""
    _new_session()
    begin_trim_session()
    launch_forward(FOLLOW_SPEED, max(KICK_S, 0.3), None, break_free=True)
    lost = None
    try:
        while True:
            s = state()
            if not (can_drive(s) and s and s.get("mode") == "follow"): return
            hint = _follow_hint()
            fresh = bool(hint) and hint.get("seen") and hint.get("age_s", 9) <= 1.0
            now = time.time()
            if not fresh:
                if lost is None: lost = now
                if now - lost >= FOLLOW_LOST_S:
                    log.info("follow lost the person")
                    call("/mode", {"mode": "idle", "source": "follow"}); return
                drive(0, 0, 0.4); continue
            lost = None
            sonar = s.get("sonar_cm")
            if s.get("sonar_age_ms") is None or s.get("sonar_age_ms") > 800: sonar = None
            pair = follow_steer.follow_steer(hint, sonar, FOLLOW_CM, FOLLOW_SPEED)
            if pair: drive(pair[0], pair[1], 0.4)
            else: drive(0, 0, 0.4)
    finally:
        end_trim_session()

def run_voice(move):
    """One voice move. It does not open or close a trim session. Forward starts with the kick."""
    _new_session()
    try:
        if move == "forward":
            launch_forward(BASE, 1.5, None, break_free=True)
        else:
            pair = voice_pair(move, BASE, TURN)
            if pair: drive(*pair)
    finally:
        call("/voice", {"move": ""})

def end_trim_session():
    """Write the slider once if it changed and stayed within 10 of the start."""
    global TRIM_START
    if TRIM_START is None: return
    value, why = trim_cal.decide(TRIM_START, TRIM)
    text = trim_cal.report(TRIM_START, TRIM, value, why)
    log.info("trim: %s", text)
    if ha_token():
        if value is not None:
            ha_service("input_number", "set_value", {"entity_id": "input_number.meccanoid_wheel_trim", "value": value})
        ha_service("persistent_notification", "create",
                   {"title": "Meccanoid trim", "message": text, "notification_id": "meccanoid_trim"})
    else:
        log.info("no HA_TOKEN in secrets.env, slider not changed")
    TRIM_START = None

def run_calibrate(passes=3, straight_s=2.0):
    """Optional short run of the same straight-segment nudge, then one write."""
    global CALIBRATING
    _new_session()
    begin_trim_session()
    CALIBRATING = True
    try:
        for _ in range(passes):
            launch_forward(150, straight_s, None, break_free=True)
    except Stop as e:
        log.info("calibrate ended: %s", e)
    finally:
        CALIBRATING = False
        end_trim_session()
        call("/mode", {"mode": "idle", "source": "calibrate"})

def _snap_frame(timeout=2):
    try:
        import cv2, numpy as np
        raw = urllib.request.urlopen("http://127.0.0.1:8770/snap.jpg", timeout=timeout).read()
        return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None

def clear_stale_commands():
    """On process start, drop a leftover mode or voice move from before this process existed."""
    s = state()
    if not s:
        return
    leftover_mode = s.get("mode") if s.get("mode") and s.get("mode") != "idle" else None
    leftover_voice = (s.get("voice_move") or "").strip()
    if not leftover_mode and not leftover_voice:
        return
    if leftover_voice:
        call("/voice", {"move": ""})
    if leftover_mode:
        call("/mode", {"mode": "idle", "source": "explorer-start"})
    log.info("cleared leftover mode=%s voice=%s on start", leftover_mode or "idle", leftover_voice or "-")


def main():
    NAV_EVENTS.start()
    RECOVERY_TRACE.start()
    global _EXPLORE_HALTED
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    log.info("explorer idle, watching %s", URL)
    clear_stale_commands()
    while True:
        s = state()
        if s and not allowed(s):
            _EXPLORE_HALTED = False
        if s and s.get("voice_move") and can_drive(s):
            try: run_voice(s.get("voice_move"))
            except Stop as e: log.info("voice move ended: %s", e); call("/voice", {"move": ""})
        elif can_drive(s) and s.get("mode") == "patrol":
            try: run_patrol()
            except Stop as e: log.info("patrol ended: %s", e); call("/mode", {"mode": "idle", "source": "patrol"})
        elif can_drive(s) and s.get("mode") == "follow":
            try: run_follow()
            except Stop as e: log.info("follow ended: %s", e)
        elif can_drive(s) and s.get("mode") == "calibrate":
            try: run_calibrate()
            except Stop as e: log.info("calibrate ended: %s", e); call("/mode", {"mode": "idle", "source": "calibrate"})
            except Exception: log.exception("calibrate failed"); call("/mode", {"mode": "idle", "source": "calibrate"})
        elif allowed(s) and not _EXPLORE_HALTED: run_once()
        else: time.sleep(0.5)

if __name__ == "__main__": main()
