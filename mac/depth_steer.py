#!/usr/bin/env python3
"""Meccanoid v2.1 depth steering hint service (Mac, 2026-10-31). Advisory only.
LAN HTTP on :8790:  GET /hint -> {"dir","scores","ts","age_s","hz","active"}
GET /floor_hint -> floor and obstacles from the Dell chest cam (2026-11-19): {"left","center","right"} words
(2-of-3 vote), wood_frac, conf, glare_frac, near (near-band words), raw, clear/near_cm/blocked per zone
(free floor from depth), range_state, blind_cm, wheel_floor, source "dell", ts, age_s, and optional
Dell chassis motion with its own age. /floor_hint_dell is the same. Explorer uses these advisory cues.   GET /floor_view.mjpg, /floor_view_dell.jpg Dell overlay
GET /motion -> optical-flow motion check on the head cam vs drive_sent (MOTION_CHECK=0 off)   GET /health
The head cam keeps /hint (depth turn side, fallback), /motion and /follow_hint; its floor labeler is retired.
The model loads only while motion-safety reports mode=explore (ACTIVE), or for HOLD_S after
any /hint?wake=1 or /wake request (used by view3d/tests). Unloaded when idle to spare RAM.
It never calls /drive, /arm, /mode or /go; explorer.py on the Pi decides and motion-safety has final say."""
import json, os, threading, time, logging, gc, urllib.request
from collections import deque
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import dell_motion as dm
import cv2, depth_core as dc, floor_hint as fh, follow as person, motion_check as mc, dell_floor as df
PORT = int(os.environ.get("DEPTH_PORT", "8790")); BIND = os.environ.get("DEPTH_BIND", "0.0.0.0")
SAFETY = os.environ.get("SAFETY_URL", "http://meccy-pi.local:8780")
HOLD_S = float(os.environ.get("DEPTH_HOLD_S", "60")); MAX_HZ = float(os.environ.get("DEPTH_MAX_HZ", "10"))
log = logging.getLogger("depth")
H = {"dir": None, "scores": None, "ts": 0.0, "hz": 0.0, "active": False}; WAKE = [0.0]; L = threading.Lock()
FLOOR = {"left": None, "center": None, "right": None, "ts": 0.0}; FL = threading.Lock()
MOTION = {"enabled": mc.ENABLED, "mode": "shadow", "moving": None, "ts": 0.0}; DRIVE = [None, 0.0]; ACTIVE = [False]
VIEW = {"jpg": None, "ts": 0.0}; VIEW_ON = os.environ.get("FLOOR_VIEW", "1").strip().lower() not in ("0", "false", "no", "off")
PERSON = {"seen": False, "cx": 0.0, "box_h": 0.0, "ts": 0.0}; PL = threading.Lock()
DELL_URL = os.environ.get("DELL_SNAP_URL", "http://meccy-pi.local:8771/snap.jpg")
DELL_HZ = float(os.environ.get("DELL_HZ", "4"))
DELL_TIMING = os.environ.get("DELL_TIMING", "0") == "1"
_HERE = os.path.dirname(os.path.abspath(__file__))
DELL_LOG = os.environ.get("DELL_FLOOR_LOG", os.path.join(_HERE, "dell_floor.jsonl"))
DELL_SNAPS = os.environ.get("DELL_FLOOR_SNAPS", os.path.join(_HERE, "dell_floor"))   # stays on the Mac
DELL_SAVE_S = float(os.environ.get("DELL_SAVE_S", "3")); DELL_KEEP = int(os.environ.get("DELL_KEEP", "300"))
DELL_VIEW = {"jpg": None, "ts": 0.0}
DELL_MOTION_FRAMES = deque(maxlen=1)
DELL_MOTION_READY = threading.Event()
DELL_MOTION = [None]  # atomically replaced (JPEG receipt, observation)
MODEL_LOCK = threading.Lock()   # transformers imports lazily; two threads loading at once can fail the import

def load_model():
    with MODEL_LOCK: return dc.Depth()

def _state():
    try: return json.loads(urllib.request.urlopen(SAFETY + "/state", timeout=1.5).read())
    except Exception: return {}
def explore_on():
    s = _state(); return s.get("state") == "ACTIVE" and s.get("mode") == "explore"
def follow_on():
    s = _state(); return s.get("state") == "ACTIVE" and s.get("mode") == "follow"

