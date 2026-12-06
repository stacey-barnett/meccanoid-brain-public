"""In-memory trim nudges. Positive yaw means the robot drifted right.

A right drift means the left wheel is ahead, so the trim steps down by 0.5
(that slows the left wheel). The slider is only a starting value. It is
written back once, as an integer, when the value changed and stayed within
10 of that start. Always inside -20..20.
"""
SETTLE_DEG = 2.0
MAX_CHANGE = 10
STEP = 0.5

def clamp_trim(n):
    try: n = float(n)
    except (TypeError, ValueError): n = 0.0
    return max(-20.0, min(20.0, n))

def as_int(n):
    """Nearest integer, half steps away from zero. 0.5 -> 1, -0.5 -> -1."""
    n = clamp_trim(n)
    return int(n + 0.5) if n >= 0 else int(n - 0.5)

def nudge(trim, yaw, step=STEP, settle_deg=SETTLE_DEG):
    """One straight segment. Ignore a small yaw. yaw > 0 lowers the trim."""
    trim = clamp_trim(trim)
    if yaw is None: return trim
    yaw = float(yaw)
    if yaw > settle_deg: return clamp_trim(trim - step)
    if yaw < -settle_deg: return clamp_trim(trim + step)
    return trim

def decide(start, final, max_change=MAX_CHANGE):
    """Return (value, why). value is None when the slider must be left alone."""
    start_i, final_i = as_int(start), as_int(final)
    if final_i == start_i:
        return None, "unchanged"
    if abs(final_i - start_i) > max_change:
        return None, "change of %d is more than %d from the start (%d)" % (final_i - start_i, max_change, start_i)
    return final_i, "ok"

def report(start, final, written, why):
    start_i, final_i = as_int(start), as_int(final)
    if written is None:
        return "Trim left at %d (latest %d). %s." % (start_i, final_i, why)
    return "Trim was %d, now %d. Move the slider back by hand if you don't want that." % (start_i, final_i)

def yaw_deg(before, after):
    """Heading change in degrees from two BGR frames. Positive drifted right.
    None if the frames can't be compared. Approximate, not a measured angle."""
    if before is None or after is None: return None
    try:
        import cv2, numpy as np
    except Exception:
        return None
    try:
        if before.shape != after.shape or before.size < 100: return None
        def gray(im):
            g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
            return cv2.resize(g[g.shape[0] // 2:, :], (160, 48))
        g1, g2 = gray(before), gray(after)
        strip = g1[:, 24:136]
        res = cv2.matchTemplate(g2, strip, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(res)
        if score < 0.3: return None
        shift = int(loc[0]) - 24   # >0: the floor pattern moved right in the image
        return -shift * 0.5        # pattern right => robot yawed left
    except Exception:
        return None
