"""Replay synthetic or sanitized Stage A JSONL fixtures to standard output."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from .coordinator import PERSONALITIES
from .shadow import Shadow


DEMO = Path(__file__).resolve().parents[1] / "examples" / "social_shadow_stage_a.jsonl"
MAX_CYCLE_CHARS = 1_048_576


def replay(stream, write, *, personality="balanced", seed=0):
    shadow = Shadow(write, personality=personality, seed=seed)
    for number, line in enumerate(iter(lambda: stream.readline(MAX_CYCLE_CHARS + 1), ""), 1):
        if len(line) > MAX_CYCLE_CHARS:
            raise ValueError(f"line {number}: read cycle is too large")
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except (ValueError, RecursionError):
            raise ValueError(f"line {number}: invalid JSON read cycle") from None
        try:
            shadow.cycle(raw)
        except ValueError as error:
            raise ValueError(f"line {number}: {error}") from None
    if not shadow.started:
        raise ValueError("fixture has no read cycles")
    shadow.finish()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", choices=("-",), help="read a sanitized fixture from stdin")
    parser.add_argument("--personality", choices=PERSONALITIES, default="balanced")
    parser.add_argument("--seed", type=int, default=0)
    options = parser.parse_args(argv)
    if os.environ.get("SOCIAL_SHADOW") != "1":
        parser.error("set SOCIAL_SHADOW=1 to run the offline replay")

    def write(row):
        print(json.dumps(row, sort_keys=True, allow_nan=False))

    try:
        if options.input == "-":
            replay(sys.stdin, write, personality=options.personality, seed=options.seed)
        else:
            with DEMO.open(encoding="utf-8") as stream:
                replay(stream, write, personality=options.personality, seed=options.seed)
    except (OSError, UnicodeError):
        parser.error("cannot read the offline fixture")
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
