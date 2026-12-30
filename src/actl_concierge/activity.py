"""What happened in an explicit window: per agent its prompts, state changes, starts and ends;
per group the counts; who needs the owner now; and the machines that are down."""

from __future__ import annotations

import json
from datetime import datetime

from agentctl_core.kernel import redact
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model import ids

from . import history, when
from .fleet import DATA_NOTE

WINDOW_MAX = when.WINDOW_MAX
CHANGE_STATES = {"done", "error", "needs_permission", "waiting_input", "limited", "dead"}
NEEDS_STATES = {"needs_permission", "waiting_input", "error"}
INCLUDE = ("prompts", "states", "starts", "groups")
OUT_MAX = 24000


def _iso(epoch, tz):
    return datetime.fromtimestamp(epoch, tz).isoformat(timespec="seconds")


def _scope(reader, group, agent):
    """(timeline scope, filter over cards): agent > group > all."""
    if agent:
        card = reader.card(agent)
        if card is None:
            raise NotFound(f"no agent {agent!r}")
        return card.ref, lambda c: c.ref == card.ref
    if group:
        row = reader.group(group)
        if row is None:
            raise NotFound(f"no group {group!r}")
        return f"group:{row['id']}", lambda c: c.group_id == row["id"]
    return None, lambda c: True


def _entry(ref, evs, card, names, include, tz):
    host, _, key = ref.partition("/")
    a = {
        "sid": card.sid if card else ids.sid(host, key),
        "ref": ref,
        "name": card.name if card else None,
        "group": names.get(card.group_id) if card else None,
        "place": card.place if card else None,
        "host": host,
        "state_now": card.state if card else None,
        "prompts": [],
        "changes": [],
        "started": False,
        "ended": False,
        "last_at": _iso(evs[-1].ts, tz),
    }
    for e in evs:
        if e.kind == "prompt" and "prompts" in include:
            a["prompts"].append({"at": _iso(e.ts, tz), "text": e.data["text"][:120]})
        elif e.kind == "state" and "states" in include and e.data["to"] in CHANGE_STATES:
            a["changes"].append({"at": _iso(e.ts, tz), "to": e.data["to"]})
        elif e.kind == "start" and "starts" in include:
            a["started"] = True
        elif e.kind == "end" and "starts" in include:
            a["ended"] = True
    for k in ("prompts", "changes"):
        a[k] = a[k][:5]
    return a


def _groups_of(agents, cards, names):
    groups = {}
    for a in agents:
        card = cards.get(a["ref"])
        gid = card.group_id if card else None
        if not gid:
            continue
        row = groups.setdefault(
            gid,
            {
                "id": gid,
                "name": names.get(gid),
                "agents": 0,
                "finished": 0,
                "failed": 0,
                "needs_now": 0,
            },
        )
        row["agents"] += 1
        if a["state_now"] == "done":
            row["finished"] += 1
        if a["state_now"] in {"error", "dead"}:
            row["failed"] += 1
        if a["state_now"] in {"needs_permission", "waiting_input"}:
            row["needs_now"] += 1
    return sorted(groups.values(), key=lambda g: g["name"] or "")


def cap_json(obj, limit, list_key):
    """Redact ``obj`` and drop the last items of ``list_key`` until its JSON fits ``limit``."""
    obj = redact.value(obj)
    items = obj[list_key]
    while items and len(json.dumps(obj, ensure_ascii=False)) > limit:
        items.pop()
        obj["truncated"] = True
    return obj


def activity(
    reader,
    booted,
    *,
    since,
    until,
    now,
    group=None,
    agent=None,
    include=None,
    limit=200,
):
    """What happened between ``since`` and ``until`` (ISO with offset; until defaults to now)."""
    start, end = when.check_window(since, until or now.isoformat(timespec="seconds"), now)
    tz = now.tzinfo
    include = set(include or INCLUDE)
    scope, wanted = _scope(reader, group, agent)
    found, truncated = history.events(booted, scope, start, end, min(1000, max(200, limit)))
    cards = {c.ref: c for c in reader.cards(include_sub=True)}
    names = {g["id"]: g["name"] for g in reader.groups()}
    by_ref = {}
    for e in found:
        if e.ref:
            by_ref.setdefault(e.ref, []).append(e)
    agents = []
    for ref, evs in by_ref.items():
        card = cards.get(ref)
        if card is not None and (card.sub or not card.main):  # subagents are dropped
            continue
        agents.append(_entry(ref, evs, card, names, include, tz))
    agents.sort(key=lambda a: a["last_at"], reverse=True)
    out = {
        "window": {
            "since": _iso(start, tz),
            "until": _iso(end, tz),
            "label": when.label(
                datetime.fromtimestamp(start, tz), datetime.fromtimestamp(end, tz), now
            ),
            "tz": getattr(tz, "key", None) or now.isoformat(timespec="seconds")[-6:],
        },
        "agents": agents,
        "groups": _groups_of(agents, cards, names) if "groups" in include else [],
        "needs_you_now": [c.sid for c in reader.cards() if c.state in NEEDS_STATES and wanted(c)],
        "hosts_down": [h["name"] for h in reader.hosts() if not h["up"]],
        "truncated": truncated,
        "note": DATA_NOTE,
    }
    return cap_json(out, OUT_MAX, "agents")
