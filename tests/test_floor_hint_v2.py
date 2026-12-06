"""Floor hint v2: glare, carpet, off-white rug, vote and v1 compatibility. Offline, no robot.
Real frames come from FLOOR_TEST_DIR (default /workspace/homelab/floor-test); those tests skip if absent."""
import importlib, json, os, pathlib, sys, unittest
import numpy as np
import cv2
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mac")); sys.path.insert(0, str(ROOT / "pi"))
import floor_hint as fh

FRAMES = pathlib.Path(os.environ.get("FLOOR_TEST_DIR", "/workspace/homelab/floor-test"))
WORDS = ("wood", "carpet", "rug")
ZONES = ("left", "center", "right")

def frame(name):
    p = FRAMES / name
    if not p.exists(): raise unittest.SkipTest("missing %s" % p)
    return cv2.imread(str(p))

def wood_synth(h=480, w=640, seed=1):
    """Cherry boards: BGR about (30, 95, 150) with smooth grain lines."""
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w, 3), np.float32); img[:] = (30, 95, 150)
    img += np.sin(np.arange(w) / 9.0)[None, :, None] * 6
    img += rng.normal(0, 2, (h, w, 1))
    img[::40, :] = (20, 60, 100)                       # board seams
    return np.clip(img, 0, 255).astype(np.uint8)

def pile(base, h, w, amp=28, seed=2):
    """Carpet-like pile: strong pixel-scale texture around one colour."""
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w, 3), np.float32); img[:] = base
    img += rng.normal(0, amp, (h, w, 1))
    return np.clip(img, 0, 255).astype(np.uint8)

def add_glare(img, x0, x1, y0, y1):
    """Smooth sun patch: near-white, washed out, soft edges."""
    out = img.astype(np.float32).copy()
    yy, xx = np.mgrid[y0:y1, x0:x1]
    cy, cx = (y0 + y1) / 2, (x0 + x1) / 2
    r = np.clip(1.2 - np.hypot((yy - cy) / ((y1 - y0) / 2), (xx - cx) / ((x1 - x0) / 2)), 0, 1)[..., None]
    out[y0:y1, x0:x1] = out[y0:y1, x0:x1] * (1 - r) + np.array((245, 248, 252)) * r
    return np.clip(out, 0, 255).astype(np.uint8)

class Glare(unittest.TestCase):
    def test_real_frame2_glare_stays_wood(self):
        img = frame("frame2-2026-11-09.jpg")
        d = fh.analyze(img)
        self.assertEqual({k: d[k] for k in ZONES}, {"left": "wood", "center": "wood", "right": "wood"})
        self.assertGreater(d["glare_frac"]["center"], 0.02)     # the patch is seen and masked
        self.assertGreater(d["wood_frac"]["center"], 0.8)

    def test_big_sun_patch_flips_v1_but_not_v2(self):
        img = add_glare(frame("frame2-2026-11-09.jpg"), 200, 440, 180, 480)
        self.assertEqual(fh.zone_labels_v1(img)["center"], "carpet")   # the v1 false avoid
        d = fh.analyze(img)
        self.assertEqual(d["center"], "wood")
        self.assertGreater(d["glare_frac"]["center"], 0.15)

    def test_synthetic_glare_on_wood(self):
        img = add_glare(wood_synth(), 213, 426, 190, 480)
        d = fh.analyze(img)
        self.assertEqual([d[k] for k in ZONES], ["wood"] * 3)

class Carpet(unittest.TestCase):
    def test_real_carpet_frame(self):
        d = fh.analyze(frame("frame-2026-11-10-1449.jpg"))
        self.assertEqual([d[k] for k in ZONES], ["carpet"] * 3)
        for k in ZONES:
            self.assertLess(d["wood_frac"][k], 0.1); self.assertGreaterEqual(d["conf"][k], 0.8)
            self.assertGreaterEqual(d["tex"][k], fh.TEX_PILE)

    def test_frame2_carpet_band_stays_carpet(self):
        img = cv2.resize(frame("frame2-2026-11-09.jpg")[0:125], (640, 480))
        d = fh.analyze(img)
        self.assertEqual([d[k] for k in ZONES], ["carpet"] * 3)

    def test_colored_rug(self):
        d = fh.analyze(pile((170, 90, 40), 480, 640, amp=18))      # blue rug
        self.assertEqual([d[k] for k in ZONES], ["rug"] * 3)

class OffWhiteRug(unittest.TestCase):
    def test_bright_offwhite_rug_is_not_masked_as_glare(self):
        img = pile((225, 232, 238), 480, 640, amp=22)             # V often >= 220, S low, but piled
        d = fh.analyze(img)
        self.assertEqual([d[k] for k in ZONES], ["carpet"] * 3)
        for k in ZONES:
            self.assertEqual(d["glare_frac"][k], 0.0)
            self.assertLess(d["wood_frac"][k], 0.05)

    def test_offwhite_rug_edge_on_wood(self):
        img = wood_synth(); img[:, 426:] = pile((215, 222, 230), 480, 640 - 426, amp=22)
        d = fh.analyze(img)
        self.assertEqual((d["left"], d["center"], d["right"]), ("wood", "wood", "carpet"))

