#!/usr/bin/env python3
"""Meccanoid phase 6: mirror motion-safety /state (Pi 5 :8780, no token needed for GET) into HA sensors every 2 s.
HA token read from ha_pub.env (mode 600). Never logs secrets. Read-only toward the robot."""
import os, time, logging
HERE = os.path.dirname(os.path.abspath(__file__))
PIHEALTH_EVERY = 30.0   # seconds between Pi 5 health reads (cam_server GET /pihealth, read-only)

def _onoff(v):
    return "unknown" if v is None else ("on" if v else "off")

def pi_health_states(h):
    """cam_server /pihealth JSON (or None when the Pi did not answer) -> [(entity_id, state, attrs)].
    Same entity ids every time, so HA never gets duplicates. Pi off -> unavailable."""
    if not isinstance(h, dict) or not h.get("ok"):
        return [(eid, "unavailable", dict(friendly_name=name, icon="mdi:raspberry-pi")) for eid, name in PI_HEALTH_NAMES]
    uv, uvb = h.get("undervoltage_now"), h.get("undervoltage_since_boot")
    thr = None if h.get("throttled_now") is None else bool(h.get("throttled_now") or h.get("freq_capped_now") or h.get("soft_temp_limit_now"))
    thrb = None if h.get("throttled_since_boot") is None else bool(h.get("throttled_since_boot") or h.get("freq_capped_since_boot") or h.get("soft_temp_limit_since_boot"))
    raw = h.get("throttled_hex")
    up = h.get("uptime_s")
    return [
        ("binary_sensor.meccanoid_pi_undervoltage", _onoff(uv), dict(friendly_name="Pi 5 undervoltage now", device_class="problem",
            icon="mdi:flash-alert" if uv else "mdi:flash", throttled=raw)),
        ("binary_sensor.meccanoid_pi_undervoltage_since_boot", _onoff(uvb), dict(friendly_name="Pi 5 undervoltage since boot", device_class="problem",
            icon="mdi:flash-alert-outline" if uvb else "mdi:flash-outline", throttled=raw)),
        ("binary_sensor.meccanoid_pi_throttled", _onoff(thr), dict(friendly_name="Pi 5 throttled or capped now", device_class="problem",
            icon="mdi:speedometer-slow", freq_capped=h.get("freq_capped_now"), throttled=h.get("throttled_now"),
            soft_temp_limit=h.get("soft_temp_limit_now"), raw=raw)),
        ("binary_sensor.meccanoid_pi_throttled_since_boot", _onoff(thrb), dict(friendly_name="Pi 5 throttled or capped since boot", device_class="problem",
            icon="mdi:speedometer-slow", freq_capped=h.get("freq_capped_since_boot"), throttled=h.get("throttled_since_boot"),
            soft_temp_limit=h.get("soft_temp_limit_since_boot"), raw=raw)),
        ("sensor.meccanoid_pi_throttled_raw", raw if raw is not None else "unknown", dict(friendly_name="Pi 5 get_throttled", icon="mdi:chip")),
        ("sensor.meccanoid_pi_cpu_temp", _num(h.get("cpu_temp_c")), dict(friendly_name="Pi 5 CPU temp", unit_of_measurement="°C",
            device_class="temperature", state_class="measurement")),
        ("sensor.meccanoid_pi_core_volts", _num(h.get("core_v")), dict(friendly_name="Pi 5 core voltage", unit_of_measurement="V",
            device_class="voltage", state_class="measurement")),
        ("sensor.meccanoid_pi_input_volts", _num(h.get("ext5v_v")), dict(friendly_name="Pi 5 input voltage (5V rail)", unit_of_measurement="V",
            device_class="voltage", state_class="measurement")),
        ("sensor.meccanoid_pi_load", _num(h.get("load_1m")), dict(friendly_name="Pi 5 load (1 min)", icon="mdi:gauge",
            state_class="measurement", load_5m=h.get("load_5m"))),
        ("sensor.meccanoid_pi_uptime", _num(None if up is None else round(up / 3600, 2)), dict(friendly_name="Pi 5 uptime",
            unit_of_measurement="h", icon="mdi:timer-outline", uptime_s=up)),
    ]

def _num(v):
    return "unknown" if v is None else v

PI_HEALTH_NAMES = (
    ("binary_sensor.meccanoid_pi_undervoltage", "Pi 5 undervoltage now"),
    ("binary_sensor.meccanoid_pi_undervoltage_since_boot", "Pi 5 undervoltage since boot"),
    ("binary_sensor.meccanoid_pi_throttled", "Pi 5 throttled or capped now"),
    ("binary_sensor.meccanoid_pi_throttled_since_boot", "Pi 5 throttled or capped since boot"),
    ("sensor.meccanoid_pi_throttled_raw", "Pi 5 get_throttled"),
    ("sensor.meccanoid_pi_cpu_temp", "Pi 5 CPU temp"),
    ("sensor.meccanoid_pi_core_volts", "Pi 5 core voltage"),
    ("sensor.meccanoid_pi_input_volts", "Pi 5 input voltage (5V rail)"),
    ("sensor.meccanoid_pi_load", "Pi 5 load (1 min)"),
    ("sensor.meccanoid_pi_uptime", "Pi 5 uptime"),
)

