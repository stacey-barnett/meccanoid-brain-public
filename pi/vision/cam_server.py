#!/usr/bin/env python3
"""Meccanoid camera sender: Pi only captures MJPEG from the C930e (no decode),
serves the latest frame over HTTP. The Mac pulls /snap.jpg.
CAM_ROLE picks the camera by name: head (default, Logitech C930e, :8770) or floor
(Dell WB3023 chest cam, run as meccanoid-cam-floor on :8771). CAM_DEV still overrides.
Camera stops after IDLE seconds without requests to save CPU/USB.
GET /pihealth is read-only Pi 5 health (vcgencmd throttled bits, temp, volts, load,
uptime). It never touches the camera or motion-safety."""
import subprocess, threading, time, json, os
import cams
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

ROLE = os.environ.get("CAM_ROLE", "head").strip().lower()

def pick_dev(role=ROLE, env_dev=None):
    """CAM_DEV wins; otherwise the camera named by CAM_ROLE (floor or head)."""
    if env_dev: return env_dev
    return cams.floor() if role == "floor" else cams.head()

DEV = pick_dev(env_dev=os.environ.get("CAM_DEV"))
W, H = int(os.environ.get("CAM_W", 640)), int(os.environ.get("CAM_H", 480))
FPS = int(os.environ.get("CAM_FPS", 15))
PORT = int(os.environ.get("CAM_PORT", 8770))
IDLE = float(os.environ.get("CAM_IDLE", 30))

lock = threading.Condition()
start_lock = threading.Lock()
STREAM_FPS = float(os.environ.get("CAM_STREAM_FPS", 10))
clients = {"n": 0}
state = {"frame": None, "seq": 0, "t": 0.0, "proc": None, "last_req": 0.0, "frames": 0, "t0": 0.0, "active": False, "seen": 0}
SKIP_FIRST = int(os.environ.get("CAM_SKIP_FIRST", 1))   # first frame after a wake is often torn
MIN_JPEG = 2048

def clean_jpeg(f):
    """One whole JPEG or None. A frame torn at stream start is the tail of one frame glued to the next:
    start from the last SOI before the EOI. Tiny frames are dropped. No decode (Pi CPU stays low)."""
    i = f.rfind(b"\xff\xd8", 2)
    if i > 0: f = f[i:]
    if len(f) < MIN_JPEG or not (f.startswith(b"\xff\xd8") and f.endswith(b"\xff\xd9")): return None
    return f

