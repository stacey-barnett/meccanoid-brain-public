#!/usr/bin/env python3
"""Meccanoid Brain v2 motion-safety service (phase 2). Sole owner of the Nano serial port.
HTTP :8780 (token on everything except GET /state and POST /stop|/estop), UDP heartbeat :8781.
POST /sonar_watch {"seconds": N} polls range for up to 600 s without arming or driving.
Rules from BRAIN_V2_DESIGN.md 5.2/5.3. --dry uses a fake Nano (no serial)."""
import argparse, subprocess, hashlib, hmac, json, logging, math, os, re, socket, sys, threading, time
from collections import OrderedDict
from dataclasses import dataclass, field
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from uuid import uuid4

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import limits  # ARMS = {joint: (side, idx, lo, hi, rest)}

def load_env(path):
    d = {}
    if os.path.exists(path):
        for ln in open(path):
            ln = ln.strip()
            if ln and not ln.startswith('#') and '=' in ln:
                k, v = ln.split('=', 1); d[k.strip()] = v.strip()
    return d

CFG = {"MAC_BRAIN_URL": "http://meccy-mac.local:8765", "BIND": "0.0.0.0", "HTTP_PORT": "8780", "HB_PORT": "8781",
       "SERIAL": "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0", "FLOOR_BLOCK": "0.08",
       "FLOOR_REQUIRED": "false", "CAP_EXPLORE_S": "3600", "CAP_SENTRY_S": "3600", "CAP_ROAST_S": "600", "CAP_GAMEPAD_S": "1800",
       "HB_WARN_S": "4.0", "HB_TRIP_S": "5.0", "HB_TS_SKEW_S": "2.0", "HB_RECOVER_BEATS": "3", "DRIVE_HZ": "5",
       "ARM_STEP": "8", "ARM_HZ": "10", "ARM_MIN_S": "1.2", "MAX_DRIVE_MS": "400",
       # Drive ramp (gear wear, 6 V wheels). 0 turns a ramp off. RAMP_START is the first step from 0 (under the 110 stall floor).
       "RAMP_UP_S": "0.25", "RAMP_DOWN_S": "0.10", "RAMP_STEP_S": "0.025", "RAMP_START": "90"}
CFG.update(load_env(os.path.join(HERE, "safety.env")))
SECRETS = load_env(os.path.join(HERE, "secrets.env"))
TOKEN = SECRETS.get("SAFETY_BEARER_TOKEN", ""); HBKEY = SECRETS.get("HEARTBEAT_KEY", "").encode()
F = lambda k: float(CFG[k]); I = lambda k: int(CFG[k]); B = lambda k: CFG[k].lower() in ("1", "true", "yes")
DRIVE_MODES = ("explore", "calibrate", "follow", "patrol", "gamepad")
log = logging.getLogger("safety")
_SONAR_LINE = re.compile(r"^S ([1-9]\d*)$")
_SONAR_REPLY = re.compile(r"S -?\d+")
SONAR_REPLY_S = 0.15
STOP_RAMP_REPLY_S = 0.08
_SERVO_REPLY = re.compile(r"C [01]{5}")
def parse_sonar(raw):
    """Only a line 'S <positive integer>' is a range. 0, negative, and garbage are missing."""
    m = _SONAR_LINE.match((raw or "").strip())
    return int(m.group(1)) if m else None

# Wheel trim. Negative slows the left wheel, positive the right. Percent, never a boost.
# 110 is the stall floor noted on explorer BASE (commands already under it are not raised).
WHEEL_FLOOR = 110
def power_cmd(reboot=False):
    """sudoers allows only these exact shutdown command lines."""
    return ["sudo", "-n", "/sbin/shutdown", "-r" if reboot else "-h", "now"]
def apply_wheel_trim(l, r, trim):
    """Scale one wheel down. Keep the sign. Skip opposite-sign spins and any zero."""
    l, r = int(l), int(r)
    try: trim = int(round(float(trim)))
    except (TypeError, ValueError): trim = 0
    trim = max(-20, min(20, trim))
    if trim == 0 or l == 0 or r == 0 or ((l > 0) != (r > 0)):
        return l, r
    pct = abs(trim)
    def slow(v):
        sign = 1 if v > 0 else -1
        mag = abs(v)
        nxt = mag * (100 - pct) // 100
        if nxt < WHEEL_FLOOR: nxt = WHEEL_FLOOR
        if nxt > mag: nxt = mag
        return sign * nxt
    if trim < 0: return slow(l), r
    return l, slow(r)
def _parse_trim(raw):
    try: n = int(round(float(raw)))
    except (TypeError, ValueError): return 0
    return max(-20, min(20, n))

# ---------------- Nano ----------------
class ArmWriteCancelled(Exception):
    """The arm permit changed while waiting for the shared Nano port."""


class Nano:
    def __init__(self, port):
        import serial
        self.s = serial.Serial(port, 115200, timeout=0.05, write_timeout=0.10)
        self.lk = threading.Lock()
        self.events = []
        self._sonar_tail = b""

    def _read_line(self, wait, skip=(), *, retain_sonar_tail=False):
        """Read complete reply lines within one monotonic deadline."""
        end = time.monotonic() + wait
        port_timeout = self.s.timeout
        buf, self._sonar_tail = self._sonar_tail, b""
        try:
            while (remaining := end - time.monotonic()) > 0:
                # Blocking for a full-size buffer can consume the timeout after OK is already available.
                budget = remaining if port_timeout is None else min(remaining, port_timeout)
                if self.s.timeout != budget:
                    self.s.timeout = budget
                buf += self.s.read(min(256, self.s.in_waiting or 1))
                if time.monotonic() > end:
                    break
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    txt = line.decode(errors="replace").strip()
                    if txt in ("WDSTOP", "SONARSTOP", "REARSTOP"):
                        self.events.append((time.time(), txt))
                        log.info("nano event %s", txt)
                        continue
                    if txt and not txt.startswith(skip):
                        return txt
            if retain_sonar_tail:
                self._sonar_tail = buf
            return ""
        finally:
            if self.s.timeout != port_timeout:
                self.s.timeout = port_timeout

    def boot(self): return self._read_line(3.0)
    def cmd(self, c, wait=0.5, *, permitted=None, settled=None):
        """The permit and result run in serial order. They may take the state lock."""
        with self.lk:
            if permitted is not None and not permitted():
                raise ArmWriteCancelled
            try:
                # Preserve framing for a typed sonar line that was split across its timeout.
                if not self._sonar_tail:
                    self.s.reset_input_buffer()
            except Exception:
                if settled is not None: settled(None)
                raise
            if permitted is not None and not permitted():
                raise ArmWriteCancelled
            try:
                payload = (c + "\n").encode()
                if self.s.write(payload) != len(payload):
                    raise OSError("short Nano write")
                sonar = c in ("S", "B")
                reply = self._read_line(wait, skip=() if sonar else ("S ", "B "), retain_sonar_tail=sonar)
            except Exception:
                if settled is not None: settled(None)
                raise
            if settled is not None: settled(reply)
            return reply


