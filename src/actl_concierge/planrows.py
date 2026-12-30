"""What a plan is made of: the checked parameters of each action, the agents a selector names,
why one of them cannot take part, the risk flags of a text and the line that asks for the confirm.

Nothing here writes or acts. Every refusal is a sentence the model or the owner can read.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from agentctl_core.kernel import redact
from agentctl_core.kernel import text as ktext
from agentctl_core.kernel.errors import Refused

from . import engines, mentions

ACTIONS = ("send", "mark", "move", "handoff", "spawn", "kill", "cleanup")
LIVE_STATES = (
    "working",
    "background",
    "waiting_input",
    "needs_permission",
    "error",
    "limited",
    "done",
    "idle",
)
MAX_ROWS = 50
MAX_TEXT, MAX_NOTE, MAX_TITLE, MAX_WHY, MAX_REF, MAX_CWD = 4000, 2000, 80, 300, 200, 1024
KINDS = ("claude", "codex", "opencode")
STARTS = ("spawn", "handoff")  # actions that start an agent count against the daily starts
# the param each action sends to an agent: risk-flagged, shown in full
TEXT_OF = {"send": "text", "spawn": "prompt", "handoff": "note"}
RISKS = (
    ("push", r"\bpush(ing|ed)?\b"),
    ("force", r"\bforce\b|--force|-f\b"),
    ("merge", r"\bmerg(e|ing|ed)\b"),
    ("rebase", r"\brebas(e|ing)\b"),
    ("reset --hard", r"reset\s+--hard"),
    ("rm -rf", r"rm\s+-\w*r\w*f|rm\s+-\w*f\w*r"),
    ("delete", r"\bdelet(e|ing)\b|\bdel\b"),
    ("drop", r"\bdrop\b"),
    ("credentials", r"credential|token|password|passwd|secret|api[_-]?key|‹redacted"),
    ("sudo", r"\bsudo\b"),
    ("url", r"https?://"),
)
PARAMS = {
    "send": {"text"},
    "mark": {"state"},
    "move": {"group"},
    "handoff": {"kind", "model", "note", "mark_old"},
    "spawn": {"prompt", "cwd", "kind", "model", "host", "group", "like"},
    "kill": set(),
    "cleanup": set(),
}
_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,79}")
# characters that reorder or hide what a person reads
_HIDDEN = re.compile(
    "[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff]"
)


def bad(text: str) -> Refused:
    return Refused("bad_request", text)


def visible(value: Any) -> str:
    """Only what can be seen: no terminal escapes, control characters or direction marks. What
    a plan shows is then what it sends."""
    text = ktext.strip_ansi(str(value or "")).replace("\r\n", "\n").replace("\r", "\n")
    text = _HIDDEN.sub("", text)
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c)[0] != "C")


def line(value: Any, limit: int) -> str:
    """One visible, redacted line."""
    return ktext.one_line(redact.text(visible(value)), limit)


def header(plan_id: str) -> str:
    """The server-made first line of a plan's message."""
    return f"[concierge plan {plan_id}, confirmed by the owner]\n"


def risks(text: Any) -> list[str]:
    """The risk flags of a text the plan would send: they never block, but need the
    acknowledgement."""
    found = str(text or "")
    return [name for name, rx in RISKS if re.search(rx, found, re.I)]


def plan_risks(plan: dict[str, Any]) -> list[str]:
    key = TEXT_OF.get(plan["action"])
    return risks(plan["params"].get(key)) if key else []


# -- params ----------------------------------------------------------------------------------


def _text(value: Any, name: str, limit: int, *, empty: bool = False) -> str:
    if not isinstance(value, str):
        raise bad(f"params.{name} is text")
    text = visible(value).strip()
    if len(text) > limit or not (text or empty):
        raise bad(f"params.{name} has {0 if empty else 1}..{limit} characters")
    text = redact.text(text)
    if token := mentions.found(text):
        raise bad(mentions.refusal(f"params.{name}", token))
    return text


def _model(value: Any, kind: str) -> str | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not _MODEL_RE.fullmatch(value):
        raise bad("params.model is not a model name")
    if engines.model_denied(kind, value):
        raise bad("the model is denied by [models] deny")
    return value


