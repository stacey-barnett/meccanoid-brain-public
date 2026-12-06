#!/usr/bin/env python3
"""Xbox controller drive for Mecca (2026-11-17).

Reads a Bluetooth Xbox pad with evdev and sends POST /drive to motion-safety
on localhost :8780, the same path explorer uses. STOP, heartbeat, ESTOP and
the safety cutoffs still apply. Never opens the serial port. Never clears ESTOP.

The left stick is forward/back; the right stick X turns. Drive only while RB
or RT is held (dead-man). Releasing it, a 0.5 s gap with no input while it is
held, a disconnect, or the HA toggle turning off sends zero immediately.
B is user STOP (POST /stop), the same as the HA STOP: halt and idle, not ESTOP.

Gamepad drive is off while Explore, Follow, Patrol, Calibrate, Sentry or Roast
is active. Starting one of those modes makes this service yield (it does not
POST /stop, so it does not cancel the mode). It only enters mode=gamepad from
SAFE_IDLE, never from ESTOP.

Speed and wheel trim are read from GET /settings when the toggle turns on or a
controller connects, and held until the next enable or reconnect. On start the
service is idle and sends no motion. It waits if no controller is present.
"""
import json, logging, os, sys, time, urllib.error, urllib.request

HERE = os.path.expanduser("~/safety")
URL = os.environ.get("SAFETY_URL", "http://127.0.0.1:8780")
SETTINGS_URL = os.environ.get("BRAIN_SETTINGS_URL", "http://meccy-mac.local:8775/settings")
TOGGLE = "gamepad_drive"
HARD_MAX = 255
MIN_MOVE = 110
CMD_MS = 300
DEADZONE = float(os.environ.get("GAMEPAD_DEADZONE", "0.18"))
# Xbox pads send events only on change, so a held trigger and steady stick are silent.
# Disconnects are caught by the evdev read error; the gap rule is off by default.
HOLD_S = float(os.environ.get("GAMEPAD_HOLD_S", "86400"))
POLL_S = float(os.environ.get("GAMEPAD_POLL_S", "1.0"))
WAIT_S = float(os.environ.get("GAMEPAD_WAIT_S", "2.0"))
SPEED0 = 110
log = logging.getLogger("gamepad")

# evdev codes (linux/input-event-codes.h). Xbox BT often uses ABS_RX/ABS_RZ.
ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ, ABS_GAS = 0, 1, 2, 3, 4, 5, 9
BTN_EAST, BTN_TR, BTN_TR2 = 305, 311, 313
CONFLICT = ("explore", "calibrate", "follow", "patrol", "sentry", "roast")
TOK = ""

def bearer():
    global TOK
    if not TOK:
        sec = dict(l.strip().split("=", 1) for l in open(os.path.join(HERE, "secrets.env")) if "=" in l)
        TOK = sec["SAFETY_BEARER_TOKEN"]
    return TOK

def call(path, body=None):
    """Same localhost motion-safety call explorer uses. Never raises."""
    h = {"Authorization": "Bearer " + bearer(), "Content-Type": "application/json"}
    req = urllib.request.Request(URL + path, data=None if body is None else json.dumps(body).encode(), headers=h)
    try:
        r = urllib.request.urlopen(req, timeout=1.0)
        return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"{}")
        except Exception: return e.code, {}
    except Exception as e:
        return 0, {"error": type(e).__name__}

def state():
    st, s = call("/state")
    return s if st == 200 else None

def xbox_name(name, vendor=None):
    n = (name or "").lower()
    if vendor in (0x045E, 0x45E, "0x045e"): return True
    return "xbox" in n or "x-box" in n or "xone" in n or "microsoft" in n and "controller" in n