class FakeNano:
    def __init__(self): self.lk = threading.Lock(); self.sent = []; self.sonar = 120; self.events = []
    def boot(self): return "READY"
    def cmd(self, c, wait=0, *, permitted=None, settled=None):
        with self.lk:
            if permitted is not None and not permitted():
                raise ArmWriteCancelled
            self.sent.append((time.time(), c))
            reply = "C 11111" if c == "C" else "S %d" % self.sonar if c == "S" else "OK"
            if settled is not None: settled(reply)
            return reply

# ---------------- State ----------------
ARM_JOB_S = 32.0
ARM_CLEANUP_S = 12.0
ARM_SERVO_DISCOVERY_TRIES = 3
ARM_ACTIONS = {
    "raise_both": ("raise", ("ls", "rs")), "lower_both": ("lower", tuple(limits.ARM_REST)),
    "raise_left": ("raise", ("ls",)), "raise_right": ("raise", ("rs",)),
    "lower_left": ("lower", ("ls", "le")), "lower_right": ("lower", ("rs", "re")),
}


@dataclass
class ArmJob:
    owner: str
    mode: str
    generation: int
    frames: list
    cleanup: bool = False
    home: bool = False
    id: str = field(default_factory=lambda: uuid4().hex)
    submitted: float = field(default_factory=time.monotonic)
    done: threading.Event = field(default_factory=threading.Event)
    cancelled: str = ""
    outcome: str = "requested"
    rest: str = "not_requested"

    def report(self):
        return {"id": self.id, "outcome": self.outcome, "rest": self.rest}


