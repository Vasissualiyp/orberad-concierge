"""Answers from the fleet's records, without a model: also the safety net of a model's answer."""

from __future__ import annotations

import re
import threading
from datetime import datetime
from typing import Any

from agentctl_core.kernel import text as ktext

from .. import activity, links, topics, when, words
from . import EngineResult

NEEDS_STATES = activity.NEEDS_STATES
AGENT_ROWS = 8
SPOKEN_NAMES = 3
NOBODY = "Nobody needs you right now."
_ME = re.compile(r"\bneeds?\s+(me|you|my)\b|\bwaiting\s+(for|on)\s+(me|you)\b", re.I)
_WHO = re.compile(r"\b(who|which agent|what agent|anyone)\b", re.I)
# what stands between "who" and the subject: "who is on the parser"
_LEADING = frozenset("is are was were be on in at of to for the a an with doing does about".split())


def _highlight(cards: list[Any], strength: str, label: str) -> list[dict[str, Any]]:
    if not cards:
        return []
    targets = [{"kind": "agent", "ref": c.ref, "sid": c.sid} for c in cards[:30]]
    return [
        {
            "targets": targets,
            "mode": "replace",
            "strength": strength,
            "label": ktext.one_line(label, 60),
            "unknown": [],
        }
    ]


def _mentions(sids: list[str]) -> str:
    return ", ".join(f"@agent:{sid}" for sid in sids)


def _needs_line(sids: list[str]) -> str:
    return f"Needs you now: {_mentions(sids[:12])}" if sids else NOBODY


def activity_text(found: dict[str, Any]) -> str:
    """Per group what happened, who needs the owner, then the agents, newest first."""
    lines = []
    for g in found["groups"]:
        lines.append(
            f"- {g['name'] or 'group'}: {g['agents']} agents, {g['finished']} finished, "
            f"{g['failed']} failed, {g['needs_now']} need you"
        )
    if not found["agents"]:
        lines.append("- nothing in that window.")
    lines.append(_needs_line(found["needs_you_now"]))
    for a in found["agents"][:AGENT_ROWS]:
        line = f"- @agent:{a['sid']} ({words.state(a['state_now'] or 'gone')})"
        if a["prompts"]:
            line += f": {ktext.one_line(a['prompts'][0]['text'], 80)}"
        lines.append(line)
    if found["hosts_down"]:
        lines.append("Hosts down: " + ", ".join(found["hosts_down"]))
    return "\n".join(lines)


def _listed(sids: list[str]) -> str:
    named = [f"@agent:{sid}" for sid in sids[:SPOKEN_NAMES]]
    if len(sids) > SPOKEN_NAMES:
        named.append(f"{len(sids) - SPOKEN_NAMES} more")
    return named[0] if len(named) == 1 else f"{', '.join(named[:-1])} and {named[-1]}"


def _sentence(sids: list[str], one: str, many: str) -> str:
    if len(sids) == 1:
        return f"{_listed(sids)} {one}."
    return f"{len(sids)} agents {many}: {_listed(sids)}."


def spoken_text(need: list[str], rows: list[tuple[str, str]], down: list[str]) -> str:
    """What is said aloud before the records: who needs the owner first, then what finished, in
    full sentences. ``rows`` are the (sid, state) of the agents it is about."""
    done = [sid for sid, state in rows if state == "done"]
    working = sum(state in ("working", "background") for _, state in rows)
    said = [_sentence(need, "needs you", "need you") if need else NOBODY]
    if done:
        said.append(_sentence(done, "has finished", "have finished"))
    if working:
        said.append(f"{working} {'agent is' if working == 1 else 'agents are'} working.")
    if not rows:
        said.append("Nothing happened in that time.")
    if down:
        said.append(f"I cannot reach {' and '.join(down)}.")
    return " ".join(said)


def _aloud(said: str, records: str) -> str:
    """The sentences, then the records for the screen; what was just said is not said again."""
    kept = [line for line in records.split("\n") if line != NOBODY]
    return f"{said}\n\n" + "\n".join(kept)


def _counts(counts: dict[str, int]) -> str:
    return ", ".join(f"{n} {words.state(state)}" for state, n in sorted(counts.items()))


