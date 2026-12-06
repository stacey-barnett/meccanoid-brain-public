"""Relative chassis motion from the fixed Dell camera's visible ground."""
import math
import os

import cv2
import numpy as np

import dell_floor as floor

ENABLED = os.environ.get("DELL_MOTION", "1") == "1"
LINEAR_CM_S = float(os.environ.get("DELL_MOTION_LINEAR_CM_S", "4"))
YAW_DEG_S = float(os.environ.get("DELL_MOTION_YAW_DEG_S", "15"))
WHEEL_RADIUS_CM = float(os.environ.get("DELL_WHEEL_RADIUS_CM", "3.175"))
MIN_DT, MAX_DT = 0.12, 0.8
SIZE = (320, 240)
TOP, BOTTOM = 0.60, 0.97
COARSE = (slice(150, 222), slice(32, 288))
WINDOW = cv2.createHanningWindow((256, 72), cv2.CV_32F)


def _ground(points):
    w, h = SIZE
    row, col = (points[:, 1] + 0.5) / h, (points[:, 0] + 0.5) / w
    x, z = floor.ground_xy(row, col, w / h)
    return np.column_stack((x, z + WHEEL_RADIUS_CM)).astype(np.float32)


def _tiles(points):
    x = (points[:, 0] * 3 / SIZE[0]).astype(int)
    y = (points[:, 1] >= SIZE[1] * (TOP + BOTTOM) / 2).astype(int)
    return x + 3 * y


def _mask(gray, free):
    w, h = SIZE
    rows = (np.arange(h)[:, None] + 0.5) / h
    cols = (np.arange(w) + 0.5) / w
    profile = free[(cols * len(free)).astype(int)]
    top = min(max(0, round(floor.SMALL[1] * floor.HORIZON)), floor.SMALL[1] - 2)
    visible = (profile > 0) & (rows >= floor._edge_rows(profile, top) + 0.015)
    glare = cv2.dilate((gray >= 230).astype(np.uint8), np.ones((7, 7), np.uint8))
    return (visible & (rows >= max(TOP, floor.HORIZON + 0.04)) & (rows < BOTTOM) & (glare == 0)).astype(np.uint8)


def _features(gray, mask):
    """Limit each tile so a small moving patch cannot provide all tracks."""
    w, h = SIZE
    y = np.arange(h)[:, None] >= (TOP + BOTTOM) * h / 2
    x = np.arange(w) * 3 // w
    tiles = x + 3 * y
    points = []
    for i in range(6):
        found = cv2.goodFeaturesToTrack(gray, 14, 0.02, 7, mask=mask * (tiles == i))
        if found is not None:
            points.append(found)
    return np.concatenate(points) if points else None


def _tracks(previous, current, old_mask, new_mask):
    points = _features(previous, old_mask)
    if points is None or len(points) < 12:
        return None
    lk = {"winSize": (19, 19), "maxLevel": 2}
    # A coarse image shift is only a starting guess for large yaw. Distributed
    # geometric inliers, rather than the image shift, decide chassis motion.
    shift, score = cv2.phaseCorrelate(previous[COARSE].astype(np.float32),
                                      current[COARSE].astype(np.float32), WINDOW)
    if score >= 0.12 and abs(shift[0]) <= 65 and abs(shift[1]) <= 35:
        guess = points + np.array(shift, np.float32)
        after, ok, _ = cv2.calcOpticalFlowPyrLK(previous, current, points, guess,
                                                flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
    else:
        after, ok, _ = cv2.calcOpticalFlowPyrLK(previous, current, points, None, **lk)
    if after is None or ok is None:
        return None
    before = points[ok.ravel() == 1]
    after = after[ok.ravel() == 1]
    if len(after) < 12 or not np.isfinite(after).all():
        return None
    back, found, _ = cv2.calcOpticalFlowPyrLK(current, previous, after, before.copy(),
                                             flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
    if back is None or found is None:
        return None
    a, b = before[:, 0], after[:, 0]
    xy = np.rint(b).astype(int)
    x, y = xy.T
    w, h = SIZE
    inside = (x >= 0) & (x < w) & (y >= 0) & (y < h)
    visible = new_mask[y.clip(0, h - 1), x.clip(0, w - 1)] != 0
    consistent = np.linalg.norm(back[:, 0] - a, axis=1) <= 1
    keep = inside & visible & consistent & (found.ravel() == 1)
    return a[keep], b[keep]


class DellMotion:
    def __init__(self):
        self.previous = None

    def update(self, frame, free, received):
        """Return a classification for a pair timed by Mac JPEG receipt."""
        gray = cv2.cvtColor(cv2.resize(frame, SIZE, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        mask = _mask(gray, free)
        old = self.previous
        self.previous = gray, mask, received
        unknown = {"kind": "unknown"}
        if old is None:
            return dict(unknown, reason="first_frame")
        previous, old_mask, stamp = old
        dt = received - stamp
        if dt < MIN_DT:
            self.previous = old
            return dict(unknown, reason="short_interval")
        if dt > MAX_DT:
            return dict(unknown, reason="frame_gap")
        if np.array_equal(previous, gray):
            # Preserve the first receipt of these pixels so duplicates cannot renew motion evidence.
            self.previous = old
            return dict(unknown, reason="duplicate")

        tracks = _tracks(previous, gray, old_mask, mask)
        if tracks is None or len(tracks[0]) < 12:
            return dict(unknown, reason="insufficient_tracks")
        a, b = tracks
        transform, inliers = cv2.estimateAffinePartial2D(_ground(a), _ground(b), method=cv2.RANSAC,
                                                       ransacReprojThreshold=1.2, maxIters=250)
        if transform is None or inliers is None:
            return dict(unknown, reason="inconsistent_tracks")
        keep = inliers.ravel() != 0
        if keep.sum() < 12 or keep.mean() < 0.65 or len(set(_tiles(a[keep]))) < 4:
            return dict(unknown, reason="inconsistent_tracks")
        rotation = transform[:, :2]
        scale = math.hypot(rotation[0, 0], rotation[1, 0])
        if not 0.92 <= scale <= 1.08:
            return dict(unknown, reason="non_rigid_scene")

        lateral, forward = -(rotation.T @ transform[:, 2]) / (scale * dt)
        yaw = math.degrees(math.atan2(rotation[1, 0], rotation[0, 0])) / dt
        speed = math.hypot(lateral, forward)
        if abs(yaw) >= YAW_DEG_S:
            kind = "turning"
        elif speed >= LINEAR_CM_S:
            kind = "translation"
        elif speed <= LINEAR_CM_S / 2 and abs(yaw) <= YAW_DEG_S / 2:
            kind = "stationary"
        else:
            return dict(unknown, reason="weak_motion")
        # Progress requires motion along the commanded axis, beyond the same calibrated thresholds.
        return {"kind": kind, "dt_s": round(dt, 3),
                "forward": (1 if forward >= LINEAR_CM_S else -1 if forward <= -LINEAR_CM_S else 0),
                "turn": (1 if yaw >= YAW_DEG_S else -1 if yaw <= -YAW_DEG_S else 0),
                "linear_cm_s": round(float(forward), 1), "yaw_deg_s": round(yaw, 1),
                "tracks": int(keep.sum())}
