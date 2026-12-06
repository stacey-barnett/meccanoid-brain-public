#!/usr/bin/env python3
"""Summarize locally collected Meccanoid evidence without copying raw event content into reports."""

import argparse
import ast
from collections import Counter, defaultdict
from datetime import datetime
import json
import math
from pathlib import Path
import re
from statistics import median
from zoneinfo import ZoneInfo

import analyze_navigation as nav
from deploy_plan import parse_deployed


MODES = ("explore", "sentry", "roast", "follow", "patrol", "calibrate", "gamepad")
RECOVERY_PHASES = ("reverse", "left", "right")
PHASE_OUTCOMES = ("observed", "unverified", "stationary_under_command", "command_unconfirmed")
ADMISSIONS = ("accepted", "retry", "denied", "unknown", "closed")
ADMISSION_REASONS = (
    "accepted", "director_busy", "speaker_reserved", "voice_unavailable_or_busy", "conversation_active",
    "duplicate", "expired", "mode_unavailable_or_changed", "tts_declined", "tts_unconfirmed",
    "admission_unavailable", "admission_unconfirmed", "arrival_unconfirmed", "initiative_budget",
    "cooldown", "quiet_period", "safety_unavailable_or_inactive", "presence_unconfirmed",
    "recognition_lost", "window_expired", "attempt_limit", "mode_ended",
)
AUDIO_CLASSES = ("jabra", "bluetooth", "other", "unknown")
MARKER_NAMES = ("mac_marker", "pi_marker")
FILE_NAMES = ("explorer", "safety", "floor", "depth", "sentry", "brain", "assist", "audio", *MARKER_NAMES)
JOURNAL = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?[+-]\d{4}) \S+ \S+: (.+)$")
DEPLOY_STAMP = re.compile(r"\d{8}-\d{4}")
SHA = re.compile(r"[0-9a-f]{7,40}")
SPEECH_RESULT = re.compile(r" -> (True|False)$")
FACE = re.compile(r"face diagnostic faces=(\d+) score=([^ ]+) source=(stream|snapshot) "
                  r"receipt_age_ms=([^ ]+) recognition_ms=(\d+) quality=(.+)$")
GREETING = re.compile(r"greeting id=\S+ outcome=(\w+) reason=(\w+)")
PHASE = re.compile(r"Explore recovery (reverse|left|right): (\w+) \(front sonar delta ([^ ]+) cm\)")
MODE = re.compile(r"mode (\w+) for (\d+)s \(asked \d+s, cap (\d+)s\)")
EXPLORE_SETTINGS = re.compile(
    r"explore started: base (\d+), floor (ignore|stay on wood|stay on carpet) \(dell cam\), steer (\d+), "
    r"max turn ([\d.]+)s, boost x([\d.]+) for ([\d.]+)s, corridor (on|off), motion stall (on|off), "
    r"cam early (\d+) back (\d+) cm"
)
TIMING = re.compile(r"\b(interval|retrieve_decode|inference|classify_vote|publish|state|jsonl|overlay_files)=([\d.]+)")
NUMERIC_HOST_SETTINGS = {
    "INTELLIGENT_EXPLORE", "DELL_MOTION", "DELL_TIMING", "COGNITIVE_CORE", "INTERACTION_DIRECTOR",
    "EXPLORE_RECOVERY_ATTEMPTS", "EXPLORE_DELL_STALL_S", "EXPLORE_COMMIT_S", "MOTION_STALL",
    "HB_TRIP_S", "RAMP_DOWN_S", "CAM_EARLY_CM", "CAM_BACK_CM", "SENTRY_FACE_DIAGNOSTICS",
}


def safe_label(value, allowed):
    return value if value in allowed else "other"


def number(value):
    try:
        if type(value) in (int, float, str):
            result = float(value)
            if math.isfinite(result):
                return result
    except (ValueError, OverflowError):
        pass
    return None


def timestamp(value, zone):
    value = value.replace(",", ".")
    if len(value) > 5 and value[-5] in "+-" and value[-4:].isdigit():
        value = value[:-2] + ":" + value[-2:]
    stamp = datetime.fromisoformat(value)
    return (stamp if stamp.tzinfo else stamp.replace(tzinfo=zone)).timestamp()


