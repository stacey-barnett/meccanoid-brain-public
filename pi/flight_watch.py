#!/usr/bin/env python3
"""Meccanoid flight watch (t348u, 2026-11-11). Speech only: no wheels, no arms, no motion-safety calls.

Off by default. Every POLL_S (5 s) it reads one HA helper, input_boolean.meccanoid_flight_watch.
When that turns on, it reads the Settings: Flights sliders (max distance in nm, max altitude in ft)
and the robot voice once, and keeps them until the toggle goes off. Sliders are never live-polled.
While on, it reads the local ADS-B receiver's aircraft.json every POLL_S and announces each aircraft
once when it is inside both limits, e.g. "Plane overhead: Delta 1234, 6 miles out, 8,500 feet."
The same aircraft is not announced again for COOLDOWN_S (15 min). It waits while the robot speaker
is already playing, so it does not talk over sentry, jokes or the voice assistant.
Speech goes the same way as sentry: HA tts.speak, Kokoro, to the Pi 5 voice satellite. Distances are
nautical miles (the slider unit). HA_TOKEN comes from ~/safety/secrets.env and is never logged.

  python flight_watch.py            service loop (systemd: meccanoid-flight-watch)
  python flight_watch.py --dry-run  one read; logs what it would say for the nearest aircraft, speaks nothing
"""
import json, logging, math, os, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
HA_URL = os.environ.get("HA_URL", "http://homeassistant.local:8123").rstrip("/")
ADSB = os.environ.get("FLIGHT_ADSB_URL", "http://adsb.local:8080/data").rstrip("/")
PLAYER = os.environ.get("FLIGHT_PLAYER", "media_player.barnett_pi5_voice_media_player")
TTS = os.environ.get("FLIGHT_TTS", "tts.kokoro")
TOGGLE = "input_boolean.meccanoid_flight_watch"
NM_ENTITY = "input_number.meccanoid_flight_max_nm"
FT_ENTITY = "input_number.meccanoid_flight_max_ft"
VOICE_ENTITY = "input_select.meccanoid_voice"
VOICES = ("af_heart", "af_bella", "af_nicole", "am_adam", "am_michael", "bm_george")
NM0, NM_MIN, NM_MAX = 8.0, 1.0, 25.0
FT0, FT_MIN, FT_MAX = 10000.0, 1000.0, 40000.0
VOICE0 = "af_heart"
POLL_S = float(os.environ.get("FLIGHT_POLL_S", "5"))
COOLDOWN_S = float(os.environ.get("FLIGHT_COOLDOWN_S", "900"))
STALE_POS_S = 30.0          # skip a position older than this
log = logging.getLogger("flight_watch")

# ICAO airline prefix -> spoken name. Anything else is read as its callsign, or the hex code.
AIRLINES = {
    "DAL": "Delta", "AAL": "American", "UAL": "United", "SWA": "Southwest", "SKW": "SkyWest",
    "ENY": "Envoy", "RPA": "Republic", "EDV": "Endeavor", "FFT": "Frontier", "NKS": "Spirit",
    "JBU": "JetBlue", "ASA": "Alaska", "QXE": "Horizon", "HAL": "Hawaiian", "SCX": "Sun Country",
    "AAY": "Allegiant", "GJS": "GoJet", "ASH": "Mesa", "PDT": "Piedmont", "JIA": "PSA",
    "CPZ": "Compass", "MXY": "Breeze", "VXP": "Avelo", "ACA": "Air Canada", "JZA": "Jazz",
    "ROU": "Air Canada Rouge", "WJA": "WestJet", "AMX": "Aeromexico", "VOI": "Volaris",
    "BAW": "British Airways", "DLH": "Lufthansa", "AFR": "Air France", "KLM": "KLM", "ICE": "Icelandair",
    "FDX": "FedEx", "UPS": "UPS", "GTI": "Atlas", "ABX": "ABX", "CKS": "Kalitta", "ATN": "Air Transport",
    "EJA": "NetJets", "LXJ": "Flexjet", "XSR": "Wheels Up", "GAJ": "Wheels Up",
}

def clamp(v, lo, hi, dflt):
    try: x = float(v)
    except Exception: return dflt
    if math.isnan(x): return dflt
    return max(lo, min(hi, x))