class Vote(unittest.TestCase):
    def raw(self, c, near=None, conf=0.9):
        return {"left": "wood", "center": c, "right": "wood", "near": {"left": "wood", "center": near or "wood", "right": "wood"},
                "conf": {"left": 0.9, "center": conf, "right": 0.9}}
    def test_single_frame_flip_is_ignored(self):
        v = fh.Vote(); t = 100.0
        outs = [v.update(self.raw(c), t + i * 0.2)["center"] for i, c in enumerate(["wood", "wood", "carpet", "wood", "wood"])]
        self.assertEqual(outs, ["wood"] * 5)
    def test_two_in_a_row_switch(self):
        v = fh.Vote(); t = 100.0
        outs = [v.update(self.raw(c), t + i * 0.2)["center"] for i, c in enumerate(["wood", "wood", "carpet", "carpet"])]
        self.assertEqual(outs, ["wood", "wood", "wood", "carpet"])
    def test_confident_near_carpet_bypasses_vote(self):
        v = fh.Vote(); t = 100.0
        v.update(self.raw("wood"), t); v.update(self.raw("wood"), t + 0.2)
        self.assertEqual(v.update(self.raw("carpet", near="carpet", conf=0.9), t + 0.4)["center"], "carpet")
    def test_weak_near_carpet_waits(self):
        v = fh.Vote(); t = 100.0
        v.update(self.raw("wood"), t); v.update(self.raw("wood"), t + 0.2)
        self.assertEqual(v.update(self.raw("carpet", near="carpet", conf=0.3), t + 0.4)["center"], "wood")
    def test_gap_resets_history(self):
        v = fh.Vote(); v.update(self.raw("wood"), 100.0); v.update(self.raw("wood"), 100.2)
        self.assertEqual(v.update(self.raw("carpet"), 105.0)["center"], "carpet")

class BackwardCompat(unittest.TestCase):
    def test_same_words_as_v1_on_real_frames(self):
        for name in ("frame2-2026-11-09.jpg", "frame-2026-11-10-1449.jpg", "frame-2026-11-09.jpg"):
            img = frame(name)
            self.assertEqual(fh.zone_labels(img), fh.zone_labels_v1(img), name)

    def test_hint_shape_and_json(self):
        d = fh.hint(wood_synth(), fh.Vote(), now=1.0)
        for k in ZONES: self.assertIn(d[k], WORDS)
        for k in ("wood_frac", "conf", "glare_frac", "tex", "near", "raw"):
            self.assertEqual(set(d[k]), set(ZONES))
        self.assertEqual(d["floor_v"], 2); self.assertNotIn("_mask", d)
        json.dumps(d)

    def test_explorer_reads_it_unchanged(self):
        try: import explorer
        except Exception as e: raise unittest.SkipTest("explorer import: %s" % e)
        d = fh.hint(wood_synth(), fh.Vote(), now=1.0)
        self.assertIsNone(explorer.floor_choice("stay on wood", d))
        img = wood_synth(); img[:, 426:] = pile((215, 222, 230), 480, 640 - 426, amp=22)
        self.assertEqual(explorer.floor_choice("stay on wood", fh.hint(img)), "left")

    def test_flag_off_is_v1(self):
        os.environ["FLOOR_V2"] = "0"
        try:
            m = importlib.reload(fh)
            img = add_glare(wood_synth(), 213, 426, 190, 480)
            d = m.hint(img, m.Vote(), now=1.0)
            self.assertEqual(d, dict(m.zone_labels_v1(img), floor_v=1))
            self.assertEqual(m.zone_labels(img), m.zone_labels_v1(img))
        finally:
            os.environ.pop("FLOOR_V2", None); importlib.reload(fh)

    def test_overlay_draws(self):
        img = add_glare(wood_synth(), 213, 426, 190, 480)
        d = fh.hint(img, None, want_mask=True)
        out = fh.overlay(img, d)
        self.assertEqual(out.shape, img.shape)
        self.assertTrue(cv2.imencode(".jpg", out)[0])

class Service(unittest.TestCase):
    def test_floor_hint_endpoint_keeps_v1_keys(self):
        import threading, urllib.request, urllib.error
        from http.server import ThreadingHTTPServer
        try: import depth_steer as ds
        except Exception as e: raise unittest.SkipTest("depth_steer import: %s" % e)
        d = fh.hint(wood_synth(), fh.Vote(), now=1.0)
        with ds.FL: ds.FLOOR.clear(); ds.FLOOR.update(d); ds.FLOOR["ts"] = __import__("time").time()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), ds.Hd); threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = "http://127.0.0.1:%d" % srv.server_address[1]
            b = json.loads(urllib.request.urlopen(url + "/floor_hint", timeout=2).read())
            for k in ("left", "center", "right", "ts", "age_s"): self.assertIn(k, b)
            for k in ZONES: self.assertIn(b[k], WORDS)
            self.assertIn("conf", b); self.assertIn("wood_frac", b)
            ds.VIEW["jpg"] = None
            with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(url + "/floor_view.mjpg", timeout=2)
            self.assertEqual(e.exception.code, 503)
        finally: srv.shutdown()

if __name__ == "__main__": unittest.main()
