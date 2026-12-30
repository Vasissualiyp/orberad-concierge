"""The reads of the fake backend."""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import Conflict, Refused
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import (
    Actor,
    Brief,
    Event,
    Fleet,
    HostRow,
    Page,
    Registry,
    SearchHit,
    SearchResult,
    TimelineEvent,
    TurnPage,
)
from agentctl_core.web.backend import AgentView

from fakecall import backend_call


class Reads:
    # -- backend reads

    @backend_call
    def fleet(self, *, all: bool = False) -> Fleet:
        with self._lock:
            cards = [self._card(ref) for ref in self._records]
            shown = cards if all else [c for c in cards if c.main]
            return Fleet(
                cards=tuple(shown),
                rev=self._rev,
                epoch=self.epoch,
                ts=iso(self._now()),
                all=all,
                hidden_count=len(cards) - len(shown),
                dismissed_count=0,
                hosts=self._host_rows(),
                groups=self._group_rows(shown),
            )

    @backend_call
    def agent(self, ref: str) -> AgentView:
        with self._lock:
            found = self._resolve(ref)
            rec = self._records[found]
            card = self._card(found)
            brief = Brief(
                card.ref,
                card.state,
                card.word,
                card.state_since,
                task=rec.task,
                last_prompt=rec.last_prompt,
            )
            return AgentView(card, to_dict(rec), brief)

    @backend_call
    def transcript(
        self,
        ref: str,
        *,
        since: str | None = None,
        before: str | None = None,
        limit: int = 40,
        around: str | None = None,
    ) -> TurnPage:
        del since, before, around
        with self._lock:
            found = self._resolve(ref)
            rec = self._records[found]
            turns = self._transcripts[found]
            count = max(0, int(limit))
            return TurnPage(
                turns=turns[-count:] if count else (),
                cursor="",
                more=False,
                source="fake",
                kind=rec.kind,
                key=rec.key,
            )

    @backend_call
    def search(self, query: str, *, scope: str | None = None, limit: int = 50) -> SearchResult:
        words = [w for w in query.lower().split() if len(w) >= 3]
        if not words:
            raise Refused("bad_request", "search for a word of 3 or more characters")
        wanted = tuple(dict.fromkeys(words))[:4]
        with self._lock:
            refs = list(self._records)
            if scope:
                if scope.startswith("group:"):
                    refs = [r for r in refs if self._assign.get(r) == scope[6:]]
                elif scope.startswith("host:"):
                    refs = [r for r in refs if self._records[r].host == scope[5:]]
                else:
                    refs = [self._resolve(scope)]
            hits = []
            for ref in refs:
                for turn in self._transcripts[ref]:
                    if turn.role not in ("user", "assistant"):
                        continue
                    found = tuple(w for w in wanted if w in turn.text.lower())
                    if not found:
                        continue
                    flat = " ".join(turn.text.split())
                    at = min(flat.lower().find(w) for w in found)
                    snippet = flat[max(0, at - 40) :][:160]
                    hits.append(SearchHit(ref, turn.id, snippet, turn.ts, found))
        hits.sort(key=lambda h: (-parse(h.ts), h.ref, h.turn))
        count = max(1, min(int(limit), 200))
        return SearchResult(tuple(hits[:count]), partial=len(hits) > count)

    @backend_call
    def hosts(self) -> tuple[HostRow, ...]:
        with self._lock:
            return self._host_rows()

    @backend_call
    def groups(self) -> Registry:
        with self._lock:
            return self._registry()

    @backend_call
    def timeline(
        self,
        scope: str | None = None,
        start: str = "",
        end: str = "",
        kinds: Sequence[str] | None = None,
        limit: int = 1000,
        *,
        cursor: str = "",
    ) -> Page:
        """Newest first, as core's backends answer; the cursor is the oldest time given."""
        for value in (start, end):
            if value and not parse(value):
                raise Refused("bad_request", f"not a time: {value}")
        low = parse(start) if start else 0.0
        high = parse(end) if end else float("inf")
        if cursor:
            high = min(high, parse(cursor) - 1)
        with self._lock:
            wanted: Callable[[TimelineEvent], bool]
            if not scope:
                wanted = lambda _event: True  # noqa: E731
            elif scope.startswith("group:"):
                wanted = lambda event: event.group == scope[6:]  # noqa: E731
            elif scope.startswith("host:"):
                wanted = lambda event: event.host == scope[5:]  # noqa: E731
            else:
                target = self._resolve(scope)
                wanted = lambda event: event.ref == target  # noqa: E731
            found = [
                event
                for event in self._timeline
                if low <= parse(event.ts) <= high
                and (not kinds or event.kind in kinds)
                and wanted(event)
            ]
        found.sort(key=lambda event: parse(event.ts), reverse=True)
        count = max(1, min(int(limit), 1000))
        more = len(found) > count
        return Page(
            tuple(found[:count]),
            cursor=found[count - 1].ts if more else "",
            more=more,
            start=start,
            end=end or iso(self._now()),
        )

    @backend_call
    def settings(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy({"rev": self._settings_rev, "values": self._settings_values})

    @backend_call
    def settings_save(
        self,
        owner: str,
        values: Mapping[str, Any],
        expect_rev: int | None = None,
        actor: Actor | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if actor is not None and actor.role != "owner":
                raise Refused("viewer", "a viewer can only look")
            if expect_rev is not None and expect_rev != self._settings_rev:
                raise Conflict(self._settings_rev)
            if not isinstance(owner, str) or not isinstance(values, Mapping):
                raise Refused("bad_request", "settings need an owner and an object")
            self._settings_values.setdefault(owner, {}).update(dict(values))
            self._settings_rev += 1
            self._rev += 1
            result = copy.deepcopy({"rev": self._settings_rev, "values": self._settings_values})
        self._emit("settings.changed", {"owner": owner, "rev": self._settings_rev})
        return result

    @backend_call
    def now(self) -> float:
        return self._now()

    @backend_call
    def subscribe(self, fn: Callable[[Event], None]) -> Callable[[], None]:
        with self._lock:
            self._subscribers.append(fn)

        def unsubscribe() -> None:
            with self._lock:
                if fn in self._subscribers:
                    self._subscribers.remove(fn)

        return unsubscribe

    @backend_call
    def features(self) -> dict[str, bool]:
        return {
            "groups": True,
            "hosts": True,
            "timeline": True,
            "settings": True,
            "search": True,
            "handoff": True,
            "delete": True,
            "answer": False,
            "uploads": False,
            "outbox": False,
            "workspaces": False,
        }