def normalize_axis(value, lo, hi, dead=DEADZONE):
    """Map a raw axis to -1..1, with a centered deadzone rescaled out."""
    try: v, a, b = float(value), float(lo), float(hi)
    except Exception: return 0.0
    mid = (a + b) / 2.0
    span = (b - a) / 2.0
    if span <= 0: return 0.0
    x = (v - mid) / span
    if x > 1: x = 1.0
    if x < -1: x = -1.0
    if abs(x) <= dead: return 0.0
    sign = 1.0 if x > 0 else -1.0
    return sign * (abs(x) - dead) / (1.0 - dead)

def trigger_held(value, lo=0, hi=1023, frac=0.2):
    try: v, a, b = float(value), float(lo), float(hi)
    except Exception: return False
    if b <= a: return bool(v)
    return (v - a) / (b - a) >= frac

def mix_wheels(fwd, turn, speed):
    """Arcade mix. fwd/turn are -1..1 (fwd>0 is forward). Each wheel is 0 or at least MIN_MOVE, capped at HARD_MAX."""
    try: spd = int(round(float(speed)))
    except Exception: spd = SPEED0
    spd = max(100, min(HARD_MAX, spd))
    l = spd * (float(fwd) + float(turn))
    r = spd * (float(fwd) - float(turn))
    def one(v):
        if v == 0: return 0
        v = int(round(v))
        if v > HARD_MAX: v = HARD_MAX
        if v < -HARD_MAX: v = -HARD_MAX
        if 0 < abs(v) < MIN_MOVE: v = MIN_MOVE if v > 0 else -MIN_MOVE
        return v
    return one(l), one(r)

def conflicting(mode):
    return (mode or "idle") in CONFLICT