def log_entries(path, zone, since):
    if path is None:
        return
    with path.open(errors="replace") as source:
        for line in source:
            match = nav.LOG_LINE.match(line.lstrip("\0")) or JOURNAL.match(line)
            if match:
                try:
                    when = timestamp(match[1], zone)
                except (ValueError, OverflowError):
                    continue
                if when >= since:
                    yield when, match[2].rstrip()


def dictionaries(value):
    if not isinstance(value, list):
        return ()
    return (row for row in value if isinstance(row, dict))


def payload(text):
    if len(text) > 4096:
        return {}
    try:
        row = ast.literal_eval(text)
    except (ValueError, SyntaxError, RecursionError):
        return {}
    return row if isinstance(row, dict) else {}


def json_records(path, since):
    if path is None:
        return
    with path.open(errors="replace") as contents:
        for line in contents:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                yield None, None
                continue
            stamp = number(row.get("ts")) if isinstance(row, dict) else None
            if stamp is None or stamp >= since:
                yield stamp, row if stamp is not None else None


class RunReport:
    def __init__(self):
        self.counts = defaultdict(Counter)
        self.metrics = defaultdict(list)
        self.coverage = {}
        self.sessions = []
        self.current = {}
        self.settings = {}
        self.versions = {}
        self.greeting_ids = set()

    def saw(self, source, when):
        entry = self.coverage.setdefault(source, {"records": 0, "first": when, "last": when})
        entry["records"] += 1
        entry["first"], entry["last"] = min(when, entry["first"]), max(when, entry["last"])

    def sample(self, field, raw):
        value = number(raw)
        if value is not None:
            self.metrics[field].append(value)

    def start(self, source, mode, when, *, refresh=False):
        current = self.current.get(source)
        if refresh and current and current["mode"] == mode:
            self.counts["sessions"]["mode_refresh"] += 1
            return
        self.end(source, when, "next observed start")
        self.current[source] = {"source": source, "mode": mode, "start": when, "end": None, "end_evidence": None}

    def note_explore(self, key, when, *, avoidance=False):
        session = self.current.get("explorer")
        if session is None:
            return
        counts = session.setdefault("events", Counter())
        counts[key] += 1
        if avoidance:
            previous = session.get("last_avoidance")
            if previous is not None and 0 <= when - previous <= 8:
                self.counts["navigation"]["adjacent_avoids_within_8s"] += 1
            session["last_avoidance"] = when

    def end(self, source, when, evidence):
        session = self.current.pop(source, None)
        if session is not None:
            if when >= session["start"]:
                session.update(end=when, end_evidence=evidence)
            self.sessions.append(session)

    def finish(self, paths, zone):
        def display(stamp):
            return datetime.fromtimestamp(stamp, zone).isoformat(timespec="seconds") if stamp is not None else None

        sessions = sorted((*self.sessions, *self.current.values()), key=lambda row: row["start"])
        summary = defaultdict(Counter)
        for entry in sessions:
            summary[entry["source"]][entry["mode"]] += 1
        return {
            "coverage": {key: ({"status": "provided", **self.coverage[key],
                               "first": display(self.coverage[key]["first"]), "last": display(self.coverage[key]["last"])}
                              if key in self.coverage else {"status": "no matching records" if paths.get(key) else "not provided"})
                         for key in FILE_NAMES if key not in MARKER_NAMES},
            "deployed_markers": self.versions,
            "settings": self.settings,
            "session_counts": dict(summary),
            "recent_sessions": [{**{k: v for k, v in row.items() if k != "last_avoidance"},
                                 "start": display(row["start"]), "end": display(row["end"])}
                                for row in sessions[-12:]],
            "event_counts": dict(self.counts),
            "greeting_request_count": len(self.greeting_ids),
            "measurements": {name: {"n": len(items), "min": round(min(items), 3),
                                    "median": round(median(items), 3),
                                    "p95": round(sorted(items)[math.ceil(0.95 * len(items)) - 1], 3),
                                    "max": round(max(items), 3)}
                             for name, items in sorted(self.metrics.items()) if items},
        }


