"""The one adapter to core's timeline.

A full boot asks ``core.backend.timeline``; a light boot asks ``agentctl_core.timeline.query``
(docs/interfaces.md, 9.5 and 11.4). Both answer newest first; here the events come oldest first,
keep only the kinds this plugin uses, and their data only the fields it needs.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agentctl_core import timeline
from agentctl_core.kernel.clock import iso, parse

from .fleet import clean

KIND_MAP = {
    "agent.state": "state",
    "agent.sent": "prompt",
    "agent.started": "start",
    "agent.removed": "end",
    "agent.deleted": "end",
    "agent.handoff": "handoff",
}
TEXT_MAX = 200


@dataclass(frozen=True)
class Ev:
    ts: float
    kind: str  # "state" | "prompt" | "start" | "end" | "handoff"
    ref: str | None
    data: dict[str, Any]


def events(
    booted: Any, scope: str | None, since: float, until: float, limit: int = 1000
) -> tuple[list[Ev], bool]:
    """(events oldest first, whether older ones were left out). ``scope`` is None, "host/key"
    or "group:<id>"; ``since`` and ``until`` are epoch seconds."""
    backend = booted.services.get("core.backend")
    start, end, kinds = iso(since), iso(until), list(KIND_MAP)
    if backend is not None:
        page = backend.timeline(scope, start, end, kinds, limit)
    else:
        page = timeline.query(scope, (start, end), kinds, limit)
    found = [
        Ev(parse(e.ts), KIND_MAP[e.kind], e.ref, _data(KIND_MAP[e.kind], e.data))
        for e in page.events
        if e.kind in KIND_MAP
    ]
    found.sort(key=lambda e: e.ts)
    return found, page.more


def _data(kind: str, data: Mapping[str, Any]) -> dict[str, Any]:
    if kind == "state":
        return {"from": data.get("from"), "to": data.get("to")}
    if kind == "prompt":
        return {"text": clean(data.get("text"), TEXT_MAX)}
    if kind == "handoff":
        return {"to": data.get("to")}
    return {}
