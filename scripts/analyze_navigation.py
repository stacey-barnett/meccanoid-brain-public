#!/usr/bin/env python3
"""Summarize local Explorer and Dell floor recordings without contacting the robot."""

import argparse
from bisect import bisect_right
from collections import Counter
from datetime import datetime
import json
import math
from pathlib import Path
import re
from statistics import median
from zoneinfo import ZoneInfo


ARC = re.compile(r"arc start (left|right) \((camera|floor|sonar), (\d+|none) cm\)")
AVOID = re.compile(r"obstacle \(sonar .*?, reason (\w+)\): avoiding")
LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) \w+ (.*)$")


def explorer_sessions(lines, timezone):
    """Read Dell sessions bounded by an explicit end or the next startup."""
    current = None
    sessions = []
    for line in lines:
        match = LOG_LINE.match(line.lstrip("\0"))
        if not match:
            continue
        stamp, message = match.groups()
        time = datetime.fromisoformat(stamp.replace(",", ".")).replace(tzinfo=timezone).timestamp()
        if message.startswith(("explore started:", "explorer idle,", "explore ended:")):
            if current and time >= current["start"]:
                if message.startswith("explore ended:"):
                    current.update(end=time, ended="explicit")
                    sessions.append(current)
                elif message.startswith("explorer idle,"):
                    current.update(end=time, ended="next startup")
                    sessions.append(current)
            current = None
            if message.startswith("explore started:") and "(dell cam)" in message:
                current = {"start": time, "arcs": [], "recoveries": Counter()}
        elif current:
            if arc := ARC.match(message):
                side, cue, cm = arc.groups()
                current["arcs"].append((time, side, cue, None if cm == "none" else int(cm)))
            if avoid := AVOID.match(message):
                current["recoveries"][avoid[1]] += 1
    return sorted(sessions, key=lambda session: session["start"])


def forward(row):
    drive = row.get("drive")
    return (
        isinstance(drive, list) and len(drive) == 2
        and all(isinstance(wheel, (int, float)) and wheel > 0 for wheel in drive)
    )


def floor_samples(lines, sessions, limit_s):
    starts = [session["start"] for session in sessions]
    samples, gaps, forward_gaps, broken = Counter(), [], [], 0
    previous = None
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            stamp = row["ts"]
            if not math.isfinite(stamp):
                raise ValueError("invalid timestamp")
        except (ValueError, KeyError, TypeError):
            broken += 1
            previous = None
            continue
        index = bisect_right(starts, stamp) - 1
        if row.get("mode") != "explore" or index < 0 or stamp > sessions[index]["end"]:
            previous = None
            continue
        samples[index] += 1
        if previous and previous[0] == index:
            gap = round(stamp - previous[1], 3)
            if gap > 0:
                gaps.append((index, gap))
                if forward(previous[2]) and forward(row):
                    forward_gaps.append(gap)
            else:
                broken += 1
        previous = (index, stamp, row)

    late = [(index, gap) for index, gap in gaps if gap > limit_s]
    values = sorted(gap for _, gap in gaps)
    return {
        "recorded_explore_rows": sum(samples.values()),
        "sessions_with_rows": len(samples),
        "intervals": len(values),
        "median_s": median(values) if values else None,
        "p95_s": values[math.ceil(0.95 * len(values)) - 1] if values else None,
        "max_s": max(values, default=None),
        "intervals_over_limit": len(late),
        "sessions_with_intervals_over_limit": len({index for index, _ in late}),
        "seconds_over_limit": round(sum(gap - limit_s for _, gap in late), 3),
        "forward_at_both_endpoints": len(forward_gaps),
        "forward_at_both_endpoints_over_limit": sum(gap > limit_s for gap in forward_gaps),
        "invalid_rows_or_intervals": broken,
    }


def summarize(explorer, floor, timezone, limit_s):
    sessions = explorer_sessions(explorer, timezone)
    counts, recovery, reversals, ranges = Counter(), Counter(), Counter(), {}
    for session in sessions:
        recovery.update(session["recoveries"])
        previous = None
        for stamp, side, cue, cm in session["arcs"]:
            counts[cue] += 1
            if cm is not None:
                ranges.setdefault(cue, []).append(cm)
            if previous and stamp - previous[0] <= 2 and side != previous[1]:
                reversals[f"{previous[2]} to {cue}"] += 1
            previous = (stamp, side, cue)
    return {
        "bounded_dell_explore_sessions": Counter(session["ended"] for session in sessions),
        "floor_hint_limit_s": limit_s,
        "floor_recording": floor_samples(floor, sessions, limit_s),
        "arc_starts": counts,
        "arc_start_reported_cm": {
            cue: {"min": min(cm), "median": median(cm), "max": max(cm)}
            for cue, cm in ranges.items()
        },
        "opposite_adjacent_arc_starts_within_2s": reversals,
        "logged_recoveries": recovery,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--explorer", type=Path, required=True, help="Copy of Pi explorer.log")
    parser.add_argument("--floor", type=Path, required=True, help="Mac dell_floor.jsonl")
    parser.add_argument("--timezone", default="America/Chicago", help="Pi explorer log time zone")
    parser.add_argument("--limit-s", type=float, default=1.0, help="Pi hint age limit in seconds")
    args = parser.parse_args()
    if not math.isfinite(args.limit_s) or args.limit_s <= 0:
        parser.error("--limit-s must be positive and finite")
    with args.explorer.open(errors="replace") as explorer, args.floor.open() as floor:
        print(json.dumps(summarize(explorer, floor, ZoneInfo(args.timezone), args.limit_s), indent=2))


if __name__ == "__main__":
    main()