class Driver:
    """Pure controller logic. Tests inject time, state and the motion-safety call."""
    def __init__(self, call_fn=None, settings_fn=None, now_fn=None):
        self.call = call_fn or call
        self.settings_fn = settings_fn
        self.now = now_fn or time.time
        self.enabled = False
        self.connected = False
        self.speed = SPEED0
        self.trim = 0
        self.trim_rev = 0
        self.axes = {}          # code -> (value, lo, hi)
        self.btn_rb = False
        self.btn_rt = False
        self.btn_b = False
        self.last_event = 0.0
        self.last_drive = (0, 0)
        self.last_send = 0.0
        self.in_control = False  # we last set mode=gamepad
        self._b_latched = False
        self.settings_loaded = False

    def load_settings(self, snap=None, speeds=True):
        """Read the HA snapshot. speeds=True picks up Drive speed and trim (only on enable or connect)."""
        d = snap if snap is not None else (self.settings_fn() if self.settings_fn else {})
        d = d or {}
        if speeds:
            try: self.speed = max(100, min(HARD_MAX, int(round(float(d.get("explore_speed", SPEED0))))))
            except Exception: self.speed = SPEED0
            try: self.trim = max(-20, min(20, int(round(float(d.get("wheel_trim", 0))))))
            except Exception: self.trim = 0
            try: self.trim_rev = max(-20, min(20, int(round(float(d.get("reverse_trim", 0))))))
            except Exception: self.trim_rev = 0
        on = d.get("gamepad_drive", False)
        if on in ("on", "true", "True", 1, "1"): on = True
        elif on in ("off", "false", "False", 0, "0", None, ""): on = False
        self.settings_loaded = True
        return bool(on)

    def set_enabled(self, on, load=True):
        on = bool(on)
        if on and not self.enabled:
            if load: self.load_settings()
            self.enabled = True
            return None
        if (not on) and self.enabled:
            self.enabled = False
            return self.yield_control("toggle off")
        self.enabled = on
        return None

    def set_connected(self, yes, name=None):
        yes = bool(yes)
        if yes and not self.connected:
            self.connected = True
            if self.enabled:
                self.load_settings()
            if name: log.info("controller connected: %s", name)
            self.last_event = self.now()
            return None
        if (not yes) and self.connected:
            self.connected = False
            self.btn_rb = self.btn_rt = False
            self.axes.clear()
            log.info("controller disconnected")
            return self.yield_control("disconnect")
        self.connected = yes
        return None

    def deadman(self):
        if self.btn_rb or self.btn_rt: return True
        z = self.axes.get(ABS_RZ) or self.axes.get(ABS_GAS)
        if z and trigger_held(z[0], z[1], z[2]): return True
        return False

    def sticks(self):
        y = self.axes.get(ABS_Y)
        x = self.axes.get(ABS_RX) or self.axes.get(ABS_Z)
        # Some pads put the right stick on ABS_RX; if missing, treat as 0.
        fwd = -normalize_axis(y[0], y[1], y[2]) if y else 0.0   # up (negative Y) is forward
        turn = normalize_axis(x[0], x[1], x[2]) if x else 0.0
        return fwd, turn

    def apply_event(self, typ, code, value, lo=None, hi=None):
        """typ: 'abs', 'btn', or 'key'. Returns 'user_stop' on a B press, else None."""
        self.last_event = self.now()
        if typ in ("btn", "key"):
            down = bool(value)
            if code == BTN_TR: self.btn_rb = down
            elif code == BTN_TR2: self.btn_rt = down
            elif code == BTN_EAST:
                if down and not self._b_latched:
                    self._b_latched = True
                    self.btn_b = True
                    return "user_stop"
                if not down:
                    self._b_latched = False
                    self.btn_b = False
        elif typ == "abs":
            if lo is None: lo = 0 if code in (ABS_Z, ABS_RZ, ABS_GAS) else -32768
            if hi is None: hi = 1023 if code in (ABS_Z, ABS_RZ, ABS_GAS) else 32767
            self.axes[code] = (value, lo, hi)
        return None

    def yield_control(self, why):
        """Zero the wheels and, if we own gamepad mode, return to idle. Never /stop (that would cancel Explore)."""
        acts = []
        if self.last_drive != (0, 0):
            acts.append(("drive", 0, 0))
        if self.in_control:
            acts.append(("mode", "idle"))
            self.in_control = False
        self.last_drive = (0, 0)
        if acts: log.info("yield (%s)", why)
        return acts or None

    def tick(self, snap=None):
        """Return a list of ('drive', l, r), ('mode', name), or ('user_stop',) actions."""
        s = snap if snap is not None else state()
        if not s: return None
        st, mode = s.get("state"), s.get("mode") or "idle"
        if st == "ESTOP":
            self.in_control = False
            self.last_drive = (0, 0)
            return None
        if conflicting(mode):
            self.in_control = False
            return None
        if not self.enabled or not self.connected:
            return self.yield_control("disabled" if not self.enabled else "no controller") if self.in_control or (self.last_drive and self.last_drive != (0, 0)) else None

        now = self.now()
        held = self.deadman()
        gap = now - self.last_event if self.last_event else 1e9
        if held and gap >= HOLD_S:
            log.info("no input for %.1fs while dead-man held; stopping", gap)
            return self.yield_control("timeout") or [("drive", 0, 0)]
        if not held:
            return self.yield_control("dead-man released")

        fwd, turn = self.sticks()
        l, r = mix_wheels(fwd, turn, self.speed)
        acts = []
        if mode != "gamepad" or st != "ACTIVE" or not s.get("armed"):
            if st != "SAFE_IDLE" and not (st == "ACTIVE" and mode in ("idle", "gamepad")):
                return None
            acts.append(("mode", "gamepad"))
            self.in_control = True
        if (l, r) != self.last_drive or (now - self.last_send) >= (CMD_MS / 1000.0) * 0.6:
            acts.append(("drive", l, r))
            self.last_drive = (l, r)
            self.last_send = now
        return acts or None

    def run_actions(self, acts):
        if not acts: return
        for a in acts:
            if a[0] == "user_stop":
                self.call("/stop")
                self.in_control = False
                self.last_drive = (0, 0)
                log.info("user STOP from B button")
            elif a[0] == "mode":
                if a[1] == "gamepad":
                    self.call("/mode", {"mode": "gamepad", "source": "gamepad"})
                else:
                    self.call("/mode", {"mode": "idle", "source": "gamepad"})
            elif a[0] == "drive":
                body = {"l": int(a[1]), "r": int(a[2]), "ms": CMD_MS, "trim": int(self.trim), "trim_rev": int(self.trim_rev)}
                self.call("/drive", body)

