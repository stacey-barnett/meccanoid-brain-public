#!/usr/bin/env python3
"""Replay local recovery evidence as aggregates, without replaying actuator actions."""
import argparse
from collections import Counter
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from analyze_runs import analyze, number, timestamp


PHASE_OUTCOMES = ("observed", "unverified", "stationary_under_command", "command_unconfirmed",
                  "conflicting_hazards", "interrupted")
TERMINATIONS = ("verified_recovery", "progress_only", "exhausted", "interrupted", "control_unavailable", "superseded")
OBSERVATIONS = ("observed", "unknown", "stationary", "unconfirmed_command", "conflicting_sonar", "other_motion", "duplicate")
SONAR = ("valid", "no_echo", "stale", "unknown")


def replay(records, *, motion_limit=0.9):
    attempts, boundaries, open_attempts = {}, {}, {}
    reported, classified, phase_counts, samples, integrity = (Counter() for _ in range(5))
    for source in records:
        for line in source:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                integrity["malformed"] += 1
                continue
            if not isinstance(row, dict) or row.get("schema") != 1:
                integrity["unsupported"] += 1
                continue
            session, ident, seq = row.get("session"), row.get("attempt"), row.get("seq")
            if (not isinstance(session, str) or not session or type(seq) is not int or seq < 1
                    or (ident is not None and (not isinstance(ident, str) or not ident))):
                integrity["malformed"] += 1
                continue
            previous = boundaries.get(session)
            if previous is not None and seq <= previous:
                integrity["duplicate_or_reordered"] += 1
                continue
            gap = previous is not None and seq != previous + 1
            if gap:
                integrity["missing_records"] += seq - previous - 1
                for active in open_attempts.get(session, ()):
                    attempts[(session, active)]["gap"] = True
            boundaries[session] = seq
            kind = row.get("kind")
            if kind == "session_end":
                for active in open_attempts.pop(session, ()):
                    attempts[(session, active)]["boundary"] = True
                continue
            if ident is None:
                continue
            attempt = attempts.setdefault((session, ident), {"phases": [], "start": False, "gap": False,
                                                             "boundary": False, "outcome": None})
            active = open_attempts.setdefault(session, set())
            if attempt["outcome"] is None:
                active.add(ident)
            if gap:
                attempt["gap"] = True
            if kind == "attempt_start":
                attempt["start"] = True
            elif kind == "observation":
                _observe(row, motion_limit, samples)
            elif kind == "phase_end":
                outcome = row.get("outcome")
                if outcome in PHASE_OUTCOMES:
                    attempt["phases"].append(outcome)
                    phase_counts[outcome] += 1
            elif kind == "attempt_end":
                outcome = row.get("outcome")
                attempt["outcome"] = outcome if outcome in TERMINATIONS else "unknown"
                active.discard(ident)
    for attempt in attempts.values():
        outcome = attempt["outcome"] or "missing_end"
        reported[outcome] += 1
        if attempt["boundary"]:
            classified["crossed_session_boundary"] += 1
        elif not attempt["start"] or attempt["gap"] or outcome == "missing_end":
            classified["incomplete"] += 1
        elif outcome == "verified_recovery" and (not attempt["phases"] or any(
                phase != "observed" for phase in attempt["phases"])):
            classified["unknown"] += 1
        else:
            classified[outcome] += 1
    return {"sessions_with_records": len(boundaries), "attempts_seen": len(attempts), "reported_outcomes": reported,
            "classified_outcomes": classified, "maneuver_outcomes": phase_counts, "observation_counts": samples,
            "integrity": integrity, "motion_receipt_age_limit_s": motion_limit}


def _observe(row, motion_limit, samples):
    for field in ("requested", "acknowledged", "legacy_wheel_command"):
        pair = row.get(field)
        if isinstance(pair, list) and len(pair) == 2 and all(number(wheel) is not None for wheel in pair):
            samples[field + "_samples"] += 1
        elif field == "acknowledged":
            samples["acknowledgement_unknown"] += 1
    age = number(row.get("motion_age_s"))
    if age is None or age < 0 or row.get("motion_sample") is None:
        samples["motion_age_or_identity_unknown"] += 1
    elif age > motion_limit:
        samples["stale_motion"] += 1
    else:
        kind = row.get("motion_kind")
        samples["fresh_" + (kind if kind in ("translation", "turning", "stationary") else "unknown_motion")] += 1
    evidence = row.get("evidence")
    if evidence in OBSERVATIONS:
        samples["evidence_" + evidence] += 1
    sonar = row.get("sonar_status")
    if sonar in SONAR:
        samples["sonar_" + sonar] += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("traces", nargs="*", type=Path, help="Rotated trace first, then current JSONL trace")
    parser.add_argument("--legacy-explorer", type=Path, help="Aggregate an older Explorer log without inventing trace linkage")
    parser.add_argument("--since", help="Optional ISO time for legacy Explorer input")
    parser.add_argument("--timezone", default="America/Chicago")
    args = parser.parse_args()
    if not args.traces and args.legacy_explorer is None:
        parser.error("provide trace files or a legacy Explorer log")
    result = {}
    if args.traces:
        def lines(path):
            with path.open(errors="replace") as source:
                yield from source
        result["trace"] = replay(lines(path) for path in args.traces)
    if args.legacy_explorer:
        zone = ZoneInfo(args.timezone)
        options = {"since": timestamp(args.since, zone)} if args.since else {}
        legacy = analyze({"explorer": args.legacy_explorer}, zone, zone, **options)
        result["legacy"] = {"sessions": legacy["session_counts"].get("explorer", {}),
                            "navigation": legacy["event_counts"].get("navigation", {}),
                            "per_attempt_linkage": "unavailable"}
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