def explorer(report, at, message):
    counts = report.counts["navigation"]
    if message.startswith("explore started:"):
        report.start("explorer", "explore", at)
        if settings := EXPLORE_SETTINGS.match(message):
            keys = ("base_pwm", "floor", "steer", "max_turn_s", "boost", "boost_s",
                    "corridor", "motion_stall", "camera_early_cm", "camera_backup_cm")
            values = {key: number(value) if number(value) is not None else value
                      for key, value in zip(keys, settings.groups())}
            report.settings["last_explore_start"] = values
            report.current["explorer"]["logged_start_settings"] = values
    elif message.startswith("explore ended:"):
        report.end("explorer", at, "logged end")
        for marker, kind in (("recovery limit", "recovery_exhausted"), ("motion-safety", "control_unavailable")):
            if marker in message.lower():
                counts[kind] += 1
    elif message.startswith("explorer idle,"):
        report.end("explorer", at, "next startup")
    elif event := nav.ARC.match(message):
        counts["arc_" + event[2]] += 1
        report.note_explore("arc_" + event[2], at)
        report.sample("arc_range_cm", event[3])
    elif event := nav.AVOID.match(message):
        reason = "avoid_" + safe_label(event[1], ("camera", "floor", "sonar", "stall", "blind", "unverified"))
        counts[reason] += 1
        report.note_explore(reason, at, avoidance=True)
    elif event := PHASE.match(message):
        counts["phase_" + event[1] + "_" + safe_label(event[2], PHASE_OUTCOMES)] += 1
        report.sample("recovery_sonar_delta_cm", event[3])
    elif message.startswith("Explore recovery attempt "):
        counts["recovery_attempt"] += 1
        report.note_explore("recovery_attempt", at)
    elif message.startswith("Explore forward progress restored"):
        outcome = "recovery_confirmed" if message.endswith("(confirmed)") else "progress_without_verified_recovery"
        counts[outcome] += 1
        report.note_explore(outcome, at)
    elif "stationary under forward command" in message or message.startswith(("no movement for ", "no verified progress for ")):
        counts["suspected_stall"] += 1
    elif message.startswith("sonar missing or stale"):
        counts["sonar_missing_or_stale"] += 1
    elif message.startswith(("camera backup ", "floor backup ", "close sonar backup ")):
        counts["direct_backup"] += 1
    elif message.startswith("Explore recovery evidence phase="):
        row = payload(message.split(" ", 4)[-1])
        for key in ("stationary_s", "sonar_cm", "sonar_age_ms", "sonar_first_cm", "sonar_last_cm"):
            report.sample("phase_" + key, row.get(key))
        evidence = row.get("evidence")
        if isinstance(evidence, dict):
            for outcome in ("observed", "unknown", "stationary", "unconfirmed_command", "conflicting_sonar", "other_motion"):
                count = evidence.get(outcome)
                if type(count) is int and count >= 0:
                    counts["phase_samples_" + outcome] += count


def safety(report, at, message):
    counts = report.counts["safety"]
    if event := MODE.match(message):
        mode = safe_label(event[1], MODES)
        report.start("safety", mode, at, refresh=True)
        report.settings["last_mode_" + mode] = {"duration_s": int(event[2]), "cap_s": int(event[3])}
    elif message.startswith(("TRIP ", "run cap reached ", "motion-safety on ")):
        trip = message.lower()
        if "transport fault" in trip:
            event = "transport_trip"
        elif trip.startswith("trip estop"):
            event = "estop"
        elif trip.startswith("trip stop"):
            event = "stop"
        elif trip.startswith("trip heartbeat"):
            event = "heartbeat_trip"
        elif message.startswith("TRIP "):
            event = "other_trip"
        else:
            event = "mode_cap" if message.startswith("run cap") else "startup"
        counts[event] += 1
        report.end("safety", at, event)
    elif message.startswith(("heartbeat WARN", "heartbeat back", "heartbeat rejected")):
        counts["heartbeat_warning" if "WARN" in message else "heartbeat_restored" if "back" in message else "heartbeat_rejected"] += 1
    elif message.startswith(("TRANSPORT FAULT ", "TRANSPORT RECOVERED ", "drive tick:")):
        kind = "transport_fault" if "FAULT" in message else "transport_recovered" if "RECOVERED" in message else "drive_loop_error"
        counts[kind] += 1
        if re.search(r"serial|writ|read|input/output|disconnect", message, re.I) or kind == "transport_fault":
            counts["serial_fault_evidence"] += 1
    elif message.startswith("nano event "):
        counts["nano_" + safe_label(message.removeprefix("nano event "), ("WDSTOP", "SONARSTOP", "REARSTOP"))] += 1
    elif message.startswith("forward drive refused:"):
        counts["forward_refusal"] += 1
    elif message.startswith("arm id="):
        arm = re.search(r" owner=(\w+) mode=(\w+) .*? outcome=(\w+) rest=(\w+) elapsed_ms=(\d+)", message)
        if arm:
            outcomes = ("acknowledged", "requested", "interrupted", "avoidance", "timeout", "unconfirmed",
                        "manual_override", "deferred", "not_requested", "stopped", "superseded")
            report.counts["arms"]["owner_" + safe_label(arm[1], ("automatic", "manual", "rest"))] += 1
            report.counts["arms"]["outcome_" + safe_label(arm[3], outcomes)] += 1
            report.counts["arms"]["cleanup_" + safe_label(arm[4], outcomes)] += 1
            report.sample("arm_elapsed_ms", arm[5])
    elif message.startswith(("arm write failed", "arm rest write failed")):
        report.counts["arms"]["serial_or_ack_failure"] += 1


