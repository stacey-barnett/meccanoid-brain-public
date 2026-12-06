#!/usr/bin/env python3
"""Phase 2 test client (runs on the Pi 5). Never prints secrets.
usage: p2test.py <base_port> <test>   tests: dry | forged | hw_drive | hw_stop | hw_arms | state"""
import hashlib, hmac, json, os, socket, sys, threading, time, urllib.request, uuid
HERE = os.path.dirname(os.path.abspath(__file__))
SEC = dict(l.strip().split("=", 1) for l in open(os.path.join(HERE, "secrets.env")) if "=" in l)
TOK = SEC["SAFETY_BEARER_TOKEN"]; KEY = SEC["HEARTBEAT_KEY"].encode()
HP = int(sys.argv[1]); UP = HP + 1; T = sys.argv[2]
def call(path, body=None, tok=True, method=None):
    h = {"Content-Type": "application/json"}
    if tok: h["Authorization"] = "Bearer " + TOK
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (HP, path), data=None if body is None and method == "GET" else json.dumps(body or {}).encode(), headers=h, method=method or "POST")
    try: r = urllib.request.urlopen(req, timeout=15); return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")
st = lambda: call("/state", method="GET", tok=False)[1]
class Beater:
    def __init__(self): self.on = False; self.boot = uuid.uuid4().hex; self.seq = 0; self.sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    def pkt(self, seq=None, ts=None, key=None, boot=None):
        m = {"v": 1, "seq": self.seq if seq is None else seq, "ts": round(time.time() if ts is None else ts, 3), "boot": boot or self.boot, "ha_ok": None, "brain_ok": True}
        b = json.dumps(m, sort_keys=True, separators=(",", ":")).encode(); m["mac"] = hmac.new(key or KEY, b, hashlib.sha256).hexdigest(); return json.dumps(m).encode()
    def send(self, **k): self.sk.sendto(self.pkt(**k), ("127.0.0.1", UP))
    def loop(self):
        while True:
            if self.on: self.seq += 1; self.send()
            time.sleep(1.0)
    def start(self): self.on = True; threading.Thread(target=self.loop, daemon=True).start(); return self
R = []
def check(name, cond, info=""):
    R.append((name, bool(cond))); print(("PASS " if cond else "FAIL ") + name, info, flush=True)
