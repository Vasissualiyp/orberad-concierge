"""``FakeBackend`` implements the part of ``core.backend`` 1.0 the plugin uses, returning real core
dataclasses. Every call is recorded in ``calls``; faults can be armed for one call with
``fail_next``; ``set_state`` edits a card.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.card import card_of
from agentctl_core.model.types import (
    STATES,
    Agent,
    Assignment,
    Card,
    Event,
    GroupRow,
    HostRow,
    Registry,
    TimelineEvent,
    Turn,
)

from fakereads import Reads
from fakewrites import Writes
from fleetdata import (
    _ASSIGN,
    _GROUPS,
    _HOSTS,
    _ROWS,
    _SUB,
    _TIMELINE_SPEC,
    _TRANSCRIPTS,
    HOSTILE,
    NOW,
    stamp,
)


class FakeBackend(Reads, Writes):
    """An in-memory backend over the neutral fixture fleet."""

    epoch = "a1b2c3"

    def __init__(self, clock: Any | None = None) -> None:
        self.clock = clock or FakeClock(NOW)
        self._lock = threading.RLock()
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.delay = 0.0
        self.in_flight = 0
        self.max_in_flight = 0
        self._faults: dict[str, Any] = {}
        self._subscribers: list[Callable[[Event], None]] = []
        self._rev = 1
        self._groups_rev = 1
        self._settings_rev = 1
        self._settings_values: dict[str, dict[str, Any]] = {}
        self._start_seq = 0
        self._sids: dict[str, str] = {}
        self._records: dict[str, Agent] = {}
        self._transcripts: dict[str, tuple[Turn, ...]] = {}
        self._assign = dict(_ASSIGN)
        self._groups = {g.id: g for g in _GROUPS}
        for sid, ref, name, kind, state, offset, cwd, title in _ROWS:
            key = ref.split("/", 1)[1]
            parent = "claude-a1b2c3d4e5f6" if ref == _SUB else None
            self._sids[ref] = sid
            self._records[ref] = Agent(
                key=key,
                host=ref.split("/", 1)[0],
                kind=kind,
                rev=1,
                state=state,
                state_since=stamp(offset),
                source="fixture",
                session_id=f"session-{sid}" if parent is None else None,
                cwd=cwd,
                project=cwd.rstrip("/").rsplit("/", 1)[-1] if cwd != "~" else "",
                task=title,
                label=title if HOSTILE in title else None,
                name=name,
                parent=parent,
                started_at=stamp(min(offset - 300, -3600)),
                last_event_at=stamp(offset),
                origin="user",
            )
            self._transcripts[ref] = tuple(
                Turn(
                    id=f"t-{sid}-{index + 1}",
                    seq=index + 1,
                    ts=stamp(when),
                    role=role,
                    text=text,
                )
                for index, (role, text, when) in enumerate(_TRANSCRIPTS[ref])
            )
        self._timeline = [
            TimelineEvent(
                stamp(offset),
                kind,
                ref,
                ref.split("/", 1)[0],
                self._assign.get(ref),
                data,
                f"t-{index:04d}",
            )
            for index, (offset, kind, ref, data) in enumerate(_TIMELINE_SPEC, start=1)
        ]

    # -- helpers

    def _now(self) -> float:
        return self.clock.now()

    def _resolve(self, text: str) -> str:
        if text in self._records:
            return text
        for ref, sid in self._sids.items():
            rec = self._records.get(ref)
            if rec is not None and text in (rec.key, sid):
                return ref
        raise NotFound(f"no agent {text!r}")

    def _card(self, ref: str) -> Card:
        rec = self._records[ref]
        up = _HOSTS[rec.host][1]
        card = card_of(rec, host_stale=not up)
        return replace(card, sid=self._sids[ref], group_id=self._assign.get(ref))

    def _cards(self, include_dead: bool = True) -> list[Card]:
        cards = [self._card(ref) for ref in self._records]
        return cards if include_dead else [c for c in cards if c.word != "dead"]

    def _group_rows(self, cards: Sequence[Card]) -> tuple[GroupRow, ...]:
        rows = []
        for group in sorted(self._groups.values(), key=lambda g: (g.order, g.name)):
            counts: dict[str, int] = {}
            live = False
            for card in cards:
                if card.group_id == group.id:
                    counts[card.word] = counts.get(card.word, 0) + 1
                    live = live or card.word != "dead"
            rows.append(
                GroupRow(
                    group.id,
                    group.name,
                    group.colour,
                    f"#{group.colour:06x}",
                    group.order,
                    group.collapsed,
                    group.source,
                    counts,
                    not live,
                    group.description,
                )
            )
        return tuple(rows)

    def _host_rows(self) -> tuple[HostRow, ...]:
        rows = []
        for name, (local, up, error) in _HOSTS.items():
            counts: dict[str, int] = {}
            for ref, rec in self._records.items():
                if rec.host == name and rec.parent is None:
                    word = self._card(ref).word
                    counts[word] = counts.get(word, 0) + 1
            rows.append(
                HostRow(
                    name,
                    local=local,
                    up=up,
                    stale=not up,
                    error=error if not up else None,
                    age_s=0.0 if up else 300.0,
                    counts=counts,
                )
            )
        return tuple(rows)

    def _registry(self) -> Registry:
        assign = {
            ref: Assignment(gid, "manual", "set by hand", iso(NOW), "fixture")
            for ref, gid in self._assign.items()
        }
        return Registry(
            rev=self._groups_rev,
            updated_at=iso(self._now()),
            stale=False,
            groups=tuple(sorted(self._groups.values(), key=lambda g: (g.order, g.name))),
            assign=assign,
            projects=(),
            projects_rev=0,
            layout={},
            layout_rev=0,
        )

    def _emit(self, name: str, data: Mapping[str, Any], scope: str | None = None) -> None:
        event = Event(name, dict(data), scope, iso(self._now()), "fixture")
        for fn in list(self._subscribers):
            fn(event)

    def _spawn(
        self,
        *,
        kind: str,
        host: str,
        cwd: str,
        title: str,
        prompt: str | None,
        model: str | None,
        name: str | None,
        refs: Mapping[str, str] | None,
        x: Mapping[str, Any] | None,
    ) -> Card:
        self._start_seq += 1
        sid = f"{0x10000 + self._start_seq:05x}"
        key = f"{kind}-{sid}"
        ref = f"{host}/{key}"
        stamp = iso(self._now())
        self._sids[ref] = sid
        self._records[ref] = Agent(
            key=key,
            host=host,
            kind=kind,
            rev=1,
            state="working",
            state_since=stamp,
            source="fixture",
            session_id=f"session-{sid}",
            cwd=cwd,
            task=title,
            model=model,
            name=name,
            last_prompt=(prompt or "")[:500],
            started_at=stamp,
            last_event_at=stamp,
            origin="user",
            refs=dict(refs or {}),
            x=dict(x or {}),
        )
        self._transcripts[ref] = ()
        self._rev += 1
        return self._card(ref)

    # -- test helpers

    def fail_next(self, method: str, error: Any) -> None:
        """Make the next call of ``method`` raise ``error`` (an exception or its class)."""
        if method.startswith("_") or not callable(getattr(self, method, None)):
            raise ValueError(f"no backend method {method!r}")
        with self._lock:
            self._faults[method] = error

    def set_state(self, ref: str, state: str) -> Card:
        """Move a card to ``state`` and set its ``state_since`` to now."""
        if state not in STATES:
            raise ValueError(f"invalid state: {state!r}")
        with self._lock:
            found = self._resolve(ref)
            rec = self._records[found]
            stamp = iso(self._now())
            self._records[found] = replace(
                rec,
                state=state,
                state_since=stamp,
                last_event_at=stamp,
                rev=rec.rev + 1,
            )
            self._rev += 1
            return self._card(found)

    def cards_by_sid(self) -> dict[str, Card]:
        """Every card (subagents included) keyed by its short id."""
        with self._lock:
            return {self._sids[ref]: self._card(ref) for ref in self._records}
