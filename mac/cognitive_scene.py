"""Coarse luma from JPEGs Sentry already receives. Only derived scalars leave this process."""
import logging
from pathlib import Path
import threading
import time


class SceneSampler:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.previous = None
        self.at = None

    def sample(self, jpg, *, comparison_s=4):
        try:
            import cv2
            import numpy as np
            gray = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_REDUCED_GRAYSCALE_8)
            if gray is None:
                return {}
            grid = cv2.resize(gray, (16, 12), interpolation=cv2.INTER_AREA).astype("int16")
        except Exception:
            return {}
        now = self.clock()
        brightness = round(float(grid.mean()) / 255, 3)
        changed, light_shift = None, None
        if self.at is not None and now - self.at < comparison_s:
            diff = brightness - self.brightness
            changed = bool(abs(grid - self.previous).mean() >= 36)
            if changed and abs(diff) >= 0.16:
                light_shift = "brighter" if diff > 0 else "darker"
        self.previous, self.at, self.brightness = grid, now, brightness
        return {"brightness": brightness, "scene_change": changed, "light_shift": light_shift}


log = logging.getLogger("sentry")


class FaceDiagnostics:
    """Sample the existing local detector at most once per five seconds, off the Sentry loop."""

    def __init__(self):
        self._lock = threading.Lock()
        self._next = 0.0
        self._detector = None

    def submit(self, jpg, source, receipt_age, faces, score, elapsed):
        now = time.monotonic()
        if now < self._next or not self._lock.acquire(blocking=False):
            return
        self._next = now + 5.0
        threading.Thread(target=self._measure, args=(jpg, source, receipt_age, faces, score, elapsed), daemon=True).start()

    def _measure(self, jpg, source, receipt_age, faces, score, elapsed):
        metrics = {}
        try:
            import cv2
            import numpy as np

            image = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
            if image is not None:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
                metrics = {"frame_px": list(gray.shape[::-1]), "luma": round(float(gray.mean()), 1),
                           "sharpness": round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 1)}
                if faces:
                    metrics.update(self._box(cv2, image))
        except Exception as error:
            metrics["quality_unavailable"] = type(error).__name__
        finally:
            log.info("face diagnostic faces=%s score=%s source=%s receipt_age_ms=%s recognition_ms=%d quality=%s",
                     faces, score, source, receipt_age, elapsed, metrics)
            self._lock.release()

    def _box(self, cv2, image):
        if self._detector is None:
            model = Path.home() / "meccanoid-brain/models/face/yunet.onnx"
            self._detector = cv2.FaceDetectorYN.create(str(model), "", (320, 320), 0.8, 0.3, 5000)
        h, w = image.shape[:2]
        scale = 2 if max(w, h) <= 800 else 1
        if scale == 2:
            image = cv2.resize(image, (w * scale, h * scale), interpolation=cv2.INTER_CUBIC)
        self._detector.setInputSize((w * scale, h * scale))
        _, boxes = self._detector.detect(image)
        if boxes is None:
            return {"box_px": None}
        usable = [box for box in boxes if min(box[2], box[3]) >= 24 * scale]
        if not usable:
            return {"box_px": None}
        box = max(usable, key=lambda b: b[2] * b[3])
        return {"box_px": [round(float(v) / scale) for v in box[2:4]],
                "detector_score": round(float(box[-1]), 3)}