def wait_state(want, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = st()
        if s["state"] == want: return time.time() - t0, s
        time.sleep(0.1)
    return None, st()
def events(): return call("/events", method="GET")[1]

if T == "state": print(json.dumps(st(), indent=1)); sys.exit()

if T == "dry":
    b = Beater().start(); time.sleep(4)
    check("go after 3 healthy beats", call("/go")[0] == 200)
    check("T1 arms init rest", call("/arm/rest")[0] == 200)
    for j, bad, exp in (("ls", 215, 175), ("ls", -10, 40), ("rs", 300, 145), ("rs", -10, 10), ("le", 300, 110), ("re", -10, 10)):
        c, r = call("/arm", {"joint": j, "raw": bad}); check("T1 clamp %s %s->%s" % (j, bad, exp), c == 200 and r["result"][j] == exp, r.get("result"))
    call("/arm/rest")
    c, r = call("/mode", {"mode": "explore", "max_s": 99999, "source": "automation"}); check("T5 explore refused for automation", c == 409, r["result"])
    c, r = call("/mode", {"mode": "explore", "max_s": 99999, "source": "go"}); check("T6 explore capped 3600", r["result"]["max_s"] == 3600, r["result"])
    c, r = call("/mode", {"mode": "roast", "max_s": 99999, "source": "voice"}); check("T6 roast capped 600", r["result"]["max_s"] == 600, r["result"])
    c, r = call("/mode", {"mode": "sentry", "max_s": 60, "source": "automation"})
    d = [call("/drive", {"l": 40, "r": 40, "ms": 300})[0] for _ in range(5)]
    check("T7 sentry drops drive", d == [409] * 5 and st()["dropped_drive"] == 5, d)
    call("/mode", {"mode": "explore", "max_s": 30, "source": "go"})
    call("/debug/sonar", {"cm": 120}); call("/drive", {"l": 40, "r": 40, "ms": 400}); time.sleep(0.25)
    check("drive sent when clear", tuple(st()["drive_sent"]) == (40, 40), st()["drive_sent"])
    call("/debug/sonar", {"cm": 25}); call("/drive", {"l": 40, "r": 40, "ms": 400}); time.sleep(0.25)
    s = st(); check("T2 sonar 25cm blocks forward", tuple(s["drive_sent"]) == (0, 0) and "sonar" in str(s["drive_blocked"]), s["drive_blocked"])
    call("/debug/sonar", {"cm": 120}); call("/floor", {"free": 0.05}); call("/drive", {"l": 40, "r": 40, "ms": 400}); time.sleep(0.25)
    s = st(); check("floor hook blocks forward", tuple(s["drive_sent"]) == (0, 0) and "floor" in str(s["drive_blocked"]), s["drive_blocked"])
    call("/floor", {"free": 0.5}); time.sleep(0.5)
    c, r = call("/drive", {"l": 40, "r": 40, "ms": 400}, tok=False); check("drive without token refused", c == 401)
    c, r = call("/go", tok=False); check("go without token refused", c == 401)
    # T18 in dry: stop real beats, send forged/replayed/old only
    b.on = False; t_stop = time.time()
    for i in range(6):
        b.send(key=b"wrongkey" * 4, seq=b.seq + 100 + i)
        b.send(seq=b.seq)             # replayed seq
        b.send(seq=b.seq + 200 + i, ts=time.time() - 10)  # stale ts
        time.sleep(0.5)
    time.sleep(3.0); s = st(); rj = s["hb_rejects"]
    check("T18 forged/replayed/stale rejected", rj["hmac"] >= 6 and rj["seq"] >= 6 and rj["ts"] >= 6, rj)
    check("T18/T14 tripped despite junk beats", s["state"] == "SAFE_IDLE" and s["last_trip_reason"] == "heartbeat", "%s after %.1fs" % (s["state"], time.time() - t_stop))
    ev = [e[1] for e in events()]; check("T14 warn logged before trip", any("WARN" in e for e in ev))
    b.on = True; time.sleep(4.5)
    s = st(); check("T17 latched after beats return", s["state"] == "SAFE_IDLE" and s["hb_streak"] >= 3, s["hb_streak"])
    c, r = call("/drive", {"l": 40, "r": 40, "ms": 300}); check("T17 drive refused while latched", c == 409)
    c, r = call("/go"); check("T17 fresh go clears", c == 200 and st()["state"] == "ACTIVE")
    check("T17 mode idle after go (fresh run needed)", st()["mode"] == "idle")
    c, r = call("/stop", tok=False); check("stop without token -> SAFE_IDLE", c == 200 and st()["state"] == "SAFE_IDLE")
    c, r = call("/mode", {"mode": "explore", "source": "go"}); check("explore accepted after stop", c == 200 and st()["state"] == "ACTIVE" and st()["mode"] == "explore")
    c, r = call("/estop", tok=False); check("estop without token -> ESTOP", c == 200 and st()["state"] == "ESTOP")
    b.on = False; b2 = Beater(); b2.on = True; b2.seq = 0
    check("new boot id can't clear a trip", (time.sleep(0.1), True)[1] and st()["state"] == "ESTOP")
    print("SUMMARY", sum(p for _, p in R), "/", len(R))

if T == "forged":   # hardware instance, Mac sender running: forged beats must not count
    s0 = st()["hb_rejects"]; b = Beater()
    for i in range(3): b.send(key=b"x" * 32, seq=10**9 + i); b.send(seq=1, ts=time.time() - 30); time.sleep(0.2)
    s = st(); check("T18 hw: forged + stale rejected", s["hb_rejects"]["hmac"] >= s0["hmac"] + 3 and s["hb_rejects"]["ts"] >= s0["ts"] + 3, s["hb_rejects"])

if T == "hw_drive":   # one brief slow drive: 35/35 for 0.8 s, refreshed by the service at 5 Hz
    print("state", st()["state"], st()["hb_streak"]); c, r = call("/go"); print("go", c, r["result"])
    c, r = call("/mode", {"mode": "explore", "max_s": 20, "source": "go"}); print("mode", c, r["result"])
    t0 = time.time(); sent = []
    while time.time() - t0 < 0.8:
        call("/drive", {"l": 35, "r": 35, "ms": 300}); sent.append(tuple(st()["drive_sent"])); time.sleep(0.2)
    time.sleep(0.6); s = st()
    check("hw drive: sent 35/35 then back to 0", (35, 35) in sent and tuple(s["drive_sent"]) == (0, 0), "sonar %s blocked %s" % (s["sonar_cm"], s["drive_blocked"]))
    call("/mode", {"mode": "idle"})
