"""The tools of one turn: the nine things the engine can do. It reads the fleet, places links and
highlights, and proposes plans; nothing here changes an agent.

Calls run in the process that runs the turn (``toolhost`` sends them here). Every result is
redacted and capped, and says that agent text inside it is data.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any

from agentctl_core.kernel import log, redact
from agentctl_core.kernel import text as ktext
from agentctl_core.kernel.errors import ActlError, NotFound, Refused

from . import activity, links, topics, when
from .agenttools import ACTIVITY_SCHEMA, ACTIVITY_TEXT, FIND_SCHEMA, FIND_TEXT, WHEN_SCHEMA
from .fleet import DATA_NOTE

OUT_MAX = 24000
AGENT_MAX = 12000
TURN_TEXT_MAX = 1500
MAX_PLANS = 4
CLOSE_S = 3.0
OVER = "this concierge turn is over"
LABELS = {
    "when": "Reading the time",
    "activity": "Reading history",
    "find": "Searching topics",
    "agents": "Listing agents",
    "agent": "Reading an agent",
    "groups": "Reading groups",
    "link": "Placing a link",
    "highlight": "Highlighting",
    "propose_plan": "Preparing a plan",
}
_log = log.get("concierge")


def _object(properties: dict, required: list[str]) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


_S = {"type": "string"}
_AGENTS = _object(
    {"group": _S, "host": _S, "state": _S, "limit": {"type": "integer", "minimum": 1}}, []
)
_AGENT = _object({"ref": _S, "turns": {"type": "integer", "minimum": 1, "maximum": 20}}, ["ref"])
_LINK = _object(
    {
        "kind": {"type": "string", "enum": list(links.LINK_KINDS)},
        "ref": _S,
        "id": _S,
        "since": _S,
        "until": _S,
        "scope": _S,
        "label": _S,
    },
    ["kind"],
)
_TARGET = _object({"agent": _S, "group": _S}, [])
_HIGHLIGHT = _object(
    {
        "targets": {"type": "array", "items": _TARGET, "minItems": 1, "maxItems": 30},
        "mode": {"type": "string", "enum": ["replace", "add"]},
        "strength": {"type": "string", "enum": ["primary", "candidate"]},
        "label": _S,
    },
    ["targets"],
)
_PLAN = _object(
    {
        "action": {
            "type": "string",
            "enum": ["send", "mark", "move", "handoff", "spawn", "kill", "cleanup"],
        },
        "title": {"type": "string", "minLength": 1, "maxLength": 80},
        "why": {"type": "string", "maxLength": 300},
        "selector": {"type": "object"},
        "params": {"type": "object"},
    },
    ["action", "title"],
)


def _tool(name: str, description: str, schema: dict) -> dict:
    return {"name": name, "description": description, "inputSchema": schema}


TOOLS: list[dict[str, Any]] = [
    _tool("when", "Resolve a time phrase to explicit bounds with an offset.", WHEN_SCHEMA),
    _tool("activity", ACTIVITY_TEXT, ACTIVITY_SCHEMA),
    _tool("find", FIND_TEXT, FIND_SCHEMA),
    _tool("agents", "List agents, optionally of one group, machine or state.", _AGENTS),
    _tool("agent", "One agent: its card and the last things said.", _AGENT),
    _tool("groups", "The groups with their descriptions and counts.", _object({}, [])),
    _tool(
        "link",
        "Make a button for your answer and return its token, like [[L1]]. kind agent (ref), "
        "group (id or name), timeline (since and until with offsets, scope), settings.",
        _LINK,
    ),
    _tool(
        "highlight",
        "Mark agents or groups on the owner's screen; strength candidate when you are not sure.",
        _HIGHLIGHT,
    ),
    _tool(
        "propose_plan",
        "Propose a change (send, mark, move, handoff, spawn, kill, cleanup). Nothing runs: the "
        "owner sees every affected agent and decides. selector: {refs, group, states, host}; "
        "params by action: send {text}, mark {state}, move {group}, handoff {kind, model, note, "
        "mark_old}, spawn {prompt, cwd, kind, model, host, group, like}.",
        _PLAN,
    ),
]
_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}


def _capped(out: dict[str, Any], key: str, limit: int, *, oldest_first: bool = False) -> str:
    """The redacted JSON; items of ``key`` go until it fits, the oldest first if asked."""
    if not oldest_first:
        return json.dumps(activity.cap_json(out, limit, key), ensure_ascii=False)
    out = redact.value(out)
    while out[key] and len(json.dumps(out, ensure_ascii=False)) > limit:
        out[key].pop(0)
        out["truncated"] = True
    return json.dumps(out, ensure_ascii=False)


class TurnTools:
    """The tools of one turn; its links, highlights, plans and last verdict stay on it."""

    def __init__(
        self,
        app: Any,
        turn: dict[str, Any],
        emit: Callable[[str, dict], None],
        now: datetime,
        last_asked: datetime | None,
    ) -> None:
        self.app, self.turn, self._emit = app, turn, emit
        self.now, self.last_asked = now, last_asked
        self.links: dict[str, dict] = {}
        self.highlights: list[dict] = []
        self.plan_ids: list[str] = []
        self.verdict: str | None = None
        self.closed = False
        self._highlight_calls = 0
        self._lock = threading.Lock()

    def close(self) -> None:
        """The engine is gone. A call still at work gets a moment; what it makes after that is
        dropped (``_propose_plan``)."""
        self.closed = True
        if self._lock.acquire(timeout=CLOSE_S):
            self._lock.release()

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """An MCP CallToolResult. A refusal comes back as an error the model can read."""
        with self._lock:
            try:
                text, failed = self._run(name, args), False
            except NotFound as error:
                text, failed = str(error), True
            except (ActlError, ValueError) as error:
                text, failed = str(error), True
            except Exception:
                _log.exception("the tool %s failed", name)
                text, failed = "internal error", True
        if failed:
            text = ktext.cap(redact.text(text), 500)[0]
        return {"content": [{"type": "text", "text": text}], "isError": failed}

    def _run(self, name: str, args: dict[str, Any]) -> str:
        if self.closed:
            raise Refused("stale", OVER)
        schema = _SCHEMAS.get(name)
        if schema is None:
            raise Refused("bad_request", "unknown tool")
        unknown = set(args) - set(schema["properties"])
        missing = [k for k in schema["required"] if k not in args]
        if unknown or missing:
            what = f"unknown {sorted(unknown)}" if unknown else f"missing {missing}"
            raise Refused("bad_request", f"bad arguments: {what}")
        return getattr(self, f"_{name}")(args)

    def _when(self, args: dict) -> str:
        window = when.parse(str(args["phrase"])[:200], self.now, self.last_asked)
        if window is None:
            raise Refused("bad_request", "cannot read that time; give ISO bounds")
        return json.dumps(window)

    def _activity(self, args: dict) -> str:
        out = activity.activity(
            self.app.reader,
            self.app.booted,
            since=args["since"],
            until=args.get("until"),
            now=self.now,
            group=args.get("group"),
            agent=args.get("agent"),
            include=args.get("include"),
            limit=int(args.get("limit", 200)),
        )
        return json.dumps(out, ensure_ascii=False)  # already redacted and capped

    def _find(self, args: dict) -> str:
        out = topics.find(
            self.app.reader,
            self.app.booted,
            args["query"],
            group=args.get("group"),
            include_dead=args.get("include_dead", True),
            deep=args.get("deep", False),
            limit=max(1, min(10, int(args.get("limit", 6)))),
            now=self.now,
        )
        self.verdict = out["verdict"]
        return _capped(out, "candidates", OUT_MAX)

    def _row(self, card: Any, names: dict[str, str]) -> dict[str, Any]:
        return {
            "sid": card.sid,
            "ref": card.ref,
            "name": card.name,
            "state": card.state,
            "title": ktext.one_line(card.title, 160),
            "place": card.place,
            "group": names.get(card.group_id),
            "host": card.host,
            "since": card.state_since,
        }

    def _agents(self, args: dict) -> str:
        reader = self.app.reader
        cards = reader.cards()
        if args.get("group"):
            row = reader.group(args["group"])
            if row is None:
                raise NotFound(f"no group {args['group']!r}")
            cards = [c for c in cards if c.group_id == row["id"]]
        for key in ("host", "state"):
            if args.get(key):
                cards = [c for c in cards if getattr(c, key) == args[key]]
        names = {g["id"]: g["name"] for g in reader.groups()}
        cards = sorted(cards, key=lambda c: c.state == "dead")
        limit = max(1, min(200, int(args.get("limit", 100))))
        out = {"agents": [self._row(c, names) for c in cards[:limit]], "note": DATA_NOTE}
        out["truncated"] = len(cards) > limit
        return _capped(out, "agents", OUT_MAX)

    def _agent(self, args: dict) -> str:
        reader = self.app.reader
        card = reader.card(args["ref"])
        if card is None:
            raise NotFound(f"no agent {args['ref']!r}")
        names = {g["id"]: g["name"] for g in reader.groups()}
        turns = reader.transcript(card.ref, max(1, min(20, int(args.get("turns", 6)))))
        out = {
            "card": {**self._row(card, names), "attention": card.attention},
            "turns": [
                {"role": t["role"], "text": ktext.cap(t["text"], TURN_TEXT_MAX)[0]} for t in turns
            ],
            "note": DATA_NOTE,
        }
        return _capped(out, "turns", AGENT_MAX, oldest_first=True)

    def _groups(self, args: dict) -> str:
        out = {"groups": self.app.reader.groups(), "note": DATA_NOTE}
        return _capped(out, "groups", OUT_MAX)

    def _link(self, args: dict) -> str:
        if len(self.links) >= links.MAX_LINKS:
            raise Refused("bad_request", "limit of this turn reached")
        chip = links.link(args, self.app.reader, self.now)
        ident = f"L{len(self.links) + 1}"
        self.links[ident] = chip
        self._emit("link", {"id": ident, "target": chip, "label": chip["label"]})
        return json.dumps({"token": f"[[{ident}]]", "label": chip["label"]})

    def _highlight(self, args: dict) -> str:
        if self._highlight_calls >= links.MAX_HIGHLIGHT_CALLS:
            raise Refused("bad_request", "limit of this turn reached")
        self._highlight_calls += 1
        downgrade = self.verdict in ("unsure", "none")
        item = links.highlight(args, self.app.reader, downgrade=downgrade)
        self.highlights.append(item)
        self._emit("highlight", item)
        out: dict[str, Any] = {"highlighted": len(item["targets"]), "unknown": item["unknown"]}
        if downgrade and args.get("strength") != "candidate":
            out["note"] = "shown as a candidate: the last find was not clear"
        return json.dumps(out, ensure_ascii=False)

    def _propose_plan(self, args: dict) -> str:
        if len(self.plan_ids) >= MAX_PLANS:
            raise Refused("bad_request", "limit of this turn reached")
        plan = self.app.plans.propose(args, turn_id=self.turn["id"], thread_id=self.turn["thread"])
        if self.closed:  # nobody hears of it any more
            self.app.plans.cancel(plan["id"])
            raise Refused("stale", OVER)
        self.plan_ids.append(plan["id"])
        self._emit("plan", {"plan": plan})
        keys = ("id", "action", "title", "state", "warnings")
        out = {k: plan.get(k) for k in keys}
        rows = plan.get("rows", [])
        out["included"] = sum(1 for r in rows if r.get("include"))
        out["excluded"] = [
            {"sid": e.get("sid"), "reason": e.get("reason")} for e in plan.get("excluded", [])
        ]
        out["note"] = "proposed only: the owner decides on the card"
        return json.dumps(redact.value(out), ensure_ascii=False)[:OUT_MAX]
