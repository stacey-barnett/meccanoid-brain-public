"""Offline projected ground-pair tests for the fixed Dell motion observer."""
import pathlib
import sys
import unittest

import cv2
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mac"))
import dell_motion as dm
import dell_floor as df


def ground_warp(frame, forward=0, yaw=0):
    """Reproject a plane through a translated and yawed nominal Dell camera."""
    w, h = dm.SIZE
    source = np.array([(10, 148), (309, 148), (10, 232), (309, 232)], np.float32)
    world = dm._ground(source)
    a = np.deg2rad(yaw)
    rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    x, z = ((world - [0, forward]) @ rot.T).T
    x -= df.LATERAL_OFFSET_CM
    z += df.FRONT_SETBACK_CM - dm.WHEEL_RADIUS_CM
    pitch = np.deg2rad(df.PITCH_DEG)
    f = h / (2 * np.tan(np.deg2rad(df.VFOV_DEG / 2)))
    depth = z * np.cos(pitch) + df.CAM_H_CM * np.sin(pitch)
    shifted = np.column_stack((w / 2 - 0.5 + f * x / depth,
                               h / 2 - 0.5 + f * (df.CAM_H_CM * np.cos(pitch) - z * np.sin(pitch)) / depth))
    return cv2.warpPerspective(frame, cv2.getPerspectiveTransform(source, shifted.astype(np.float32)), (w, h))


class DellMotion(unittest.TestCase):
    def setUp(self):
        noise = np.random.default_rng(3).integers(25, 205, dm.SIZE[::-1], dtype=np.uint8)
        self.gray = cv2.GaussianBlur(noise, (3, 3), 0)
        self.profile = np.ones(df.SMALL[0])
        self.obs = dm.DellMotion()

    def see(self, gray, stamp, profile=None):
        return self.obs.update(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR),
                               self.profile if profile is None else profile, stamp)

    def test_forward_reverse_and_yaw_have_their_own_signs(self):
        for cm, yaw, kind, forward, turn in (
            (2, 0, "translation", 1, 0),
            (-2, 0, "translation", -1, 0),
            (0, 4.5, "turning", 0, 1),
            (0, -4.5, "turning", 0, -1),
        ):
            with self.subTest(cm=cm, yaw=yaw):
                self.obs = dm.DellMotion()
                self.see(self.gray, 10)
                result = self.see(ground_warp(self.gray, cm, yaw), 10.25)
                self.assertEqual((result["kind"], result.get("forward"), result.get("turn")), (kind, forward, turn),
                                 result)

    def test_same_positions_with_sensor_variation_are_stationary(self):
        self.see(self.gray, 10)
        self.assertEqual(self.see(cv2.add(self.gray, 3), 10.25)["kind"], "stationary")

    def test_identical_pixels_or_gaps_are_unknown(self):
        self.see(self.gray, 10)
        self.assertEqual(self.see(self.gray, 10.25)["reason"], "duplicate")
        self.assertEqual(self.see(ground_warp(self.gray, 1), 11.0)["reason"], "frame_gap")
        self.assertEqual(self.see(self.gray, 11.05)["reason"], "short_interval")

    def test_texture_glare_and_depth_mask_fail_closed(self):
        source = self.gray
        for frame, profile in ((np.full_like(source, 70), self.profile),
                               (source // 10 + 230, self.profile),
                               (source, np.full_like(self.profile, np.nan))):
            with self.subTest(mean=int(frame.mean())):
                self.obs = dm.DellMotion()
                self.see(frame, 10, profile)
                self.assertEqual(self.see(cv2.add(frame, 1), 10.25, profile)["kind"], "unknown")

    def test_local_moving_patch_does_not_count_as_chassis_motion(self):
        next_frame = cv2.add(self.gray, 2)
        next_frame[168:204, 20:115] = np.roll(self.gray[168:204, 20:115], 10, axis=1)
        self.see(self.gray, 10)
        evidence = self.see(next_frame, 10.25)
        self.assertIn(evidence["kind"], ("stationary", "unknown"))
        self.assertFalse(evidence.get("forward", 0) or evidence.get("turn", 0))


if __name__ == "__main__":
    unittest.main()
