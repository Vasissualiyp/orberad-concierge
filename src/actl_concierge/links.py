"""The closed vocabulary of link targets, the highlights, and the tokens in an answer.

The model names a target; this module checks it against the fleet and makes a chip. The page
gets text with ``[[...]]`` tokens and the chips they stand for, never HTML.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from agentctl_core.kernel import redact
from agentctl_core.kernel import text as ktext
from agentctl_core.kernel.errors import Refused

from . import when

LINK_KINDS = ("agent", "group", "timeline", "settings")
MAX_LINKS, MAX_HIGHLIGHT_CALLS, MAX_HL_TARGETS = 40, 10, 30
LABEL_MAX = 60
ANSWER_MAX = 20000
TOKEN_RE = re.compile(r"\[\[(L\d{1,3}|A:[0-9a-f]{4,12}|G:[A-Za-z0-9._-]{1,120})\]\]")
_STRAY_TOKEN_RE = re.compile(r"\[\[([^\[\]\n]{0,200})\]\]")
_AGENT_RE = re.compile(r"@agent:([0-9a-f]{4,12})(?![0-9a-z])")
_GROUP_RE = re.compile(r'@group:"([^"\n]+)"|@group:([^\s\[\]]+)')
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_CHATTER = re.compile(
    r"highlight|\bchip|\blink|button|placeholder|\bstray\b|\bignore\b|in the app", re.I
)
THIN_CHARS = 20


def _bad(text: str) -> Refused:
    return Refused("bad_request", text)


def _label(value: Any, default: str) -> str:
    return ktext.one_line(redact.text(str(value or default)), LABEL_MAX)


def agent_chip(card: Any, label: Any = None) -> dict[str, Any]:
    return {
        "kind": "agent",
        "ref": card.ref,
        "sid": card.sid,
        "label": _label(label, card.name or card.sid),
    }


def group_chip(row: dict[str, Any], label: Any = None) -> dict[str, Any]:
    return {"kind": "group", "id": row["id"], "label": _label(label, row["name"])}


def _card(reader: Any, value: Any) -> Any:
    card = reader.card(value) if isinstance(value, str) else None
    if card is None:
        raise _bad("ref: unknown agent; resolve it first")
    return card


def _group(reader: Any, value: Any) -> dict[str, Any]:
    row = reader.group(value) if isinstance(value, str) else None
    if row is None:
        raise _bad("id: unknown group")
    return row


def link(args: dict[str, Any], reader: Any, now: datetime) -> dict[str, Any]:
    """The closed target schema: validate ``args`` for its kind and return the chip."""
    kind, label = args.get("kind"), args.get("label")
    if kind == "agent":
        return agent_chip(_card(reader, args.get("ref")), label)
    if kind == "group":
        return group_chip(_group(reader, args.get("id")), label)
    if kind == "settings":
        return {"kind": "settings", "label": _label(label, "Concierge settings")}
    if kind != "timeline":
        raise _bad(f"kind: use one of {', '.join(LINK_KINDS)}")
    since, until = args.get("since"), args.get("until")
    if not isinstance(since, str) or not isinstance(until, str):
        raise _bad("since and until: a timeline needs both, with the offset")
    try:
        lo, hi = when.check_window(since, until, now)
    except ValueError as error:
        raise _bad(f"since/until: {error}") from None
    scope = args.get("scope")
    if scope is not None:
        if not isinstance(scope, str):
            raise _bad("scope: group:<id>, an agent ref, or nothing")
        if scope.startswith("group:"):
            scope = f"group:{_group(reader, scope[6:])['id']}"
        else:
            scope = _card(reader, scope).ref
    window = when.label(
        datetime.fromtimestamp(lo, now.tzinfo), datetime.fromtimestamp(hi, now.tzinfo), now
    )
    return timeline_chip(scope, since, until, _label(label, window))


def timeline_chip(scope: str | None, since: str, until: str, label: str) -> dict[str, Any]:
    return {"kind": "timeline", "scope": scope, "since": since, "until": until, "label": label}


def highlight(args: dict[str, Any], reader: Any, *, downgrade: bool) -> dict[str, Any]:
    """1..30 agent or group targets; unknown ones are dropped and named in ``unknown``."""
    targets = args.get("targets")
    if not isinstance(targets, list) or not 1 <= len(targets) <= MAX_HL_TARGETS:
        raise _bad(f"targets: 1..{MAX_HL_TARGETS}")
    out, unknown = [], []
    for target in targets:
        item = target if isinstance(target, dict) else {}
        agent, group = item.get("agent"), item.get("group")
        card = reader.card(agent) if isinstance(agent, str) else None
        row = reader.group(group) if isinstance(group, str) else None
        if card is not None:
            out.append({"kind": "agent", "ref": card.ref, "sid": card.sid})
        elif row is not None:
            out.append({"kind": "group", "id": row["id"], "name": row["name"]})
        else:
            unknown.append(_label(agent or group, "?"))
    if not out:
        raise _bad("targets: none of them is known")
    mode = args.get("mode") or "replace"
    if mode not in ("replace", "add"):
        raise _bad("mode: replace | add")
    strength = args.get("strength") or "primary"
    if strength not in ("primary", "candidate"):
        raise _bad("strength: primary | candidate")
    return {
        "targets": out,
        "mode": mode,
        "strength": "candidate" if downgrade else strength,
        "label": _label(args.get("label"), ""),
        "unknown": unknown,
    }


def strip_stray_tokens(text: str, chips: dict[str, Any] | None = None) -> str:
    """Every ``[[...]]`` that is not a chip's token (tool names, placeholders, unknown ids) goes."""
    chips = chips or {}
    previous = None
    while previous != text:  # "[[[[x]]L1]]" must not leave a token behind
        previous = text
        text = _STRAY_TOKEN_RE.sub(lambda m: m.group(0) if m.group(1) in chips else "", text)
    return text