def sentry(report, at, message):
    if match := re.match(r"(explore jokes watcher|patrol watch|sentry|roast) started", message):
        modes = {"explore jokes watcher": "explore", "patrol watch": "patrol", "sentry": "sentry", "roast": "roast"}
        report.start("sentry", modes[match[1]], at)
    elif re.match(r"(explore jokes|patrol watch|sentry|roast) ended", message):
        report.end("sentry", at, "logged end")
    elif event := FACE.match(message):
        report.counts["face_quality"]["sample_" + event[3]] += 1
        report.counts["face_quality"]["faces_" + ("present" if int(event[1]) else "absent")] += 1
        for key, value in zip(("face_score", "frame_receipt_age_ms", "recognition_ms"), (event[2], event[4], event[5])):
            report.sample(key, value)
        row = payload(event[6])
        for metric in ("luma", "sharpness", "detector_score"):
            report.sample("face_" + metric, row.get(metric))
        box, frame = row.get("box_px"), row.get("frame_px")
        if isinstance(box, list) and isinstance(frame, list) and len(box) == len(frame) == 2:
            for axis, size, extent in zip(("width", "height"), box, frame):
                width, frame_size = number(size), number(extent)
                if width is not None and frame_size and frame_size > 0:
                    report.sample("face_box_" + axis + "_frac", width / frame_size)
        elif int(event[1]):
            report.counts["face_quality"]["box_unknown_on_face_sample"] += 1
        if "quality_unavailable" in row:
            report.counts["face_quality"]["quality_unavailable"] += 1
    elif event := GREETING.match(message):
        report.greeting_ids.add(message.split(" ", 2)[1])
        report.counts["greeting_outcomes"][safe_label(event[1], ADMISSIONS)] += 1
        report.counts["greeting_reasons"][safe_label(event[2], ADMISSION_REASONS)] += 1
    elif message.startswith("unknown face alert sent"):
        report.counts["face_quality"]["unknown_alert"] += 1
    elif message.startswith(("greet ", "roast ", "joke:", "explore joke:", "explore quip (")):
        if match := SPEECH_RESULT.search(message):
            label = "admitted" if match[1] == "True" else "not_admitted"
            report.counts["speech"][label] += 1
        elif message.startswith("greet ") and message.endswith((": True", ": False")):
            report.counts["speech"]["greeting_" + ("admitted" if message.endswith(": True") else "not_admitted")] += 1


def depth(report, _, message):
    if "dell timing ms " in message:
        for key, value in TIMING.findall(message):
            report.sample("dell_" + key + "_ms", value)
    elif "motion shadow:" in message:
        report.counts["camera"]["head_motion_samples"] += 1
        if "stall_suspect" in message:
            report.counts["camera"]["head_stall_suspected"] += 1


def brain(report, _, message):
    if "'route': 'llm'" in message:
        report.counts["conversation"]["llm_reply"] += 1
    elif "'route': 'memory'" in message:
        report.counts["conversation"]["memory_reply"] += 1
    elif "'route': 'tool'" in message:
        report.counts["conversation"]["tool_reply"] += 1
    elif "interaction dispatch unconfirmed" in message:
        report.counts["speech"]["dispatch_unconfirmed"] += 1
    elif "interaction unavailable" in message:
        report.counts["speech"]["admission_unavailable"] += 1


