#!/usr/bin/env python3
"""Read-only Apple Depth Pro 2-S shadow for the Mac.

Serves LAN HTTP on :8791 (override with DEPTHPRO2_PORT). Never talks to
explorer, steering, motion-safety or Home Assistant. Frames stay in memory
and are never written to disk. The optional CSV holds numbers only.
"""
from __future__ import annotations

import io
import json
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from camstream import MJPEGReader  # noqa: E402

HEAD_STREAM = os.environ.get("STREAM_URL", "http://meccy-pi.local:8770/stream.mjpg")
HEAD_SNAP = os.environ.get("SNAP_URL", "http://meccy-pi.local:8770/snap.jpg")
FLOOR_STREAM = os.environ.get("FLOOR_STREAM_URL", "http://meccy-pi.local:8771/stream.mjpg")
FLOOR_SNAP = os.environ.get("FLOOR_SNAP_URL", "http://meccy-pi.local:8771/snap.jpg")
FLOOR_HINT_URL = os.environ.get("FLOOR_HINT_URL", "http://127.0.0.1:8790/floor_hint")
PORT = int(os.environ.get("DEPTHPRO2_PORT", "8791"))
BIND = os.environ.get("DEPTHPRO2_BIND", "0.0.0.0")
HZ = float(os.environ.get("DEPTHPRO2_HZ", "3"))
CAM = os.environ.get("DEPTHPRO2_CAM", "head").strip().lower()  # head | floor
MAX_W = int(os.environ.get("DEPTHPRO2_MAX_W", "854"))
WINDOW = int(os.environ.get("DEPTHPRO2_WINDOW", "4"))
CSV_PATH = os.environ.get("DEPTHPRO2_CSV", os.path.expanduser("~/depthpro2-shadow.csv"))
NEAR_M, FAR_M = 0.15, 12.0

_lock = threading.Lock()
_state = {
    "ok": False,
    "cam": CAM,
    "source": None,
    "device": None,
    "model": "depthpro2-s",
    "window": WINDOW,
    "fps": 0.0,
    "latency_ms": None,
    "frame_age_ms": None,
    "zones_m": {"left": None, "center": None, "right": None},
    "error": None,
    "ts": 0.0,
}
_jpg = None
_floor_hint = None


def _decode(jpg: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(jpg)).convert("RGB"))


def _resize(rgb: np.ndarray) -> np.ndarray:
    h, w = rgb.shape[:2]
    if w <= MAX_W:
        return rgb
    nh = max(1, int(round(h * (MAX_W / w))))
    return np.asarray(Image.fromarray(rgb).resize((MAX_W, nh), Image.BILINEAR))


