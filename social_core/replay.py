"""Replay synthetic JSON Lines events without audio, hardware or network access."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from itertools import groupby
import json
from pathlib import Path
import sys

from .coordinator import PERSONALITIES, SocialCoordinator
from .events import Event
from .speech import SpeakerState, SpeakerStatus, SpeechDirector


DEMO = Path(__file__).resolve().parents[1] / "examples" / "social_core_demo.jsonl"


@dataclass
class ReplayClock:
    now: float = 0

    def __call__(self):
        return self.now


class FakeSpeaker:
    def __init__(self, clock, *, duration_s=2, external=SpeakerState.UNKNOWN):
        self.clock = clock
        self.duration_s = duration_s
        self.external = external
        self._ends_at = 0
        self._sequence = 0

    def state(self):
        if self.external is not SpeakerState.IDLE:
            return SpeakerStatus(self.external)
        if self.clock() < self._ends_at:
            return SpeakerStatus(SpeakerState.BUSY, f"fake:{self._sequence}")
        return SpeakerStatus(SpeakerState.IDLE)

    def start(self, request):
        if self.state().state is not SpeakerState.IDLE:
            return None
        self._sequence += 1
        self._ends_at = self.clock() + self.duration_s
        return f"fake:{self._sequence}"

    def cancel(self, playback_id):
        if not playback_id or self.state().playback_id != playback_id:
            return False
        self._ends_at = self.clock()
        return True


def load_events(lines):
    events = []
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            event = Event.parse(json.loads(line))
            if events and event.at < events[-1].at:
                raise ValueError("events must be in chronological order")
        except ValueError as error:
            raise ValueError(f"line {line_number}: {error}") from error
        events.append(event)
    if not events:
        raise ValueError("scenario has no events")
    return events


def _write_speech(write, updates):
    for update in updates:
        item = update.request
        write(f"    speech {update.action} [{item.priority.name.lower()}] "
              f"{item.source}/{item.event_id}: {item.text!r} ({update.reason})")


def replay(events, *, personality="balanced", seed=0, write=print):
    profile = PERSONALITIES[personality]
    clock = ReplayClock()
    speaker = FakeSpeaker(clock)
    director = SpeechDirector(clock, speaker, min_silence_s=profile.min_silence_s,
                              spontaneous_interval_s=profile.spontaneous_interval_s)
    coordinator = SocialCoordinator(director, profile, seed=seed)
    write(f"Meccanoid social replay | personality={personality} seed={seed}")
    for now, batch in groupby(events, key=lambda event: event.at):
        clock.now = now
        for event in batch:
            write(f"{now:07.3f}s {event.kind} {event.source}/{event.event_id} "
                  + json.dumps(event.data, sort_keys=True))
            decision = coordinator.handle(event)
            speaker_updates = []
            if decision.action == "update speaker":
                speaker.external = SpeakerState(event.data["state"])
                speaker_updates = director.speaker_changed()
            context = coordinator.context()
            status = speaker.state()
            context["speaker"] = status.state.value
            if status.state is SpeakerState.BUSY:
                context["speaker_owner"] = "social_core" if status.playback_id else "external"
            context["queued"] = len(director.pending)
            write("    context " + json.dumps(context, sort_keys=True))
            write(f"    decision {decision.action} ({decision.reason})")
            _write_speech(write, decision.speech)
            _write_speech(write, speaker_updates)
        _write_speech(write, coordinator.tick())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", nargs="?", default=str(DEMO), help="JSONL file, or - for stdin")
    parser.add_argument("--personality", choices=PERSONALITIES, default="balanced")
    parser.add_argument("--seed", type=int, default=0)
    options = parser.parse_args(argv)
    try:
        if options.scenario == "-":
            events = load_events(sys.stdin)
        else:
            with open(options.scenario, encoding="utf-8") as stream:
                events = load_events(stream)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    replay(events, personality=options.personality, seed=options.seed)


if __name__ == "__main__":
    main()
