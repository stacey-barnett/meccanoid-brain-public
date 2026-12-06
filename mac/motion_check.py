"""Optical-flow motion check, SHADOW mode only (Mac, 2026-11-16).

Compares what the head camera sees with what motion-safety says the wheels were
sent (`drive_sent` from GET /state). It only logs and reports on GET /motion; it
never sends a command and does not change Explore's stall rule.

DIS optical flow (ultrafast preset) runs on the lower floor band at half size.
`flow_px` is the median flow magnitude in full-size pixels per frame. A frame with
too little texture reports `moving: null` (unknown) rather than a guess.
MOTION_CHECK=0 turns it off. The head camera moves with the head servos, so a
head move also reads as motion.
"""
import os, time, logging
import numpy as np
import cv2

ENABLED = os.environ.get("MOTION_CHECK", "1").strip().lower() not in ("0", "false", "no", "off")
MOVE_PX = float(os.environ.get("MOTION_MOVE_PX", "1.0"))        # full-size px per frame
STALL_S = float(os.environ.get("MOTION_STALL_S", "1.5"))
TOP = float(os.environ.get("MOTION_TOP", "0.50"))               # floor band from here to the bottom
MIN_TEX = float(os.environ.get("MOTION_MIN_TEX", "0.03"))       # share of pixels with real gradient
LOG_EVERY_S = float(os.environ.get("MOTION_LOG_S", "2.0"))
SCALE = 0.5
log = logging.getLogger("motion")

def _flow_fn():
    if hasattr(cv2, "DISOpticalFlow_create"):
        dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_ULTRAFAST)
        return "dis", lambda a, b: dis.calc(a, b, None)
    return "farneback", lambda a, b: cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 2, 9, 2, 5, 1.1, 0)

def _band(bgr):
    h = bgr.shape[0]
    g = cv2.cvtColor(bgr[int(h * TOP):], cv2.COLOR_BGR2GRAY)
    return cv2.resize(g, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)

class MotionCheck:
    def __init__(self, gap_s=1.0):
        self.kind, self.flow = _flow_fn()
        self.gap_s = gap_s; self.prev = None; self.t = 0.0; self.hist = []
        self.stall_since = None; self.unexp_since = None; self.last_log = 0.0
        self.out = {"enabled": ENABLED, "mode": "shadow", "moving": None, "ts": 0.0}

    def update(self, bgr, drive=None, now=None):
        now = time.time() if now is None else now
        if not ENABLED: return dict(self.out)
        g = _band(bgr)
        if self.prev is None or self.prev.shape != g.shape or now - self.t > self.gap_s:
            self.prev, self.t, self.hist = g, now, []
            self.stall_since = self.unexp_since = None
            self.out = {"enabled": True, "mode": "shadow", "method": self.kind, "moving": None, "flow_px": None,
                        "dx": None, "dy": None, "texture": None, "drive": list(drive) if drive else None,
                        "commanded": None, "agree": None, "stall_suspect": False, "stall_s": 0.0, "ts": now}
            return dict(self.out)
        f = self.flow(self.prev, g); self.prev, self.t = g, now
        gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3); gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
        tex = float((np.hypot(gx, gy) > 40).mean())
        mag = np.hypot(f[..., 0], f[..., 1]) / SCALE
        flow_px = float(np.median(mag)); dx = float(np.median(f[..., 0])) / SCALE; dy = float(np.median(f[..., 1])) / SCALE
        raw = None if tex < MIN_TEX else flow_px >= MOVE_PX
        self.hist = (self.hist + [raw])[-3:]
        known = [x for x in self.hist if x is not None]
        if not known: moving = None                                  # 2 of the last 3 frames; a tie takes the newest
        elif known.count(True) * 2 == len(known): moving = known[-1]
        else: moving = known.count(True) * 2 > len(known)
        cmd = None if drive is None else any(int(x) != 0 for x in drive)
        agree = None if moving is None or cmd is None else moving == cmd
        if cmd and moving is False:
            self.stall_since = self.stall_since or now
        else:
            if self.stall_since and now - self.stall_since >= STALL_S:
                log.info("motion shadow: stall suspect ended after %.1fs", now - self.stall_since)
            self.stall_since = None
        if cmd is False and moving:
            self.unexp_since = self.unexp_since or now
        else: self.unexp_since = None
        stall_s = round(now - self.stall_since, 2) if self.stall_since else 0.0
        suspect = stall_s >= STALL_S
        if suspect and self.out.get("stall_suspect") is not True:
            log.warning("motion shadow: STALL SUSPECT drive=%s flow=%.2fpx for %.1fs (shadow only, no action)", drive, flow_px, stall_s)
        if self.unexp_since and now - self.unexp_since >= STALL_S and not self.out.get("unexpected"):
            log.info("motion shadow: camera moving with wheels at 0 (head move or carried) flow=%.2fpx", flow_px)
        if cmd and now - self.last_log >= LOG_EVERY_S:
            self.last_log = now
            log.info("motion shadow: drive=%s flow=%.2fpx dx=%.2f dy=%.2f tex=%.3f moving=%s", drive, flow_px, dx, dy, tex, moving)
        self.out = {"enabled": True, "mode": "shadow", "method": self.kind, "moving": moving, "flow_px": round(flow_px, 3),
                    "dx": round(dx, 3), "dy": round(dy, 3), "texture": round(tex, 3), "drive": list(drive) if drive else None,
                    "commanded": cmd, "agree": agree, "stall_suspect": suspect, "stall_s": stall_s,
                    "unexpected": bool(self.unexp_since and now - self.unexp_since >= STALL_S), "ts": now}
        return dict(self.out)