def _digest(reader: Any) -> str:
    cards = reader.cards()
    need = [c for c in cards if c.state in NEEDS_STATES]
    count = {
        "working": sum(c.state == "working" for c in cards),
        "done": sum(c.state == "done" for c in cards),
    }
    lines = [
        f"{len(cards)} agents: {count['working']} working, {len(need)} need you, "
        f"{count['done']} done.",
        _needs_line([c.sid for c in need]),
    ]
    for g in reader.groups():
        lines.append(f"- {g['name']}: {_counts(g['counts']) or 'empty'}")
    return "\n".join(lines)


def _counted(reader: Any, spoken: bool) -> str:
    if not spoken:
        return _digest(reader)
    cards = reader.cards()
    need = [c.sid for c in cards if c.state in NEEDS_STATES]
    down = [h["name"] for h in reader.hosts() if not h["up"]]
    said = spoken_text(need, [(c.sid, c.state) for c in cards], down)
    return _aloud(said, _digest(reader))


def _who(question: str, reader: Any, booted: Any, now: datetime) -> tuple[str, list] | None:
    """The answer to "who works on X"; None when the question is not of that kind."""
    if not _WHO.search(question):
        return None
    found = re.findall(r"[\w.-]+", _WHO.sub(" ", question))
    kept = [w for w in found if w.lower() not in topics.STOPWORDS]
    while kept and kept[0].lower() in _LEADING:
        del kept[0]
    query = " ".join(kept).rstrip(".")
    if len(query) < topics.QUERY_MIN:
        return None
    found = topics.find(reader, booted, query[: topics.QUERY_MAX], now=now)
    cands, verdict = found["candidates"], found["verdict"]
    if verdict == "none" or not cands:
        return f"No agent matches “{ktext.one_line(query, 80)}”.", []
    shown = cands[:1] if verdict == "clear" else cands[:3]
    cards = [c for c in (reader.card(row["ref"]) for row in shown) if c]
    if verdict == "clear":
        top = cands[0]
        evidence = next((e["text"] for e in top["evidence"]), "")
        text = f"@agent:{top['sid']} ({top['why']}): {ktext.one_line(evidence, 160)}"
    else:
        text = "Maybe: " + _mentions([c["sid"] for c in shown])
    return text, _highlight(cards, "primary" if verdict == "clear" else "candidate", query)


class OfflineEngine:
    id = "offline"
    label = "Offline: records only"

    def available(self, conf: Any) -> str | None:
        return None

    def answer(
        self,
        question: str,
        *,
        reader: Any,
        booted: Any,
        now: datetime,
        last_asked: datetime | None,
        window: dict | None,
        first: int = 1,
        spoken: bool = False,
    ) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
        """(text, chips, highlights). A question about who needs the owner gets the counts; "who
        works on" the topic search, unless it names a time itself; a time window its activity;
        anything else the counts. A timeline chip is numbered ``L<first>``. A ``spoken`` answer
        begins with what is said aloud."""
        if _ME.search(question):
            need = [c for c in reader.cards() if c.state in NEEDS_STATES]
            return _counted(reader, spoken), {}, _highlight(need, "primary", "Needs you")
        named = when.find(question, now, last_asked)
        if named is None:
            who = _who(question, reader, booted, now)
            if who:
                return who[0], {}, who[1]
        window = named or window
        if window is None:
            return _counted(reader, spoken), {}, []
        try:
            found = activity.activity(
                reader, booted, since=window["since"], until=window["until"], now=now
            )
        except ValueError as error:
            return f"I cannot read that window: {error}.\n{_digest(reader)}", {}, []
        token = f"L{first}"
        chip = links.timeline_chip(
            None, window["since"], window["until"], f"Timeline {window['label']}"
        )
        text = f"**{window['label']}**\n{activity_text(found)}\n[[{token}]]"
        if spoken:
            rows = [(a["sid"], a["state_now"]) for a in found["agents"]]
            said = spoken_text(found["needs_you_now"], rows, found["hosts_down"])
            text = _aloud(said, text)
        need = [c for c in (reader.card(s) for s in found["needs_you_now"]) if c]
        return text, {token: chip}, _highlight(need, "primary", "Needs you")

    def run(self, spec: Any, sink: Any, stop: threading.Event) -> EngineResult:
        """A turn calls ``answer`` itself: there is no prompt to run."""
        return EngineResult("", error="engine_failed", detail="the offline engine takes no prompt")
