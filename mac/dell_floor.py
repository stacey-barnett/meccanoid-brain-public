"""Dell chest camera floor and obstacle hints for Explore."""

import math
import os

import cv2
import numpy as np

import floor_hint as fh

FAR_TOP = float(os.environ.get("DELL_FAR_TOP", "0.58"))
SPLIT = float(os.environ.get("DELL_SPLIT", "0.77"))
FLAT = float(os.environ.get("DELL_FLAT", "0.35"))
GAP_ROWS = int(os.environ.get("DELL_GAP_ROWS", "3"))
CAM_H_CM = float(os.environ.get("DELL_CAM_H_CM", "22.225"))
VFOV_DEG = float(os.environ.get("DELL_VFOV_DEG", "64.2"))
PITCH_DEG = float(os.environ.get("DELL_PITCH_DEG", "4"))
FRONT_SETBACK_CM = float(os.environ.get("DELL_FRONT_SETBACK_CM", "3.81"))
LATERAL_OFFSET_CM = float(os.environ.get("DELL_LATERAL_OFFSET_CM", "0"))
BODY_WIDTH_CM = float(os.environ.get("DELL_BODY_WIDTH_CM", "30.48"))
WHEEL_TRACK_CM = float(os.environ.get("DELL_WHEEL_TRACK_CM", "10.795"))
WHEEL_OUTSIDE_CM = float(os.environ.get("DELL_WHEEL_OUTSIDE_CM", "12.7"))
PATH_MARGIN_CM = float(os.environ.get("DELL_PATH_MARGIN_CM", "2"))
NEAR_CM = float(os.environ.get("DELL_NEAR_CM", "45"))
PCT = float(os.environ.get("DELL_PCT", "10"))
SMALL = (160, 120)
ZONES = fh.ZONES

_TAN_HALF_FOV = math.tan(math.radians(VFOV_DEG) / 2)
_SIN_PITCH = math.sin(math.radians(PITCH_DEG))
_COS_PITCH = math.cos(math.radians(PITCH_DEG))
HORIZON = 0.5 - math.tan(math.radians(PITCH_DEG)) / (2 * _TAN_HALF_FOV)


def ground_xy(row, col, aspect=4 / 3):
    """Ground intersection (lateral, ahead of wheel edge), for fractional image coordinates.

    Pinhole projection with centered principal point, square pixels, and a level floor.
    Call with rows below the horizon. Coordinates may be arrays.
    """
    v = (row - 0.5) * (2 * _TAN_HALF_FOV)
    u = (col - 0.5) * (2 * _TAN_HALF_FOV * aspect)
    down = _SIN_PITCH + v * _COS_PITCH
    return (LATERAL_OFFSET_CM + CAM_H_CM * u / down,
            CAM_H_CM * (_COS_PITCH - v * _SIN_PITCH) / down - FRONT_SETBACK_CM)


BLIND_CM = round(ground_xy(1.0, 0.5)[1], 1)


def free_floor(inv, horizon=HORIZON):
    """Scan up from the image bottom. NaN means there was no usable floor gradient."""
    s = cv2.GaussianBlur(cv2.resize(inv.astype(np.float32), SMALL, interpolation=cv2.INTER_AREA), (5, 5), 0)
    h, w = s.shape
    g = s[1:, :] - s[:-1, :]
    top = min(max(0, round(h * horizon)), h - 2)
    span = h - 1 - top
    gf = float(np.median(g[int(h * 0.80):, :]))
    if not np.isfinite(gf) or gf <= 1e-6:
        return np.full(w, np.nan, np.float32), top

    good = (g[top:, :] >= FLAT * gf)[::-1]
    # First run of GAP_ROWS flat rows, then the last floor row before that run.
    gap = min(max(GAP_ROWS, 1), span)
    flat_runs = np.lib.stride_tricks.sliding_window_view(~good, gap, axis=0).all(axis=-1)
    end = np.where(flat_runs.any(axis=0), flat_runs.argmax(axis=0), span)
    i = np.arange(span)[:, None]
    free = np.where(good & (i < end), i + 1, 0).max(axis=0) / span
    free[~np.isfinite(s).all(axis=0)] = np.nan
    return free, top


def _edge_rows(free, top):
    h = SMALL[1]
    return (h - 0.5 - free * (h - 1 - top)) / h