class Safety:
    def __init__(self, nano, *, arm_interlock=None, transport_marker=None):
        self.n = nano; self.lk = threading.RLock()
        self.state = "SAFE_IDLE"; self.last_trip_reason = "startup"; self.armed = False
        self.mode = "idle"; self.mode_until = 0.0; self.mode_source = None
        self.hb_last = 0.0; self.hb_streak = 0; self.hb_warn = False; self.hb_boot = None; self.hb_seq = -1
        self.hb_rejects = {"hmac": 0, "ts": 0, "seq": 0, "parse": 0}; self.hb_ha_ok = None; self.hb_accepted = 0
        self.drive_target = (0, 0); self.drive_until = 0.0; self.sent_drive = (0, 0); self.dropped = 0
        self.stop_count = 0; self.wheel_gen = 0; self.sent_t = self.drive_ack_t = 0.0; self.ramp_t = 0.0; self.wake = threading.Event()
        self.wheel_trim = 0   # last percent given on /drive; 0 until explore sends one
        self.reverse_trim = 0   # used instead of wheel_trim when both wheels go backward
        self.voice_move = ""
        self.sonar_cm = None; self.sonar_t = 0.0; self.sonar_watch_until = 0.0
        self.floor_free = None; self.floor_t = 0.0; self.drive_blocked = None
        self.pos = {}; self.arm_gen = 0; self.servos = None
        self.arm_job = self.arm_pending = None
        self.arm_results = OrderedDict()
        self.arm_hold = self.gestures_paused = False
        self.arm_interlock = arm_interlock
        self.arm_travel_blocked = bool(arm_interlock and arm_interlock.exists())
        self.arm_inhibit = False
        self.ev_log = []
        self.transport_marker = transport_marker
        self.transport_fault = "persisted" if transport_marker and transport_marker.exists() else None
        self.transport_stop_pending = False
        self.recovering_transport = False

    @property
    def stopping(self):
        return self.stop_count > 0

    def _invalidate_drive(self):
        self.wheel_gen += 1
        self.drive_target, self.drive_until = (0, 0), 0
        self.wake.set()

    def _disarm(self, state, reason):
        self._invalidate_drive()
        self.arm_gen += 1
        self.state, self.armed, self.mode = state, False, "idle"
        self.mode_until, self.mode_source, self.voice_move = 0, None, ""
        self.last_trip_reason = reason

    def _latch_transport(self, reason):
        with self.lk:
            first = self.transport_fault is None
            if first:
                self.transport_fault = reason
                self.transport_stop_pending = not self.stopping
                self.ev("TRANSPORT FAULT %s" % reason)
            state = "ESTOP" if self.state == "ESTOP" else "SAFE_IDLE"
            self._disarm(state, "Nano transport fault")

    def _persist_transport_fault(self):
        with self.lk:
            if self.transport_fault and self.transport_marker is not None:
                try:
                    self.transport_marker.touch(mode=0o600, exist_ok=True)
                except OSError:
                    log.error("Could not persist Nano transport fault")

    def _nano_cmd(self, command, *, wait=0.5, permitted=None, expected="OK", wheels=None, allow_timeout=False):
        """Validate the transaction under the serial lock before another write can start."""
        handled = failed = False
        issued_at = time.time()

        def admit():
            nonlocal issued_at
            if permitted is not None and not permitted():
                return False
            issued_at = time.time()
            return True

        def settle(reply):
            nonlocal handled, failed
            handled = True
            matched = getattr(expected, "fullmatch", None)
            valid = isinstance(reply, str) and (bool(matched(reply)) if matched else reply == expected)
            if reply == "" and allow_timeout:
                return
            if not valid:
                failed = True
                issue = "io_error" if reply is None else "missing_reply" if not reply else "unexpected_reply"
                self._latch_transport(f"{command.split()[0]}:{issue}")
            elif wheels is not None:
                with self.lk:
                    if self.transport_fault is None:
                        self.sent_drive, self.sent_t, self.drive_ack_t = wheels, issued_at, time.time()

        try:
            reply = self.n.cmd(command, wait=wait, permitted=admit, settled=settle)
        except ArmWriteCancelled:
            raise
        except Exception:
            reply = None
        if not handled:  # adapters that raise before entering the shared port
            settle(reply)
        if failed:
            self._persist_transport_fault()
        return None if failed else reply
    def ev(self, msg):
        log.info(msg); self.ev_log.append((round(time.time(), 3), msg)); self.ev_log[:] = self.ev_log[-200:]
    # ---- servos ----
    def wait_servos(self, tries=20, *, permitted=None):
        for attempt in range(tries):
            if permitted is not None and not permitted():
                return False
            try:
                reply = self._nano_cmd("C", permitted=permitted, expected=_SERVO_REPLY)
            except ArmWriteCancelled:
                return False
            if reply is None: return False
            fields = reply.split()
            self.servos = fields[1] if reply.startswith("C ") and len(fields) > 1 else ""
            if self.servos == "11111":
                return True
            if attempt + 1 < tries:
                time.sleep(1.0)
        return False
    # ---- trips ----
    RAMP_DOWN_MAX_S = 0.12  # Software ramp cap. Serial I/O and physical stopping take additional time.
    def ramp_step(self, cur, tgt, dt):
        """One per-wheel ramp step. Up: jump to RAMP_START, then reach full scale in RAMP_UP_S.
        Down: full scale to 0 in RAMP_DOWN_S. A sign flip eases to 0 first (0 is sent), then ramps the other way."""
        up, dn, start = F("RAMP_UP_S"), F("RAMP_DOWN_S"), I("RAMP_START")
        cur, tgt = int(cur), int(tgt)
        if cur == tgt: return tgt
        if cur != 0 and (tgt == 0 or (cur > 0) != (tgt > 0) or abs(tgt) < abs(cur)):
            goal = tgt if tgt != 0 and (cur > 0) == (tgt > 0) else 0
            if dn > 0:
                mag = abs(cur) - 255.0 * dt / dn
                if mag <= abs(goal) or (goal == 0 and mag < start): return goal
                return int(math.copysign(int(mag), cur))
            if goal != 0 or up > 0: return goal   # ramp-down off: drop straight to goal (0 on a flip)
            return tgt
        if up <= 0: return tgt
        if cur == 0: return int(math.copysign(min(abs(tgt), start), tgt))
        mag = abs(cur) + (255.0 - start) * dt / up
        return tgt if mag >= abs(tgt) else int(math.copysign(int(mag), tgt))
    def ease_stop(self, generation, initial):
        """Try the configured deceleration only while this stop owns the ramp."""
        dn = min(F("RAMP_DOWN_S"), self.RAMP_DOWN_MAX_S)
        step = max(0.005, F("RAMP_STEP_S"))
        start = I("RAMP_START")
        l0, r0 = initial
        if dn <= 0 or (l0, r0) == (0, 0):
            return
        end = time.time() + dn

        def permitted():
            with self.lk:
                return (self.wheel_gen == generation and self.transport_fault is None
                        and time.time() < end)

        while permitted():
            remaining = end - time.time() - step
            if remaining <= 0:
                break
            pair = (int(l0 * remaining / dn), int(r0 * remaining / dn))
            pair = tuple(wheel if abs(wheel) >= start else 0 for wheel in pair)
            if pair == (0, 0):
                break
            try:
                if self._wheel_write(pair, wait=STOP_RAMP_REPLY_S, permitted=permitted) is None:
                    break
            except ArmWriteCancelled:
                break
            if permitted():
                time.sleep(step)

    def _wheel_write(self, pair, *, wait=0.5, permitted=None):
        return self._nano_cmd("D %d %d" % pair, wait=wait, permitted=permitted, wheels=pair)

    def trip(self, reason, state="SAFE_IDLE", *, preserve_estop=False):
        # Publish logical stop and invalidate queued wheel/arm permits before waiting for the port.
        with self.lk:
            nested = self.stopping
            self.stop_count += 1
            target = "ESTOP" if (nested or preserve_estop) and self.state == "ESTOP" else state
            was = self.state
            self._disarm(target, reason if target == state else self.last_trip_reason)
            generation, initial = self.wheel_gen, self.sent_drive
            self.transport_stop_pending = False
            self.ev("TRIP %s -> %s (was %s)" % (reason, target, was))
        try:
            if not nested:
                self.ease_stop(generation, initial)
            self._wheel_write((0, 0))
            self._wheel_write((0, 0))
            self._nano_cmd("X", wheels=(0, 0))
            self._nano_cmd("L 7 0 0")
        finally:
            with self.lk:
                self.stop_count -= 1
                result = self.stop_result()
        return result

    def stop_result(self):
        with self.lk:
            confirmed = self.transport_fault is None and self.drive_ack_t > 0 and self.sent_drive == (0, 0)
            return {"ok": confirmed, "logical_stop": True, "state": self.state,
                    "wheel_stop_acknowledged": confirmed, "transport_fault": self.transport_fault}

    def recover_transport(self):
        """An explicit, authenticated probe and stop sequence. Leaves mode idle and disarmed."""
        with self.lk:
            if not self.transport_fault:
                return False, "no latched Nano transport fault"
            if self.stopping or self.recovering_transport or self.armed or self.mode != "idle":
                return False, "transport recovery requires an idle, disarmed service"
            if not self.hb_fresh() or self.hb_warn or self.hb_streak < I("HB_RECOVER_BEATS"):
                return False, "transport recovery requires healthy heartbeats"
            self.recovering_transport = True
            self._invalidate_drive()
            generation = self.wheel_gen

        def permitted():
            with self.lk:
                return self.wheel_gen == generation and not self.stopping and self.hb_fresh()

        try:
            # A typed reply fences late generic OK lines before assessing the zero commands.
            if (self._nano_cmd("C", permitted=permitted, expected=_SERVO_REPLY) is None
                    or self._wheel_write((0, 0), permitted=permitted) is None
                    or self._nano_cmd("X", permitted=permitted) is None):
                return False, "Nano probe or stop acknowledgement failed"
            with self.lk:
                if not permitted():
                    return False, "transport recovery interrupted"
                try:
                    if self.transport_marker is not None:
                        self.transport_marker.unlink(missing_ok=True)
                except OSError:
                    return False, "could not clear persistent transport fault"
                self.transport_fault, self.transport_stop_pending = None, False
                self.sent_drive, self.sent_t, self.drive_ack_t = (0, 0), time.time(), time.time()
                self.ev("TRANSPORT RECOVERED (idle and disarmed)")
                return True, "transport confirmed and wheels commanded to zero; mode remains idle"
        except ArmWriteCancelled:
            return False, "transport recovery interrupted"
        finally:
            with self.lk:
                self.recovering_transport = False

    def hb_age(self): return time.time() - self.hb_last if self.hb_last else 1e9
    def hb_fresh(self): return self.hb_age() < F("HB_TRIP_S")
    # ---- heartbeat ----
    def beat(self, data):
        try:
            msg = json.loads(data.decode())
            mac = msg.pop("mac"); body = json.dumps(msg, sort_keys=True, separators=(",", ":")).encode()
        except Exception:
            self.hb_rejects["parse"] += 1; return "parse"
        if not HBKEY or not hmac.compare_digest(mac, hmac.new(HBKEY, body, hashlib.sha256).hexdigest()):
            self.hb_rejects["hmac"] += 1; return "hmac"
        if abs(time.time() - float(msg.get("ts", 0))) > F("HB_TS_SKEW_S"):
            self.hb_rejects["ts"] += 1; return "ts"
        with self.lk:
            boot, seq = str(msg.get("boot")), int(msg.get("seq", -1))
            if boot == self.hb_boot and seq <= self.hb_seq:
                self.hb_rejects["seq"] += 1; return "seq"
            if boot != self.hb_boot: self.ev("heartbeat boot id %s" % boot[:8])
            self.hb_boot, self.hb_seq = boot, seq
            gap = self.hb_age(); self.hb_last = time.time(); self.hb_accepted += 1
            self.hb_streak = self.hb_streak + 1 if gap < F("HB_WARN_S") else 1
            self.hb_ha_ok = msg.get("ha_ok")
            if self.hb_warn: self.hb_warn = False; self.ev("heartbeat back (gap %.1fs)" % gap)
        return "ok"
    # ---- go / mode ----
    def _arming_refusal(self):
        if self.stopping:
            return "stopping"
        if self.transport_fault or self.recovering_transport:
            return "Nano transport fault; explicit recovery required"
        return None

    def _active_indicator(self):
        try:
            self._nano_cmd("L 0 7 0", permitted=self.arm_allowed)
        except ArmWriteCancelled:
            pass

    def go(self):
        with self.lk:
            if refusal := self._arming_refusal():
                return False, refusal
            need = I("HB_RECOVER_BEATS")
            if not self.hb_fresh() or self.hb_streak < need:
                return False, "need %d healthy heartbeats in a row (have %d, age %.1fs)" % (need, self.hb_streak, self.hb_age())
            if self.state != "ACTIVE" or not self.armed:
                self.ev("GO: %s cleared (%s)" % (self.state, self.last_trip_reason))
                self._invalidate_drive()
            self.state = "ACTIVE"; self.armed = True
        self._active_indicator()
        with self.lk:
            if self.transport_fault:
                return False, "Nano transport fault; explicit recovery required"
            if self.state != "ACTIVE" or not self.armed:
                return False, "arming interrupted"
        if self.arms_known and not self.arm_hold: self.rest_async()
        return True, "armed"

    def set_mode(self, mode, max_s, source):
        caps = {"explore": F("CAP_EXPLORE_S"), "sentry": F("CAP_SENTRY_S"), "roast": F("CAP_ROAST_S"),
                "calibrate": 90, "follow": F("CAP_EXPLORE_S"), "patrol": 600, "gamepad": F("CAP_GAMEPAD_S"), "idle": 0}
        if mode not in caps: return False, "unknown mode"
        with self.lk:
            if mode != "idle" and (refusal := self._arming_refusal()):
                return False, refusal
            if mode in DRIVE_MODES and (
                self.arm_travel_blocked or
                (self.arm_job is not None and self.arm_job.mode not in DRIVE_MODES)
            ):
                return False, "arms need confirmed compact rest before travel"
            if mode == "idle":
                if self.mode != mode: self.arm_gen += 1
                self.mode = "idle"
                self._invalidate_drive()
                generation = self.wheel_gen
                direct_zero = F("RAMP_DOWN_S") <= 0 and not self.stopping and not self.recovering_transport
            else:
                # Keep the historical ESTOP auto-arm policy pending ADR 0006.
                auto_arm = self.state != "ACTIVE" or not self.armed
                if auto_arm:
                    need = I("HB_RECOVER_BEATS")
                    if not self.hb_fresh() or self.hb_streak < need:
                        return False, "heartbeat not healthy: need %d good beats in a row (have %d, age %.1fs)" % (need, self.hb_streak, self.hb_age())
                cap = caps[mode]; dur = min(float(max_s or cap), cap)
                if auto_arm:
                    self.ev("AUTO-ARM by %s command from %s (%s)" % (mode, self.state, self.last_trip_reason))
                    self.state = "ACTIVE"; self.armed = True
                if self.mode != mode or auto_arm:
                    self._invalidate_drive()
                    self.arm_gen += 1
                    self.arm_inhibit = False
                self.mode = mode; self.mode_until = time.time() + dur; self.mode_source = source
                self.ev("mode %s for %.0fs (asked %s, cap %.0f) source=%s" % (mode, dur, max_s, cap, source))
        if mode == "idle":
            if direct_zero:
                try:
                    self._wheel_write((0, 0), permitted=lambda: self._wheel_permitted(generation))
                except ArmWriteCancelled:
                    pass
            return True, "idle"
        if auto_arm:
            self._active_indicator()
            with self.lk:
                if self.transport_fault:
                    return False, "Nano transport fault; explicit recovery required"
                if self.state != "ACTIVE" or self.mode != mode:
                    return False, "mode activation interrupted"
        return True, {"mode": mode, "max_s": dur}

    # ---- drive ----
    def request_drive(self, l, r, ms, trim=None, trim_rev=None, arm_inhibit=False):
        with self.lk:
            l, r = max(-255, min(255, int(l))), max(-255, min(255, int(r))); ms = min(int(ms), I("MAX_DRIVE_MS"))
            if self.mode in ("sentry", "roast") and (l or r):
                self.dropped += 1; return False, "wheels locked in %s (dropped %d)" % (self.mode, self.dropped)
            if refusal := self._arming_refusal(): return False, refusal
            if not (self.state == "ACTIVE" and self.armed and self.mode in DRIVE_MODES):
                return False, "not allowed: state=%s armed=%s mode=%s" % (self.state, self.armed, self.mode)
            if self.mode == "explore":
                self.arm_inhibit = arm_inhibit is True
                if self.arm_inhibit and self.arm_job is not None and self.arm_job.owner == "automatic":
                    self.arm_job.cancelled = self.arm_job.cancelled or "avoidance"
            previous = self.drive_target, self.wheel_trim, self.reverse_trim
            if trim is not None: self.wheel_trim = _parse_trim(trim)
            if trim_rev is not None: self.reverse_trim = _parse_trim(trim_rev)
            now = time.time()
            if previous != ((l, r), self.wheel_trim, self.reverse_trim) or now >= self.drive_until:
                self.wheel_gen += 1
            self.drive_target = (l, r); self.drive_until = now + ms / 1000.0
            self.wake.set()
            return True, {"l": l, "r": r, "ms": ms, "trim": self.wheel_trim, "trim_rev": self.reverse_trim}
    def set_voice(self, move):
        move = move if move in ("forward", "spin", "back") else ""
        with self.lk:
            if not self._arming_refusal():
                self.voice_move = move
            return {"move": self.voice_move}
    def sonar_watch(self, seconds):
        """Turn the range poller on for a while. Does not arm the robot or change drive."""
        try: n = float(seconds)
        except (TypeError, ValueError): n = 0.0
        n = 0.0 if n < 0 else min(n, 600.0)
        with self.lk:
            self.sonar_watch_until = 0.0 if n == 0 else time.time() + n
        return {"seconds": n}
    def sonar_due(self, now=None):
        now = time.time() if now is None else now
        with self.lk:
            explore = self.state == "ACTIVE" and self.mode in ("explore", "calibrate", "follow", "patrol")
            return explore or now < self.sonar_watch_until
    def poll_sonar(self):
        """Missing range is an observation gap. A typed probe checks a silent port."""
        reply = self._nano_cmd("S", wait=SONAR_REPLY_S, expected=_SONAR_REPLY, allow_timeout=True)
        cm = parse_sonar(reply)
        with self.lk:
            if cm is None: self.sonar_cm = None; self.sonar_t = 0.0
            else: self.sonar_cm = cm; self.sonar_t = time.time()
        if reply == "":
            # Typed replies cannot be confused with a late sonar line. Never probe ahead
            # of a STOP already waiting for the port.
            try:
                self._nano_cmd("C", wait=SONAR_REPLY_S, expected=_SERVO_REPLY, permitted=self._sonar_probe_allowed)
            except ArmWriteCancelled:
                pass

    def _sonar_probe_allowed(self):
        with self.lk:
            return not (self.stopping or self.recovering_transport or self.transport_fault)

    def sonar_loop(self):
        while True:
            t0 = time.time()
            if self.sonar_due(): self.poll_sonar()
            time.sleep(max(0.05, 0.2 - (time.time() - t0)))
    def drive_loop(self):
        period = 1.0 / F("DRIVE_HZ")
        while True:
            t0 = time.time()
            try: self.drive_tick()
            except Exception as e: log.exception("drive tick: %s", e)
            p = F("RAMP_STEP_S") if self.ramping() else period   # fast steps only while a ramp is running
            self.wake.wait(max(0, p - (time.time() - t0))); self.wake.clear()
    def ramping(self):
        with self.lk:
            if self.transport_fault or self.stopping:
                return False
            tgt = self.drive_target if time.time() < self.drive_until else (0, 0)
            return self.sent_drive != tgt or (self.sent_drive != (0, 0) and not (self.state == "ACTIVE" and self.armed))

    def _floor_veto(self, now):
        fresh = self.floor_free is not None and now - self.floor_t < 1.0
        if fresh and self.floor_free < F("FLOOR_BLOCK"):
            return "floor %.2f" % self.floor_free
        if B("FLOOR_REQUIRED") and not fresh:
            return "no floor data"
        return None

    def set_floor(self, free):
        with self.lk:
            now = time.time()
            blocked = bool(self._floor_veto(now))
            self.floor_free, self.floor_t = free, now
            if blocked != bool(self._floor_veto(now)):
                self.wheel_gen += 1

    def _wheel_permitted(self, generation, *, deadline=None, forward=False, live=False):
        with self.lk:
            if generation != self.wheel_gen or self._arming_refusal():
                return False
            now = time.time()
            if deadline is not None and now >= deadline:
                return False
            if self.state == "ACTIVE" and not self.hb_fresh():
                return False
            if live and not (self.state == "ACTIVE" and self.armed and self.mode in DRIVE_MODES
                             and now < self.mode_until and now < self.drive_until):
                return False
            return not (forward and self._floor_veto(now))

    def _service_transport_stop(self):
        with self.lk:
            if not self.transport_stop_pending or self.stopping or self.recovering_transport:
                return False
            self.transport_stop_pending = False
        self.trip("Nano transport fault", preserve_estop=True)
        return True

    def drive_tick(self):
        if self._service_transport_stop():
            return
        with self.lk:
            if self._arming_refusal():
                return
            heartbeat_trip = self.state == "ACTIVE" and not self.hb_fresh()
        if heartbeat_trip:
            self.trip("heartbeat", preserve_estop=True)
            return
        with self.lk:
            if self._arming_refusal():
                return
            now = time.time()
            if self.mode != "idle" and now >= self.mode_until:
                self.ev("run cap reached for %s" % self.mode)
                self.mode = "idle"
                self.arm_gen += 1
                self._invalidate_drive()
            if self.hb_age() >= F("HB_WARN_S") and not self.hb_warn and self.hb_last:
                self.hb_warn = True; self.hb_streak = 0; self.ev("heartbeat WARN: %.1fs since last beat" % self.hb_age())
            active = self.state == "ACTIVE" and self.armed and self.mode in DRIVE_MODES
            l, r = self.drive_target if active and now < self.drive_until else (0, 0)
            forward = l > 0 and r > 0
            blocked = self._floor_veto(now) if forward else None
            if blocked:
                l, r = 0, 0
                if self.drive_blocked != blocked: self.ev("forward drive refused: %s" % blocked)
            self.drive_blocked = blocked
            l, r = apply_wheel_trim(l, r, self.reverse_trim if (l < 0 and r < 0) else self.wheel_trim)
            dt = min(max(0.0, now - self.ramp_t), 2 * F("RAMP_STEP_S")); self.ramp_t = now
            sl, sr = self.sent_drive
            pair = (self.ramp_step(sl, l, dt), self.ramp_step(sr, r, dt))
            moving = pair != (0, 0)
            keep = moving and now - self.sent_t >= 1.0 / F("DRIVE_HZ") - 0.01
            if pair == self.sent_drive and not keep:
                return
            generation = self.wheel_gen
            live = moving and (l, r) != (0, 0)
            deadline = min(self.drive_until, self.mode_until) if live else now + self.RAMP_DOWN_MAX_S if moving else None
        try:
            reply = self._wheel_write(pair, permitted=lambda: self._wheel_permitted(
                generation, deadline=deadline, forward=live and forward, live=live))
        except ArmWriteCancelled:
            return
        if reply is None:
            self._service_transport_stop()

    # ---- arms ----
    @property
    def arms_known(self):
        return all(joint in self.pos for joint in limits.ARMS)

    def arm_allowed(self):
        return (self.state == "ACTIVE" and self.armed and not self._arming_refusal()
                and self.hb_fresh() and not self.hb_warn)

    def _write(self, joint, value, permitted):
        side, idx, low, high, _ = limits.ARMS[joint]
        value = max(low, min(high, int(round(value))))
        try:
            reply = self._nano_cmd("A %s %d %d" % (side, idx, value), permitted=permitted)
            if reply != "OK":
                raise RuntimeError("missing Nano arm acknowledgement")
        except ArmWriteCancelled:
            return False
        except Exception:
            self.pos.pop(joint, None)
            raise
        self.pos[joint] = value
        return True

    def _arm_permitted(self, job):
        return self.arm_allowed() and self.mode == job.mode and self.arm_gen == job.generation

    def _arm_step(self, job, targets, deadline, *, cleanup=False):
        """Use the existing easing and check cancellation between each serial write."""
        def ready():
            return (time.monotonic() < deadline and self._arm_permitted(job)
                    and (cleanup or not job.cancelled)
                    and (not cleanup or (self.arm_pending is None and
                                         (job.mode != "explore" or not self.arm_inhibit))))

        # Unknown joints can only be initialized at their calibrated rest.
        for joint in targets:
            if joint not in self.pos:
                if not ready() or not self._write(joint, limits.ARM_REST[joint], ready):
                    return False
        start = {joint: self.pos[joint] for joint in targets}
        step = max(1, I("ARM_STEP"))
        hz = max(1, I("ARM_HZ"))
        distance = max(abs(value - start[joint]) for joint, value in targets.items())
        # Smoothstep's peak slope is 1.5. Cover it so the last step reaches the target.
        steps = max(1, math.ceil(1.5 * distance / step), math.ceil(F("ARM_MIN_S") * hz))
        if not distance:
            return ready()
        for tick in range(1, steps + 1):
            time.sleep(1 / hz)
            x = tick / steps
            eased = x * x * (3 - 2 * x)
            for joint, goal in targets.items():
                if not ready():
                    return False
                value = round(start[joint] + (goal - start[joint]) * eased)
                if value != self.pos[joint] and not self._write(joint, value, ready):
                    return False
        return ready()

    def _record_wide_pose(self):
        # Record the interlock before any wide write, so it survives a service restart.
        if self.arm_interlock is None:
            return
        with self.arm_interlock.open("wb") as marker:
            os.fsync(marker.fileno())
        parent = os.open(self.arm_interlock.parent, os.O_RDONLY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)

    def _clear_wide_pose(self):
        if not self.arm_travel_blocked or not self.arms_known or not limits.arms_compact(self.pos):
            return False
        if self.arm_interlock is not None:
            try:
                self.arm_interlock.unlink(missing_ok=True)
            except OSError as error:
                log.warning("arm travel interlock could not be cleared (%s)", type(error).__name__)
                return False
        return True

    def _run_arm_jobs(self, job):
        while job is not None:
            self._execute_arm_job(job)
            cleared = self._clear_wide_pose()
            with self.lk:
                if cleared and (self.arm_pending is None or all(limits.arms_compact(f) for f in self.arm_pending.frames)):
                    self.arm_travel_blocked = False
                self.arm_results[job.id] = job.report()
                if len(self.arm_results) > 16:
                    self.arm_results.popitem(last=False)
                self.arm_job, self.arm_pending = self.arm_pending, None
                job.done.set()
                job = self.arm_job

    def _execute_arm_job(self, job):
        started = time.monotonic()
        deadline = job.submitted + ARM_JOB_S
        touched = set()

        def permitted():
            return not job.cancelled and self._arm_permitted(job) and time.monotonic() < deadline

        try:
            # Late servo power-on is checked on the arm worker, within this job's budget.
            if permitted() and self.servos != "11111":
                if not self.wait_servos(ARM_SERVO_DISCOVERY_TRIES, permitted=permitted) and permitted():
                    job.outcome = "servos_unavailable"
            if job.outcome == "requested":
                frames = job.frames
                if permitted() and any(not limits.arms_compact(frame) for frame in frames):
                    self.arm_travel_blocked = True
                    self._record_wide_pose()
                if job.home and not self.arms_known:
                    frames = [limits.ARM_REST, *frames]
                for frame in frames:
                    if not permitted():
                        break
                    touched.update(frame)
                    if not self._arm_step(job, frame, deadline):
                        break
                else:
                    job.outcome = "acknowledged"
            if job.outcome == "requested":
                job.outcome = job.cancelled or ("timeout" if time.monotonic() >= deadline else "interrupted")
        except Exception as error:
            job.outcome = "unconfirmed"
            log.warning("arm write failed (%s)", type(error).__name__)
        if touched and (job.cleanup or job.outcome != "acknowledged"):
            self._arm_cleanup(job, touched)
        log.info("arm id=%s owner=%s mode=%s joints=%s outcome=%s rest=%s elapsed_ms=%d",
                 job.id, job.owner, job.mode, ",".join(sorted(touched)), job.outcome, job.rest,
                 round(1000 * (time.monotonic() - started)))

    def _arm_cleanup(self, job, touched):
        deadline = time.monotonic() + ARM_CLEANUP_S
        while job.mode == "explore" and self.arm_inhibit and self._arm_permitted(job):
            if self.arm_pending is not None or time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        job.rest = "deferred"
        if (not self._arm_permitted(job) or self.arm_pending is not None
                or (job.mode == "explore" and self.arm_inhibit)):
            return
        targets = {joint: limits.ARM_REST[joint] for joint in touched}
        try:
            job.rest = "acknowledged" if self._arm_step(job, targets, deadline, cleanup=True) else "interrupted"
        except Exception as error:
            job.rest = "unconfirmed"
            log.warning("arm rest write failed (%s)", type(error).__name__)

    def _start_arm_job(self, frames, owner, *, expected_mode=None, cleanup=False, home=False, hold=False):
        with self.lk:
            if not self.arm_allowed() or (expected_mode is not None and expected_mode != self.mode):
                return None, "arms locked or mode changed"
            wide = any(not limits.arms_compact(frame) for frame in frames)
            if wide and (self.mode in DRIVE_MODES or self.sent_drive != (0, 0)):
                return None, "wide arm poses require stopped wheels in a stationary mode"
            if owner == "automatic" and (self.gestures_paused or self.arm_hold or
                                         (self.mode == "explore" and self.arm_inhibit)):
                return None, "automatic gestures held"
            job = ArmJob(owner, self.mode, self.arm_gen, frames, cleanup, home)
            if self.arm_job is not None:
                if owner != "manual" or not hold or self.arm_job.owner != "automatic" or self.arm_pending is not None:
                    return None, "arm request busy"
                self.arm_pending = job
                self.arm_job.cancelled = "manual_override"
            else:
                self.arm_job = job
            if hold:
                self.arm_hold = True
            if self.arm_job is job:
                threading.Thread(target=self._run_arm_jobs, args=(job,), daemon=True).start()
            return job, None

    def arm_action(self, action):
        with self.lk:
            if action in ("pause", "resume"):
                self.gestures_paused = action == "pause"
                if self.gestures_paused and self.arm_job is not None and self.arm_job.owner == "automatic":
                    self.arm_job.cancelled = "paused"
                if not self.gestures_paused:
                    self.arm_hold = False
                return 200, {"outcome": "acknowledged"}
            if not isinstance(action, str) or action not in ARM_ACTIONS:
                return 400, "unknown arm action"
            direction, joints = ARM_ACTIONS[action]
            table = limits.ARM_REST
            if direction == "raise":
                table = limits.ARM_TRAVEL_RAISED if self.mode in DRIVE_MODES else limits.ARM_RAISED
            job, reason = self._start_arm_job([{joint: table[joint] for joint in joints}], "manual", hold=True)
            return (202, job.report()) if job else (409, reason)

    def arm_sequence(self, frames, expected_mode, *, automatic):
        if automatic is not True and automatic is not False:
            return 400, "invalid arm owner"
        if not isinstance(frames, list) or not 1 <= len(frames) <= 6 or not all(
            isinstance(frame, dict) and frame and all(j in limits.ARMS and type(v) is int for j, v in frame.items())
            for frame in frames
        ):
            return 400, "invalid arm keyframes"
        frames = [self._clamp(frame) for frame in frames]
        if expected_mode not in ("idle", "sentry", "roast", "explore"):
            return 400, "arm sequence requires a supported mode"
        job, reason = self._start_arm_job(
            frames, "automatic" if automatic else "explicit", expected_mode=expected_mode,
            cleanup=True, home=True,
        )
        return (202, job.report()) if job else (409, reason)

    def arm_report(self, job_id):
        with self.lk:
            for job in (self.arm_job, self.arm_pending):
                if job is not None and job.id == job_id:
                    return {**job.report(), "outcome": "requested"}
            return self.arm_results.get(job_id)

    @staticmethod
    def _clamp(targets):
        return {j: max(limits.ARMS[j][2], min(limits.ARMS[j][3], int(v))) for j, v in targets.items()}

    def arm_move(self, targets, wait=True):
        if not targets or any(j not in limits.ARMS for j in targets):
            return False, "unknown joint"
        if not self.arms_known:
            return False, "arm positions unknown: POST /arm/rest first"
        job, reason = self._start_arm_job([self._clamp(targets)], "legacy")
        if job is None:
            return False, reason
        if wait:
            job.done.wait(ARM_JOB_S + ARM_CLEANUP_S + 1)
        return (not wait or job.outcome == "acknowledged"), job.report()

    def rest(self, wait=True):
        job, reason = self._start_arm_job([limits.ARM_REST], "rest")
        if job is None:
            return False, reason
        if wait:
            job.done.wait(ARM_JOB_S + ARM_CLEANUP_S + 1)
        return (not wait or job.outcome == "acknowledged"), job.report()

    def rest_async(self):
        self.rest(wait=False)

    def snapshot(self):
        with self.lk:
            return self._snapshot_locked()

    def _snapshot_locked(self):
        arm_job = self.arm_job
        acknowledged = self.sent_drive if self.drive_ack_t > 0 and not self.transport_fault else None
        return {"state": self.state, "armed": self.armed, "mode": self.mode,
                "run_s_left": max(0, round(self.mode_until - time.time())) if self.mode != "idle" else 0,
                "sonar_cm": self.sonar_cm,
                "sonar_age_ms": None if not self.sonar_t else int((time.time() - self.sonar_t) * 1000),
                "sonar_watch_s_left": max(0, round(self.sonar_watch_until - time.time(), 1)),
                "hb_age_ms": int(min(self.hb_age(), 9999) * 1000), "hb_streak": self.hb_streak,
                "hb_warn": self.hb_warn, "hb_accepted": self.hb_accepted, "hb_rejects": self.hb_rejects, "ha_ok": self.hb_ha_ok,
                "last_trip_reason": self.last_trip_reason, "servos": self.servos, "arms": self.pos.copy(), "arms_known": self.arms_known,
                "arms_requested": arm_job.frames if arm_job else [],
                "arm_status": arm_job.report() if arm_job else None,
                "arm_hold": self.arm_hold, "gestures_paused": self.gestures_paused,
                "arm_travel_blocked": self.arm_travel_blocked,
                "drive_sent": acknowledged, "drive_requested": self.drive_target,
                "drive_acknowledged": acknowledged, "wheel_state": "acknowledged" if acknowledged is not None else "unknown",
                "drive_ack_age_ms": None if acknowledged is None else max(0, round(1000 * (time.time() - self.drive_ack_t))),
                "transport_fault": self.transport_fault, "stopping": self.stopping,
                "ramp": {"up_s": F("RAMP_UP_S"), "down_s": F("RAMP_DOWN_S"), "step_s": F("RAMP_STEP_S")}, "drive_blocked": self.drive_blocked, "dropped_drive": self.dropped,
                "wheel_trim": self.wheel_trim, "reverse_trim": self.reverse_trim, "voice_move": self.voice_move,
                "battery_v": None, "last_person": None, "mac_brain_url": CFG["MAC_BRAIN_URL"], "dry": DRY}

