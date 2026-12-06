"""Depth step shared by depth_steer.py and view3d.py (Brain v2.1, 2026-10-31).
Depth Anything V2 Small (relative depth) on Apple MPS. Output is inverse-relative depth
(bigger = closer); zone 'openness' is derived from it. Approximate only: no metric scale."""
import os, time, numpy as np, cv2
MODEL = os.environ.get("DEPTH_MODEL", "depth-anything/Depth-Anything-V2-Small-hf")
STREAM = os.environ.get("STREAM_URL", "http://meccy-pi.local:8770/stream.mjpg")
SNAP = os.environ.get("SNAP_URL", "http://meccy-pi.local:8770/snap.jpg")
INPUT = int(os.environ.get("DEPTH_INPUT", "252"))   # multiple of 14; lower = faster

class Depth:
    def __init__(self):
        import torch
        from transformers import AutoModelForDepthEstimation
        self.torch = torch
        self.dev = "mps" if torch.backends.mps.is_available() else "cpu"
        self.model = AutoModelForDepthEstimation.from_pretrained(MODEL).to(self.dev).eval()
        self.mean = np.array([0.485, 0.456, 0.406], np.float32); self.std = np.array([0.229, 0.224, 0.225], np.float32)

    def __call__(self, bgr):
        h, w = bgr.shape[:2]
        rgb = cv2.cvtColor(cv2.resize(bgr, (INPUT * w // h // 14 * 14, INPUT)), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        x = self.torch.from_numpy(((rgb - self.mean) / self.std).transpose(2, 0, 1)[None]).to(self.dev)
        with self.torch.no_grad(): d = self.model(pixel_values=x).predicted_depth[0]
        return cv2.resize(d.float().cpu().numpy(), (w, h))   # inverse relative depth, larger = nearer

def zones(inv, band=(0.35, 0.80)):
    """Split the middle-to-lower band into L/C/R. Score = openness 0..1 (1 = farthest/most open).
    Uses the 80th percentile of nearness per zone so one close object counts."""
    h, w = inv.shape; lo, hi = np.percentile(inv, 2), np.percentile(inv, 98)
    n = np.clip((inv - lo) / max(hi - lo, 1e-6), 0, 1)[int(h * band[0]):int(h * band[1])]
    t = n.shape[1] // 3
    sc = {k: round(float(1 - np.percentile(n[:, i * t:(i + 1) * t], 80)), 3) for i, k in enumerate(("left", "center", "right"))}
    return sc

def pick(sc, margin=0.05):
    """Turn hint for explorer: only 'left' or 'right' matter (it turns at obstacles)."""
    if abs(sc["left"] - sc["right"]) < margin: return "either"
    return "left" if sc["left"] > sc["right"] else "right"

def to_points(bgr, inv, fx=None, step=4):
    """Pseudo point cloud from inverse depth (display only, not metric)."""
    h, w = inv.shape; fx = fx or 0.9 * w
    z = 1.0 / np.clip(inv / max(float(inv.max()), 1e-6), 0.05, 1.0)   # 1 (near) .. 20 (far), relative
    ys, xs = np.mgrid[0:h:step, 0:w:step]; zz = z[ys, xs]
    pts = np.stack([(xs - w / 2) * zz / fx, -(ys - h / 2) * zz / fx, -zz], -1).reshape(-1, 3)
    col = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)[ys, xs].reshape(-1, 3) / 255.0
    return pts.astype(np.float64), col.astype(np.float64)

def open_stream():
    cap = cv2.VideoCapture(STREAM)
    return cap if cap.isOpened() else None

def snap_frame():
    import urllib.request
    b = urllib.request.urlopen(SNAP, timeout=3).read()
    return cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