def main():
  import httpx
  E = dict(l.strip().split("=", 1) for l in open(os.path.join(HERE, "ha_pub.env")) if "=" in l)
  HA = E.get("HA_URL", "http://homeassistant.local:8123"); TOK = E["HA_PUB_TOKEN"]
  SAFE = E.get("SAFETY_STATE_URL", "http://meccy-pi.local:8780/state"); CAM = E.get("CAM_STATS_URL", "http://meccy-pi.local:8770/stats")
  PIH = E.get("PI_HEALTH_URL", CAM.rsplit("/", 1)[0] + "/pihealth")
  logging.basicConfig(filename=os.path.join(HERE, "state_pub.log"), level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
  logging.getLogger("httpx").setLevel(logging.WARNING); log = logging.getLogger("pub"); c = httpx.Client(timeout=3.0); H = {"Authorization": "Bearer " + TOK}
  def put(eid, state, **attrs):
    r = c.post(f"{HA}/api/states/{eid}", headers=H, json={"state": state, "attributes": attrs})
    if r.status_code >= 300: log.warning("HA %s -> %s", eid, r.status_code)
  last_ok = None; next_pih = 0.0
  while True:
    t0 = time.time()
    try:
        s = c.get(SAFE).json(); ok = True
    except Exception as e:
        s = {}; ok = False
    try: cam = c.get(CAM).json()
    except Exception: cam = {}
    try:
        if ok:
            put("sensor.meccanoid_safety_state", s.get("state"), friendly_name="Meccanoid safety state", icon="mdi:robot",
                mode=s.get("mode"), armed=s.get("armed"), run_s_left=s.get("run_s_left"), last_trip_reason=s.get("last_trip_reason"),
                drive_sent=s.get("drive_sent"), drive_blocked=s.get("drive_blocked"), servos=s.get("servos"), ha_ok=s.get("ha_ok"))
            put("sensor.meccanoid_mode", s.get("mode"), friendly_name="Meccanoid mode", icon="mdi:robot-outline")
            put("sensor.meccanoid_heartbeat_age", s.get("hb_age_ms"), friendly_name="Meccanoid heartbeat age", unit_of_measurement="ms",
                icon="mdi:heart-pulse", hb_warn=s.get("hb_warn"), hb_streak=s.get("hb_streak"), hb_rejects=s.get("hb_rejects"))
            put("binary_sensor.meccanoid_heartbeat_ok", "off" if s.get("hb_warn") or (s.get("hb_age_ms") or 0) > 5000 else "on",
                friendly_name="Meccanoid heartbeat OK", device_class="connectivity")
            put("sensor.meccanoid_sonar", s.get("sonar_cm") if s.get("sonar_cm") is not None else "unknown",
                friendly_name="Meccanoid sonar", unit_of_measurement="cm", icon="mdi:signal-distance-variant")
            put("sensor.meccanoid_servos", s.get("servos"), friendly_name="Meccanoid servos present", icon="mdi:robot-industrial")
            put("sensor.meccanoid_last_trip", s.get("last_trip_reason"), friendly_name="Meccanoid last trip reason", icon="mdi:alert-octagon")
            lp = s.get("last_person") or "unknown"
            put("sensor.meccanoid_last_seen", lp if isinstance(lp, str) else str(lp), friendly_name="Meccanoid last seen", icon="mdi:account-eye")
        else:
            put("sensor.meccanoid_safety_state", "unavailable", friendly_name="Meccanoid safety state", icon="mdi:robot-off")
        put("sensor.meccanoid_camera_clients", cam.get("stream_clients", "unknown"), friendly_name="Meccanoid camera stream clients",
            icon="mdi:cctv", running=cam.get("running"), fps=cam.get("fps"))
        if ok != last_ok: log.info("safety reachable=%s", ok); last_ok = ok
    except Exception as e:
        log.warning("publish failed: %s", type(e).__name__)
    if t0 >= next_pih:   # Pi 5 health every PIHEALTH_EVERY s; a slow Pi only delays this loop by the 3 s timeout
        next_pih = t0 + PIHEALTH_EVERY
        try: h = c.get(PIH).json()
        except Exception: h = None
        try:
            for eid, st, attrs in pi_health_states(h): put(eid, st, **attrs)
        except Exception as e:
            log.warning("pi health publish failed: %s", type(e).__name__)
    time.sleep(max(0.2, 2.0 - (time.time() - t0)))

if __name__ == "__main__":
    main()
