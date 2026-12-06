"""Stable camera paths. /dev/videoN numbers can swap after a reboot or replug,
so each camera is found by its USB hardware name under /dev/v4l/by-id."""
import glob, os

BY_ID = "/dev/v4l/by-id"
HEAD = "usb-*Logitech_Webcam_C930e*-video-index0"   # head cam: faces, follow, sentry, depth
FLOOR = "usb-*Dell_Webcam_WB3023*-video-index0"     # chest cam: floor and obstacles (not used yet)

def find(pattern, fallback, by_id=BY_ID):
    hits = sorted(glob.glob(os.path.join(by_id, pattern)))
    return hits[0] if hits else fallback

def head(by_id=BY_ID):
    return find(HEAD, "/dev/video0", by_id)

def floor(by_id=BY_ID):
    return find(FLOOR, "/dev/video2", by_id)