def haversine_nm(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 3440.065 * math.asin(min(1.0, math.sqrt(a)))

def altitude_ft(ac):
    """Barometric altitude, else geometric. None on the ground or unknown."""
    for k in ("alt_baro", "alt_geom"):
        v = ac.get(k)
        if isinstance(v, (int, float)): return float(v)
    return None

def distance_nm(ac, home):
    """readsb's r_dst when present, else great-circle from the receiver location."""
    v = ac.get("r_dst")
    if isinstance(v, (int, float)): return float(v)
    if home and isinstance(ac.get("lat"), (int, float)) and isinstance(ac.get("lon"), (int, float)):
        if ac.get("seen_pos") is not None and ac.get("seen_pos") > STALE_POS_S: return None
        return haversine_nm(home[0], home[1], ac["lat"], ac["lon"])
    return None

def spoken_name(ac):
    """'Delta 1234', 'N123AB', or 'aircraft A1B2C3'."""
    cs = (ac.get("flight") or "").strip().upper()
    if len(cs) > 3 and cs[:3].isalpha() and cs[3:4].isdigit() and cs[:3] in AIRLINES:
        num = cs[3:].lstrip("0") or "0"
        return "%s %s" % (AIRLINES[cs[:3]], num)
    if cs: return cs
    return "aircraft %s" % (ac.get("hex") or "unknown").strip("~").upper()

def phrase(ac, nm, ft):
    miles = max(1, int(round(nm)))
    return "Plane overhead: %s, %d mile%s out, %s feet." % (
        spoken_name(ac), miles, "" if miles == 1 else "s", format(int(round(ft / 100.0) * 100), ","))

def candidates(aircraft, home, max_nm, max_ft):
    """[(nm, ft, ac)] inside both limits, nearest first."""
    out = []
    for ac in aircraft or []:
        if not isinstance(ac, dict) or not ac.get("hex"): continue
        ft, nm = altitude_ft(ac), distance_nm(ac, home)
        if ft is None or nm is None: continue
        if nm <= max_nm and ft <= max_ft: out.append((nm, ft, ac))
    return sorted(out, key=lambda t: t[0])

def nearest(aircraft, home):
    """(nm, ft, ac) of the nearest aircraft with a distance and altitude, ignoring limits."""
    c = candidates(aircraft, home, float("inf"), float("inf"))
    return c[0] if c else None

class Cooldown:
    """Each hex once per COOLDOWN_S."""
    def __init__(self, secs=COOLDOWN_S): self.secs, self.last = secs, {}
    def due(self, key, now): return now - self.last.get(key, -1e18) >= self.secs
    def mark(self, key, now):
        self.last[key] = now
        for k in [k for k, t in self.last.items() if now - t > self.secs]: del self.last[k]

# ---- I/O ----
def ha_token():
    """HA_TOKEN from ~/safety/secrets.env. Never log the value."""
    try:
        for ln in open(os.path.join(HERE, "secrets.env")):
            ln = ln.strip()
            if ln.startswith("HA_TOKEN="): return ln.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""

def get_json(url, headers=None, timeout=3.0):
    return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=timeout).read())

def ha_state(entity):
    tok = ha_token()
    if not tok: return None
    try: return get_json(HA_URL + "/api/states/" + entity, {"Authorization": "Bearer " + tok}, 2.0).get("state")
    except Exception: return None

def speak(text, voice):
    tok = ha_token()
    if not tok: log.info("no HA_TOKEN, not speaking"); return False
    body = {"entity_id": TTS, "media_player_entity_id": PLAYER, "message": text, "options": {"voice": voice}}
    req = urllib.request.Request(HA_URL + "/api/services/tts/speak", data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    try: urllib.request.urlopen(req, timeout=8).read(); return True
    except Exception as e: log.info("tts.speak failed (%s)", type(e).__name__); return False

def speaker_busy():
    """True while the robot speaker is playing (sentry, jokes, assistant replies)."""
    return ha_state(PLAYER) in ("playing", "buffering")

def receiver_home():
    try:
        r = get_json(ADSB + "/receiver.json")
        if isinstance(r.get("lat"), (int, float)) and isinstance(r.get("lon"), (int, float)): return (r["lat"], r["lon"])
    except Exception as e:
        log.info("receiver.json unavailable (%s)", type(e).__name__)
    return None

def aircraft():
    return get_json(ADSB + "/aircraft.json").get("aircraft") or []

def read_limits():
    """One read when the toggle turns on. HA missing means the defaults."""
    nm = clamp(ha_state(NM_ENTITY), NM_MIN, NM_MAX, NM0)
    ft = clamp(ha_state(FT_ENTITY), FT_MIN, FT_MAX, FT0)
    v = ha_state(VOICE_ENTITY)
    return nm, ft, (v if v in VOICES else VOICE0)

def session(sleep=time.sleep, now=time.time):
    nm_max, ft_max, voice = read_limits()
    home = receiver_home()
    log.info("flight watch started: max %.0f nm, %.0f ft, voice %s, receiver %s", nm_max, ft_max, voice,
             "located" if home else "no location (r_dst only)")
    cd, busy_until = Cooldown(), 0.0
    while ha_state(TOGGLE) == "on":
        t0 = now()
        try: planes = aircraft()
        except Exception as e: planes = []; log.info("aircraft.json unavailable (%s)", type(e).__name__)
        if home is None and planes: home = receiver_home()
        for nm, ft, ac in candidates(planes, home, nm_max, ft_max):
            if not cd.due(ac["hex"], t0): continue
            if t0 < busy_until or speaker_busy(): break   # try again next poll
            text = phrase(ac, nm, ft)
            ok = speak(text, voice)
            log.info("announce %s: %s -> %s", ac["hex"], text, ok)
            cd.mark(ac["hex"], t0)
            busy_until = t0 + 1.5 + 0.075 * len(text)
            break                                          # one announcement per poll
        sleep(max(0.5, POLL_S - (now() - t0)))
    log.info("flight watch ended")

def dry_run():
    nm_max, ft_max, voice = read_limits()
    home = receiver_home()
    planes = aircraft()
    log.info("dry run: %d aircraft, receiver %s, limits %.0f nm / %.0f ft, voice %s", len(planes),
             "located" if home else "no location", nm_max, ft_max, voice)
    n = nearest(planes, home)
    if not n: log.info("dry run: no aircraft with position and altitude"); return 0
    nm, ft, ac = n
    inside = nm <= nm_max and ft <= ft_max
    log.info("dry run: nearest %s %.1f nm %.0f ft (%s) would say: %s", ac.get("hex"), nm, ft,
             "inside limits" if inside else "outside limits, would stay quiet", phrase(ac, nm, ft))
    return 0

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    if "--dry-run" in sys.argv: return dry_run()
    log.info("flight watch idle, toggle %s, receiver %s", TOGGLE, ADSB)
    while True:
        if ha_state(TOGGLE) == "on":
            try: session()
            except Exception: log.exception("flight watch session failed")
        time.sleep(POLL_S)

if __name__ == "__main__": sys.exit(main())
