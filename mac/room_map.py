"""Coarse room map from drive commands. Approximate: no wheel encoders.

25 cm/s at command 255 and 90 deg/s at a full opposite-wheel spin are guesses.
Cells are 10 cm. The robot starts in the middle, facing up on the picture.
"""
import math, threading

CELL = 10.0
N = 80
CM_PER_S = 25.0
DEG_PER_S = 90.0

def _trim(l, r, trim):
    try: trim = int(round(float(trim)))
    except (TypeError, ValueError): trim = 0
    trim = max(-20, min(20, trim))
    if trim == 0 or l == 0 or r == 0 or (l > 0) != (r > 0):
        return int(l), int(r)
    def slow(v):
        sign = 1 if v > 0 else -1
        mag = abs(int(v)) * (100 - abs(trim)) // 100
        return sign * mag
    if trim < 0: return slow(l), int(r)
    return int(l), slow(r)

class RoomMap:
    def __init__(self):
        self.lk = threading.Lock()
        self.reset()
    def reset(self):
        with self.lk:
            self.grid = [[0] * N for _ in range(N)]
            self.x = self.y = (N / 2.0) * CELL
            self.h = 0.0
            self.grid[N // 2][N // 2] = 1
    def _cell(self, x, y):
        c, r = int(x / CELL), int(y / CELL)
        if 0 <= c < N and 0 <= r < N: return c, r
        return None
    def _paint(self, x, y, val):
        hit = self._cell(x, y)
        if not hit: return
        c, r = hit
        if self.grid[r][c] == 2 and val != 2: return
        self.grid[r][c] = val
    def add(self, segments):
        with self.lk:
            for seg in segments or []:
                self._one(seg)
    def _one(self, seg):
        try:
            dt = max(0.0, min(5.0, float(seg.get("dt") or 0)))
            l, r = _trim(int(seg.get("l") or 0), int(seg.get("r") or 0), seg.get("trim") or 0)
        except (TypeError, ValueError):
            return
        vl, vr = l / 255.0 * CM_PER_S, r / 255.0 * CM_PER_S
        v = (vl + vr) / 2.0
        w = (vl - vr) / CM_PER_S * DEG_PER_S
        rad = math.radians(self.h)
        self.x += math.sin(rad) * v * dt
        self.y += math.cos(rad) * v * dt
        self.h = (self.h + w * dt) % 360.0
        floor = seg.get("floor")
        self._paint(self.x, self.y, 4 if floor == "carpet" else 3 if floor == "wood" else 1)
        sonar = seg.get("sonar")
        if sonar and l > 0 and r > 0:
            try: dist = float(sonar)
            except (TypeError, ValueError): dist = 0
            if 0 < dist < 200:
                rad = math.radians(self.h)
                self._paint(self.x + math.sin(rad) * dist, self.y + math.cos(rad) * dist, 2)
    def png(self):
        import cv2, numpy as np
        colors = {0: (32, 32, 32), 1: (180, 180, 180), 2: (40, 40, 220), 3: (40, 90, 180), 4: (180, 200, 210)}
        with self.lk:
            img = np.zeros((N, N, 3), np.uint8)
            for r in range(N):
                for c in range(N):
                    img[N - 1 - r, c] = colors.get(self.grid[r][c], colors[0])
            here = self._cell(self.x, self.y)
        if here:
            img[N - 1 - here[1], here[0]] = (0, 220, 0)
        ok, buf = cv2.imencode(".png", img)
        return buf.tobytes() if ok else b""

MAP = RoomMap()
