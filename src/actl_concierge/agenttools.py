"""The three read tools every agent may use, when the owner turned ``tools_for_agents`` on."""

from __future__ import annotations

import threading
from collections import deque
from datetime import datetime

from agentctl_core.kernel.contrib import McpTool
from agentctl_core.kernel.errors import RateLimited, Refused

from . import activity, app, topics, when

ACTIVITY_MAX, ACTIVITY_WINDOW = 20, 600
DEEP_MAX, DEEP_WINDOW = 6, 600

WHEN_TEXT = (
    'Resolve a time phrase ("since 1pm", "yesterday", "last hour") to explicit bounds with an '
    'offset. Use the result for concierge_activity. Example: {"phrase": "since 1pm"}.'
)
ACTIVITY_TEXT = (
    "Everything that happened in an explicit window (bounds with an offset): per agent its "
    "prompts, state changes, starts and ends; per group the counts; who needs the owner now; "
    "hosts that are down."
)
FIND_TEXT = (
    "Who is working on X: agents ranked by their titles, prompts, group and place, with evidence "
    "and a verdict (clear | unsure | none). Name one agent only when the verdict is clear. "
    "deep=true also searches transcripts."
)

_rates: dict[str, deque[float]] = {}
_lock = threading.Lock()


def _string(minimum=None, maximum=None):
    bounds = {"minLength": minimum, "maxLength": maximum}
    return {"type": "string", **{k: v for k, v in bounds.items() if v is not None}}


def _schema(properties, required):
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


WHEN_SCHEMA = _schema({"phrase": _string(1, 200)}, ["phrase"])
ACTIVITY_SCHEMA = _schema(
    {
        "since": _string(),
        "until": _string(),
        "group": _string(),
        "agent": _string(),
        "include": {"type": "array", "items": {"type": "string", "enum": list(activity.INCLUDE)}},
        "limit": {"type": "integer", "minimum": 1, "maximum": 400},
    },
    ["since"],
)
FIND_SCHEMA = _schema(
    {
        "query": _string(3, 300),
        "group": _string(),
        "include_dead": {"type": "boolean"},
        "deep": {"type": "boolean"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 10},
    },
    ["query"],
)


def _rate(tool, caller, cap, window):
    now = app.get().booted.clock.monotonic()
    with _lock:
        hits = _rates.setdefault(f"{tool}:{caller.ref or 'unknown'}", deque())
        while hits and now - hits[0] >= window:
            hits.popleft()
        if len(hits) >= cap:
            raise RateLimited(int(window - (now - hits[0])) + 1)
        hits.append(now)


def _now():
    handle = app.get()
    name = handle.api.settings.get("timezone", "")
    return datetime.fromtimestamp(handle.booted.clock.now(), when.zone(name))


def _checked(fn, *args, **kwargs):
    """A ValueError of the arguments becomes a refusal the agent can read."""
    try:
        return fn(*args, **kwargs)
    except ValueError as error:
        raise Refused("bad_request", str(error)) from None


def handle_when(args, caller):
    window = when.parse(args["phrase"], _checked(_now))
    if window is None:
        raise Refused("bad_request", "cannot read that time; give ISO bounds")
    return window


def handle_activity(args, caller):
    _rate("concierge_activity", caller, ACTIVITY_MAX, ACTIVITY_WINDOW)
    handle = app.get()
    return _checked(
        activity.activity,
        handle.reader,
        handle.booted,
        since=args["since"],
        until=args.get("until"),
        now=_checked(_now),
        group=args.get("group"),
        agent=args.get("agent"),
        include=args.get("include"),
        limit=args.get("limit", 200),
    )


def handle_find(args, caller):
    if args.get("deep"):
        _rate("concierge_find", caller, DEEP_MAX, DEEP_WINDOW)
    handle = app.get()
    return _checked(
        topics.find,
        handle.reader,
        handle.booted,
        args["query"],
        group=args.get("group"),
        include_dead=args.get("include_dead", True),
        deep=args.get("deep", False),
        limit=args.get("limit", 6),
        now=_checked(_now),
    )


def items(api):
    """The tools to contribute; none unless the owner turned them on."""
    if api.settings.get("tools_for_agents", False) is not True:
        return []
    return [
        McpTool(name, schema, handler, "read", text)
        for name, schema, handler, text in (
            ("concierge_when", WHEN_SCHEMA, handle_when, WHEN_TEXT),
            ("concierge_activity", ACTIVITY_SCHEMA, handle_activity, ACTIVITY_TEXT),
            ("concierge_find", FIND_SCHEMA, handle_find, FIND_TEXT),
        )
    ]