def person_worker():
    """About 4 Hz while follow mode is on. Keeps the box, not the picture."""
    cap = None; last = 0.0; want = False
    while True:
        if time.time() - last > 1.0: want = follow_on(); last = time.time()
        if not want:
            if cap is not None: cap.release(); cap = None
            time.sleep(0.5); continue
        t0 = time.time(); frame = None
        if cap is None: cap = dc.open_stream()
        if cap is not None:
            ok, frame = cap.read()
            if not ok:
                cap.release(); cap = None; frame = None
        if frame is None:
            try: frame = dc.snap_frame()
            except Exception: time.sleep(0.3); continue
        try: box = person.detect(frame)
        except Exception: box = {"seen": False, "cx": 0.0, "box_h": 0.0}
        frame = None
        with PL: PERSON.update(seen=box["seen"], cx=box["cx"], box_h=box["box_h"], ts=time.time())
        time.sleep(max(0.0, 0.25 - (time.time() - t0)))

def drive_worker():
    """Motion check: reads drive_sent from motion-safety /state about 2.5 Hz while Explore
    runs. Its own thread, so a slow /state never delays the floor hint."""
    while True:
        if not (ACTIVE[0] and mc.ENABLED):
            DRIVE[0] = None; time.sleep(0.5); continue
        d = _state().get("drive_sent")
        DRIVE[0] = tuple(d) if isinstance(d, (list, tuple)) and len(d) == 2 else None; DRIVE[1] = time.time()
        time.sleep(0.4)

def floor_worker():
    """About 5 Hz while explore is on: sets ACTIVE and runs the head-cam motion check.
    The head-cam floor labeler is retired (2026-11-19); dell_worker publishes /floor_hint."""
    cap = None; last_chk = 0.0; want = False; motion = mc.MotionCheck() if mc.ENABLED else None
    while True:
        if time.time() - last_chk > 1.0:
            want = explore_on() or time.time() < WAKE[0]; last_chk = time.time()
            ACTIVE[0] = want
        if not want:
            if cap is not None: cap.release(); cap = None
            time.sleep(0.5); continue
        t0 = time.time(); frame = None
        if cap is None: cap = dc.open_stream()
        if cap is not None:
            ok, frame = cap.read()
            if not ok:
                cap.release(); cap = None; frame = None
        if frame is None:
            try: frame = dc.snap_frame()
            except Exception: time.sleep(0.3); continue
        if motion is not None:
            drv = DRIVE[0] if time.time() - DRIVE[1] < 1.5 else None   # stale drive state = unknown
            try:
                m = motion.update(frame, drv)
                with FL: MOTION.clear(); MOTION.update(m)
            except Exception: log.exception("motion check failed")
        time.sleep(max(0.0, 1.0 / max(fh.HZ, 0.1) - (time.time() - t0)))

def _dell_frame():
    import numpy as np
    b = urllib.request.urlopen(DELL_URL, timeout=2).read()
    received = time.monotonic()
    frame = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
    return frame, received

def dell_motion_worker():
    observer = dm.DellMotion()
    while True:
        DELL_MOTION_READY.wait()
        DELL_MOTION_READY.clear()
        if not DELL_MOTION_FRAMES:
            continue
        frame, free, received = DELL_MOTION_FRAMES.pop()
        try:
            evidence = observer.update(frame, free, received)
        except Exception:
            log.exception("Dell motion check failed")
            observer = dm.DellMotion()
            evidence = {"kind": "unknown", "reason": "processing_error"}
        DELL_MOTION[0] = (received, evidence)


def _dell_motion_hint():
    latest = DELL_MOTION[0]
    if not dm.ENABLED or latest is None or not ACTIVE[0]:
        return None
    received, evidence = latest
    return dict(evidence, sample=received, age_s=round(time.monotonic() - received, 3))


def _keep_snaps(path, keep):
    try:
        names = sorted(n for n in os.listdir(path) if n.endswith(".jpg"))
        for n in names[:-keep]: os.remove(os.path.join(path, n))
    except OSError: pass

def dell_row(dell, depth, st, now):
    """One JSONL row: what the explorer was told (Dell words, free floor) next to sonar, drive and the head depth side."""
    pick = lambda d, ks: {k: d.get(k) for k in ks}
    return {"ts": round(now, 2), "mode": st.get("mode"), "sonar_cm": st.get("sonar_cm"), "drive": st.get("drive_sent"),
            "head_depth": {"dir": depth.get("dir"), "hz": depth.get("hz")},
            "dell": dict(pick(dell, fh.ZONES), **pick(dell, ("raw", "near", "conf", "glare_frac", "clear", "near_cm", "blocked",
                                                                "range_state", "blind_cm", "wheel_floor")))}