def _kind(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if value not in KINDS:
        raise bad(f"params.kind is one of {', '.join(KINDS)}")
    return value


def _group(reader: Any, value: Any) -> dict[str, Any]:
    row = reader.group(value) if isinstance(value, str) else None
    if row is None:
        raise bad("unknown group; use one that exists")
    return row


def _cwd(value: Any) -> str:
    ok = isinstance(value, str) and 0 < len(value) <= MAX_CWD and visible(value) == value
    if not ok or "\n" in value or "\t" in value or redact.text(value) != value:
        raise bad("params.cwd is a directory: /... or ~/...")
    if not (value.startswith("/") or value == "~" or value.startswith("~/")):
        raise bad("params.cwd is a directory: /... or ~/...")
    return value


def _handoff_params(p: dict[str, Any]) -> dict[str, Any]:
    kind = _kind(p.get("kind"))
    mark_old = p.get("mark_old") or None
    if mark_old not in (None, "done", "idle"):
        raise bad("params.mark_old is done or idle")
    return {
        "kind": kind,
        "model": _model(p.get("model"), kind or "claude"),
        "note": _text(p.get("note") or "", "note", MAX_NOTE, empty=True),
        "mark_old": mark_old,
    }


def _spawn_params(p: dict[str, Any], reader: Any) -> dict[str, Any]:
    like = None
    if p.get("like"):
        like = reader.card(p["like"]) if isinstance(p["like"], str) else None
        if like is None:
            raise bad("params.like: unknown agent")
    kind = _kind(p.get("kind") or (like.kind if like else None)) or "claude"
    host = p.get("host") or (like.host if like else None)
    if host is not None and host not in [h["name"] for h in reader.hosts()]:
        raise bad("params.host: unknown machine")
    group = _group(reader, p["group"]) if p.get("group") else None
    return {
        "prompt": _text(p.get("prompt"), "prompt", MAX_TEXT),
        "cwd": _cwd(p.get("cwd") or (like.cwd if like else None)),
        "kind": kind,
        "model": _model(p.get("model"), kind),
        "host": host,
        "group": group["id"] if group else None,
        "group_name": group["name"] if group else None,
    }


def clean_params(action: str, params: Any, reader: Any) -> dict[str, Any]:
    """``params`` for ``action`` in the stored form."""
    if params is not None and not isinstance(params, dict):
        raise bad("params is an object")
    p = params or {}
    allowed = PARAMS[action]
    if set(p) - allowed:
        raise bad(f"{action} takes: {', '.join(sorted(allowed)) or 'no params'}")
    if action == "send":
        return {"text": _text(p.get("text"), "text", MAX_TEXT)}
    if action == "mark":
        if "state" not in p or p["state"] not in ("done", "idle", "working", None):
            raise bad("mark needs params.state: done, idle, working or null")
        return {"state": p["state"]}
    if action == "move":
        row = _group(reader, p.get("group"))
        return {"group": row["id"], "group_name": row["name"]}
    if action == "handoff":
        return _handoff_params(p)
    if action == "spawn":
        return _spawn_params(p, reader)
    return {}


# -- selection -------------------------------------------------------------------------------


def _strings(value: Any, name: str, limit: int, size: int) -> list[str]:
    ok = isinstance(value, list) and len(value) <= limit
    if not ok or not all(isinstance(v, str) and 0 < len(v) <= size for v in value):
        raise bad(f"selector.{name} is a list of at most {limit} names")
    return value


def clean_selector(selector: Any) -> dict[str, Any]:
    if not isinstance(selector, dict) or set(selector) - {"refs", "group", "states", "host"}:
        raise bad("selector: refs, group, states, host")
    out: dict[str, Any] = {}
    if selector.get("refs"):
        out["refs"] = _strings(selector["refs"], "refs", MAX_ROWS, MAX_REF)
    if selector.get("states"):
        out["states"] = _strings(selector["states"], "states", 20, 40)
        if set(out["states"]) - {*LIVE_STATES, "dead"}:
            raise bad("selector.states: unknown state")
    for key in ("group", "host"):
        value = selector.get(key)
        if value:
            if not isinstance(value, str) or len(value) > MAX_REF:
                raise bad(f"selector.{key} is a name")
            out[key] = value
    if not out:
        raise bad("name the agents: selector refs, group, states or host")
    return out


def _outside(card: Any, selector: dict[str, Any]) -> str | None:
    if selector.get("states") and card.state not in selector["states"]:
        return "not in the chosen states"
    if selector.get("host") and card.host != selector["host"]:
        return "on another machine"
    return None


def select(action: str, selector: dict[str, Any], reader: Any) -> tuple[list[Any], list[dict]]:
    """(cards that are asked for, what was asked for and left out). Named agents are taken as
    they are; a group or a sweep takes the live ones (cleanup: the dead ones) unless states say
    otherwise."""
    found: dict[str, Any] = {}
    left: list[dict] = []
    for text in selector.get("refs") or []:
        card = reader.card(text)
        if card is None:
            left.append({"ref": line(text, 80), "sid": "", "reason": "unknown agent"})
            continue
        why = _outside(card, selector)
        if why:
            left.append({"ref": card.ref, "sid": card.sid, "reason": why})
        else:
            found[card.ref] = card
    if selector.get("group") or not selector.get("refs"):
        cards = reader.cards(include_sub=True)
        if selector.get("group"):
            row = _group(reader, selector["group"])
            cards = [c for c in cards if c.group_id == row["id"]]
        states = selector.get("states") or (("dead",) if action == "cleanup" else LIVE_STATES)
        for card in cards:
            if card.state in states and selector.get("host") in (None, card.host):
                found.setdefault(card.ref, card)
    total = len(found) + len(left)
    if total > MAX_ROWS:
        raise bad(f"too many agents ({total}); narrow it down")
    return list(found.values()), left


def exclusion(action: str, card: Any) -> str | None:
    """Why ``card`` cannot be part of ``action``, or None. Used at proposal and again at the
    run (a state may have changed)."""
    state = card.state
    if card.sub or not card.main:
        return "subagent"
    if state == "needs_permission" and action not in ("mark", "move"):
        return "waiting on a permission prompt"
    if state == "waiting_input" and action == "send":
        return "asking a question"
    if state == "dead" and action in ("send", "mark", "kill"):
        return "already ended"
    if state != "dead" and action == "cleanup":
        return "still running"
    if action in ("kill", "cleanup") and not card.state_since:
        return "state unknown"
    return None


# -- rows ------------------------------------------------------------------------------------


def _preview(plan: dict[str, Any], state: str) -> dict[str, str]:
    action, p = plan["action"], plan["params"]
    if action == "send":
        text = header(plan["id"]) + p["text"]
        return {"text": text}
    if action == "mark":
        return {"line": f"marked {p['state']}" if p["state"] else "mark removed"}
    if action == "move":
        return {"line": f"→ {p['group_name']}"}
    if action == "kill":
        return {"line": f"stops it ({state})"}
    if action == "cleanup":
        return {"line": "removes the ended agent"}
    if action == "handoff":
        kind, model = p["kind"] or "same program", p["model"] or "default model"
        return {"line": f"→ {kind} · {model}", "text": p["note"]}
    return {"line": f"new {p['kind']} agent in {p['cwd']}", "text": p["prompt"]}


def _row(**fields: Any) -> dict[str, Any]:
    return {**fields, "include": True, "reason": None, "status": None, "result": None}


def rows_of(
    plan: dict[str, Any], selector: dict[str, Any] | None, reader: Any
) -> tuple[list[dict], list[dict]]:
    """The rows of a plan against the fleet as it is now, and who is not included."""
    if plan["action"] == "spawn":  # one row: there is no agent to select
        p = plan["params"]
        row = _row(
            ref="new",
            sid="new",
            name="",
            title="",
            host=p["host"],
            place=p["cwd"],
            state="new",
            state_since=None,
            preview=_preview(plan, "new"),
        )
        return [row], []
    cards, excluded = select(plan["action"], selector or {}, reader)
    rows = []
    for card in cards:
        why = exclusion(plan["action"], card)
        if why:
            excluded.append({"ref": card.ref, "sid": card.sid, "reason": why})
            continue
        row = _row(
            ref=card.ref,
            sid=card.sid,
            name=line(card.name, 40),
            title=line(card.title, 80),  # as it was when the plan was made
            host=card.host,
            place=line(card.place, 80),
            state=card.state,
            state_since=card.state_since,
            preview=_preview(plan, card.state),
        )
        rows.append(row)
    return rows, excluded


def refresh_previews(plan: dict[str, Any]) -> None:
    for row in plan["rows"]:
        row["preview"] = _preview(plan, row["state"])


def agents_word(n: int) -> str:
    return f"{n} agent{'' if n == 1 else 's'}"


def confirm_line(plan: dict[str, Any]) -> dict[str, Any]:
    """What the confirm button says and what has to be acknowledged first."""
    rows = [r for r in plan["rows"] if r["include"]]
    action, p, n = plan["action"], plan["params"], len(rows)
    who = agents_word(n)
    label = {
        "send": f"Send to {who}",
        "mark": f"Mark {who} {p.get('state') or 'unmarked'}",
        "move": f"Move {who} to {p.get('group_name')}",
        "handoff": f"Hand off {who}",
        "spawn": f"Start {who}",
        "kill": f"Stop {who}",
        "cleanup": f"Remove {n} ended agent{'' if n == 1 else 's'}",
    }[action]
    active = sum(r["state"] in ("working", "background") for r in rows) if action == "kill" else 0
    return {
        "risks": plan_risks(plan),
        "danger": action in ("kill", "cleanup"),
        "active_stops": active,
        "label": label,
    }
