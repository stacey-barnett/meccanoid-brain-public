"""Meccanoid v2 arm gestures (Mac, 2026-10-30, Stacey t186u).
Sends small keyframe sequences to motion-safety POST /arm (token-auth'd). motion-safety enforces everything:
arms move only while ACTIVE with a fresh heartbeat, joints are clamped to limits.py, moves ease at ARM_STEP/ARM_HZ,
STOP/heartbeat trip cancels mid-move. If the servos are unpowered/missing, /arm answers 409 and we just report it.
Motion-safety owns the whole sequence and its return to rest."""
import threading, logging, time, httpx
log = logging.getLogger("gestures")
# raw servo values, all inside limits.ARMS (ls 40..175 rest175, rs 10..145 rest10, le 0..110 rest60, re 10..190 rest120)
MOVES = {
    "wave":  [{"rs": 145, "re": 60}, {"re": 120}, {"re": 60}, {"re": 120}],
    "hands": [{"ls": 90, "rs": 100}],
    "dab":   [{"ls": 60, "le": 20, "rs": 120, "re": 180}],
    "hit":   [{"re": 180}, {"re": 120}],
    "nod":   [{"ls": 140, "rs": 45}],   # small "hello" lift of both arms
}
def submit(client, safety_url, token, body, *, wait_s):
    headers = {"Authorization": "Bearer " + token}
    try:
        response = client.post(safety_url + "/arm", json=body, headers=headers, timeout=2.0)
        status, data = response.status_code, response.json().get("result")
        if status not in (200, 202) or not isinstance(data, dict):
            return "refused", str(data or "arm request refused")
        if status == 200:
            return "acknowledged", "done"
        job_id = data.get("id")
        if not isinstance(job_id, str) or len(job_id) != 32:
            return "unknown", "arm acknowledgement missing"
        end = time.monotonic() + wait_s
        while time.monotonic() < end:
            result = client.get(f"{safety_url}/arm/job/{job_id}", headers=headers, timeout=0.5)
            if result.status_code != 200:
                break
            report = result.json()
            if report.get("outcome") != "requested":
                return report["outcome"], report.get("rest", "not_requested")
            time.sleep(0.15)
        return "requested", "awaiting arm acknowledgement"
    except (httpx.HTTPError, ValueError, AttributeError, KeyError) as error:
        return "unknown", type(error).__name__


def run(safety_url, token, name="wave", dry=False, cli=None, *, expected_mode=None):
    """Submit one complete gesture. An explicit voice gesture may run while stationary."""
    if name not in MOVES:
        return False, "unknown move"
    if dry:
        log.info("DRY gesture %s", name)
        return True, "dry"

    def send(client):
        try:
            mode = expected_mode or client.get(safety_url + "/state", timeout=1.0).json().get("mode")
        except (httpx.HTTPError, ValueError, AttributeError) as error:
            return False, type(error).__name__
        if mode not in ("idle", "sentry", "roast"):
            return False, "large gestures require a stationary mode"
        result, detail = submit(client, safety_url, token, {
            "mode": mode, "frames": MOVES[name], "automatic": expected_mode is not None,
        }, wait_s=45.0)
        return result == "acknowledged" and detail == "acknowledged", detail

    if cli is not None:
        return send(cli)
    with httpx.Client() as client:
        return send(client)


def run_async(*a, **k):
    threading.Thread(target=lambda: log.info("gesture %s -> %s", k.get("name") or (a[2] if len(a) > 2 else "wave"), run(*a, **k)), daemon=True).start()
