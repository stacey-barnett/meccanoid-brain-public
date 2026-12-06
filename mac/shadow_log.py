"""Opt-in Sentry recognition log line for the Social Core Stage B shadow (ADR 0002, PR #63).

Off unless SENTRY_SHADOW_LOG=1. When off, sentry.py writes nothing new and behaves exactly as before.
Line (message part, after the usual "asctime LEVEL "):
    seen <name|unknown> faces=<n> cos_sim=<float|None> obs_age_max_s=<float>
- name: the v1 recognizer's accepted match (the same names `greet <name>` lines already log); "unknown" when a face
  was found but not accepted. No line when no face is found.
- cos_sim: v1 faces.py best cosine similarity (SFace 128-d, normalized): higher = better match, range -1..1.
  A name is accepted only at cos_sim >= 0.45 AND >= 0.06 above the runner-up, so "unknown" can still show 0.5+.
- obs_age_max_s: upper bound on the observation's age when the line is written, on the Mac monotonic clock:
  (now - time just before look()) + FRAME_MAX_AGE_S. Never a wall-clock or cross-host value.
"""
import time

FRAME_MAX_AGE_S = 1.5   # camstream.latest(max_age=1.0) is measured from Mac receipt, + 0.5 s for Pi capture-to-Mac transport


def enabled(env):
    return str(env.get("SENTRY_SHADOW_LOG", "0")).strip() == "1"


def seen_line(who, faces, score, t_before_look, now=None):
    """Message text for one recognition, or None when there is nothing to log (no face)."""
    if not faces:
        return None
    age = (time.monotonic() if now is None else now) - t_before_look + FRAME_MAX_AGE_S
    sim = "None" if score is None else "%.3f" % float(score)
    return "seen %s faces=%d cos_sim=%s obs_age_max_s=%.2f" % (who or "unknown", int(faces), sim, age)
