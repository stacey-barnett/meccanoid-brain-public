"""Floor labels from the head camera (advisory only).

Looks ahead from FLOOR_FAR_TOP (default 0.40 of the frame height) to the
bottom, so carpet is noticed a few inches sooner. That strip is a far band
down to FLOOR_SPLIT (default 0.55) and a near band from there to the bottom.
Each band is split into left, center, and right. A zone is wood only when
both bands are wood. Otherwise it uses the first band that is not wood.

Each piece is labeled from the zone mean in OpenCV HSV (H 0-179). Wood is a
cherry or red-brown hue (at most FLOOR_H_WOOD, or at least FLOOR_H_WRAP) that
is saturated or, for the low hues, not very bright. A hue from FLOOR_H_RUG_LO
to FLOOR_H_RUG_HI with real saturation is a rug, not wood. Low saturation
stays carpet, including an off-white rug.

v2 (default, FLOOR_V2=0 turns it off): each piece drops specular glare pixels
(V >= FLOOR_GLARE_V and S < FLOOR_GLARE_S) before the mean, unless the piece has
pile texture (carpet or the off-white rug are never glare). It also reports the
per-zone wood fraction, glare fraction, texture and a 0-1 confidence, and
depth_steer runs a 2-of-3 frame vote on the words. The words and their combine
rule are unchanged, so explorer.py reads it as before.
"""
import os, time
import cv2

S_WOOD = float(os.environ.get("FLOOR_S_WOOD", "134"))
H_WOOD = float(os.environ.get("FLOOR_H_WOOD", "22"))
H_WRAP = float(os.environ.get("FLOOR_H_WRAP", "165"))
H_RUG_LO = float(os.environ.get("FLOOR_H_RUG_LO", "35"))
H_RUG_HI = float(os.environ.get("FLOOR_H_RUG_HI", "150"))
V_BRIGHT = float(os.environ.get("FLOOR_V_BRIGHT", "200"))
FAR_TOP = float(os.environ.get("FLOOR_FAR_TOP", "0.40"))
SPLIT = float(os.environ.get("FLOOR_SPLIT", "0.55"))
HZ = float(os.environ.get("FLOOR_HZ", "5"))

def label_mean(mean_s, mean_h, mean_v=0, s_min=None, h_max=None, h_wrap=None, v_bright=None, rug_lo=None, rug_hi=None):
    """'wood', 'rug', or 'carpet' from one zone mean. mean_v is OpenCV V, 0-255."""
    s_min = S_WOOD if s_min is None else s_min
    h_max = H_WOOD if h_max is None else h_max
    h_wrap = H_WRAP if h_wrap is None else h_wrap
    v_bright = V_BRIGHT if v_bright is None else v_bright
    rug_lo = H_RUG_LO if rug_lo is None else rug_lo
    rug_hi = H_RUG_HI if rug_hi is None else rug_hi
    if rug_lo <= mean_h <= rug_hi:
        return "carpet" if mean_s < s_min else "rug"
    cherry = mean_h <= h_max or mean_h >= h_wrap
    dark_red = mean_h <= h_max and mean_v < v_bright
    if cherry and (mean_s >= s_min or dark_red):
        return "wood"
    return "carpet"

def _band_label(band, i, span):
    z = band[:, i * span:(i + 1) * span]
    if z.size == 0: return "wood"
    return label_mean(float(z[:, :, 1].mean()), float(z[:, :, 0].mean()), float(z[:, :, 2].mean()))
def zone_labels(bgr):
    """Return {'left','center','right'} (v2 words when FLOOR_V2 is on, else v1)."""
    if V2: return {k: v for k, v in analyze(bgr).items() if k in ZONES}
    return _zone_labels_v1(bgr)

