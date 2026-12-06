"""Optical-flow motion check (shadow mode). Offline, synthetic shifts of saved or generated frames."""
import importlib, json, os, pathlib, sys, threading, time, unittest, urllib.request
import numpy as np
import cv2
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mac"))
import motion_check as mc

FRAMES = pathlib.Path(os.environ.get("FLOOR_TEST_DIR", "/workspace/homelab/floor-test"))

def base():
    p = FRAMES / "frame2-2026-11-09.jpg"
    if p.exists(): return cv2.imread(str(p))
    rng = np.random.default_rng(3)                                 # textured stand-in
    return cv2.GaussianBlur(rng.integers(0, 255, (480, 640, 3), dtype=np.uint8), (5, 5), 0)

def shift(img, dx, dy):
    m = np.float32([[1, 0, dx], [0, 1, dy]])
    return cv2.warpAffine(img, m, (img.shape[1], img.shape[0]), borderMode=cv2.BORDER_REFLECT)

def noisy(img, seed):
    rng = np.random.default_rng(seed)
    return np.clip(img.astype(np.int16) + rng.integers(-3, 4, img.shape), 0, 255).astype(np.uint8)

def run(frames, drive, dt=0.2):
    m = mc.MotionCheck(); out = None
    for i, f in enumerate(frames): out = m.update(f, drive, now=100.0 + i * dt)
    return out

class Motion(unittest.TestCase):
    def test_still_camera_is_not_moving(self):
        b = base(); out = run([noisy(b, i) for i in range(6)], (0, 0))
        self.assertIs(out["moving"], False); self.assertIs(out["agree"], True)
        self.assertLess(out["flow_px"], mc.MOVE_PX)

    def test_forward_motion_is_moving(self):
        b = base(); out = run([shift(b, 0, 6 * i) for i in range(6)], (150, 150))
        self.assertIs(out["moving"], True); self.assertIs(out["agree"], True)
        self.assertGreater(out["dy"], 3)
        self.assertFalse(out["stall_suspect"])

    def test_turn_shows_sideways_flow(self):
        b = base(); out = run([shift(b, 5 * i, 0) for i in range(6)], (150, -150))
        self.assertIs(out["moving"], True); self.assertGreater(abs(out["dx"]), 3)

    def test_stall_suspect_after_threshold(self):
        b = base(); m = mc.MotionCheck(); outs = [m.update(noisy(b, i), (150, 150), now=100.0 + i * 0.2) for i in range(12)]
        self.assertFalse(outs[3]["stall_suspect"])           # under 1.5 s
        self.assertTrue(outs[-1]["stall_suspect"]); self.assertIs(outs[-1]["agree"], False)
        self.assertGreaterEqual(outs[-1]["stall_s"], mc.STALL_S)

    def test_no_stall_when_wheels_stopped_or_unknown(self):
        b = base()
        self.assertFalse(run([noisy(b, i) for i in range(12)], (0, 0))["stall_suspect"])
        out = run([noisy(b, i) for i in range(12)], None)
        self.assertFalse(out["stall_suspect"]); self.assertIsNone(out["agree"])

    def test_featureless_floor_is_unknown(self):
        flat = np.full((480, 640, 3), 128, np.uint8)
        out = run([flat] * 5, (150, 150))
        self.assertIsNone(out["moving"]); self.assertFalse(out["stall_suspect"])

    def test_gap_resets(self):
        b = base(); m = mc.MotionCheck()
        m.update(b, (0, 0), now=100.0); m.update(b, (0, 0), now=100.2)
        self.assertIsNone(m.update(b, (0, 0), now=110.0)["moving"])

    def test_flag_off(self):
        os.environ["MOTION_CHECK"] = "0"
        try:
            m = importlib.reload(mc)
            out = m.MotionCheck().update(base(), (150, 150), now=1.0)
            self.assertFalse(out["enabled"]); self.assertIsNone(out["moving"])
        finally:
            os.environ.pop("MOTION_CHECK", None); importlib.reload(mc)

    def test_json_safe(self):
        b = base(); json.dumps(run([shift(b, 0, 4 * i) for i in range(4)], (120, 120)))

class ShadowOnly(unittest.TestCase):
    def test_no_drive_calls_in_motion_code(self):
        src = (ROOT / "mac" / "motion_check.py").read_text() + (ROOT / "mac" / "depth_steer.py").read_text()
        self.assertNotIn("urlopen(SAFETY + \"/drive", src)
        for bad in ("/drive\"", "/arm\"", "/mode\"", "/go\"", "/estop", "method=\"POST\""):
            self.assertNotIn(bad, src)

    def test_motion_endpoint(self):
        from http.server import ThreadingHTTPServer
        try: import depth_steer as ds
        except Exception as e: raise unittest.SkipTest("depth_steer import: %s" % e)
        b = base(); out = run([shift(b, 0, 6 * i) for i in range(5)], (150, 150))
        with ds.FL: ds.MOTION.clear(); ds.MOTION.update(out); ds.MOTION["ts"] = time.time()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), ds.Hd); threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            got = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/motion" % srv.server_address[1], timeout=2).read())
            self.assertEqual(got["mode"], "shadow"); self.assertTrue(got["moving"]); self.assertIn("age_s", got)
            fh_ = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/floor_hint" % srv.server_address[1], timeout=2).read())
            self.assertNotIn("moving", fh_)                    # /floor_hint is unchanged by PR 2
        finally: srv.shutdown()

if __name__ == "__main__": unittest.main()
