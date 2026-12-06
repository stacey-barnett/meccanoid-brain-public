"""Follow steering from a person box and sonar. Not a brake.

cx < 0 means the person is left of center. A missing person returns None
so the caller can count how long they have been gone.
"""
def follow_steer(hint, sonar_cm, distance_cm, speed):
    if not hint or not hint.get("seen"):
        return None
    speed = max(100, min(255, int(speed)))
    dist = max(40.0, float(distance_cm))
    cx = float(hint.get("cx") or 0)
    box = float(hint.get("box_h") or 0)
    close = sonar_cm is not None and sonar_cm < dist * 0.75
    far = sonar_cm is not None and sonar_cm > dist * 1.25
    if close or box > 0.55:
        return -speed, -speed
    if cx < -0.18:
        return int(speed * 0.45), speed
    if cx > 0.18:
        return speed, int(speed * 0.45)
    if far or (sonar_cm is None and box < 0.25):
        return speed, speed
    return 0, 0