def zones_from_free(free, top=None):
    """Report open, visible edge, bottom-edge occlusion, or unknown for each zone."""
    w = len(free)
    h = SMALL[1]
    top = round(h * HORIZON) if top is None else top
    cols = (np.arange(w) + 0.5) / w
    # Full-height profiles represent open view; use a below-horizon row for their projection.
    rows = np.maximum(_edge_rows(free, top), HORIZON + 1 / h)
    lateral, _ = ground_xy(np.where(free == 0, 1.0, rows), cols)
    in_body_path = np.abs(lateral) <= BODY_WIDTH_CM / 2 + PATH_MARGIN_CM
    usable = np.isfinite(free)
    thirds = np.array_split(np.arange(w), 3)
    clear, cm, blocked, status = {}, {}, {}, {}
    for name, indices in zip(ZONES, thirds):
        if usable[indices].mean() < 0.5:
            clear[name], status[name] = None, "unknown"
            continue
        if name == "center":
            # An edge's projected position determines whether it intersects the straight body path.
            # Keep the same approximate support (10% of a third by default) for thin objects.
            candidates = np.where(usable & in_body_path, free, 1.0)
            n = min(max(1, math.ceil(PCT / 100 * len(indices))), w)
            frac = float(np.partition(candidates, n - 1)[n - 1])
        else:
            frac = float(np.percentile(free[indices][usable[indices]], PCT))
        clear[name] = round(frac, 3)
        row = float(_edge_rows(frac, top))
        if row <= HORIZON + 1.5 / h:
            cm[name], status[name] = None, "open"
        elif frac == 0:
            cm[name], status[name] = BLIND_CM, "occluded"
        else:
            cm[name], status[name] = round(ground_xy(row, 0.5)[1], 1), "edge"
        blocked[name] = cm[name] is not None and cm[name] < NEAR_CM
    return clear, cm, blocked, status


def _wheel_patches(shape, free, top):
    """Visible ground immediately ahead of each tire, with a lateral margin."""
    h, w = shape[:2]
    start = min(max(0, round(h * SPLIT)), h - 1)
    rows = (np.arange(start, h)[:, None] + 0.5) / h
    cols = (np.arange(w) + 0.5) / w
    lateral, _ = ground_xy(np.maximum(rows, HORIZON + 0.5 / h), cols, w / h)
    profile = free[(cols * len(free)).astype(int)]
    # A zero-length floor profile has no visible ground samples.
    visible = (profile > 0) & (rows >= _edge_rows(profile, top)) & (rows > HORIZON)
    half_tire = (WHEEL_OUTSIDE_CM - WHEEL_TRACK_CM) / 2 + PATH_MARGIN_CM
    patches = {}
    for side, wheel in (("left", -WHEEL_TRACK_CM / 2), ("right", WHEEL_TRACK_CM / 2)):
        path = np.abs(lateral - wheel) <= half_tire
        patch = path & visible
        if patch.any() and patch.sum() >= 0.5 * path.sum():
            patches[side] = (start, patch)
    return patches


def words(bgr, patches=None):
    d = fh.analyze(bgr, far_top=FAR_TOP, split=SPLIT, patches=patches)
    return {k: d[k] for k in (*ZONES, "wood_frac", "conf", "glare_frac", "near", "wheel_floor") if k in d}


def hint(bgr, inv=None):
    """What /floor_hint_dell serves (minus ts/age_s)."""
    if inv is None:
        return words(bgr)
    free, top = free_floor(inv)
    out = words(bgr, _wheel_patches(bgr.shape, free, top))
    out["clear"], out["near_cm"], out["blocked"], out["range_state"] = zones_from_free(free, top)
    out["blind_cm"] = BLIND_CM
    out["_free"] = free
    return out


def overlay(bgr, d):
    """Debug image with floor profile, surface words and wheel-relative ranges."""
    img = bgr.copy()
    h, w = img.shape[:2]
    horizon = round(h * HORIZON)
    free = d.get("_free")
    if free is not None and np.isfinite(free).any():
        xs = np.linspace(0, w - 1, len(free)).astype(int)
        ys = h - 1 - np.nan_to_num(free) * (h - 1 - horizon)
        pts = np.column_stack((xs, ys)).astype(np.int32)
        poly = np.vstack([pts, [[w - 1, h - 1], [0, h - 1]]])
        tint = img.copy()
        cv2.fillPoly(tint, [poly], (60, 200, 60))
        img = cv2.addWeighted(tint, 0.25, img, 0.75, 0)
        cv2.polylines(img, [pts], False, (0, 255, 255), 2)
    cv2.line(img, (0, horizon), (w, horizon), (255, 255, 255), 1)
    for band in (FAR_TOP, SPLIT):
        y = round(h * band)
        cv2.line(img, (0, y), (w, y), (200, 200, 200), 1)
    for i, k in enumerate(ZONES):
        x = i * (w // 3) + 6
        state = d.get("range_state", {}).get(k, "unknown")
        cm = d.get("near_cm", {}).get(k)
        label = f"~{cm:.0f} cm" if state == "edge" else state
        color = (0, 0, 255) if d.get("blocked", {}).get(k) else (255, 255, 255)
        cv2.putText(img, str(d.get(k)), (x, h - 32), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
        cv2.putText(img, label, (x, h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)
    cv2.putText(img, "Dell floor + obstacles (advisory)", (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
    return img
