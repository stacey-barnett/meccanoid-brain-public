"""Person box for follow mode. No face recognition and no saved image.

OpenCV's HOG person detector returns a box. The frame is dropped after that.
"""
def detect(bgr):
    """Largest person box as ratios. seen False when the frame has nobody."""
    import cv2
    if bgr is None or bgr.size < 100:
        return {"seen": False, "cx": 0.0, "box_h": 0.0}
    h, w = bgr.shape[:2]
    small = cv2.resize(bgr, (320, max(128, int(h * 320 / max(w, 1)))))
    hog = _hog()
    if hog is None:
        return {"seen": False, "cx": 0.0, "box_h": 0.0}
    rects, _ = hog.detectMultiScale(small, winStride=(8, 8), padding=(4, 4), scale=1.1)
    if len(rects) == 0:
        return {"seen": False, "cx": 0.0, "box_h": 0.0}
    x, y, rw, rh = max(rects, key=lambda r: r[2] * r[3])
    sh, sw = small.shape[:2]
    cx = ((x + rw / 2.0) / sw) * 2.0 - 1.0
    return {"seen": True, "cx": round(float(cx), 3), "box_h": round(float(rh) / sh, 3)}

def _hog():
    """OpenCV's person detector. A build without it (some OpenCV 5 wheels) sees nobody."""
    import cv2
    if not hasattr(cv2, "HOGDescriptor"):
        return None
    hog = getattr(_hog, "d", None)
    if hog is None:
        hog = cv2.HOGDescriptor()
        hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        _hog.d = hog
    return hog
