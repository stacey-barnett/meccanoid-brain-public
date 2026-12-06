import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pi", "vision"))
import cams

class Cams(unittest.TestCase):
    def test_finds_each_camera_by_name_not_number(self):
        d = tempfile.mkdtemp()
        for n in ("usb-Wistron_Tech._Inc._Dell_Webcam_WB3023_X-video-index0",
                  "usb-046d_Logitech_Webcam_C930e_Y-video-index0",
                  "usb-046d_Logitech_Webcam_C930e_Y-video-index1"):
            open(os.path.join(d, n), "w").close()
        self.assertTrue(cams.head(d).endswith("C930e_Y-video-index0"))
        self.assertTrue(cams.floor(d).endswith("WB3023_X-video-index0"))

    def test_falls_back_when_missing(self):
        d = tempfile.mkdtemp()
        self.assertEqual(cams.head(d), "/dev/video0")
        self.assertEqual(cams.floor(d), "/dev/video2")

class Role(unittest.TestCase):
    def test_floor_role_picks_the_dell_and_cam_dev_wins(self):
        import cam_server
        orig_f, orig_h = cams.floor, cams.head
        cams.floor = lambda: "/dev/dell"; cams.head = lambda: "/dev/logi"
        try:
            self.assertEqual(cam_server.pick_dev("floor"), "/dev/dell")
            self.assertEqual(cam_server.pick_dev("head"), "/dev/logi")
            self.assertEqual(cam_server.pick_dev("floor", "/dev/video9"), "/dev/video9")
        finally:
            cams.floor, cams.head = orig_f, orig_h

class CleanFrames(unittest.TestCase):
    def test_torn_frame_keeps_the_last_whole_jpeg_and_drops_tiny_ones(self):
        import cam_server
        whole = b"\xff\xd8" + b"\x11" * 4000 + b"\xff\xd9"
        torn = b"\xff\xd8" + b"\x22" * 3000 + whole          # tail of a cut frame glued to the next one
        self.assertEqual(cam_server.clean_jpeg(torn), whole)
        self.assertEqual(cam_server.clean_jpeg(whole), whole)
        self.assertIsNone(cam_server.clean_jpeg(b"\xff\xd8\x00\xff\xd9"))
