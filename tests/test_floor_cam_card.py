"""Rerunning the HA settings setup keeps one Dell floor camera card, right after the head cam."""
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ha"))
import settings_setup as S


class FloorCamCard(unittest.TestCase):
    def test_one_card_after_head_cam_on_rerun(self):
        cards = [{"type": "picture-entity", "entity": "camera.meccanoid"}, {"type": "entities", "title": "Status"}]
        S.place_floor_cam_card(cards)
        S.place_floor_cam_card(cards)
        floor = [i for i, c in enumerate(cards) if c.get("entity") == S.FLOOR_CAM_ENTITY]
        self.assertEqual(floor, [1])
        self.assertEqual(cards[2]["title"], "Status")

    def test_goes_first_without_head_cam(self):
        cards = [{"type": "entities", "title": "Status"}]
        S.place_floor_cam_card(cards)
        self.assertEqual(cards[0]["entity"], S.FLOOR_CAM_ENTITY)

    def test_uses_the_dell_feed(self):
        self.assertIn(":8771/stream.mjpg", S.FLOOR_CAM_STREAM)


if __name__ == "__main__":
    unittest.main()
