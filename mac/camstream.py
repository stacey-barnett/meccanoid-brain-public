"""Shared MJPEG reader for the Pi cam_server /stream.mjpg (Brain v2.1, 2026-10-31).
Stdlib only. Starts a background reader on first use, keeps only the latest JPEG in memory,
and disconnects after IDLE_S without callers so the Pi camera can stop. Callers fall back to
/snap.jpg when no fresh frame is available. Frames are never written to disk."""
import threading, time, urllib.request

class MJPEGReader:
    def __init__(self, url, idle_s=15.0, timeout=5.0):
        self.url, self.idle_s, self.timeout = url, idle_s, timeout
        self._lock = threading.Lock(); self._jpg = None; self._ts = 0.0; self._used = 0.0
        self._thread = None; self.frames = 0; self.errors = 0

    def _run(self):
        while time.time() - self._used < self.idle_s:
            try:
                r = urllib.request.urlopen(self.url, timeout=self.timeout); buf = b""
                while time.time() - self._used < self.idle_s:
                    chunk = r.read(16384)
                    if not chunk: break
                    buf += chunk
                    a = buf.find(b"\xff\xd8")
                    b = buf.find(b"\xff\xd9", a + 2) if a >= 0 else -1
                    while a >= 0 and b >= 0:
                        jpg = buf[a:b + 2]; buf = buf[b + 2:]
                        with self._lock: self._jpg, self._ts = jpg, time.time()
                        self.frames += 1
                        a = buf.find(b"\xff\xd8"); b = buf.find(b"\xff\xd9", a + 2) if a >= 0 else -1
                    if len(buf) > 4_000_000: buf = b""
                r.close()
            except Exception:
                self.errors += 1; time.sleep(1.0)
        with self._lock: self._jpg = None
        self._thread = None

    def latest(self, max_age=1.0, wait=1.5):
        sample = self.latest_sample(max_age, wait)
        return sample[0] if sample else None

    def latest_sample(self, max_age=1.0, wait=1.5):
        """Newest JPEG and its age since Mac receipt, if available."""
        self._used = time.time()
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True); self._thread.start()
        end = time.time() + wait
        while True:
            with self._lock:
                age = time.time() - self._ts
                if self._jpg is not None and 0 <= age <= max_age:
                    return self._jpg, age
            if time.time() >= end: return None
            time.sleep(0.03)
