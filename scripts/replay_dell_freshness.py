#!/usr/bin/env python3
"""Replay ten minutes of Dell hint timing from deterministic inputs and optional local JSONL."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
import json
import math
from pathlib import Path
from statistics import median

DURATION = 600_000                 # all times in milliseconds
HINT_LIMIT = 1_000
EXPLORER_TIMEOUT = 300
EXPLORER_TICK = 200
DELL_PERIOD = 250
DECODE, INFERENCE, CLASSIFY = 8, 13, 6
NORMAL_OFFERS = tuple(range(0, DURATION, 340))

# (start, end) in seconds, with the same exposure schedule for every policy.
EPISODES = {
    "slow_state": (30, 38),
    "failed_state": (65, 80),
    "slow_log": (130, 140),
    "slow_overlay": (180, 197),
    "repeated_frames": (215, 222),
    "slow_camera": (255, 270),
    "missing_frames": (282, 288),
    "slow_explorer": (360, 372),
    "unknown_capture": (405, 413),
    "missing_updates": (465, 469),
}


def in_episode(name, when):
    start, end = EPISODES[name]
    return start * 1_000 <= when < end * 1_000


@dataclass(frozen=True)
class Frame:
    seq: int
    ready: int
    capture: int | None


@dataclass(frozen=True)
class Offer:
    time: int
    frame: Frame | None


@dataclass(frozen=True)
class Hint:
    frame: Frame
    receipt: int
    inferred: int
    classified: int
    published: int


def historical_offers(lines):
    """Keep the last ten minutes of within-Explore timestamp spacing, compressing breaks."""
    offsets = [0]
    last = None
    for line in lines:
        row = json.loads(line)
        stamp = round(row["ts"] * 1_000) if row.get("mode") == "explore" else None
        if stamp is not None and last is not None and 0 < stamp - last <= 3_000:
            offsets.append(offsets[-1] + stamp - last)
        last = stamp
    if offsets[-1] < DURATION:
        raise ValueError("need at least ten minutes of eligible Explore intervals in the input")
    end = offsets[-1]
    start = end - DURATION
    # Integer time offsets preserve the source spacing without retaining its dates.
    return [offset - start for offset in offsets if start <= offset < end]


def camera_offers(offsets, stress):
    """The virtual snapshot source keeps the latest offer, including misses and repeats."""
    last = None
    for seq, when in enumerate(offsets):
        if stress and 300_000 <= when < 310_000:
            continue
        if stress and in_episode("missing_frames", when):
            yield Offer(when, None)
            continue
        if not (stress and in_episode("repeated_frames", when) and last is not None):
            capture = None if stress and in_episode("unknown_capture", when) else when - 40
            last = Frame(seq, when, capture)
        yield Offer(when, last)


class DiagnosticSlot:
    """Timing model of one running diagnostic and one replaceable pending item."""

    def __init__(self):
        self.busy_until = 0
        self.pending = None
        self.coalesced = 0

    def submit(self, now, duration):
        if self.pending is not None and now >= self.busy_until:
            self.busy_until += self.pending
            self.pending = None
        if now >= self.busy_until:
            self.busy_until = now + duration
        else:
            self.coalesced += self.pending is not None
            self.pending = duration


def produce(offers, start, end, warmup, policy, stress, counts):
    """Run one active span. A/B do the same synchronous work, with different publish points."""
    times = [offer.time for offer in offers]
    next_at = start + warmup
    next_overlay = start
    last_seq = -1
    slot = DiagnosticSlot()
    hints = []
    index = 0
    while index < len(offers):
        request = max(next_at, times[index])
        if request >= end:
            break
        latest = bisect_right(times, request) - 1
        counts["superseded_offers"] += latest - index
        index = latest + 1
        frame = offers[latest].frame
        next_at = request + DELL_PERIOD
        if frame is None:
            counts["missing_samples"] += 1
            next_at = request + 2_000 + 1_000  # snapshot timeout and worker retry pause
            continue
        retrieval = 24
        if stress and in_episode("slow_camera", request):
            retrieval = 750 if request < 265_000 else 1_100
        receipt = request + retrieval
        if frame.seq <= last_seq:
            counts["duplicates_ignored"] += 1
            next_at = max(next_at, receipt)
            continue
        last_seq = frame.seq
        inferred = receipt + DECODE + INFERENCE
        classified = inferred + CLASSIFY

        state_ms, log_ms = 45, 5
        if stress and in_episode("slow_state", request):
            state_ms = 850
        if stress and in_episode("failed_state", request):
            state_ms = 1_500
            counts["state_timeouts_scheduled"] += 1
        if stress and in_episode("slow_log", request):
            log_ms = 1_100
        diagnostics = state_ms + log_ms
        if classified >= next_overlay:
            overlay_ms, disk_ms = (900, 500) if stress and in_episode("slow_overlay", request) else (35, 20)
            diagnostics += overlay_ms + disk_ms
            next_overlay = classified + 3_000

        published = classified + diagnostics if policy == "A" else classified
        if published >= end:
            break
        if stress and in_episode("missing_updates", request):
            counts["missing_updates"] += 1
        else:
            hints.append(Hint(frame, receipt, inferred, classified, published))
        if policy == "C":
            slot.submit(classified, diagnostics)
            next_at = max(next_at, classified)
        else:
            next_at = max(next_at, classified + diagnostics)
    counts["diagnostics_coalesced"] += slot.coalesced
    return hints


def explorer_reads(hints, start, end, stress):
    """Return classification and observation age for each simulated forward-loop request."""
    published = [hint.published for hint in hints]
    request = start
    while request < end:
        delay = 22
        if stress and in_episode("slow_explorer", request):
            delay = 350 if request < 366_000 else 250
        finished = request + min(delay, EXPLORER_TIMEOUT)
        if finished >= end:
            break
        server_read = request + delay // 2
        index = bisect_right(published, server_read) - 1
        if delay > EXPLORER_TIMEOUT:
            yield request, "timeout", None, False
        elif index < 0:
            yield request, "no_hint", None, False
        else:
            hint = hints[index]
            legacy_pass = server_read - hint.classified + delay <= HINT_LIMIT
            if hint.frame.capture is None:
                yield request, "unknown_capture", None, legacy_pass
            else:
                state = "usable" if server_read - hint.frame.capture + delay <= HINT_LIMIT else "stale"
                yield request, state, finished - hint.frame.capture, legacy_pass
        request = finished + EXPLORER_TICK


def timing(values):
    if not values:
        return {"median": None, "p95": None, "max": None}
    values = sorted(values)
    return {"median": median(values), "p95": values[math.ceil(0.95 * len(values)) - 1], "max": values[-1]}


def replay(offsets, policy, stress):
    offers = list(camera_offers(offsets, stress))
    spans = ((0, 300_000, 500), (310_000, DURATION, 1_700)) if stress else ((0, DURATION, 0),)
    counts = Counter(missing_samples=0, duplicates_ignored=0, superseded_offers=0,
                     state_timeouts_scheduled=0, diagnostics_coalesced=0, missing_updates=0)
    gaps, reads, first, published = [], [], [], []
    for start, end, warmup in spans:
        span_offers = [offer for offer in offers if start <= offer.time < end]
        hints = produce(span_offers, start, end, warmup, policy, stress, counts)
        span_reads = list(explorer_reads(hints, start, end, stress))
        reads.extend(span_reads)
        published.extend(hints)
        first.append({
            "first_publish_ms": hints[0].published - start if hints else None,
            "first_usable_read_start_ms": next((t - start for t, state, _, _ in span_reads if state == "usable"), None),
        })
        gaps.extend(b.published - a.published for a, b in zip(hints, hints[1:]))
    statuses = Counter(state for _, state, _, _ in reads)
    return {
        "counts": counts,
        "published_hints": len(published),
        "published_stage_ms": {
            "jpeg_ready_to_receipt": timing([h.receipt - h.frame.ready for h in published]),
            "receipt_through_inference": timing([h.inferred - h.receipt for h in published]),
            "inference_to_classification": timing([h.classified - h.inferred for h in published]),
            "classification_to_publication": timing([h.published - h.classified for h in published]),
        },
        "publication_intervals": len(gaps),
        "publication_gap_ms": timing(gaps),
        "gaps_over_one_second": sum(gap > HINT_LIMIT for gap in gaps),
        "reads": statuses,
        "usable_pct": round(100 * statuses["usable"] / len(reads), 2),
        "completion_timestamp_pass_pct": round(100 * sum(legacy for _, _, _, legacy in reads) / len(reads), 2),
        "usable_observation_age_ms": timing([age for _, state, age, _ in reads if state == "usable"]),
        "first_after_activation": first,
        "episode_usable": {
            name: [sum(state == "usable" for _, state, _, _ in matching), len(matching)]
            for name in EPISODES
            if (matching := [read for read in reads if stress and in_episode(name, read[0])])
        },
    }


def compare(offsets, stress):
    results = {policy: replay(offsets, policy, stress) for policy in ("A", "B")}
    # Try decoupling only when a diagnostic episode still loses usable reads under B.
    if stress and any(
        usable < total for name, (usable, total) in results["B"]["episode_usable"].items()
        if name in ("slow_state", "failed_state", "slow_log", "slow_overlay")
    ):
        results["C"] = replay(offsets, "C", stress)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dell-jsonl", type=Path, help="optional local Dell diagnostic recording")
    args = parser.parse_args()
    result = {"nominal": compare(NORMAL_OFFERS, False), "synthetic_stress": compare(NORMAL_OFFERS, True)}
    if args.dell_jsonl:
        try:
            with args.dell_jsonl.open() as recording:
                offsets = historical_offers(recording)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            parser.error(str(exc))
        result["historical_cadence"] = {
            "offer_gap_ms": timing([b - a for a, b in zip(offsets, offsets[1:])]),
            "offer_gaps_over_one_second": sum(b - a > HINT_LIMIT for a, b in zip(offsets, offsets[1:])),
            "offers": len(offsets),
            "cadence_only": compare(offsets, False),
            "with_synthetic_stress": compare(offsets, True),
        }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