def assist(report, _, message):
    match = re.search(r"\b(?:assist[_ ]retry|retry outcome)[ =:]+(requested|allowed|suppressed)\b", message, re.I)
    if match:
        report.counts["assist"][match[1].lower()] += 1
    elif re.search(r"\bcontinue_conversation['\"]?\s*[:=]\s*(true|false)\b", message, re.I):
        report.counts["assist"]["continuation_flag_true" if re.search(r"[:=]\s*true\b", message, re.I)
                               else "continuation_flag_false"] += 1


def audio(report, _, message):
    match = re.search(r"audio gain (baseline|transition) (.+)$", message)
    if match:
        row = payload(match[2])
        report.counts["audio"]["gain_" + match[1]] += 1
        for group in ("sinks", "playback"):
            for device in dictionaries(row.get(group)):
                label = safe_label(device.get("device"), AUDIO_CLASSES)
                report.counts["audio"][group + "_" + label] += 1
                gains = device.get("gain")
                if isinstance(gains, list):
                    for channel in gains:
                        if isinstance(channel, list) and len(channel) == 2:
                            report.sample(group + "_" + label + "_percent", str(channel[0]).removesuffix("%"))
                            report.sample(group + "_" + label + "_db", str(channel[1]).removesuffix(" dB"))
        if isinstance(pcm := row.get("jabra_pcm"), dict):
            report.sample("jabra_pcm_percent", pcm.get("percent"))
            report.sample("jabra_pcm_db", pcm.get("db"))
    elif "audio gain diagnostic unavailable" in message:
        report.counts["audio"]["diagnostic_unavailable"] += 1


def floor(report, path, since, age_limit):
    counts = report.counts["camera"]
    latest_motion = None
    for at, row in json_records(path, since):
        if row is None:
            counts["invalid_floor_row"] += 1
            continue
        report.saw("floor", at)
        if row.get("mode") != "explore":
            latest_motion = None
            continue
        counts["explore_floor_rows"] += 1
        drive = row.get("drive")
        wheels = [number(wheel) for wheel in drive] if isinstance(drive, list) else []
        if len(wheels) != 2 or None in wheels:
            counts["wheel_command_unknown"] += 1
        elif any(wheels):
            counts["nonzero_wheel_command_sample"] += 1
        else:
            counts["zero_wheel_command_sample"] += 1
        distance = number(row.get("sonar_cm"))
        if distance is None or distance <= 0 or distance >= 999:
            counts["sonar_missing_or_no_echo"] += 1
        else:
            report.sample("front_sonar_cm", distance)
        dell = row.get("dell")
        ranges = dell.get("range_state") if isinstance(dell, dict) else None
        center = ranges.get("center") if isinstance(ranges, dict) else None
        counts["floor_center_" + safe_label(center, ("edge", "open", "occluded", "unknown"))] += 1
        motion = row.get("motion")
        if not isinstance(motion, dict):
            counts["motion_absent"] += 1
            continue
        age = number(motion.get("age_s"))
        report.sample("motion_age_s", age)
        if age is None or age < 0 or age > age_limit:
            counts["motion_age_unusable"] += 1
            continue
        sample = number(motion.get("sample"))
        if sample is None:
            counts["motion_sample_identity_unknown"] += 1
        if sample is not None and sample == latest_motion:
            counts["motion_duplicate"] += 1
            continue
        latest_motion = sample
        counts["motion_" + safe_label(motion.get("kind"), ("translation", "turning", "stationary", "unknown"))] += 1
        for key in ("tracks", "dt_s", "linear_cm_s", "yaw_deg_s"):
            report.sample("motion_" + key, motion.get(key))


def marker(path):
    if path is None:
        return None
    data = parse_deployed(path.read_text(errors="replace")[:1024])
    version = data.get("sha")
    if not version or not SHA.fullmatch(version):
        return None
    stamp = data.get("stamp")
    return {"sha": version, "deploy_stamp": stamp if stamp and DEPLOY_STAMP.fullmatch(stamp) else None}


def legacy_rows(path, zone, since):
    for at, message in log_entries(path, zone, since):
        when = datetime.fromtimestamp(at, zone)
        yield f"{when:%Y-%m-%d %H:%M:%S},{when.microsecond // 1000:03d} INFO {message}\n"