def _zones(depth: np.ndarray) -> dict:
    h, w = depth.shape
    band = depth[(2 * h) // 3 :, :]
    t = w // 3
    out = {}
    for name, sl in (("left", band[:, :t]), ("center", band[:, t : 2 * t]), ("right", band[:, 2 * t :])):
        v = sl[np.isfinite(sl) & (sl > NEAR_M) & (sl < FAR_M)]
        out[name] = round(float(np.median(v)), 3) if v.size else None
    return out


def _colorize(depth: np.ndarray, zones: dict) -> bytes:
    finite = np.isfinite(depth)
    lo, hi = 0.3, 8.0
    x = np.clip((np.where(finite, depth, hi) - lo) / (hi - lo), 0, 1)
    r = np.clip(1.5 - 2 * x, 0, 1)
    g = np.clip(1.5 - 2 * np.abs(x - 0.5), 0, 1)
    b = np.clip(2 * x - 0.5, 0, 1)
    rgb = (np.stack([r, g, b], -1) * 255).astype(np.uint8)
    rgb[~finite] = 0
    im = Image.fromarray(rgb, "RGB")
    draw = ImageDraw.Draw(im)
    font = ImageFont.load_default()
    w, h = im.size
    t = w // 3
    y = (2 * h) // 3
    draw.line([(0, y), (w, y)], fill=(255, 255, 255), width=1)
    draw.line([(t, y), (t, h)], fill=(255, 255, 255), width=1)
    draw.line([(2 * t, y), (2 * t, h)], fill=(255, 255, 255), width=1)
    for i, name in enumerate(("left", "center", "right")):
        v = zones.get(name)
        label = f"{name[0].upper()} {v:.2f}m" if v is not None else f"{name[0].upper()} --"
        draw.text((i * t + 6, y + 6), label, fill=(255, 255, 255), font=font)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def _snap(url: str, timeout: float = 3.0) -> bytes | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.read()
    except Exception:
        return None


def _hint() -> dict | None:
    try:
        with urllib.request.urlopen(FLOOR_HINT_URL, timeout=0.6) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def _csv(zones: dict, fps: float, lat_ms: float, age_ms: float, cam: str) -> None:
    if not CSV_PATH:
        return
    hint = _hint()
    global _floor_hint
    _floor_hint = hint
    near = (hint or {}).get("near_cm") or {}
    row = [
        f"{time.time():.3f}",
        cam,
        "" if zones["left"] is None else f"{zones['left']:.3f}",
        "" if zones["center"] is None else f"{zones['center']:.3f}",
        "" if zones["right"] is None else f"{zones['right']:.3f}",
        f"{fps:.2f}",
        f"{lat_ms:.0f}",
        f"{age_ms:.0f}",
        "" if not hint else str(hint.get("left") or ""),
        "" if not hint else str(hint.get("center") or ""),
        "" if not hint else str(hint.get("right") or ""),
        "" if near.get("left") is None else str(near.get("left")),
        "" if near.get("center") is None else str(near.get("center")),
        "" if near.get("right") is None else str(near.get("right")),
    ]
    new = not os.path.exists(CSV_PATH)
    with open(CSV_PATH, "a") as f:
        if new:
            f.write(
                "ts,cam,left_m,center_m,right_m,fps,latency_ms,frame_age_ms,"
                "floor_left,floor_center,floor_right,floor_near_cm_l,floor_near_cm_c,floor_near_cm_r\n"
            )
        f.write(",".join(row) + "\n")


def _load_model():
    from depth_pro_2 import create_model_and_transforms

    model, transform = create_model_and_transforms("depthpro2-s")
    try:
        stream = model.stream(mode="unbuffered", window=WINDOW)
    except TypeError:
        stream = model.stream(mode="unbuffered")
    try:
        device = str(next(model.parameters()).device)
    except Exception:
        device = str(getattr(model, "device", None) or "unknown")
    return model, transform, stream, device


def _frame_from_pi(reader: MJPEGReader, snap: str):
    jpg = reader.latest(max_age=1.5, wait=1.5)
    ts = time.time()
    if jpg:
        return jpg, ts, "pi"
    jpg = _snap(snap)
    return (jpg, time.time(), "snap") if jpg else (None, 0.0, None)


def _frame_from_image(path: str):
    with open(path, "rb") as f:
        return f.read(), time.time(), "image"


def _frame_from_webcam(idx: int):
    import cv2

    cap = cv2.VideoCapture(idx)
    ok, bgr = cap.read()
    cap.release()
    if not ok:
        return None, 0.0, None
    rgb = bgr[:, :, ::-1]
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="JPEG", quality=85)
    return buf.getvalue(), time.time(), "webcam"


