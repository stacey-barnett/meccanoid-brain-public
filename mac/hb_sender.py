#!/usr/bin/env python3
"""Brain v2 heartbeat sender (Mac -> Pi 5 motion-safety, UDP :8781, 1 beat/s, HMAC-SHA256).
Sends only while its health checks pass; otherwise stays silent so the robot trips.
Config: ~/meccanoid-brain-v2/hb.env (mode 600): HEARTBEAT_KEY, PI_HOST, HB_PORT, REQUIRE_HA, HA_URL, HA_TOKEN, HA_ENTITY."""
import hashlib, hmac, json, os, socket, sys, threading, time, urllib.request, uuid
HERE = os.path.dirname(os.path.abspath(__file__))
def load_env(p):
    d = {}
    for ln in open(p):
        ln = ln.strip()
        if ln and not ln.startswith('#') and '=' in ln: k, v = ln.split('=', 1); d[k] = v
    return d
C = load_env(os.path.join(HERE, "hb.env"))
KEY = C["HEARTBEAT_KEY"].encode(); HOST = C.get("PI_HOST", "meccy-pi.local"); PORT = int(C.get("HB_PORT", 8781))
INTERVAL = float(C.get("HB_INTERVAL_S", "3.0"))   # Pi warns at 4 s, trips at 5 s
REQUIRE_HA = C.get("REQUIRE_HA", "false").lower() == "true"
health = {"ollama": False, "ha": None}
def get(url, hdr=None, t=1.0):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=hdr or {}), timeout=t); return r.status, r.read()
    except Exception: return 0, b""
def checker():
    while True:
        health["ollama"] = get("http://127.0.0.1:11434/api/tags")[0] == 200
        if C.get("HA_TOKEN"):
            h = {"Authorization": "Bearer " + C["HA_TOKEN"]}
            ok = get(C.get("HA_URL", "http://homeassistant.local:8123") + "/api/", h)[0] == 200
            ent = C.get("HA_ENTITY")
            if ok and ent:
                st, b = get(C["HA_URL"] + "/api/states/" + ent, h)
                ok = st == 200 and json.loads(b or b"{}").get("state") != "unavailable"
            health["ha"] = ok
        time.sleep(2.0)
def main():
    threading.Thread(target=checker, daemon=True).start(); time.sleep(1.5)
    sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); boot = uuid.uuid4().hex; seq = 0
    print("hb_sender boot", boot[:8], "->", HOST, PORT, "require_ha", REQUIRE_HA, flush=True)
    last_state = None
    while True:
        t0 = time.time()
        ok = health["ollama"] and (health["ha"] is True or not REQUIRE_HA)
        if ok != last_state: print(time.strftime("%H:%M:%S"), "sending" if ok else "SILENT", health, flush=True); last_state = ok
        if ok:
            seq += 1
            msg = {"v": 1, "seq": seq, "ts": round(time.time(), 3), "boot": boot, "ha_ok": health["ha"], "brain_ok": True}
            body = json.dumps(msg, sort_keys=True, separators=(",", ":")).encode()
            msg["mac"] = hmac.new(KEY, body, hashlib.sha256).hexdigest()
            try: sk.sendto(json.dumps(msg).encode(), (HOST, PORT))
            except OSError as e: print("send error", e, flush=True)
        time.sleep(max(0, INTERVAL - (time.time() - t0)))
if __name__ == "__main__": main()