def analyze(paths, mac_zone, pi_zone, since=-math.inf, age_limit=1.0, motion_limit=0.9, settings_path=None):
    report = RunReport()
    parsers = {"explorer": explorer, "safety": safety, "sentry": sentry, "depth": depth,
               "brain": brain, "assist": assist, "audio": audio}
    for key, parse in parsers.items():
        zone = pi_zone if key in ("explorer", "safety", "audio") else mac_zone
        for at, message in log_entries(paths.get(key), zone, since):
            report.saw(key, at)
            parse(report, at, message)
    floor(report, paths.get("floor"), since, motion_limit)
    report.versions = {key: marker(paths.get(key)) for key in MARKER_NAMES}
    if settings_path:
        value = json.loads(settings_path.read_text())
        if isinstance(value, dict):
            report.settings["supplied_settings_snapshot"] = {
                key: value[key] if type(value[key]) is bool else number(value[key])
                for key in sorted(NUMERIC_HOST_SETTINGS & value.keys())
                if type(value[key]) is bool or number(value[key]) is not None
            }
    result = report.finish(paths, mac_zone)
    if paths.get("explorer") and paths.get("floor"):
        # Preserve the existing analyzer's spacing semantics and session boundaries.
        pi_rows = legacy_rows(paths["explorer"], pi_zone, since)
        dell_rows = (json.dumps(row) if row is not None else "invalid"
                     for _, row in json_records(paths["floor"], since))
        result["navigation_cadence"] = nav.summarize(pi_rows, dell_rows, pi_zone, age_limit)
    result["motion_age_limit_s"] = motion_limit
    result["limits"] = [
        "Input clocks are interpreted in their declared zones. Cross-host clock skew is unmeasured.",
        "Drive samples and actuator acknowledgements are command evidence. Camera motion is observational evidence.",
        "Acoustic playback and physical clearance need independent evidence. Speech admission alone cannot confirm playback.",
        "Counts reflect retained records. Missing captures, boundaries, and effective settings stay unknown.",
        "Version markers describe their recorded deployments. A log record is attributable to a build only when the time and deployment evidence align.",
    ]
    return result


def markdown(result):
    lines = ["# Meccanoid offline run report"]
    for title, key in (("Source coverage", "coverage"), ("Deployment markers", "deployed_markers"),
                       ("Effective settings evidence", "settings"), ("Operating sessions", "session_counts"),
                       ("Recent session boundaries", "recent_sessions"), ("Evidence counts", "event_counts"),
                       ("Measurements", "measurements"), ("Navigation cadence", "navigation_cadence")):
        if key not in result:
            continue
        lines.extend(("", "## " + title, ""))
        data = result[key]
        rows = data.items() if isinstance(data, dict) else enumerate(data, 1)
        for label, value in rows:
            lines.append(f"- **{label}** {json.dumps(value, ensure_ascii=False, sort_keys=True)}")
    lines.extend(("", f"Distinct greeting request IDs counted locally: {result['greeting_request_count']}",
                  "", "## Evidence limits", "", *("- " + note for note in result["limits"])))
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in FILE_NAMES:
        parser.add_argument("--" + name.replace("_", "-"), type=Path)
    parser.add_argument("--settings", type=Path, help="Optional local JSON snapshot of effective settings")
    parser.add_argument("--mac-timezone", default="America/Chicago")
    parser.add_argument("--pi-timezone", default="America/Chicago")
    parser.add_argument("--since", help="ISO date/time, interpreted in the Mac time zone if no offset is given")
    parser.add_argument("--limit-s", type=float, default=1.0, help="Recorded floor gap threshold")
    parser.add_argument("--motion-limit-s", type=float, default=0.9, help="Dell motion receipt-age threshold")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args()
    paths = {name: getattr(args, name) for name in FILE_NAMES}
    if not any(paths.values()):
        parser.error("provide at least one local input")
    if not all(math.isfinite(value) and value > 0 for value in (args.limit_s, args.motion_limit_s)):
        parser.error("age limits must be positive and finite")
    try:
        mac_zone, pi_zone = ZoneInfo(args.mac_timezone), ZoneInfo(args.pi_timezone)
        since = timestamp(args.since, mac_zone) if args.since else -math.inf
        result = analyze(paths, mac_zone, pi_zone, since, args.limit_s, args.motion_limit_s, args.settings)
    except (OSError, ValueError, KeyError, OverflowError) as error:
        parser.exit(2, f"Could not analyze a local input ({type(error).__name__}).\n")
    print(json.dumps(result, indent=2, sort_keys=True) if args.format == "json" else markdown(result))


if __name__ == "__main__":
    main()
