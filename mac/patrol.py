"""Motion between two frames. No face detection and no stored face data.

The caller may save the camera JPEG for the alert. This module only
returns whether the picture changed.
"""
def changed(before, after, thresh=12.0):
    if before is None or after is None: return False
    try:
        import cv2, numpy as np
    except Exception:
        return False
    def small(im):
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        return cv2.resize(g, (80, 60)).astype("int16")
    return float(np.mean(np.abs(small(before) - small(after)))) > thresh