def reader():
    subprocess.run(["v4l2-ctl", "-d", DEV, f"--set-fmt-video=width={W},height={H},pixelformat=MJPG", f"--set-parm={FPS}"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    p = subprocess.Popen(["v4l2-ctl", "-d", DEV, "--stream-mmap=4", "--stream-to=-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
    state["proc"] = p; state["t0"] = time.time(); state["frames"] = 0; state["seen"] = 0
    buf = b""
    while True:
        chunk = p.stdout.read(65536)
        if not chunk:
            break
        buf += chunk
        while True:
            s = buf.find(b"\xff\xd8")
            if s < 0: buf = b""; break
            e = buf.find(b"\xff\xd9", s + 2)
            if e < 0: buf = buf[s:]; break
            f = clean_jpeg(buf[s:e + 2])
            buf = buf[e + 2:]
            state["seen"] += 1
            if f is None or state["seen"] <= SKIP_FIRST:
                continue   # torn or first frame after the camera wakes: never served
            with lock:
                state["frame"] = f; state["seq"] += 1; state["t"] = time.time(); state["frames"] += 1
                lock.notify_all()
        if time.time() - state["last_req"] > IDLE:
            break
    p.kill(); p.wait()
    with start_lock:
        state["proc"] = None; state["active"] = False

def ensure_running():
    state["last_req"] = time.time()
    with start_lock:
        if not state["active"]:
            state["active"] = True
            threading.Thread(target=reader, daemon=True).start()

def latest(fresh_after=0.0, timeout=3.0):
    end = time.time() + timeout
    with lock:
        while state["frame"] is None or state["t"] <= fresh_after:
            r = end - time.time()
            if r <= 0: return None
            lock.wait(r)
        return state["frame"]

# vcgencmd get_throttled bits (Raspberry Pi docs)
THROTTLE_BITS = {
    "undervoltage_now": 0, "freq_capped_now": 1, "throttled_now": 2, "soft_temp_limit_now": 3,
    "undervoltage_since_boot": 16, "freq_capped_since_boot": 17, "throttled_since_boot": 18, "soft_temp_limit_since_boot": 19,
}
HEALTH_TTL = float(os.environ.get("PIHEALTH_TTL", 10))
_health = {"t": 0.0, "body": None}
_health_lock = threading.Lock()

def decode_throttled(raw):
    """'throttled=0x50005' or '0x50005' -> dict of named bits plus the hex value. None if unparsable."""
    try:
        v = int(str(raw).strip().split("=")[-1], 16)
    except (TypeError, ValueError):
        return None
    out = {k: bool(v >> b & 1) for k, b in THROTTLE_BITS.items()}
    out["throttled_hex"] = hex(v)
    return out

def parse_volts(text):
    """'volt=0.8257V' or '  EXT5V_V volt(24)=4.94058000V' -> 0.826 / 4.941. None if missing."""
    try:
        return round(float(str(text).strip().split("=")[-1].rstrip("V").strip()), 3)
    except (TypeError, ValueError):
        return None

def _vc(*args):
    try:
        return subprocess.run(["vcgencmd", *args], capture_output=True, text=True, timeout=2).stdout.strip()
    except Exception:
        return ""

def _read(path):
    try:
        with open(path) as f: return f.read()
    except OSError:
        return ""

def read_pihealth():
    t = _read("/sys/class/thermal/thermal_zone0/temp").strip()
    load = _read("/proc/loadavg").split()
    up = _read("/proc/uptime").split()
    body = {"ok": True, "t": round(time.time(), 1)}
    bits = decode_throttled(_vc("get_throttled"))
    if bits is None:
        body["ok"] = False
        bits = {k: None for k in THROTTLE_BITS}; bits["throttled_hex"] = None
    body.update(bits)
    body["cpu_temp_c"] = round(int(t) / 1000, 1) if t.isdigit() else None
    body["core_v"] = parse_volts(_vc("measure_volts", "core"))
    body["ext5v_v"] = parse_volts(_vc("pmic_read_adc", "EXT5V_V"))
    body["load_1m"] = float(load[0]) if load else None
    body["load_5m"] = float(load[1]) if len(load) > 1 else None
    body["uptime_s"] = int(float(up[0])) if up else None
    return body

def pihealth():
    """Cached for HEALTH_TTL seconds so a busy poller cannot spawn vcgencmd in a loop."""
    with _health_lock:
        if _health["body"] is None or time.time() - _health["t"] > HEALTH_TTL:
            _health["body"] = read_pihealth(); _health["t"] = time.time()
        return _health["body"]

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path.startswith("/snap"):
            ensure_running()
            f = latest(fresh_after=time.time() - 0.2)
            if f is None:
                self.send_response(503); self.end_headers(); return
            self.send_response(200); self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(f))); self.end_headers(); self.wfile.write(f)
        elif self.path.startswith("/stream.mjpg"):
            # MJPEG for the HA dashboard: reuses the captured frames, only while a client is connected
            self.send_response(200); self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame"); self.end_headers()
            with start_lock: clients["n"] += 1
            try:
                last = 0.0
                while True:
                    ensure_running()
                    f = latest(fresh_after=last, timeout=3.0)
                    if f is None: continue
                    last = state["t"]
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(f)).encode() + b"\r\n\r\n" + f + b"\r\n")
                    time.sleep(max(0.0, 1.0 / STREAM_FPS - (time.time() - last)))
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                with start_lock: clients["n"] -= 1
        elif self.path.startswith("/stats"):
            el = time.time() - state["t0"] if state["t0"] else 0
            run = state["proc"] is not None and state["proc"].poll() is None
            body = json.dumps({"running": run, "fps": round(state["frames"] / el, 2) if el and run else 0,
                               "size": [W, H], "seq": state["seq"], "stream_clients": clients["n"], "role": ROLE, "dev": DEV}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)
        elif self.path.startswith("/pihealth"):
            body = json.dumps(pihealth()).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        else:
            self.send_response(404); self.end_headers()

if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()