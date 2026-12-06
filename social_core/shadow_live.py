"""Manually observe Sentry greetings with the Stage A evaluator and fake speaker."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import Future
from dataclasses import dataclass
from http.client import HTTPException
import json
from logging.handlers import RotatingFileHandler
import logging
import os
from pathlib import Path
from threading import Thread
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from .coordinator import PERSONALITIES
from .shadow import MAX_GAP_S, QUEUE_CAPACITY, Shadow
from .shadow_adapters import (MAX_RECORD_CHARS, PLAYER_BUSY, PLAYER_IDLE, SATELLITE_ACTIVE,
                              parse_mode)


PLAYER = "media_player.barnett_pi5_voice_media_player"
SATELLITE = "assist_satellite.barnett_pi5_voice_assist_satellite"
PLAYER_PATH = f"/api/states/{PLAYER}"
SATELLITE_PATH = f"/api/states/{SATELLITE}"
RUNTIME = Path.home() / "meccanoid-brain-v2"
STATE_URL = os.environ.get("SAFETY_STATE_URL", "http://meccy-pi.local:8780/state")
HA_URL = os.environ.get("HA_URL", "http://homeassistant.local:8123")
MODE_FIELDS = ("mode", "state", "run_s_left", "last_trip_reason")
POLL_PERIOD_S = HTTP_TIMEOUT_S = 1.0
TAIL_PERIOD_S = 0.25
MAX_MINUTES = 60
MATCH_S = 10.0
MAX_HTTP_BYTES = 64 * 1024
MAX_LINE_BYTES = MAX_RECORD_CHARS * 4
MAX_TAIL_BYTES = 1024 * 1024
TRACE_BYTES = 5_000_000
TRACE_BACKUPS = 3
TRACE_AGE_S = 7 * 24 * 60 * 60
UNKNOWN_VOICE = ("unknown", None, None)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_json(url, token, *, opener=None):
    allowed_paths = ("/state",) if token is None else (PLAYER_PATH, SATELLITE_PATH)
    path = urlsplit(url).path
    if path not in allowed_paths:
        raise ValueError("invalid read endpoint")
    url = _origin(url, path)
    if opener is None:
        opener = build_opener(ProxyHandler({}), NoRedirect())
    headers = {"Accept": "application/json", "Cache-Control": "no-cache"}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    request = Request(url, headers=headers, method="GET")
    with opener.open(request, timeout=HTTP_TIMEOUT_S) as response:
        data = response.read(MAX_HTTP_BYTES + 1)
        if len(data) > MAX_HTTP_BYTES or int(response.headers.get("Age", "0")) != 0:
            return None
        return json.loads(data)


def _mode_sample(raw):
    parse_mode(raw)
    return {key: raw[key] for key in MODE_FIELDS}


def _entity_state(raw, entity, recognized):
    if isinstance(raw, dict) and raw.get("entity_id") == entity and raw.get("state") in recognized:
        return raw["state"]
    return None


class Poll:
    """Sample one endpoint without waiting on its worker in the tail loop."""

    def __init__(self, url, token, decode, get, clock):
        self.url, self.token, self.decode = url, token, decode
        self.get, self.clock = get, clock
        self.pending = None
        self.waiting = False
        self.next_at = 0.0
        self.deadline = 0.0
        self.failures = 0

    def _start(self, now):
        pending = self.pending = Future()
        deadline = self.deadline = now + HTTP_TIMEOUT_S
        self.waiting = True
        self.next_at = now + POLL_PERIOD_S

        def fetch():
            started = self.clock()
            value = None
            if started < deadline:
                try:
                    value = self.decode(self.get(self.url, self.token))
                except (OSError, HTTPException, ValueError, RecursionError):
                    pass
            pending.set_result((started, self.clock(), value))

        # A socket timeout alone doesn't bound DNS or a slow trickle of bytes.
        # Ignore late results and let shutdown proceed even if a GET is still stuck.
        Thread(target=fetch, daemon=True).start()

    def _fail(self, now):
        self.failures += 1
        self.next_at = max(self.next_at, now + POLL_PERIOD_S)
        if self.failures >= 3:
            self.next_at = now + 5.0
        return "failed", None

    def update(self):
        now = self.clock()
        if not self.waiting:
            if now < self.next_at:
                return None
            if self.pending is not None and not self.pending.done():
                return self._fail(now)
            if self.pending is not None:
                started, _, _ = self.pending.result()
                if now < started + POLL_PERIOD_S:
                    self.next_at = started + POLL_PERIOD_S
                    return None
            self._start(now)

        if self.pending.done():
            _, received, value = self.pending.result()
            self.waiting = False
            if received <= self.deadline and value is not None:
                self.failures = 0
                return "normal", (received, value)
            return self._fail(now)
        if now >= self.deadline:
            self.waiting = False
            return self._fail(now)
        return None


class Read:
    def __init__(self, producer):
        self.producer = producer
        self.boot = str(uuid4())
        self.seq = 0

    def cycle(self, status="normal", records=()):
        items = []
        for record in records:
            self.seq += 1
            items.append(dict(record, seq=self.seq))
        return dict(producer=self.producer, boot=self.boot, status=status, records=items)


class SentryTail:
    """Read appended complete lines, bounded by bytes and by Stage A queue size."""

    ANCHOR_BYTES = 64

    def __init__(self, path, clock):
        self.path, self.clock = path, clock
        self.identity = None
        self.offset = 0
        self.anchor = b""
        self.discard_fragment = False
        self.last_scan = None
        self.fragment = None

    def _anchor_at(self, stream):
        size = min(self.offset, self.ANCHOR_BYTES)
        stream.seek(self.offset - size)
        return stream.read(size)

    def _skip_existing(self, stream):
        self.offset = stream.seek(0, os.SEEK_END)
        self.anchor = self._anchor_at(stream)
        self.discard_fragment = bool(self.anchor and not self.anchor.endswith(b"\n"))
        self.fragment = None

    def scan(self):
        started = self.clock()
        before = self.last_scan
        self.last_scan = started
        try:
            with self.path.open("rb") as stream:
                stat = os.fstat(stream.fileno())
                identity = (stat.st_dev, stat.st_ino)
                if identity != self.identity:
                    status = "startup" if self.identity is None else "rotated"
                    self.identity = identity
                    self._skip_existing(stream)
                    return status, ()
                if stat.st_size < self.offset or self._anchor_at(stream) != self.anchor:
                    self._skip_existing(stream)
                    return "truncated", ()

                # Leave an incomplete line unread. Its age bound starts at the last
                # scan at which the first byte could not yet have been present.
                data = stream.read(MAX_TAIL_BYTES + 1)
                if len(data) > MAX_TAIL_BYTES:
                    self._skip_existing(stream)
                    return "overflow", ()
                end = data.rfind(b"\n") + 1
                self.offset += end
                self.anchor = self._anchor_at(stream)
                lines = data[:end].split(b"\n", QUEUE_CAPACITY + 1) if end else []
                if lines:
                    lines.pop()  # Empty suffix, or unprocessed remainder after the cap.
                if len(lines) > QUEUE_CAPACITY:
                    self._skip_existing(stream)
                    return "overflow", ()
                first_since = self.fragment[0] if self.fragment else before
                if end or not data or self.fragment is None:
                    self.fragment = (before,) if end < len(data) else None
                ages = [first_since, *([before] * (len(lines) - 1))] if lines else []
                if self.discard_fragment and lines:
                    lines.pop(0)
                    ages.pop(0)
                    self.discard_fragment = False
                return "normal", list(zip(lines, ages))
        except OSError:
            self.last_scan = None
            self.fragment = (None,)
            return "failed", ()


@dataclass
class Recognition:
    row: dict
    voice: tuple
    dispatched: bool = False
    decision: str = ""
    attempts: int = 0
    attempt: dict | None = None
    ambiguous: bool = False
    mode_invalidated: bool = False


class Report:
    """Keep only open comparison windows and aggregate the rest."""

    def __init__(self, trace, console):
        self.trace, self.console = trace, console
        self.open = {}
        self.counts = Counter()
        self.coverage = {}
        self.voice = UNKNOWN_VOICE
        self.last_uncertain_session = None

    def write(self, row):
        self.trace(row)
        record, kind = row["record"], row.get("kind")
        if record == "health":
            reason = row["reason"]
            if row.get("producer") == "sentry" or reason == "queue_overflow":
                for item in self.open.values():
                    item.ambiguous = True
            if reason == "mode_session_invalid":
                for item in self.open.values():
                    if (item.row["mode_session"] == row["mode_session"]
                            and row["at"] - item.row["received_at"] <= MATCH_S):
                        item.mode_invalidated = True
            if reason in ("duplicate_sequence", "out_of_order_sequence", "queue_overflow",
                          "mode_session_invalid", "tail_overflow"):
                self.counts[reason] += 1
        elif record == "coverage":
            self.coverage[row["producer"]] = row["visibility"]
        elif record == "event" and kind == "ha_activity":
            self.voice = UNKNOWN_VOICE
            if row["freshness"] == "fresh":
                self.voice = (row["speaker"], row["listening"], row["conversation"])
            if None in self.voice or self.voice[0] == "unknown":
                self.counts["ha_context_unknown"] += 1
        elif record == "event" and kind == "mode_sample":
            if row["certainty"] == "uncertain" and row["mode_session"] != self.last_uncertain_session:
                self.last_uncertain_session = row["mode_session"]
                self.counts["uncertain_mode_sessions"] += 1
            for item in self.open.values():
                if not item.attempts and (row["certainty"] == "invalid"
                                          or row["mode_session"] != item.row["mode_session"]):
                    item.ambiguous = True
        elif record == "event" and kind in ("person_seen", "sentry_unknown_seen"):
            self.counts["recognitions"] += 1
            stale = row["freshness"] == "stale"
            self.counts["stale_recognitions"] += stale
            decision = "stale (" + row["reason"] + ")" if stale else "no policy outcome"
            self.open[row["event_id"]] = Recognition(row, self.voice, decision=decision,
                                                     ambiguous=stale or row["certainty"] != "observed")
        elif record == "event" and kind == "producer_outcome" and row["cue"] in ("greet_known", "greet_unknown"):
            self._attempt(row)
        elif record == "speech":
            decision = row["decision"]
            self.counts[decision] += 1
            item = self.open.get(row["event_id"])
            if item is not None and row["at"] - item.row["received_at"] <= MATCH_S:
                item.dispatched |= decision == "would_request"
                if decision == "would_request" or not item.dispatched:
                    item.decision = f"{decision} ({row['reason']})"

    def _attempt(self, row):
        self.counts["greeting_attempts"] += 1
        unknown = row["cue"] == "greet_unknown"
        matches = [item for item in self.open.values()
                   if row["received_at"] - item.row["received_at"] <= MATCH_S
                   and item.row["mode_session"] == row["mode_session"]
                   and (item.row["kind"] == "sentry_unknown_seen" if unknown
                        else item.row["person_token"] == row["person_token"])]
        if not matches:
            comparison = self._comparison(row, "ambiguous", "attempt without a matching observation", row)
            self.console(f"+{row['received_at']:7.2f}s {row['person_token']} logged attempt | {comparison}")
        for item in matches:
            item.attempts += 1
            item.attempt = row
            item.ambiguous |= (unknown or len(matches) > 1 or row["freshness"] == "stale"
                               or row["certainty"] != "observed")

    def _comparison(self, row, result, detail, attempt, *, at=None):
        at = row["at"] if at is None else at
        outcome = attempt["outcome"] if attempt else None
        self.counts[result] += 1
        self.trace(dict(schema_version=row["schema_version"], record="comparison", at=at,
                        event_id=row["event_id"], person_token=row["person_token"],
                        mode_session=row["mode_session"], certainty=row["certainty"],
                        result=result, detail=detail, call_outcome=outcome,
                        attempt_event_id=attempt["event_id"] if attempt else None))
        return f"{result} ({detail})" + (f", {outcome}" if outcome else "")

    def close_windows(self, now, *, ending=False):
        for event_id, item in list(self.open.items()):
            row = item.row
            complete = now - row["received_at"] >= MATCH_S
            if not complete and not ending:
                continue
            del self.open[event_id]
            notes = []
            if not complete:
                notes.append("window ended early")
            if item.mode_invalidated:
                notes.append("mode session invalidated")
            if item.attempts and item.voice[0] == "busy":
                notes.append("Sentry attempt may have affected the sampled speaker state")
            if item.ambiguous or item.attempts > 1:
                notes.append("evidence is inconclusive")
            if notes:
                result, detail = "ambiguous", ", ".join(notes)
            elif item.dispatched and not item.attempts:
                result, detail = "shadow_only", "no attempt logged in window"
            elif item.attempts and not item.dispatched:
                result, detail = "sentry_only", "logged attempt with no hypothetical request"
            else:
                result = "agree"
                detail = "hypothetical request and logged attempt" if item.attempts else "neither logged"
            comparison = self._comparison(row, result, detail,
                                          item.attempt if item.attempts == 1 and not item.ambiguous else None,
                                          at=now)
            age = row["age_bound_s"]
            age_label = "unknown" if age is None else f"≤{age:.2f}s"
            speaker, listening, conversation = item.voice
            flags = [("unknown" if value is None else "yes" if value else "no")
                     for value in (listening, conversation)]
            self.console(f"+{row['received_at']:7.2f}s session {row['mode_session']} {row['certainty']} "
                         f"{row['person_token']} age {age_label} speaker {speaker} "
                         f"listening {flags[0]} conversation {flags[1]} → {item.decision} | {comparison}")

    def finish(self, now, reason):
        self.close_windows(now, ending=True)
        count_keys = ("recognitions", "stale_recognitions", "greeting_attempts", "would_request",
                      "would_defer", "would_suppress", "expired", "agree", "shadow_only",
                      "sentry_only", "ambiguous", "duplicate_sequence", "out_of_order_sequence",
                      "uncertain_mode_sessions", "mode_session_invalid", "ha_context_unknown",
                      "queue_overflow", "tail_overflow")
        counts = {key: self.counts[key] for key in count_keys}
        total = counts["recognitions"]
        stale_pct = 100 * counts["stale_recognitions"] / total if total else None
        stale_label = "" if stale_pct is None else f" ({stale_pct:.1f}%)"
        self.trace(dict(schema_version=1, record="summary", at=now, reason=reason,
                        counts=counts, stale_pct=stale_pct, coverage=self.coverage))
        self.console(f"Session {reason} after {now:.1f}s. "
                     f"{total} recognitions, {counts['stale_recognitions']} stale{stale_label}, "
                     f"{counts['greeting_attempts']} logged greeting attempts.")
        self.console("Policy updates and comparisons | " +
                     " | ".join(f"{key.replace('_', ' ')} {counts[key]}" for key in count_keys[3:]))
        self.console("Coverage | " + " | ".join(f"{key} {value}" for key, value in self.coverage.items()))


def run_trial(*, state_url, ha_url, token, sentry_log, duration_s, personality, trace,
              console=print, get=get_json, clock=time.monotonic, sleep=time.sleep):
    report = Report(trace, console)
    shadow = Shadow(report.write, personality=personality, sentry_trial=True)
    tail = SentryTail(sentry_log, clock)
    pi, ha, sentry = (Read(producer) for producer in ("pi_state", "ha_state", "sentry"))
    polls = (
        Poll(state_url, None, _mode_sample, get, clock),
        Poll(ha_url + PLAYER_PATH, token,
             lambda raw: _entity_state(raw, PLAYER, (*PLAYER_IDLE, *PLAYER_BUSY)), get, clock),
        Poll(ha_url + SATELLITE_PATH, token,
             lambda raw: _entity_state(raw, SATELLITE, ("idle", *SATELLITE_ACTIVE)), get, clock),
    )
    start = clock()
    deadline = start + min(duration_s, MAX_MINUTES * 60)
    ha_samples = [None, None]
    last_ha_states = None
    reason = "time limit"
    try:
        while clock() < deadline:
            next_cycle = clock() + TAIL_PERIOD_S
            pi_result, *ha_results = (poll.update() for poll in polls)
            status, lines = tail.scan()
            now = clock()
            if now >= deadline:
                break
            reads = []
            if pi_result is not None:
                pi_status, mode = pi_result
                if mode is not None and now - mode[0] > MAX_GAP_S:
                    pi_status, mode = "failed", None
                samples = () if mode is None else (dict(sample=mode[1], age_bound_s=now - mode[0]),)
                reads.append(pi.cycle(pi_status, samples))
            # Keep each reading only while fresh. A completed failure clears it.
            for index, result in enumerate(ha_results):
                if result is not None:
                    ha_samples[index] = result[1]
            ha_states = tuple(sample[1] if sample is not None and now - sample[0] <= MAX_GAP_S else None
                              for sample in ha_samples)
            if ha_states != last_ha_states or any(result is not None for result in ha_results):
                player, satellite = ha_states
                reads.append(ha.cycle(records=(dict(player=player, satellite=satellite),)))
                last_ha_states = ha_states

            # Measure through evaluation, using the earlier scan for a partial line.
            records = (dict(line=line.decode("utf-8", errors="replace") if len(line) <= MAX_LINE_BYTES else None,
                            write_age_s=now - since if since is not None and since <= now else None)
                       for line, since in lines)
            reads.append(sentry.cycle(status, records))
            shadow.cycle(dict(at=now - start, reads=reads))
            report.close_windows(now - start)
            sleep(max(0, min(next_cycle, deadline) - clock()))
    except KeyboardInterrupt:
        reason = "interrupted"
    shadow.finish()
    report.finish(min(clock(), deadline) - start, reason)


def _origin(url, path):
    parts = urlsplit(url)
    if (parts.scheme not in ("http", "https") or not parts.hostname
            or parts.username is not None or parts.password is not None or parts.query
            or parts.fragment or parts.path != path):
        raise ValueError("invalid read endpoint")
    # Validate an explicitly supplied port before starting the trial.
    if parts.port == 0:
        raise ValueError("invalid read endpoint")
    return f"{parts.scheme}://{parts.netloc}{path}"


class TraceFile(RotatingFileHandler):
    def _open(self):
        return open(self.baseFilename, self.mode, encoding="ascii",
                    opener=lambda path, flags: os.open(path, flags, 0o600))

    def handleError(self, record):
        raise OSError("cannot write shadow trace") from None


def _open_trace(directory, duration_s, source_log):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "trace.jsonl"
    cutoff = time.time() - TRACE_AGE_S + duration_s
    paths = [path, *(path.with_suffix(f".jsonl.{i}") for i in range(1, TRACE_BACKUPS + 1))]
    if any(candidate.resolve() == source_log.resolve() for candidate in paths):
        raise ValueError("trace files overlap the source log")
    for candidate in paths:
        if candidate.exists():
            stat = candidate.stat()
            if stat.st_mtime <= cutoff or stat.st_size > TRACE_BYTES:
                candidate.unlink()
    handler = TraceFile(path, maxBytes=TRACE_BYTES, backupCount=TRACE_BACKUPS, delay=True, encoding="ascii")
    if path.exists():
        handler.doRollover()
    return handler


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-url", default=STATE_URL)
    parser.add_argument("--sentry-log", type=Path, default=RUNTIME / "sentry.log")
    parser.add_argument("--ha-env", type=Path, default=RUNTIME / "ha_pub.env")
    parser.add_argument("--out", type=Path, default=RUNTIME / "social_shadow")
    parser.add_argument("--minutes", type=int, choices=range(1, MAX_MINUTES + 1),
                        default=MAX_MINUTES, metavar="1–60")
    parser.add_argument("--personality", choices=PERSONALITIES, default="balanced")
    options = parser.parse_args(argv)
    if os.environ.get("SOCIAL_SHADOW") != "1":
        parser.error("set SOCIAL_SHADOW=1 to start a separately approved manual trial")

    try:
        config = dict(line.strip().split("=", 1) for line in
                      options.ha_env.expanduser().read_text(encoding="utf-8").splitlines()
                      if "=" in line and not line.lstrip().startswith("#"))
        token = config["HA_PUB_TOKEN"].strip()
        if not token or not token.isascii() or not token.isprintable():
            raise ValueError("invalid credential")
        ha_url = _origin(config.get("HA_URL", HA_URL).rstrip("/"), "")
        state_url = _origin(options.state_url, "/state")
    except (KeyError, OSError, ValueError):
        parser.error("could not load HA read settings or validate the read endpoints")

    duration = options.minutes * 60
    sentry_log = options.sentry_log.expanduser()
    try:
        handler = _open_trace(options.out.expanduser(), duration, sentry_log)
        try:
            def trace(row):
                message = json.dumps(row, allow_nan=False)
                handler.handle(logging.LogRecord(__name__, logging.INFO, "", 0, message, (), None))

            print("Sentry shadow running. Decisions are hypothetical. Ctrl-C ends the session.", flush=True)
            run_trial(state_url=state_url, ha_url=ha_url, token=token, sentry_log=sentry_log,
                      duration_s=duration, personality=options.personality, trace=trace,
                      console=lambda line: print(line, flush=True))
        finally:
            handler.close()
    except (OSError, ValueError):
        parser.error("could not complete the observer run")


if __name__ == "__main__":
    main()
