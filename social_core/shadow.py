"""Single-owner, offline Social Core evaluation with privacy-safe trace records."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from uuid import UUID

from .coordinator import MIN_CONFIDENCE, PERSONALITIES, SocialCoordinator
from .events import Event, MODES
from .replay import FakeSpeaker, ReplayClock
from .shadow_adapters import (LOG_PRODUCERS, PRODUCERS, ModeSample, PersonTokens, Signal,
                              VoiceActivity, parse_ha_activity, parse_log, parse_mode,
                              parse_simulation)
from .speech import Priority, SpeakerState, SpeechDirector, SpeechRequest, valid_time


SCHEMA_VERSION = 1
QUEUE_CAPACITY = 256
MAX_GAP_S = 2.0
HISTORY_S = 600
READ_STATUSES = ("normal", "startup", "restart", "rotated", "truncated", "failed", "backoff")
CONTEXT_KINDS = ("speaker", "listening", "conversation")
SPEECH_MODES = {
    "greet_known": "sentry", "greet_unknown": "sentry", "sentry_joke": "sentry",
    "roast": "roast", "roast_opener": "roast", "roast_heckle": "roast",
    "explore_joke": "explore", "explore_quip": "explore", "explore_talk": "explore",
}
SPEECH_OUTCOMES = {
    "delivered": "would_request", "deferred": "would_defer", "discarded": "would_suppress",
    "suppressed": "would_suppress", "cancelled": "would_suppress",
}


@dataclass(frozen=True)
class ModeSession:
    id: int = 0
    certainty: str = "invalid"
    started_at: float = 0


@dataclass(frozen=True)
class Envelope:
    producer: str
    producer_session: str
    seq: int
    event_id: str
    received_at: float
    payload: ModeSample | Signal | VoiceActivity
    stale_reason: str | None
    age_bound_s: float | None
    mode_session: ModeSession = ModeSession()
    schema_version: int = SCHEMA_VERSION
    write_age_s: float | None = None


@dataclass
class Adapter:
    boot: str
    seq: int = 0
    last_read: float | None = None
    recovering: bool = False


def _boot_id(value):
    if not isinstance(value, str) or len(value) != 36:
        raise ValueError("invalid producer boot UUID")
    try:
        boot = UUID(value)
    except ValueError:
        raise ValueError("invalid producer boot UUID") from None
    if boot.int == 0 or str(boot) != value:
        raise ValueError("invalid producer boot UUID")
    return value


def _control_order(event):
    if isinstance(event.payload, ModeSample):
        return 0
    return 1 if isinstance(event.payload, VoiceActivity) or event.payload.kind in CONTEXT_KINDS else 2


class Shadow:
    """Replay complete read cycles. Only this loop owns or advances the Phase 1 policy."""

    def __init__(self, write, *, personality="balanced", seed=0, capacity=QUEUE_CAPACITY,
                 sentry_trial=False):
        if type(capacity) is not int or not 1 <= capacity <= QUEUE_CAPACITY:
            raise ValueError("invalid ingress capacity")
        self.write = write
        self.sentry_trial = sentry_trial
        self.producers = (*PRODUCERS, "ha_state") if sentry_trial else PRODUCERS
        self.capacity = capacity
        self.clock = ReplayClock()
        self.speaker = FakeSpeaker(self.clock)
        self.profile = PERSONALITIES[personality]
        self.director = SpeechDirector(self.clock, self.speaker,
                                       min_silence_s=self.profile.min_silence_s,
                                       spontaneous_interval_s=self.profile.spontaneous_interval_s)
        self.core = SocialCoordinator(self.director, self.profile, seed=seed)
        self.people = PersonTokens()
        self.session = ModeSession()
        self.sample = None
        self.last_mode_receipt = None
        self.activity = {}
        self.adapters = {}
        self.boots = set()
        self.queue = deque()
        self.request_events = {}
        self.observed_producers = set()
        self.drops = 0
        self.dropped_producers = set()
        self.started = False

    def _emit(self, record, *, event=None, **fields):
        session = event.mode_session if event else self.session
        row = dict(schema_version=event.schema_version if event else SCHEMA_VERSION,
                   record=record, at=self.clock(),
                   mode_session=session.id, certainty=session.certainty, **fields)
        if event:
            payload = event.payload
            row.update(producer=event.producer, producer_session=event.producer_session,
                       seq=event.seq, event_id=event.event_id, received_at=event.received_at,
                       freshness="stale" if event.stale_reason else "fresh",
                       age_bound_s=event.age_bound_s)
            if isinstance(payload, ModeSample):
                row.update(kind="mode_sample", mode=payload.mode, state=payload.state,
                           run_s_left=payload.run_s_left, trip=payload.trip)
            elif isinstance(payload, VoiceActivity):
                row.update(kind="ha_activity", speaker=payload.speaker, listening=payload.listening,
                           conversation=payload.conversation)
            else:
                row["kind"] = payload.kind
                for key in ("source_time", "char_count", "person_token", "outcome", "cue",
                            "faces", "obs_age_max_s"):
                    value = getattr(payload, key)
                    if value is not None:
                        row[key] = value
                if event.write_age_s is not None:
                    row["write_age_s"] = event.write_age_s
                if payload.kind == "speaker":
                    row["state"] = payload.value
                elif payload.kind in ("listening", "conversation"):
                    row["active"] = payload.value
        self.write(row)

    def _health(self, reason, **fields):
        self._emit("health", reason=reason, **fields)

    def _decision(self, event, decision, reason, **fields):
        self._emit("speech", event=event, decision=decision, reason=reason, **fields)

    def _speech(self, updates):
        for update in updates:
            decision = SPEECH_OUTCOMES.get(update.action)
            if decision is None:
                continue
            request = update.request
            event = self.request_events[request.event_id]
            if update.reason == "request expired":
                decision = "expired"
            reason = ("eligible for simulated dispatch" if decision == "would_request" else update.reason)
            effect = {"discarded": "discard", "cancelled": "cancel"}.get(update.action)
            fields = {"effect": effect} if effect else {}
            self._decision(event, decision, reason, priority=request.priority.name.lower(),
                           expires_at=request.expires_at, **fields)

    def _phase_one(self, event, kind, **data):
        return self.core.handle(Event.parse(dict(at=self.clock(), kind=kind, source=event.producer,
                                                  id=f"{event.event_id}:{kind}", **data)))

    def _invalidate_mode(self, reason):
        if self.session.certainty == "invalid":
            return
        self._speech(self.director.clear(reason))
        self.session = replace(self.session, certainty="invalid")
        self.core.people.clear()
        self.core.obstacles.clear()
        self._health("mode_session_invalid", cause=reason)

    def _discard_producer(self, producer, reason):
        self._speech(self.director.discard(lambda request: request.source == producer, reason))
        if producer == "pi_state":
            self._invalidate_mode(reason)
        if producer in ("simulation", "ha_state"):
            self._forget_activity(CONTEXT_KINDS)

    def _stage_read(self, read):
        now = self.clock()
        producer, boot, status, records = (read["producer"], read["boot"], read["status"], read["records"])
        adapter = self.adapters.get(producer)
        restarting = adapter is not None and status == "restart"
        if adapter is None or restarting:
            if boot in self.boots:
                self._health("retired_or_reused_boot", producer=producer)
                return
            if restarting:
                self._discard_producer(producer, "adapter_restarted")
                self._health("adapter_restarted", producer=producer, producer_session=boot)
            adapter = self.adapters[producer] = Adapter(boot)
            self.boots.add(boot)
        elif boot != adapter.boot:
            self._health("inactive_boot", producer=producer, producer_session=boot)
            return

        gap = adapter.last_read is not None and now - adapter.last_read > MAX_GAP_S
        first_read = adapter.last_read is None
        recovering = adapter.recovering
        adapter.last_read = now
        adapter.recovering = status in ("failed", "backoff")
        if status == "overflow":
            self.drops += 1  # The live tail discarded at least one uncounted record.
            self.dropped_producers.add(producer)
            self._health("tail_overflow", producer=producer)
            self._discard_producer(producer, status)
            return
        if gap or status in ("failed", "backoff", "rotated", "truncated"):
            reason = "read_gap" if gap else status
            self._health(reason, producer=producer, producer_session=boot)
            self._discard_producer(producer, reason)
        if status in ("failed", "backoff"):
            return
        stale = None
        if gap:
            stale = "read_gap"
        elif restarting:
            stale = "adapter_restarted"
        elif recovering:
            stale = "after_backoff"
        elif status in ("rotated", "truncated"):
            stale = status
        elif producer in LOG_PRODUCERS and (first_read or status == "startup"):
            stale = "startup_backlog"

        for record in records:
            self._stage_record(producer, adapter, record, stale)
        if producer == "pi_state" and not records:
            self._health("missing_mode_sample", producer=producer, producer_session=boot)
            self._invalidate_mode("missing_mode_sample")

    def _stage_record(self, producer, adapter, record, stale):
        now, boot = self.clock(), adapter.boot
        seq = record["seq"]
        provenance = dict(producer=producer, producer_session=boot, seq=seq)
        if seq <= adapter.seq:
            self._health("duplicate_sequence" if seq == adapter.seq else "out_of_order_sequence",
                         **provenance)
            return
        if producer == "pi_state" and seq != adapter.seq + 1:
            self._health("missed_mode_sequence", **provenance)
            self._invalidate_mode("missed_mode_sequence")
            stale = "missed_mode_sequence"
        adapter.seq = seq

        age = record.get("age_bound_s", 0 if producer not in LOG_PRODUCERS else None)
        write_age = None
        try:
            if producer in LOG_PRODUCERS:
                live_sentry = self.sentry_trial and producer == "sentry"
                payload = parse_log(producer, record.get("line"), self.people, sentry_trial=live_sentry)
                if live_sentry and payload is not None:
                    write_age = record.get("write_age_s")
                    age = None if write_age is None else write_age + (payload.obs_age_max_s or 0)
                    if not valid_time(age):
                        age = None
            elif producer == "pi_state":
                payload = parse_mode(record.get("sample"))
            elif producer == "ha_state":
                payload = parse_ha_activity(record.get("player"), record.get("satellite"))
            else:
                payload = parse_simulation(record.get("signal"), self.people)
        except ValueError as error:
            reason = str(error)
            self._health(reason, **provenance)
            if producer not in LOG_PRODUCERS:
                self._discard_producer(producer, reason)
            return
        if payload is None:
            return
        if age is None or age > MAX_GAP_S:
            stale = stale or "unbounded_or_old"
        event = Envelope(producer, boot, seq, f"{producer}:{boot}:{seq}", now, payload, stale, age,
                         write_age_s=write_age)
        if len(self.queue) == self.capacity:
            dropped = self.queue.popleft()
            self.drops += 1
            self.dropped_producers.add(dropped.producer)
            self._emit("health", event=replace(dropped, mode_session=self.session,
                                               stale_reason="queue_overflow"),
                       reason="queue_drop_oldest")
        self.queue.append(event)

    def _mode(self, event):
        sample, previous = event.payload, self.sample
        self.last_mode_receipt = event.received_at
        changed = (previous is None or (sample.mode, sample.state) != (previous.mode, previous.state)
                   or sample.run_s_left > previous.run_s_left or sample.trip != previous.trip)
        recovered = self.session.certainty == "invalid" and previous is not None
        new_session = changed or recovered
        stop = sample.trip in ("stop", "heartbeat_trip") and new_session
        estop = sample.trip == "estop" and not self.core.estopped
        if new_session:
            if not (stop or estop):
                self._speech(self.director.clear("mode_session_changed"))
                self.core.obstacles.clear()
            certainty = "observed" if previous is not None else "uncertain"
            self.session = ModeSession(self.session.id + 1, certainty, event.received_at)
        elif self.session.certainty == "uncertain" and sample.mode == "idle":
            self.session = replace(self.session, certainty="observed")
        self.sample = sample
        event = replace(event, mode_session=self.session)

        if estop:
            self._speech(self._phase_one(event, "estop").speech)
            self._emit("health", event=event, reason="simulated_estop")
        elif stop:
            self._speech(self._phase_one(event, "stop").speech)
            self._emit("health", event=event, reason="simulated_" + sample.trip)
        if sample.state != "ESTOP":
            if self.core.estopped:
                self._speech(self._phase_one(event, "estop_cleared").speech)
                self._emit("health", event=event, reason="simulated_estop_cleared")
            self._speech(self._phase_one(event, "mode", mode=sample.mode if sample.mode in MODES else "idle").speech)
        return event

    def _forget_activity(self, kinds):
        kinds = set(kinds)
        for kind in kinds:
            self.activity.pop(kind, None)
        if "speaker" in kinds:
            self.speaker.external = SpeakerState.UNKNOWN
            self._speech(self.director.speaker_changed())
        if kinds:
            # Keep attributable pending speech from dispatching on obsolete context.
            self._speech(self.director.discard(
                lambda request: ("listening" in kinds or request.priority is not Priority.CONVERSATIONAL),
                "activity_unknown"))

    def _context(self, event):
        signal = event.payload
        self.activity[signal.kind] = event.received_at
        if signal.kind == "speaker":
            self.speaker.external = SpeakerState(signal.value)
            self._speech(self.director.speaker_changed())
            if self.speaker.external is SpeakerState.UNKNOWN:
                self._speech(self.director.discard(
                    lambda request: request.priority is not Priority.CONVERSATIONAL, "speaker_unknown"))
        else:
            self._speech(self._phase_one(event, signal.kind, active=signal.value).speech)

    def _ha_context(self, event):
        activity = event.payload
        signals = (("speaker", activity.speaker), ("listening", activity.listening),
                   ("conversation", activity.conversation))
        self._forget_activity(kind for kind, value in signals if value is None)
        for kind, value in signals:
            if value is not None:
                self._context(replace(event, payload=Signal(kind, value=value)))

    def _candidate(self, event):
        signal = event.payload
        kind = signal.kind
        if kind in ("assist_turn", "assist_shutdown_turn", "producer_outcome"):
            return
        if signal.outcome in ("skipped", "failed"):
            self._decision(event, "would_suppress", "producer_" + signal.outcome)
            return
        if kind == "person_left":
            if (self.session.certainty == "observed"
                    and event.received_at - event.age_bound_s >= self.session.started_at):
                self._speech(self._phase_one(event, kind, person_id=signal.person_token).speech)
            return
        if kind == "reply":
            priority = Priority.CONVERSATIONAL
        elif kind in ("person_seen", "sentry_unknown_seen", "greet_known", "greet_unknown"):
            priority = Priority.SOCIAL
        else:
            priority = Priority.COMMENTARY

        reason = self._block_reason(event, priority)
        if reason:
            self._decision(event, "would_defer" if reason == "listening_unknown" and kind == "reply"
                           else "would_suppress", reason, priority=priority.name.lower())
            return

        if kind == "person_seen":
            phase_id = f"{event.event_id}:{kind}"
            self.request_events[phase_id] = event
            evidence = {}
            if signal.obs_age_max_s is not None:
                # v1 already applied its identity threshold and runner-up margin.
                evidence = {"observed_at": event.received_at - event.age_bound_s}
            confidence = MIN_CONFIDENCE if evidence else signal.confidence
            choice = self._phase_one(event, kind, person_id=signal.person_token, name=signal.person_token,
                                     confidence=confidence, **evidence)
            self._speech(choice.speech)
            if not any(update.request.event_id == phase_id for update in choice.speech):
                self._decision(event, "would_suppress", choice.reason, priority=priority.name.lower())
            return

        # Only a generated placeholder enters the Phase 1 Director. The adapter
        # has neither original text nor enough evidence to compare two texts.
        key = f"attempt:{signal.person_token}" if kind == "greet_known" else None
        if kind == "sentry_unknown_seen":
            key = "sentry:unknown"
        ttl = 5 if priority is Priority.COMMENTARY else 8
        request = SpeechRequest(event.event_id, priority, event.received_at, event.received_at + ttl,
                                event.producer, event.event_id, key)
        self.request_events[request.event_id] = event
        self._speech(self.director.submit(request))

    def _block_reason(self, event, priority):
        if self.session.certainty == "invalid":
            return "session_invalid"
        if self.session.certainty == "uncertain":
            return "session_uncertain"
        if self.core.estopped or self.core.stopped:
            return "simulated_estop_hold" if self.core.estopped else "simulated_stop_hold"
        required_mode = SPEECH_MODES.get(event.payload.kind)
        if self.sentry_trial and event.producer == "sentry":
            required_mode = "sentry"
        if required_mode is not None and self.sample.mode != required_mode:
            return "outside_producer_mode"
        if event.received_at - event.age_bound_s < self.session.started_at:
            return "observation_may_predate_session"
        if priority is not Priority.CONVERSATIONAL and self.speaker.external is SpeakerState.UNKNOWN:
            return "speaker_unknown"
        if "listening" not in self.activity:
            return "listening_unknown"
        if priority is not Priority.CONVERSATIONAL and "conversation" not in self.activity:
            return "conversation_unknown"
        if priority is Priority.COMMENTARY and not self.profile.commentary:
            return "quiet personality"
        return None

    def _apply(self, event):
        if (not isinstance(event.payload, VoiceActivity)
                or (not event.stale_reason and
                    (event.payload.speaker != "unknown" or event.payload.conversation is not None))):
            self.observed_producers.add(event.producer)
        event = replace(event, mode_session=self.session)
        if event.stale_reason:
            self._emit("event", event=event, reason=event.stale_reason)
            if isinstance(event.payload, ModeSample):
                self._invalidate_mode(event.stale_reason)
            elif isinstance(event.payload, VoiceActivity):
                self._forget_activity(CONTEXT_KINDS)
            elif event.payload.kind in CONTEXT_KINDS:
                self._forget_activity((event.payload.kind,))
            return
        if isinstance(event.payload, ModeSample):
            event = self._mode(event)
            self._emit("event", event=event)
            return
        self._emit("event", event=event)
        if isinstance(event.payload, VoiceActivity):
            self._ha_context(event)
        elif event.payload.kind in CONTEXT_KINDS:
            self._context(event)
        else:
            self._candidate(event)

    def cycle(self, raw):
        """One receipt timestamp, bounded staging, serialized application, one arbitration."""
        now, reads = self._validate_cycle(raw)
        self.clock.now = now
        self.started = True
        self._speech(self.director.discard(lambda item: item.expires_at <= now, "request expired"))
        self._forget_activity(kind for kind, at in self.activity.items() if now - at > MAX_GAP_S)
        if self.last_mode_receipt is not None and now - self.last_mode_receipt > MAX_GAP_S:
            self._invalidate_mode("missed_mode_observation")

        for read in reads:
            self._stage_read(read)
        if self.drops:
            self._invalidate_mode("queue_overflow")
            self._forget_activity(CONTEXT_KINDS)
            self._health("queue_overflow", dropped=self.drops, producers=sorted(self.dropped_producers))
        for event in sorted(self.queue, key=_control_order):
            self._apply(replace(event, stale_reason="queue_overflow") if self.drops else event)
        self.queue.clear()
        self.drops = 0
        self.dropped_producers.clear()
        if self.session.certainty == "observed":
            self._speech(self.core.tick())
        self._prune_history(now)

    def finish(self):
        observed = "live_evidence" if self.sentry_trial else "fixture_evidence"
        for producer in self.producers:
            visibility = observed if producer in self.observed_producers else "unknown"
            self._emit("coverage", producer=producer, visibility=visibility)

    def _prune_history(self, now):
        tracked = self.director.pending + ((self.director.active,) if self.director.active else ())
        self.request_events = {request.event_id: self.request_events[request.event_id] for request in tracked}
        cutoff = now - HISTORY_S
        self.director.prune_history(cutoff)
        for token, presence in list(self.core.people.items()):
            if presence.observed_at <= cutoff:
                del self.core.people[token]
        while self.core.events and self.core.events[0].at <= cutoff:
            self.core.events.popleft()
        for history in (self.core.greetings, self.core.remarks):
            while history and history[0][1] <= cutoff:
                history.popleft()

    def _validate_cycle(self, raw):
        if not isinstance(raw, dict) or set(raw) - {"at", "reads"}:
            raise ValueError("invalid read cycle")
        at, reads = raw.get("at"), raw.get("reads", [])
        if not valid_time(at) or (self.started and at <= self.clock()):
            raise ValueError("read cycles require strictly increasing monotonic receipt times")
        if not isinstance(reads, list):
            raise ValueError("reads must be an array")
        seen = set()
        valid = []
        for read in reads:
            if not isinstance(read, dict) or set(read) - {"producer", "boot", "status", "records"}:
                raise ValueError("invalid adapter read")
            producer = read.get("producer")
            if producer not in self.producers or producer in seen:
                raise ValueError("invalid or repeated producer in read cycle")
            seen.add(producer)
            boot = _boot_id(read.get("boot"))
            status, records = read.get("status", "normal"), read.get("records", [])
            tail_overflow = self.sentry_trial and producer == "sentry" and status == "overflow"
            if (status not in READ_STATUSES and not tail_overflow) or not isinstance(records, list):
                raise ValueError("invalid adapter status or records")
            if ((status in ("failed", "backoff", "overflow") and records)
                    or (producer in ("pi_state", "ha_state") and len(records) > 1)):
                raise ValueError("invalid records for adapter read")
            for record in records:
                if (not isinstance(record, dict) or type(record.get("seq")) is not int
                        or not 1 <= record["seq"] <= 2 ** 63 - 1):
                    raise ValueError("records require a positive sequence number")
                age = record.get("age_bound_s")
                if age is not None and not valid_time(age):
                    raise ValueError("invalid observation age bound")
                write_age = record.get("write_age_s")
                if write_age is not None and not valid_time(write_age):
                    raise ValueError("invalid log write age bound")
            valid.append(dict(producer=producer, boot=boot, status=status, records=records))
        return at, valid
