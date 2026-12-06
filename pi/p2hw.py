#!/usr/bin/env python3
"""Phase 2 hardware tests against the live motion-safety (:8780). usage: p2hw.py <step>"""
import sys, time, json
sys.argv = [sys.argv[0], "8780", "state"] + sys.argv[1:]
step = sys.argv[3]
import importlib.util
spec = importlib.util.spec_from_file_location("t", "/home/admin/safety/p2test.py")
src = open("/home/admin/safety/p2test.py").read().split('if T == "state"')[0]
g = {"__file__": "/home/admin/safety/p2test.py"}; exec(compile(src, "p2test", "exec"), g)
call, st, check, wait_state, events, R = g["call"], g["st"], g["check"], g["wait_state"], g["events"], g["R"]
def show(*k): s = st(); print({x: s[x] for x in k}, flush=True)
if step == "arms":
    c, r = call("/go"); check("go (3+ healthy Mac beats)", c == 200, r["result"])
    time.sleep(0.5); c, r = call("/arm/rest"); check("arms init at rest", c == 200, r["result"])
    c, r = call("/arm", {"joint": "ls", "raw": 215}); check("T1 hw clamp ls 215->175 (no motion, already 175)", c == 200 and r["result"]["ls"] == 175)
    c, r = call("/arm", {"joint": "rs", "raw": -10}); check("T1 hw clamp rs -10->10 (no motion)", c == 200 and r["result"]["rs"] == 10)
    t0 = time.time(); c, r = call("/arm", {"joint": "ls", "raw": 155}); t1 = time.time() - t0
    check("small arm move ls 175->155", c == 200 and st()["arms"]["ls"] == 155, "%.1fs" % t1)
    time.sleep(1); t0 = time.time(); c, r = call("/arm/rest"); t2 = time.time() - t0
    check("ease down to rest ls 155->175", c == 200 and st()["arms"]["ls"] == 175, "%.1fs" % t2)
if step == "drive":
    if st()["state"] != "ACTIVE": print("go", call("/go")[1]["result"])
    c, r = call("/mode", {"mode": "explore", "max_s": 20, "source": "go"}); print("mode", c, r["result"])
    t0 = time.time(); sent = []
    while time.time() - t0 < 0.8:
        call("/drive", {"l": 35, "r": 35, "ms": 300}); sent.append(tuple(st()["drive_sent"])); time.sleep(0.2)
    time.sleep(0.6); s = st()
    check("hw drive 35/35 for 0.8 s then 0", (35, 35) in sent and tuple(s["drive_sent"]) == (0, 0), "sonar %s cm" % s["sonar_cm"])
if step == "stop":
    if st()["state"] != "ACTIVE": print("go", call("/go")[1]["result"])
    call("/mode", {"mode": "explore", "max_s": 20, "source": "go"})
    before = (0, 0); t0 = time.time()
    while before != (35, 35) and time.time() - t0 < 1.0:
        call("/drive", {"l": 35, "r": 35, "ms": 400}); time.sleep(0.1); before = tuple(st()["drive_sent"])
    t0 = time.time(); c, r = call("/stop", tok=False); dt = time.time() - t0; s = st()
    check("STOP (no token) mid-drive -> D 0 0 + ESTOP", before == (35, 35) and tuple(s["drive_sent"]) == (0, 0) and s["state"] == "ESTOP", "%.0f ms, was %s" % (dt * 1000, before))
    c, r = call("/drive", {"l": 35, "r": 35, "ms": 300}); check("drive refused after stop", c == 409)
    c, r = call("/arm", {"joint": "ls", "raw": 165}); check("arms locked after stop", c == 409)
if step == "pre_t14":
    if st()["state"] != "ACTIVE": print("go", call("/go")[1]["result"])
    c, r = call("/mode", {"mode": "explore", "max_s": 60, "source": "go"}); print("explore (no drive requests)", c, r["result"])
    show("state", "mode", "hb_streak")
if step == "watch_t14":
    t0 = time.time(); warn = None; trip = None
    while time.time() - t0 < 12:
        s = st()
        if s["hb_warn"] and warn is None: warn = time.time() - t0
        if s["state"] == "SAFE_IDLE": trip = time.time() - t0; break
        time.sleep(0.05)
    s = st(); print("last beat age at trip", s["hb_age_ms"], "ms")
    check("T14 warn after first missed beat", warn is not None, "warn at +%.1fs after kill" % (warn or -1))
    check("T14 trip ~5 s, reason heartbeat", trip is not None and s["last_trip_reason"] == "heartbeat", "trip at +%.1fs after kill, beat age %d ms" % (trip or -1, s["hb_age_ms"]))
if step == "t17":
    time.sleep(5); s = st()
    check("T17 still SAFE_IDLE after beats return", s["state"] == "SAFE_IDLE" and s["hb_streak"] >= 3, "streak %d" % s["hb_streak"])
    c, r = call("/mode", {"mode": "explore", "source": "go"}); check("T17 explore refused while latched", c == 409)
    c, r = call("/go"); check("T17 fresh go clears", c == 200 and st()["state"] == "ACTIVE")
    check("T17 mode idle until fresh run", st()["mode"] == "idle")
if step == "t3_start":
    if st()["state"] != "ACTIVE": print("go", call("/go")[1]["result"])
    call("/mode", {"mode": "explore", "max_s": 20, "source": "go"})
    for _ in range(3): call("/drive", {"l": 35, "r": 35, "ms": 400}); time.sleep(0.2)
    print("driving", st()["drive_sent"], flush=True)
