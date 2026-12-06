"""Per-mode settings from the HA Robot dashboard (t236u, 2026-11-04).
The sliders are test knobs. all_settings() reads the helpers once and clamps them to SPEC.
Call it when a mode starts and keep the dict until that run ends. There is no cache and no refresh thread.
If Home Assistant does not answer, the defaults are used. Wheel speeds stop at 255, the existing
motion-safety per-wheel clamp (not raised; 150–255 is not a measured safe speed and has not been tried
on the robot). Safety (STOP, heartbeat, sonar, run caps, motion-safety) is never a setting here."""
import os, httpx
D = os.path.dirname(os.path.abspath(__file__))
def _env(p): return dict(l.strip().split("=", 1) for l in open(p) if "=" in l and not l.startswith("#")) if os.path.exists(p) else {}
E = _env(os.path.join(D, "ha_pub.env")); S = _env(os.path.join(D, "sentry.env"))
HA = E.get("HA_URL", "http://homeassistant.local:8123")
# key: (kind, default, min, max, step | options, label, mode)
SPEC = {
 "explore_speed":        ("number", 110, 100, 255, 5, "Drive speed", "explore"),
 "wheel_trim":           ("number", 0, -20, 20, 1, "Wheel trim", "explore"),
 "reverse_trim":         ("number", 0, -20, 20, 1, "Reverse trim", "explore"),
 "explore_turn_speed":   ("number", 120, 100, 255, 5, "Turn speed", "explore"),
 "explore_kick_s":       ("number", 0.3, 0.0, 1.5, 0.05, "Startup kick (s)", "explore"),
 "explore_drive_s":      ("number", 1.75, 0.4, 120.0, 0.05, "Drive duration (s)", "explore"),
 "explore_rest_s":       ("number", 0.7, 0.0, 60.0, 0.05, "Rest duration (s)", "explore"),
 "explore_back_s":       ("number", 1.5, 0.0, 5.0, 0.1, "Reverse time (s)", "explore"),
 "explore_turn_max_s":   ("number", 0.9, 0.3, 2.5, 0.1, "Max turn time", "explore"),
 "explore_steer":        ("number", 65, 0, 100, 1, "Steer strength", "explore"),
 "floor_mode":           ("select", "ignore", None, None, ["stay on wood", "stay on carpet", "ignore"], "Floor", "explore"),
 "explore_jokes":        ("bool", False, None, None, None, "Tell jokes while exploring", "explore"),
 "explore_joke_every_s": ("number", 90, 30, 600, 15, "Explore joke every (s)", "explore"),
 # Flight watch runs on the Pi (pi/flight_watch.py). It reads these itself when the toggle turns on.
 "flight_watch":         ("bool", False, None, None, None, "Flight watch", "flights"),
 "flight_max_nm":        ("number", 8, 1, 25, 1, "Max distance (nm)", "flights"),
 "flight_max_ft":        ("number", 10000, 1000, 40000, 500, "Max altitude (ft)", "flights"),
 "sentry_jokes":         ("bool", True, None, None, None, "Tell jokes", "sentry"),
 "sentry_joke_every_s":  ("number", float(S.get("SENTRY_JOKE_EVERY_S", 60)), 30, 600, 15, "Joke every (s)", "sentry"),
 "sentry_gestures":      ("bool", S.get("SENTRY_GESTURES", "1") == "1", None, None, None, "Arm gestures (sentry + roast)", "sentry"),
 "sentry_greet_cooldown_s": ("number", float(S.get("SENTRY_GREET_COOLDOWN_S", 30)), 10, 300, 5, "Re-greet same person after (s)", "sentry"),
 "roast_profanity":      ("bool", S.get("ROAST_PROFANITY", "0") == "1", None, None, None, "Swearing (adults only)", "roast"),
 "roast_streak":         ("number", int(S.get("ROAST_STREAK", 5)), 1, 10, 1, "Roasts per person", "roast"),
 "roast_gap_s":          ("number", float(S.get("ROAST_GAP_S", 1.75)), 1, 10, 0.25, "Pause between roasts (s)", "roast"),
 "roast_name_first":     ("bool", True, None, None, None, "Say name on first roast of a streak", "roast"),
 "roast_use_llm":        ("bool", True, None, None, None, "Use AI roasts (mistral-nemo); off = joke bank", "roast"),
 "voice":                ("select", S.get("SENTRY_VOICE", "af_heart"), None, None, ["af_heart", "af_bella", "af_nicole", "am_adam", "am_michael", "bm_george"], "Voice", "general"),
 "gamepad_drive":        ("bool", False, None, None, None, "Gamepad drive", "general"),
 "follow_speed":         ("number", 110, 100, 255, 5, "Follow speed", "follow"),
 "follow_distance":      ("number", 80, 40, 200, 10, "Follow distance (cm)", "follow"),
 "patrol_s":             ("number", 120, 30, 600, 30, "Patrol duration (s)", "patrol"),
}
def entity(k): return ("input_boolean." if SPEC[k][0] == "bool" else "input_select." if SPEC[k][0] == "select" else "input_number.") + "meccanoid_" + k
def clamp(k, raw):
    kind, dflt, lo, hi, step, *_ = SPEC[k]
    try:
        if kind == "bool": return {"on": True, "off": False}[str(raw)]
        if kind == "select": return raw if raw in step else dflt
        v = max(lo, min(hi, float(raw))); return int(round(v)) if isinstance(dflt, int) else v
    except Exception: return dflt
def _fetch_states():
    """One GET per meccanoid_* helper. A failed call is skipped and that key stays at its default."""
    headers = {"Authorization": "Bearer " + E["HA_PUB_TOKEN"]}
    st = {}
    for k in SPEC:
        eid = entity(k)
        try: r = httpx.get(HA + "/api/states/" + eid, headers=headers, timeout=1.5)
        except Exception: continue
        if r.status_code != 200: continue
        body = r.json()
        if isinstance(body, dict) and body.get("state") is not None: st[eid] = body["state"]
    return st
def defaults():
    return {k: s[1] for k, s in SPEC.items()}
def all_settings():
    """One read. No cache. Home Assistant down means every key is its default. Keep the dict for the run."""
    v = defaults()
    try: st = _fetch_states()
    except Exception: return v
    for k in SPEC:
        eid = entity(k)
        if eid in st: v[k] = clamp(k, st[eid])
    return v