def finalize(text: str, chips: dict[str, Any], reader: Any) -> tuple[str, dict[str, Any]]:
    """The answer as it is kept: known ``@agent:`` and ``@group:`` mentions become tokens, stray
    tokens and control characters go. Returns the text and the chips it uses."""
    chips = dict(chips)
    by_sid = {c.sid: c for c in reader.cards(include_sub=True)}
    groups = reader.groups()
    by_id = {g["id"]: g for g in groups}

    def group_named(name: str) -> dict[str, Any] | None:
        found = [g for g in groups if g["name"].casefold() == name.casefold()]
        return found[0] if len(found) == 1 else None

    def agent_repl(m: re.Match) -> str:
        card = by_sid.get(m.group(1))
        if card is None:
            return m.group(0)
        chips[f"A:{card.sid}"] = agent_chip(card)
        return f"[[A:{card.sid}]]"

    def group_repl(m: re.Match) -> str:
        name, trail = m.group(1) or m.group(2), ""
        if m.group(1) is None:
            trimmed = name.rstrip(".,;:!?)")
            name, trail = trimmed, name[len(trimmed) :]
        row = group_named(name)
        if row is None:
            return m.group(0)
        chips[f"G:{row['id']}"] = group_chip(row)
        return f"[[G:{row['id']}]]" + trail

    text = redact.text(_CONTROL.sub("", str(text or "")))
    text = _GROUP_RE.sub(group_repl, _AGENT_RE.sub(agent_repl, text))
    for token in TOKEN_RE.findall(text):  # a token the model wrote itself for a real target
        if token.startswith("A:") and token[2:] in by_sid:
            chips[token] = agent_chip(by_sid[token[2:]])
        elif token.startswith("G:") and token[2:] in by_id:
            chips[token] = group_chip(by_id[token[2:]])
    text = strip_stray_tokens(text, chips)[:ANSWER_MAX]
    text = re.sub(r"\[\[[^\[\]]*\]?$", "", text)  # the cap cut a token in two
    used = set(TOKEN_RE.findall(text))
    return text, {k: v for k, v in chips.items() if k in used}


def plain(text: str, chips: dict[str, Any]) -> str:
    """Tokens as "[label]", for the command line and summaries."""
    return TOKEN_RE.sub(
        lambda m: f"[{chips[m.group(1)]['label']}]" if m.group(1) in chips else "", text
    )


def _words(answer: str) -> str:
    return re.sub(r"\[\[[^\]]*\]\]|@agent:[0-9a-f]{4,12}|@group:(\"[^\"]+\"|\S+)", "", answer)


def has_substance(answer: str) -> bool:
    """True when the answer has a sentence of more than ~40 chars that is not highlight or link
    talk (tokens removed)."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", _words(str(answer or ""))):
        if len(sentence.strip()) > 40 and not _CHATTER.search(sentence):
            return True
    return False


def thin(answer: str) -> bool:
    """Empty, only chips, or only talk about highlights and buttons: the records must be added."""
    if len(_words(str(answer or "")).strip()) < THIN_CHARS:
        return True
    return bool(_CHATTER.search(answer)) and not has_substance(answer)