S = None; DRY = False
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        try: return json.loads(self.rfile.read(n) or b"{}")
        except Exception: return {}
    def authed(self):
        h = self.headers.get("Authorization", "")
        return bool(TOKEN) and hmac.compare_digest(h, "Bearer " + TOKEN)
    def do_GET(self):
        if self.path.startswith("/state"): return self.reply(200, S.snapshot())
        if self.path.startswith("/arm/job/") and self.authed():
            report = S.arm_report(self.path.removeprefix("/arm/job/"))
            return self.reply(200 if report else 404, report or {"error": "unknown arm request"})
        if self.path.startswith("/events") and self.authed(): return self.reply(200, S.ev_log[-50:])
        self.reply(404 if self.authed() else 401, {"error": "not found or unauthorized"})
    def do_POST(self):
        try: self._post()
        except (BrokenPipeError, ConnectionResetError):
            log.info("HTTP client disconnected while awaiting %s", self.path.split("?")[0])
        except Exception as e:
            log.exception("POST %s failed", self.path); self.reply(500, {"ok": False, "error": str(e), "state": S.state})
    def _post(self):
        p = self.path.split("?")[0]
        if p == "/stop":
            # User STOP (HA button / voice) lands in a normal ready state, not ESTOP.
            result = S.trip("stop (%s)" % self.client_address[0], "SAFE_IDLE")
            return self.reply(200 if result["ok"] else 503, result)
        if p == "/estop":
            result = S.trip("estop (%s)" % self.client_address[0], "ESTOP")
            return self.reply(200 if result["ok"] else 503, result)
        if not self.authed(): return self.reply(401, {"error": "token required"})
        d = self.body()
        if p == "/go": ok, r = S.go()
        elif p == "/transport/recover": ok, r = S.recover_transport()
        elif p == "/mode": ok, r = S.set_mode(d.get("mode"), d.get("max_s"), d.get("source"))
        elif p == "/drive":
            if self.client_address[0] != "127.0.0.1": return self.reply(403, {"error": "drive is localhost only"})
            ok, r = S.request_drive(
                d.get("l", 0), d.get("r", 0), d.get("ms", 250), d.get("trim"), d.get("trim_rev"),
                arm_inhibit=d.get("arm_inhibit", False),
            )
        elif p == "/arm":
            if "action" in d or "frames" in d:
                status, result = (S.arm_action(d["action"]) if "action" in d else
                                  S.arm_sequence(d["frames"], d.get("mode"), automatic=d.get("automatic")))
                return self.reply(status, {"ok": status < 300, "result": result})
            if "joints" in d: ok, r = S.arm_move({k: v for k, v in d["joints"].items()})
            else: ok, r = S.arm_move({d.get("joint"): d.get("raw")})
        elif p == "/arm/rest": ok, r = S.rest()
        elif p in ("/shutdown", "/reboot"):
            # Clean Pi shutdown or reboot: wheels 0 and ESTOP first, then
            # `sudo -n /sbin/shutdown -h now` or `sudo -n /sbin/shutdown -r now`.
            # Dry run when the body has "dry": true or safety.env has SHUTDOWN_DRY=1: it only logs what it would do.
            reboot = p == "/reboot"
            dry = bool(d.get("dry")) or CFG.get("SHUTDOWN_DRY", "0") == "1"
            label = "reboot" if reboot else "shutdown"
            result = S.trip("%s requested (%s)" % (label, self.client_address[0]), "ESTOP")
            cmd = power_cmd(reboot)
            if dry:
                log.warning("%s DRY RUN from %s: robot in %s, wheels %s; would run: %s", label.upper(), self.client_address[0], S.state, S.sent_drive, " ".join(cmd))
                return self.reply(200, {"ok": True, "result": "dry run: would %s" % label, "state": S.state, "dry": True})
            if not result["ok"]:
                return self.reply(503, result)
            log.warning("%s from %s: robot in %s, wheels %s; running: %s", label.upper(), self.client_address[0], S.state, S.sent_drive, " ".join(cmd))
            self.reply(200, {"ok": True, "result": "rebooting" if reboot else "shutting down", "state": S.state, "dry": False})
            threading.Timer(1.5, lambda: subprocess.Popen(cmd)).start(); return
        elif p == "/voice": ok, r = True, S.set_voice(d.get("move", ""))
        elif p == "/sonar_watch": ok, r = True, S.sonar_watch(d.get("seconds", 0))
        elif p == "/floor": S.set_floor(float(d.get("free", 0))); ok, r = True, "ok"
        elif p == "/debug/sonar" and DRY: S.n.sonar = int(d.get("cm", 120)); ok, r = True, S.n.sonar
        else: return self.reply(404, {"error": "unknown"})
        self.reply(200 if ok else 409, {"ok": bool(ok), "result": r, "state": S.state})