def _worker(get_frame):
    global _jpg
    try:
        _model, transform, stream, device = _load_model()
    except Exception as e:
        with _lock:
            _state["error"] = f"model load failed: {e}"
        return
    with _lock:
        _state["device"] = device
        _state["error"] = None
    times = []
    while True:
        t0 = time.time()
        try:
            jpg, grabbed, source = get_frame()
            if not jpg:
                with _lock:
                    _state["error"] = "no frame"
                    _state["ok"] = False
                time.sleep(0.5)
                continue
            rgb = _resize(_decode(jpg))
            t1 = time.time()
            pred = None
            rgb = np.ascontiguousarray(rgb.copy())
            for pred in stream.step(transform(rgb)):
                pass
            if pred is None or "depth" not in pred:
                time.sleep(max(0.0, (1.0 / HZ) - (time.time() - t0)))
                continue
            depth = pred["depth"]
            if hasattr(depth, "detach"):
                depth = depth.detach()
            depth = np.asarray(depth.cpu() if hasattr(depth, "cpu") else depth, dtype=np.float32)
            if depth.ndim == 3:
                depth = depth[0]
            zones = _zones(depth)
            vis = _colorize(depth, zones)
            now = time.time()
            lat = (now - t1) * 1000.0
            age = (now - grabbed) * 1000.0
            times.append(now)
            times = [t for t in times if now - t <= 5.0]
            fps = (len(times) - 1) / (times[-1] - times[0]) if len(times) >= 2 else 0.0
            with _lock:
                _jpg = vis
                _state.update(
                    ok=True,
                    cam=CAM,
                    source=source,
                    fps=round(fps, 2),
                    latency_ms=round(lat, 1),
                    frame_age_ms=round(age, 1),
                    zones_m=zones,
                    error=None,
                    ts=now,
                )
            try:
                _csv(zones, fps, lat, age, CAM)
            except Exception:
                pass
        except Exception as e:
            with _lock:
                _state["error"] = str(e)
                _state["ok"] = False
        dt = time.time() - t0
        time.sleep(max(0.0, (1.0 / HZ) - dt))


class Hd(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/status", "/health"):
            with _lock:
                body = dict(_state)
                if _floor_hint is not None:
                    body["floor_hint"] = {
                        k: _floor_hint.get(k)
                        for k in ("left", "center", "right", "near_cm", "blocked", "age_s")
                        if k in _floor_hint
                    }
            self._send(200, json.dumps(body).encode(), "application/json")
            return
        if path in ("/depth.jpg", "/depth.jpeg"):
            with _lock:
                jpg = _jpg
            if not jpg:
                self._send(503, b"no depth yet", "text/plain")
                return
            self._send(200, jpg, "image/jpeg")
            return
        if path in ("/depth.mjpg", "/depth.mjpeg"):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    with _lock:
                        jpg = _jpg
                    if jpg:
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ")
                        self.wfile.write(str(len(jpg)).encode())
                        self.wfile.write(b"\r\n\r\n")
                        self.wfile.write(jpg)
                        self.wfile.write(b"\r\n")
                    time.sleep(0.2)
            except (BrokenPipeError, ConnectionResetError):
                return
        self._send(200, b"depthpro2 shadow: GET /status /depth.jpg /depth.mjpg\n", "text/plain")


def main():
    import argparse
    global CAM, PORT

    p = argparse.ArgumentParser(description="Read-only Depth Pro 2-S shadow (no motion).")
    p.add_argument("--cam", choices=("head", "floor"), default=CAM)
    p.add_argument("--image", help="Smoke-test from a local still (Pi offline).")
    p.add_argument("--webcam", type=int, default=-1, help="Smoke-test from a Mac camera index.")
    p.add_argument("--port", type=int, default=PORT)
    args = p.parse_args()
    CAM, PORT = args.cam, args.port

    if args.image:
        get_frame = lambda: _frame_from_image(args.image)
    elif args.webcam >= 0:
        get_frame = lambda: _frame_from_webcam(args.webcam)
    else:
        stream = HEAD_STREAM if CAM == "head" else FLOOR_STREAM
        snap = HEAD_SNAP if CAM == "head" else FLOOR_SNAP
        reader = MJPEGReader(stream)
        get_frame = lambda: _frame_from_pi(reader, snap)

    threading.Thread(target=_worker, args=(get_frame,), daemon=True).start()
    print(f"depthpro2 shadow on {BIND}:{PORT} cam={CAM} (read-only, no motion)", flush=True)
    ThreadingHTTPServer((BIND, PORT), Hd).serve_forever()


if __name__ == "__main__":
    main()