def _zone_labels_v1(bgr):
    """v1: zone means only. Wood only if the far and near bands are both wood."""
    h, w = bgr.shape[:2]
    top = min(max(h - 1, 0), max(0, int(round(h * FAR_TOP))))
    split = min(h, max(top + 1, int(round(h * SPLIT))))
    hsv = cv2.cvtColor(bgr[top:, :], cv2.COLOR_BGR2HSV)
    far, near = hsv[:split - top, :], hsv[split - top:, :]
    span = max(1, hsv.shape[1] // 3)
    out = {}
    for i, name in enumerate(("left", "center", "right")):
        out[name] = "wood"
        for lab in (_band_label(far, i, span), _band_label(near, i, span)):
            if lab != "wood":
                out[name] = lab
                break
    return out

# ---- v2 (2026-11-16): glare mask, texture check, wood fraction, confidence, vote ----
# Same left/center/right words as v1, so explorer.py is unchanged. FLOOR_V2=0 uses v1 only.
import numpy as np
V2 = os.environ.get("FLOOR_V2", "1").strip().lower() not in ("0", "false", "no", "off")
GLARE_V = float(os.environ.get("FLOOR_GLARE_V", "220"))       # specular: very bright ...
GLARE_S = float(os.environ.get("FLOOR_GLARE_S", "110"))       # ... and washed out
TEX_PILE = float(os.environ.get("FLOOR_TEX_PILE", "16"))      # median |Laplacian| at or above = pile (carpet, rug)
TEX_SMOOTH = float(os.environ.get("FLOOR_TEX_SMOOTH", "12"))  # below = smooth (wood, glare)
GLARE_UNSURE = float(os.environ.get("FLOOR_GLARE_UNSURE", "0.30"))
MIN_VALID = float(os.environ.get("FLOOR_MIN_VALID", "0.10"))  # keep at least this share after the mask
BYPASS_CONF = float(os.environ.get("FLOOR_BYPASS_CONF", "0.6"))
HALO_V = float(os.environ.get("FLOOR_HALO_V", "185"))
HALO_PX = int(os.environ.get("FLOOR_HALO_PX", "15"))
S_PX_MIN = float(os.environ.get("FLOOR_S_PX_MIN", "60"))      # per-pixel hue is noise below this saturation
ZONES = ("left", "center", "right")

def _texture(gray):
    """Per-pixel local texture: mean |Laplacian| over 9x9 after a light blur."""
    g = cv2.GaussianBlur(gray, (3, 3), 0)
    return cv2.blur(np.abs(cv2.Laplacian(g, cv2.CV_32F, ksize=3)), (9, 9))

def _wood_px(h, s, v):
    """Per-pixel version of label_mean's wood rule. Gray pixels (S < S_PX_MIN) are never wood."""
    rug_hue = (h >= H_RUG_LO) & (h <= H_RUG_HI)
    low = h <= H_WOOD
    cherry = low | (h >= H_WRAP)
    return cherry & ~rug_hue & (s >= S_PX_MIN) & ((s >= S_WOOD) | (low & (v < V_BRIGHT)))

def _piece(hsv, tex, valid=None):
    """One band x zone. Returns label, wood_frac, glare_frac, tex, conf and the glare mask."""
    h = hsv[:, :, 0].astype(np.float32); s = hsv[:, :, 1].astype(np.float32); v = hsv[:, :, 2].astype(np.float32)
    n = h.size
    if n == 0:
        return {"label": "wood", "wood_frac": 1.0, "glare_frac": 0.0, "tex": 0.0, "conf": 0.0, "mask": None}
    t_med = float(np.median(tex if valid is None else tex[valid]))
    spec = (v >= GLARE_V) & (s < GLARE_S)
    if valid is not None:
        spec &= valid
    if spec.any():   # soft halo next to a specular core: bright and washed out, within HALO_PX
        near = cv2.dilate(spec.astype(np.uint8), np.ones((2 * HALO_PX + 1, 2 * HALO_PX + 1), np.uint8)) > 0
        spec |= near & (v >= HALO_V) & (s < S_WOOD)
    # Texture check: pile (carpet, off-white rug) is never glare, even when bright and pale.
    glare = spec if t_med < TEX_PILE else np.zeros_like(spec)
    keep = ~glare
    if valid is not None:
        glare &= valid
        keep &= valid
    count = n if valid is None else int(valid.sum())
    gfrac = float(glare.sum() / count)
    if keep.sum() < MIN_VALID * count:   # almost all glare: fall back to the plain mean
        keep = np.ones_like(keep) if valid is None else valid
    label = label_mean(float(s[keep].mean()), float(h[keep].mean()), float(v[keep].mean()))
    wf = float(_wood_px(h[keep], s[keep], v[keep]).mean())
    conf = abs(2.0 * wf - 1.0)
    if gfrac > GLARE_UNSURE: conf *= 0.5
    if label != "wood" and t_med < TEX_SMOOTH: conf *= 0.5   # pale but smooth: maybe a sheen, not carpet
    if label == "wood" and t_med >= TEX_PILE: conf *= 0.5    # red-brown but piled: maybe a red rug
    return {"label": label, "wood_frac": wf, "glare_frac": gfrac, "tex": t_med, "conf": min(1.0, conf), "mask": glare}

def analyze(bgr, want_mask=False, far_top=None, split=None, patches=None):
    """v2 labels plus per-zone detail. left/center/right use v1's words and combine rule.
    far_top/split override FLOOR_FAR_TOP/FLOOR_SPLIT. Optional patches map names to
    (first image row, boolean pixel mask) within the strip."""
    hgt, w = bgr.shape[:2]
    far_top = FAR_TOP if far_top is None else far_top
    split_f = SPLIT if split is None else split
    top = min(max(hgt - 1, 0), max(0, int(round(hgt * far_top))))
    split = min(hgt, max(top + 1, int(round(hgt * split_f))))
    hsv = cv2.cvtColor(bgr[top:, :], cv2.COLOR_BGR2HSV)
    tex = _texture(cv2.cvtColor(bgr[top:, :], cv2.COLOR_BGR2GRAY))
    span = max(1, hsv.shape[1] // 3); cut = split - top
    out = {"floor_v": 2}
    det = {k: {} for k in ("wood_frac", "conf", "glare_frac", "tex", "near")}
    mask = np.zeros(hsv.shape[:2], bool) if want_mask else None
    for i, name in enumerate(ZONES):
        sl = slice(i * span, (i + 1) * span)
        far = _piece(hsv[:cut, sl], tex[:cut, sl]); near = _piece(hsv[cut:, sl], tex[cut:, sl])
        if want_mask:
            if far["mask"] is not None: mask[:cut, sl] = far["mask"]
            if near["mask"] is not None: mask[cut:, sl] = near["mask"]
        nf = max(far["mask"].size if far["mask"] is not None else 0, 1); nn = max(near["mask"].size if near["mask"] is not None else 0, 1)
        if far["label"] == "wood" and near["label"] == "wood":
            lab, conf = "wood", min(far["conf"], near["conf"])
        else:
            first = far if far["label"] != "wood" else near
            lab, conf = first["label"], first["conf"]
        out[name] = lab
        det["wood_frac"][name] = round((far["wood_frac"] * nf + near["wood_frac"] * nn) / (nf + nn), 3)
        det["glare_frac"][name] = round((far["glare_frac"] * nf + near["glare_frac"] * nn) / (nf + nn), 3)
        det["tex"][name] = round((far["tex"] + near["tex"]) / 2.0, 1)
        det["conf"][name] = round(conf, 2)
        det["near"][name] = near["label"]
    out.update(det)
    if patches is not None:
        out["wheel_floor"] = {}
        for side, (row, valid) in patches.items():
            first = max(row, top)
            valid = valid[first - row:]
            if valid.any():
                piece = _piece(hsv[first - top:], tex[first - top:], valid)
                out["wheel_floor"][side] = {"label": piece["label"], "conf": round(piece["conf"], 2)}
    if want_mask: out["_mask"] = (top, mask)
    return out

class Vote:
    """2-of-3 temporal vote per zone. A confident non-wood call from the near band is used at once.
    History resets after a gap (the worker sleeps while Explore is off)."""
    def __init__(self, n=3, gap_s=1.0):
        self.n, self.gap_s, self.hist, self.out, self.t = n, gap_s, [], {}, 0.0
    def update(self, raw, now):
        if now - self.t > self.gap_s: self.hist, self.out = [], {}
        self.t = now
        self.hist = (self.hist + [{k: raw[k] for k in ZONES}])[-self.n:]
        res = {}
        for k in ZONES:
            votes = [h[k] for h in self.hist]
            best = max(set(votes), key=votes.count)
            if raw.get("near", {}).get(k) not in (None, "wood") and raw[k] != "wood" and raw.get("conf", {}).get(k, 0) >= BYPASS_CONF:
                res[k] = raw[k]                       # safety bypass: near edge, confident
            elif len(votes) < 2 or votes.count(best) >= 2:
                res[k] = best if len(votes) >= 2 else raw[k]
            else:
                res[k] = self.out.get(k, raw[k])      # three different words: hold the last answer
        self.out = res
        return res

def zone_labels_v1(bgr):
    return _zone_labels_v1(bgr)

def hint(bgr, vote=None, now=None, want_mask=False):
    """What /floor_hint serves (minus ts/age_s). v1 when FLOOR_V2=0."""
    if not V2:
        d = _zone_labels_v1(bgr); d["floor_v"] = 1; return d
    d = analyze(bgr, want_mask)
    d["raw"] = {k: d[k] for k in ZONES}
    if vote is not None:
        d.update(vote.update(d, time.time() if now is None else now))
    return d

def overlay(bgr, d):
    """Small debug picture: zone tint by label, glare pixels magenta, numbers per zone."""
    img = bgr.copy(); hgt, w = img.shape[:2]
    top, mask = d.get("_mask", (int(round(hgt * FAR_TOP)), None))
    span = max(1, w // 3); col = {"wood": (60, 200, 60), "carpet": (60, 60, 230), "rug": (0, 200, 230)}
    tint = img.copy()
    for i, k in enumerate(ZONES):
        cv2.rectangle(tint, (i * span, top), ((i + 1) * span - 1, hgt - 1), col.get(d.get(k), (128, 128, 128)), -1)
    img = cv2.addWeighted(tint, 0.25, img, 0.75, 0)
    if mask is not None: img[top:][mask] = (255, 0, 255)
    split = int(round(hgt * SPLIT))
    cv2.line(img, (0, top), (w, top), (255, 255, 255), 1); cv2.line(img, (0, split), (w, split), (200, 200, 200), 1)
    for i, k in enumerate(ZONES):
        x = i * span + 6
        cv2.putText(img, str(d.get(k)), (x, top + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
        if "conf" in d:
            cv2.putText(img, "w%.2f c%.2f g%.2f" % (d["wood_frac"][k], d["conf"][k], d["glare_frac"][k]), (x, top + 38), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1)
    cv2.putText(img, "floor v%s (advisory)" % d.get("floor_v", 1), (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
    return img
