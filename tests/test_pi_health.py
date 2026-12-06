"""Pi 5 health: get_throttled decode, volt parsing, HA entity mapping, dashboard card placement. Offline."""
import pathlib, sys, unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
for d in ("pi/vision", "mac", "ha"):
    sys.path.insert(0, str(ROOT / d))
import cam_server as cs
import state_pub as sp
import settings_setup as ss


class Throttled(unittest.TestCase):
    def test_zero(self):
        b = cs.decode_throttled("throttled=0x0")
        self.assertFalse(any(v for k, v in b.items() if k != "throttled_hex"))
        self.assertEqual(b["throttled_hex"], "0x0")

    def test_undervolt_now_and_since_boot(self):
        b = cs.decode_throttled("throttled=0x50005")   # bits 0,2,16,18
        self.assertTrue(b["undervoltage_now"]); self.assertTrue(b["throttled_now"])
        self.assertFalse(b["freq_capped_now"]); self.assertFalse(b["soft_temp_limit_now"])
        self.assertTrue(b["undervoltage_since_boot"]); self.assertTrue(b["throttled_since_boot"])
        self.assertFalse(b["freq_capped_since_boot"])

    def test_since_boot_only(self):
        b = cs.decode_throttled("0x10000")
        self.assertFalse(b["undervoltage_now"]); self.assertTrue(b["undervoltage_since_boot"])

    def test_capped_and_soft_limit(self):
        b = cs.decode_throttled("throttled=0xa000a")   # bits 1,3,17,19
        self.assertTrue(b["freq_capped_now"]); self.assertTrue(b["soft_temp_limit_now"])
        self.assertTrue(b["freq_capped_since_boot"]); self.assertTrue(b["soft_temp_limit_since_boot"])

    def test_garbage(self):
        self.assertIsNone(cs.decode_throttled("")); self.assertIsNone(cs.decode_throttled(None))


class Volts(unittest.TestCase):
    def test_core(self): self.assertEqual(cs.parse_volts("volt=0.8257V"), 0.826)
    def test_pmic(self): self.assertEqual(cs.parse_volts("     EXT5V_V volt(24)=4.94058000V"), 4.941)
    def test_missing(self): self.assertIsNone(cs.parse_volts(""))


def health(**kw):
    h = {"ok": True, "throttled_hex": "0x0", "cpu_temp_c": 48.8, "core_v": 0.826, "ext5v_v": 4.941,
         "load_1m": 0.03, "load_5m": 0.04, "uptime_s": 7200}
    for k in cs.THROTTLE_BITS: h[k] = False
    h.update(kw); return h


class Entities(unittest.TestCase):
    def states(self, h): return {e: (s, a) for e, s, a in sp.pi_health_states(h)}

    def test_ok(self):
        st = self.states(health())
        self.assertEqual(st["binary_sensor.meccanoid_pi_undervoltage"][0], "off")
        self.assertEqual(st["binary_sensor.meccanoid_pi_undervoltage_since_boot"][0], "off")
        self.assertEqual(st["sensor.meccanoid_pi_input_volts"][0], 4.941)
        self.assertEqual(st["sensor.meccanoid_pi_uptime"][0], 2.0)
        self.assertEqual(st["binary_sensor.meccanoid_pi_undervoltage"][1]["device_class"], "problem")

    def test_undervolt(self):
        st = self.states(health(undervoltage_now=True, undervoltage_since_boot=True, throttled_hex="0x10001"))
        self.assertEqual(st["binary_sensor.meccanoid_pi_undervoltage"][0], "on")
        self.assertEqual(st["binary_sensor.meccanoid_pi_undervoltage_since_boot"][0], "on")

    def test_capped_counts_as_throttled(self):
        st = self.states(health(freq_capped_since_boot=True))
        self.assertEqual(st["binary_sensor.meccanoid_pi_throttled"][0], "off")
        self.assertEqual(st["binary_sensor.meccanoid_pi_throttled_since_boot"][0], "on")

    def test_pi_off_same_ids_unavailable(self):
        off = sp.pi_health_states(None)
        self.assertEqual([e for e, _s, _a in off], [e for e, _s, _a in sp.pi_health_states(health())])
        self.assertTrue(all(s == "unavailable" for _e, s, _a in off))

    def test_ids_unique(self):
        ids = [e for e, _s, _a in sp.pi_health_states(health())]
        self.assertEqual(len(ids), len(set(ids)))


class Card(unittest.TestCase):
    def grid(self):
        return {"type": "grid", "cards": [{"tap_action": {"perform_action": "script.meccanoid_shutdown"}}]}

    def test_after_power_grid_once(self):
        cards = [{"type": "picture"}, self.grid(), {"title": "Settings: Explore"}]
        ss.place_pi_health_card(cards); ss.place_pi_health_card(cards)
        titles = [c.get("title") for c in cards]
        self.assertEqual(titles.count(ss.PI_HEALTH_TITLE), 1)
        self.assertEqual(titles.index(ss.PI_HEALTH_TITLE), 2)

    def test_no_grid_goes_first(self):
        cards = [{"title": "x"}]
        ss.place_pi_health_card(cards)
        self.assertEqual(cards[0]["title"], ss.PI_HEALTH_TITLE)

    def test_card_entities_exist_in_publisher(self):
        pub = {e for e, _s, _a in sp.pi_health_states(health())}
        ents = [e["entity"] for e in ss.pi_health_card()["cards"][1]["entities"]]
        self.assertTrue(set(ents) <= pub)


if __name__ == "__main__":
    unittest.main()
