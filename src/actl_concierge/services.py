"""The service ``concierge.threads`` 1.0 for other plugins: finished turns, and their notes on
them (a voice or an escalation plugin)."""

from __future__ import annotations

import re
from typing import Any

from agentctl_core.kernel import redact
from agentctl_core.kernel import text as ktext
from agentctl_core.kernel.errors import NotFound, Refused

from . import app, links

TURNS_MAX = 12
ANSWER_MAX = 4000
_OWNER_RE = re.compile(r"[a-z][a-z0-9-]{1,40}")


def _public(turn: dict[str, Any]) -> dict[str, Any]:
    answer = redact.text(links.plain(turn.get("answer") or "", turn.get("chips") or {}))
    keys = ("id", "seq", "at", "state", "engine", "q")
    return {
        **{k: turn.get(k) for k in keys},
        "spoken": turn.get("spoken") is True,
        "error": (turn.get("error") or {}).get("code"),
        "answer": ktext.cap(answer, ANSWER_MAX)[0],
        # ok is None for a step that had not ended when the turn did
        "tools": [{"name": t["name"], "ok": t.get("ok")} for t in turn.get("tools") or []],
        "notes": turn.get("notes") or {},
    }


class Threads:
    """Reaches the booted plugin only when called."""

    def turns(
        self, thread: str | None = None, *, upto: str | None = None, n: int = 6
    ) -> list[dict[str, Any]]:
        """Finished turns of the live thread or of an archive, oldest first, ending at ``upto``."""
        store = app.get().store
        live = store.thread()
        data = live if thread in (None, live["id"]) else store.archive(thread)
        done = [t for t in data["turns"] if t["state"] != "running"]
        if upto is not None:
            index = next((i for i, t in enumerate(done) if t["id"] == upto), None)
            if index is None:
                raise NotFound(f"no turn {upto}")
            done = done[: index + 1]
        return [_public(t) for t in done[-max(1, min(TURNS_MAX, n)) :]]

    def note(self, turn_id: str, owner: str, text: str) -> dict[str, Any]:
        """``owner`` is the calling plugin's id."""
        if not isinstance(owner, str) or not _OWNER_RE.fullmatch(owner):
            raise Refused("bad_request", "owner is a plugin id")
        if not isinstance(text, str):
            raise Refused("bad_request", "a note is text")
        return _public(app.get().store.note(turn_id, owner, text))

    def notes(self, turn_id: str) -> dict[str, Any]:
        store = app.get().store
        threads = [store.thread(), *(store.archive(r["id"]) for r in store.archives())]
        for data in threads:
            for turn in data["turns"]:
                if turn["id"] == turn_id:
                    return turn.get("notes") or {}
        raise NotFound(f"no turn {turn_id}")
