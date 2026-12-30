"""The thread, its archives and the day's counts, as JSON files in the plugin's state directory.

Every file goes through ``api.store`` (docs/interfaces.md, 4.4: locked, atomic, mode 0600).
Free text is redacted and capped before it is written.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable
from datetime import datetime
from typing import Any

from agentctl_core.kernel import redact
from agentctl_core.kernel import text as ktext
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import NotFound, Refused

from . import links

TH_RE = re.compile(r"th-\d{6}-[0-9a-f]{6}")
CT_RE = re.compile(r"ct-[0-9a-f]{10}")
MAX_Q = 4000
MAX_ANSWER = 20000
TURNS_MAX = 60  # in the live thread; beyond that the oldest FOLD become summary lines
FOLD = 20
SUMMARY_MAX = 4000
TITLE_MAX = 60
NOTE_MAX = 2000
USAGE_DAYS = 14
USAGE = {"turns": 0, "usd": 0.0, "plan_steps": 0, "plan_starts": 0}


def new_turn_id() -> str:
    return "ct-" + secrets.token_hex(5)


def _clean(turn: dict[str, Any]) -> dict[str, Any]:
    """Redacted, and the two long texts capped."""
    out = redact.value(turn)
    for key, limit in (("q", MAX_Q), ("answer", MAX_ANSWER)):
        if key in out:
            out[key] = ktext.cap(out[key], limit)[0]
    return out


def summary_line(turn: dict[str, Any]) -> str:
    q = ktext.one_line(turn.get("q"), 80)
    answer = links.plain(turn.get("answer") or "", turn.get("chips") or {})
    first = re.split(r"(?<=[.!?])\s|\n", answer.strip(), maxsplit=1)[0]
    return f"Q: {q} → {ktext.one_line(first, 120)}"


def fold(thread: dict[str, Any]) -> None:
    """Move the oldest turns into the summary, which keeps its last SUMMARY_MAX characters."""
    while len(thread["turns"]) > TURNS_MAX:
        old, thread["turns"] = thread["turns"][:FOLD], thread["turns"][FOLD:]
        lines = "\n".join(summary_line(t) for t in old)
        thread["summary"] = f"{thread['summary']}\n{lines}".strip()[-SUMMARY_MAX:]


class Store:
    def __init__(self, api: Any) -> None:
        self._api = api

    def _now(self) -> float:
        return self._api.clock.now()

    def _fresh(self) -> dict[str, Any]:
        now = self._now()
        day = datetime.fromtimestamp(now).strftime("%y%m%d")
        return {
            "id": f"th-{day}-{secrets.token_hex(3)}",
            "started": iso(now),
            "title": "",
            "summary": "",
            "last_asked": None,
            "next_seq": 1,
            "promoted": None,
            "turns": [],
        }

    def thread(self) -> dict[str, Any]:
        store = self._api.store("thread")
        data = store.read()
        if "id" in data:
            return data
        return store.update(lambda d: None if "id" in d else {**d, **self._fresh()})

    def update_thread(self, fn: Callable[[dict], dict | None]) -> dict[str, Any]:
        self.thread()
        return self._api.store("thread").update(fn)

    def add_turn(
        self, turn: dict[str, Any], check: Callable[[dict], None] | None = None
    ) -> dict[str, Any]:
        """Append; ``check`` sees the thread under the same lock, may refuse, and may still fill
        in the turn."""
        added: dict[str, Any] = {}

        def change(thread: dict) -> dict:
            if check:
                check(thread)
            added.update(_clean(turn))
            added["seq"] = thread["next_seq"]
            thread["next_seq"] += 1
            thread["title"] = thread["title"] or ktext.one_line(added["q"], TITLE_MAX)
            thread["turns"].append(added)
            fold(thread)
            return thread

        self.update_thread(change)
        return added

    def patch_turn(self, turn_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        clean, found = _clean(patch), {}

        def change(thread: dict) -> dict:
            turn = next((t for t in thread["turns"] if t["id"] == turn_id), None)
            if turn is None:
                raise NotFound(f"no turn {turn_id}")
            turn.update(clean)
            found.update(turn)
            return thread

        self.update_thread(change)
        return found

    def turn(self, turn_id: str) -> dict[str, Any]:
        for turn in self.thread()["turns"]:
            if turn["id"] == turn_id:
                return turn
        raise NotFound(f"no turn {turn_id}")

    def view(self, *, before: int | None = None, limit: int = 20) -> dict[str, Any]:
        thread = self.thread()
        turns = [t for t in thread["turns"] if before is None or t["seq"] < before]
        limit = max(0, limit)
        shown = turns[len(turns) - limit :] if limit < len(turns) else turns
        keys = ("id", "title", "started", "summary", "promoted")
        return {
            **{k: thread[k] for k in keys},
            "turns": shown,
            "more": len(shown) < len(turns),
        }

    def new_topic(self) -> dict[str, Any]:
        """Archive the thread and start a new one; open plans stay confirmable."""

        def change(thread: dict) -> dict:
            if thread.get("promoted"):
                raise Refused("busy", "return to quick mode before starting a new topic")
            if any(t["state"] == "running" for t in thread["turns"]):
                raise Refused("busy", "one question at a time")
            if thread["turns"] or thread["summary"]:
                ended = {**thread, "ended": iso(self._now())}
                ended.pop("rev", None)
                self._api.store(f"archive-{thread['id']}").write(ended)
            return {**thread, **self._fresh()}

        return self.update_thread(change)

    def _archive_ids(self) -> list[str]:
        folder = self._api.store("thread").path.parent
        names = (p.stem.removeprefix("archive-") for p in folder.glob("archive-*.json"))
        return [n for n in names if TH_RE.fullmatch(n)]

    def archives(self) -> list[dict[str, Any]]:
        out = []
        for thread_id in self._archive_ids():
            data = self._api.store(f"archive-{thread_id}").read()
            if "id" in data:
                row = {k: data.get(k) for k in ("id", "title", "started", "ended")}
                out.append({**row, "turns": len(data.get("turns", []))})
        return sorted(out, key=lambda r: (parse(r["ended"]), r["id"]), reverse=True)

    def archive(self, thread_id: str) -> dict[str, Any]:
        if not TH_RE.fullmatch(thread_id) or thread_id not in self._archive_ids():
            raise NotFound("no such thread")
        return self._api.store(f"archive-{thread_id}").read()

    def delete_archive(self, thread_id: str | None) -> int:
        """One archive, or all of them with None; returns how many went."""
        if thread_id is not None:
            self.archive(thread_id)
        ids = self._archive_ids() if thread_id is None else [thread_id]
        for one in ids:
            self._api.store(f"archive-{one}").remove()
        return len(ids)

    def prune(self, conf: Any, now: float) -> None:
        for index, row in enumerate(self.archives()):
            if index >= conf.archive_max or now - parse(row["ended"]) > conf.archive_days * 86400:
                self._api.store(f"archive-{row['id']}").remove()

    def usage(self, day: str) -> dict[str, Any]:
        return {**USAGE, **self._api.store("usage").read().get("days", {}).get(day, {})}

    def count(self, day: str, **adds: float) -> dict[str, Any]:
        def change(data: dict) -> dict:
            days = data.get("days", {})
            row = {**USAGE, **days.get(day, {})}
            for key, value in adds.items():
                row[key] = round(row[key] + value, 4)
            days[day] = row
            data["days"] = {d: days[d] for d in sorted(days)[-USAGE_DAYS:]}
            return data

        return self._api.store("usage").update(change)["days"][day]

    def charge(self, day: str, adds: dict[str, int], limits: dict[str, int]) -> bool:
        """``count``, unless one of the counts would pass its limit: check and add in one, so
        that two runs cannot both take the last step."""
        taken = []

        def change(data: dict) -> dict | None:
            days = data.get("days", {})
            row = {**USAGE, **days.get(day, {})}
            if any(row[key] + value > limits[key] for key, value in adds.items()):
                return None
            for key, value in adds.items():
                row[key] += value
            days[day] = row
            data["days"] = {d: days[d] for d in sorted(days)[-USAGE_DAYS:]}
            taken.append(True)
            return data

        self._api.store("usage").update(change)
        return bool(taken)

    def note(self, turn_id: str, owner: str, text: str) -> dict[str, Any]:
        """Another plugin's note on a turn of the live thread or of an archive."""
        note = {"text": ktext.cap(redact.text(text), NOTE_MAX)[0], "at": iso(self._now())}
        self.thread()
        names = ["thread", *(f"archive-{i}" for i in self._archive_ids())]
        for name in names:
            found: dict[str, Any] = {}

            def change(data: dict, found: dict = found) -> dict | None:
                turn = next((t for t in data.get("turns", []) if t["id"] == turn_id), None)
                if turn is None:
                    return None
                turn.setdefault("notes", {})[owner] = note
                found.update(turn)
                return data

            self._api.store(name).update(change)
            if found:
                return found
        raise NotFound(f"no turn {turn_id}")
