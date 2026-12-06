"""Flight watch: phrase, limits, cooldown, and no motion. No network."""
import pathlib, sys, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi")); sys.path.insert(0, str(ROOT / "mac")); sys.path.insert(0, str(ROOT / "scripts"))
import flight_watch as fw

HOME = (44.98, -93.27)
def ac(hex_, flight=None, nm=None, ft=None, **kw):
    d = {"hex": hex_}
    if flight is not None: d["flight"] = flight
    if nm is not None: d["r_dst"] = nm
    if ft is not None: d["alt_baro"] = ft
    d.update(kw); return d

class Phrase(unittest.TestCase):
    def test_example(self):
        self.assertEqual(fw.phrase(ac("a1", "DAL1234 "), 6.2, 8480), "Plane overhead: Delta 1234, 6 miles out, 8,500 feet.")
    def test_fallbacks(self):
        self.assertEqual(fw.spoken_name(ac("a1", "N123AB  ")), "N123AB")
        self.assertEqual(fw.spoken_name(ac("a1b2c3")), "aircraft A1B2C3")
        self.assertEqual(fw.spoken_name(ac("a1", "SKW0042")), "SkyWest 42")
        self.assertEqual(fw.spoken_name(ac("a1", "ZZZ12")), "ZZZ12")
        self.assertIn("1 mile out", fw.phrase(ac("a1", "UAL1"), 0.6, 3000))

class Limits(unittest.TestCase):
    def test_both_limits_and_order(self):
        planes = [ac("far", "DAL1", 9, 5000), ac("high", "DAL2", 3, 12000), ac("near", "DAL3", 2, 4000),
                  ac("mid", "DAL4", 5, 9500), ac("gnd", "DAL5", 1, "ground"), ac("nopos", "DAL6", ft=3000)]
        got = [a["hex"] for _, _, a in fw.candidates(planes, None, 8, 10000)]
        self.assertEqual(got, ["near", "mid"])
    def test_distance_from_lat_lon(self):
        p = ac("x", "AAL9", ft=6000, lat=HOME[0] + 0.1, lon=HOME[1])
        nm = fw.distance_nm(p, HOME)
        self.assertAlmostEqual(nm, 6.0, delta=0.1)
        self.assertIsNone(fw.distance_nm(dict(p, seen_pos=60), HOME))
    def test_clamps(self):
        self.assertEqual(fw.clamp("99", fw.NM_MIN, fw.NM_MAX, fw.NM0), 25.0)
        self.assertEqual(fw.clamp("unavailable", fw.FT_MIN, fw.FT_MAX, fw.FT0), 10000.0)

class CooldownTest(unittest.TestCase):
    def test_15_min(self):
        c = fw.Cooldown(900)
        self.assertTrue(c.due("a", 0)); c.mark("a", 0)
        self.assertFalse(c.due("a", 899)); self.assertTrue(c.due("a", 900))

class Session(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(fw, k) for k in ("ha_state", "aircraft", "receiver_home", "speak", "speaker_busy")}
    def tearDown(self):
        for k, v in self.saved.items(): setattr(fw, k, v)
    def test_announces_once_waits_for_speaker_and_reads_sliders_once(self):
        reads, said, busy = [], [], [True, False, False, False]
        polls = {"n": 0}
        def ha_state(e):
            reads.append(e)
            if e == fw.TOGGLE:
                polls["n"] += 1; return "on" if polls["n"] <= 4 else "off"
            return {fw.NM_ENTITY: "8", fw.FT_ENTITY: "10000", fw.VOICE_ENTITY: "af_heart"}[e]
        fw.ha_state = ha_state
        fw.receiver_home = lambda: HOME
        fw.aircraft = lambda: [ac("a1", "DAL1234", 6, 8500), ac("b2", "UAL5", 20, 3000)]
        fw.speaker_busy = lambda: busy.pop(0)
        fw.speak = lambda text, voice: said.append((text, voice)) or True
        t = {"now": 0.0}
        def sleep(s): t["now"] += s
        fw.session(sleep=sleep, now=lambda: t["now"])
        self.assertEqual(said, [("Plane overhead: Delta 1234, 6 miles out, 8,500 feet.", "af_heart")])
        for e in (fw.NM_ENTITY, fw.FT_ENTITY, fw.VOICE_ENTITY): self.assertEqual(reads.count(e), 1)

class NoMotion(unittest.TestCase):
    def test_never_touches_motion_safety(self):
        src = (ROOT / "pi" / "flight_watch.py").read_text()
        for word in ("/drive", "/mode", "/arm", "8780", "SAFETY_BEARER"):
            self.assertNotIn(word, src)

class Wiring(unittest.TestCase):
    def test_settings_and_deploy(self):
        import settings, deploy_plan
        self.assertEqual(settings.SPEC["flight_watch"][:2], ("bool", False))
        self.assertEqual(settings.SPEC["flight_max_nm"][1:5], (8, 1, 25, 1))
        self.assertEqual(settings.SPEC["flight_max_ft"][1:5], (10000, 1000, 40000, 500))
        self.assertEqual(settings.entity("flight_watch"), fw.TOGGLE)
        self.assertEqual(settings.entity("flight_max_nm"), fw.NM_ENTITY)
        self.assertEqual(settings.entity("flight_max_ft"), fw.FT_ENTITY)
        self.assertEqual(settings.entity("voice"), fw.VOICE_ENTITY)
        self.assertEqual(tuple(settings.SPEC["voice"][4]), fw.VOICES)
        rows = [r for r in deploy_plan.TABLE if r[0] == "pi/flight_watch.py"]
        self.assertEqual(rows[0][1:4], ("pi", "safety/flight_watch.py", ("meccanoid-flight-watch",)))
        self.assertIn("meccanoid-flight-watch", deploy_plan.PI_SERVICE_ORDER)

if __name__ == "__main__": unittest.main()