def hb_server(port):
    sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); sk.bind((CFG["BIND"], port))
    while True:
        data, addr = sk.recvfrom(2048); res = S.beat(data)
        if res != "ok": log.warning("heartbeat rejected (%s) from %s", res, addr[0])

def main():
    global S, DRY
    ap = argparse.ArgumentParser(); ap.add_argument("--dry", action="store_true")
    ap.add_argument("--http-port", type=int); ap.add_argument("--hb-port", type=int); a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    DRY = a.dry
    if not TOKEN or not HBKEY: log.error("secrets.env missing SAFETY_BEARER_TOKEN or HEARTBEAT_KEY"); sys.exit(2)
    n = FakeNano() if a.dry else Nano(CFG["SERIAL"])
    interlock = None if a.dry else Path(HERE) / ".arm-travel-interlock"
    fault_marker = None if a.dry else Path(HERE) / ".nano-transport-fault"
    S = Safety(n, arm_interlock=interlock, transport_marker=fault_marker)
    try:
        log.info("nano boot: %s", n.boot())
    except Exception:
        S._latch_transport("startup:io_error")
        S._persist_transport_fault()
    S.trip("startup")
    if not S.transport_fault:
        log.info("servos all present: %s (%s)", S.wait_servos(), S.servos)
    threading.Thread(target=S.sonar_loop, daemon=True).start()
    threading.Thread(target=S.drive_loop, daemon=True).start()
    threading.Thread(target=hb_server, args=(a.hb_port or I("HB_PORT"),), daemon=True).start()
    hp = a.http_port or I("HTTP_PORT"); log.info("motion-safety on :%d (dry=%s), heartbeat udp :%d, state SAFE_IDLE (startup)", hp, DRY, a.hb_port or I("HB_PORT"))
    ThreadingHTTPServer((CFG["BIND"], hp), H).serve_forever()

if __name__ == "__main__": main()