def dell_worker():
    """Publish the Dell advisory hint as soon as classification and voting finish.
    Synchronous diagnostics follow publication. The depth model unloads when idle.
    """
    model = None; last_save = 0.0; vote = fh.Vote()
    last_publish = None
    while True:
        if not ACTIVE[0]:
            if model is not None:
                model = None; gc.collect(); log.info("dell floor idle: model unloaded")
            last_publish = None
            time.sleep(0.5); continue
        t0 = time.monotonic()
        try:
            if model is None:
                model = load_model(); log.info("dell floor: model loaded on %s", model.dev)
            if DELL_TIMING: retrieval_start = time.monotonic()
            frame, received = _dell_frame()
            if frame is None: raise ValueError("no Dell frame")
            if DELL_TIMING: decoded = time.monotonic()
            inv = model(frame)
            if DELL_TIMING: inferred = time.monotonic()
            d = df.hint(frame, inv); now = time.time()
            d["raw"] = {k: d[k] for k in fh.ZONES}
            d.update(vote.update(d, now)); d["source"] = "dell"; d["floor_v"] = 2
            if DELL_TIMING: classified = time.monotonic()

            # Keep the free-floor profile in d for the overlay. Preserve the pre-vote
            # classification timestamp as the origin for the public hint's age.
            hint = d.copy()
            hint.pop("_free", None)
            hint["ts"] = now
            with FL:
                prev = (FLOOR.get("left"), FLOOR.get("center"), FLOOR.get("right"))
                FLOOR.clear(); FLOOR.update(hint)
                if DELL_TIMING: published = time.monotonic()
            if DELL_TIMING:
                interval_ms = None if last_publish is None else (published - last_publish) * 1000
                last_publish = published

            if dm.ENABLED and received is not None and d.get("_free") is not None:
                DELL_MOTION_FRAMES.append((frame, d["_free"], received))
                DELL_MOTION_READY.set()

            with L: depth = dict(H)
            if DELL_TIMING: state_start = time.monotonic()
            st = _state()
            if DELL_TIMING: state_done = time.monotonic()
            row = dell_row(d, depth, st, now)
            motion = _dell_motion_hint()
            if motion is not None:
                row["motion"] = motion
            with open(DELL_LOG, "a") as f: f.write(json.dumps(row) + "\n")
            if DELL_TIMING: logged = time.monotonic()
            if now - last_save >= DELL_SAVE_S or not DELL_VIEW["jpg"]:
                ok, jpg = cv2.imencode(".jpg", df.overlay(frame, d), [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok:
                    DELL_VIEW.update(jpg=jpg.tobytes(), ts=now)
                    if VIEW_ON: VIEW.update(jpg=jpg.tobytes(), ts=now)
                    if now - last_save >= DELL_SAVE_S:
                        os.makedirs(DELL_SNAPS, exist_ok=True); last_save = now
                        with open(os.path.join(DELL_SNAPS, time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + ".jpg"), "wb") as f: f.write(jpg.tobytes())
                        _keep_snaps(DELL_SNAPS, DELL_KEEP)
            if DELL_TIMING: overlay_done = time.monotonic()
            if (d["left"], d["center"], d["right"]) != prev:
                log.info("floor hint (dell) L=%s C=%s R=%s near_cm %s", d["left"], d["center"], d["right"], d.get("near_cm"))
            if DELL_TIMING:
                cycle_done = time.monotonic()
                log.info(
                    "dell timing ms receipt_at=%.1f classified_at=%.1f published_at=%.1f "
                    "retrieve_decode=%.1f inference=%.1f classify_vote=%.1f publish=%.1f "
                    "state=%.1f jsonl=%.1f overlay_files=%.1f cycle=%.1f interval=%s",
                    (received - t0) * 1000, (classified - t0) * 1000, (published - t0) * 1000,
                    (decoded - retrieval_start) * 1000, (inferred - decoded) * 1000,
                    (classified - inferred) * 1000, (published - classified) * 1000,
                    (state_done - state_start) * 1000, (logged - state_done) * 1000,
                    (overlay_done - logged) * 1000, (cycle_done - t0) * 1000,
                    "-" if interval_ms is None else f"{interval_ms:.1f}",
                )
        except Exception: log.exception("dell floor failed"); time.sleep(1.0); continue
        time.sleep(max(0.0, 1.0 / max(DELL_HZ, 0.1) - (time.monotonic() - t0)))

def worker():
    model = cap = None; times = []; last_chk = 0; want = False
    while True:
        if time.time() - last_chk > 1.0: want = explore_on() or time.time() < WAKE[0]; last_chk = time.time()
        if not want:
            if model is not None:
                if cap is not None: cap.release()
                model = cap = None; gc.collect()
                try:
                    import torch; torch.mps.empty_cache()
                except Exception: pass
                with L: H["active"] = False
                log.info("idle: model unloaded")
            time.sleep(0.5); continue
        if model is None:
            t = time.time()
            try: model = load_model()
            except Exception: log.exception("depth model load failed; retrying"); time.sleep(2.0); continue
            log.info("model loaded on %s in %.1fs", model.dev, time.time() - t)
            with L: H["active"] = True
        if cap is None: cap = dc.open_stream()
        t0 = time.time()
        ok, frame = cap.read() if cap is not None else (False, None)
        if not ok:
            if cap is not None: cap.release()
            cap = None
            try: frame = dc.snap_frame()
            except Exception: time.sleep(0.5); continue
        else:
            cap.grab()   # drop a buffered frame to stay near real time
        sc = dc.zones(model(frame)); d = dc.pick(sc); now = time.time()
        times = [x for x in times + [now] if now - x < 5]
        with L: H.update(dir=d, scores=sc, ts=now, hz=round((len(times) - 1) / max(now - times[0], 1e-3), 2) if len(times) > 1 else 0.0)
        time.sleep(max(0.0, 1.0 / MAX_HZ - (time.time() - t0)))

class Hd(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/follow_hint"):
            with PL: b = dict(PERSON)
            b["age_s"] = round(time.time() - b["ts"], 3) if b["ts"] else None
            out = json.dumps(b).encode(); self.send_response(200)
            self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out); return
        if self.path.startswith("/floor_view_dell"):
            j = DELL_VIEW["jpg"]
            if j is None: return self.send_error(503, "no Dell frames yet: runs while Explore is on or after /wake")
            self.send_response(200); self.send_header("Content-Type", "image/jpeg"); self.send_header("Content-Length", str(len(j)))
            self.end_headers(); self.wfile.write(j); return
        if self.path.startswith("/floor_view"):
            return self._view()
        if self.path.startswith("/motion"):
            with FL: b = dict(MOTION)
            b["age_s"] = round(time.time() - b["ts"], 3) if b.get("ts") else None
            out = json.dumps(b).encode(); self.send_response(200)
            self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out); return
        if self.path.startswith("/floor_hint"):   # also /floor_hint_dell
            with FL: b = dict(FLOOR)
            motion = _dell_motion_hint()
            if motion is not None:
                b["motion"] = motion
            b["age_s"] = round(time.time() - b["ts"], 3) if b["ts"] else None
            out = json.dumps(b).encode(); self.send_response(200)
            self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out); return
        if self.path.startswith("/hint") or self.path.startswith("/wake") or self.path == "/health":
            if "wake=1" in self.path or self.path.startswith("/wake"): WAKE[0] = time.time() + HOLD_S
            with L: b = dict(H)
            b["age_s"] = round(time.time() - b["ts"], 3) if b["ts"] else None
            out = json.dumps(b).encode(); self.send_response(200)
            self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
        else: self.send_error(404)
    def _view(self):
        """Debug MJPEG of what the floor labeler sees (about 5 fps, only while it runs)."""
        if not VIEW_ON or VIEW["jpg"] is None:
            return self.send_error(503, "no floor frames yet: runs while Explore is on or after /wake")
        self.send_response(200); self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame"); self.end_headers()
        last = 0.0; t_end = time.time() + 600
        try:
            while time.time() < t_end:
                if VIEW["ts"] != last and VIEW["jpg"] is not None:
                    last = VIEW["ts"]; j = VIEW["jpg"]
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(j)).encode() + b"\r\n\r\n" + j + b"\r\n")
                time.sleep(0.1)
        except (BrokenPipeError, ConnectionResetError): pass
    def log_message(self, *a): pass

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=floor_worker, daemon=True).start()
    threading.Thread(target=drive_worker, daemon=True).start()
    threading.Thread(target=person_worker, daemon=True).start()
    if dm.ENABLED:
        threading.Thread(target=dell_motion_worker, daemon=True).start()
    threading.Thread(target=dell_worker, daemon=True).start()
    log.info("depth hint on %s:%d (advisory, LAN only)", BIND, PORT)
    ThreadingHTTPServer((BIND, PORT), Hd).serve_forever()

if __name__ == "__main__": main()