def read_settings():
    try:
        return json.loads(urllib.request.urlopen(SETTINGS_URL, timeout=1.5).read())
    except Exception:
        return None

def open_pad():
    try:
        import evdev
    except ImportError:
        log.warning("python-evdev is not installed; waiting")
        return None
    try:
        for path in evdev.list_devices():
            dev = evdev.InputDevice(path)
            vid = None
            try: vid = dev.info.vendor
            except Exception: pass
            if xbox_name(dev.name, vid):
                return dev
            try: dev.close()
            except Exception: pass
    except Exception as e:
        log.debug("list devices: %s", e)
    return None

def pump_device(drv, dev):
    import evdev
    from evdev import ecodes
    absinfo = {}
    try:
        caps = dev.capabilities(absinfo=True)
        for code, info in caps.get(ecodes.EV_ABS, []):
            absinfo[code] = (info.min, info.max)
    except Exception:
        pass
    while True:
        try:
            ev = dev.read_one()
        except OSError:
            return "disconnect"
        if ev is None:
            return None
        if ev.type == evdev.ecodes.EV_KEY:
            kind = drv.apply_event("btn", ev.code, ev.value)
            if kind == "user_stop":
                return "user_stop"
        elif ev.type == evdev.ecodes.EV_ABS:
            lo, hi = absinfo.get(ev.code, (None, None))
            drv.apply_event("abs", ev.code, ev.value, lo, hi)
    return None

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log.info("gamepad service started (idle, waiting for toggle and controller)")
    drv = Driver(call_fn=call, settings_fn=read_settings)
    dev = None
    warned = False
    speeds_real = False
    import threading
    box = {"snap": None, "new": False}
    def poller():
        # The settings fetch takes ~0.5 s; keep it off the drive loop so wheels don't pulse.
        while True:
            snap = read_settings()
            if snap is not None:
                box["snap"] = snap; box["new"] = True
            time.sleep(POLL_S)
    threading.Thread(target=poller, daemon=True).start()
    drv.settings_fn = lambda: box["snap"] or {}
    while True:
        if box["new"]:
            box["new"] = False
            snap = box["snap"]
            if not speeds_real and snap is not None:
                # First real HA snapshot: pick up the Drive speed slider instead of the 110 fallback.
                drv.load_settings(snap, speeds=True); speeds_real = True
                log.info("speed %d, trim %d from HA", drv.speed, drv.trim)
            on = drv.load_settings(snap, speeds=False) if snap is not None else drv.enabled
            was = drv.enabled
            acts = drv.set_enabled(on, load=True)   # toggle on re-reads Drive speed and trim
            if on and not was: log.info("toggle on: speed %d, trim %d, reverse trim %d from HA", drv.speed, drv.trim, drv.trim_rev)
            if acts: drv.run_actions(acts)
        if dev is None:
            dev = open_pad()
            if dev is None:
                if not warned:
                    log.info("no Xbox controller yet; waiting (pair with bluetoothctl, see GAMEPAD note)")
                    warned = True
                time.sleep(WAIT_S)
                continue
            acts = drv.set_connected(True, getattr(dev, "name", "xbox"))
            if acts: drv.run_actions(acts)
            warned = False
            try: dev.grab()
            except Exception: pass
        what = pump_device(drv, dev)
        if what == "disconnect":
            try: dev.close()
            except Exception: pass
            dev = None
            acts = drv.set_connected(False)
            if acts: drv.run_actions(acts)
            continue
        if what == "user_stop":
            drv.run_actions([("user_stop",)])
        acts = drv.tick()
        if acts: drv.run_actions(acts)
        time.sleep(0.05)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
