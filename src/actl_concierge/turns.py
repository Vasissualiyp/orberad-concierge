"""One question at a time: admission, the running turns of this process with their event rings,
Stop, Retry and the recovery of turns that never finished. ``turnrun`` runs one.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any

from agentctl_core.kernel import log
from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.errors import RateLimited, Refused
from agentctl_core.model.types import Event

from . import liveness, prompt, store, turnrun, when
from .engines import proc

RING_KEEP_S = 600  # finished turns' event rings stay this long for replay
FOLLOWUP_S = 30 * 60
STALE_EXTRA_S = 30
SHUTDOWN_S = 1.5  # the web server gives its workers two seconds in all
ASK_KEYS = ("route", "agent", "section")
_NAME_RE = re.compile(r"[a-z][a-z0-9-]{0,23}")
INTERRUPTED = {"code": "interrupted", "message": "The question was interrupted."}
_log = log.get("concierge")


class Ring:
    """Events of one turn or plan: ``seq`` from 1; safe to append from any thread."""

    def __init__(self) -> None:
        self._events: list[tuple[int, str, dict]] = []
        self._lock = threading.Lock()
        self.done = False
        self.finished_at: float | None = None

    def append(self, type: str, data: dict) -> int:
        with self._lock:
            seq = len(self._events) + 1
            self._events.append((seq, type, data))
            return seq

    def since(self, seq: int) -> list[tuple[int, str, dict]]:
        with self._lock:
            return self._events[max(0, seq) :]

    def finish(self, now: float) -> None:
        self.done, self.finished_at = True, now


def changed(app: Any, what: str, ident: str, state: str) -> None:
    """Tell every open view to reload; the event carries ids and states only."""
    try:
        data = {"what": what, "id": ident, "state": state}
        app.api.journal().append(Event("concierge.changed", data))
    except (OSError, ValueError) as error:
        _log.warning("cannot journal a change: %s", error)


def day_of(app: Any, conf: Any) -> tuple[str, int]:
    """(today in the owner's zone, seconds until the next day)."""
    now = datetime.fromtimestamp(app.api.clock.now(), conf.tz())
    tomorrow = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), now.tzinfo)
    return now.date().isoformat(), max(1, int(tomorrow.timestamp() - now.timestamp()))


def _checked_ctx(ctx: Any) -> dict[str, str]:
    if ctx is None:
        return {}
    if not isinstance(ctx, dict) or set(ctx) - set(ASK_KEYS):
        raise Refused("bad_request", "ctx has only route, agent and section")
    for key, value in ctx.items():
        ok = isinstance(value, str) and (
            0 < len(value) <= prompt.REF_ID_MAX and value.isprintable()
            if key == "agent"
            else _NAME_RE.fullmatch(value) is not None
        )
        if not ok:
            raise Refused("bad_request", f"bad ctx {key}")
    return dict(ctx)


class TurnBook:
    """Running and recently finished turns of this process."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self._lock = threading.Lock()
        self._rings: dict[str, Ring] = {}
        self._stops: dict[str, threading.Event] = {}  # the turns running here
        self._threads: dict[str, threading.Thread] = {}
        self.closing = threading.Event()  # this process is going: its turns are interrupted

    def _window(self, text: str, now: datetime, thread: dict) -> dict | None:
        """The window the question names; else the previous turn's, when that was just now."""
        last = thread.get("last_asked")
        asked = datetime.fromtimestamp(parse(last), now.tzinfo) if last else None
        found = when.find(text, now, asked)
        if found or not thread["turns"]:
            return found
        previous = thread["turns"][-1]
        fresh = now.timestamp() - parse(previous["at"]) < FOLLOWUP_S
        return previous.get("window") if fresh else None

    def _admit(self, thread: dict) -> None:
        from . import promote  # it imports this module

        if promote.starting():
            raise Refused("busy", "the concierge is being continued as an agent")
        promoted = thread.get("promoted")
        if promoted:
            raise Refused(
                "busy",
                f"the concierge runs as agent {promoted.get('sid')}; return to quick mode first",
            )
        if any(t["state"] == "running" for t in thread["turns"]):
            raise Refused("busy", "one question at a time")

    def _caps(self, conf: Any) -> str:
        day, left = day_of(self.app, conf)
        used = self.app.store.usage(day)
        over = None
        if used["turns"] >= conf.turns_per_day:
            over = "questions"
        elif conf.models_on and used["usd"] >= conf.usd_per_day > 0:
            over = "model cost"
        if over:
            error = RateLimited(left)
            error.args = (f"daily limit reached: {over}",)
            raise error
        return day

    def ask(
        self,
        text: str,
        *,
        ctx: dict | None = None,
        refs: list | None = None,
        via: str,
        wait: bool = False,
        engine: str | None = None,
        spoken: bool = False,
    ) -> dict[str, Any]:
        """Admit and store the question, then run it in a thread (``wait``: and wait for it).
        ``engine`` forces one by id (the command line); ``spoken``: the answer is heard."""
        question = text.strip() if isinstance(text, str) else ""
        if not 0 < len(question) <= store.MAX_Q:
            raise Refused("bad_request", f"a question has 1..{store.MAX_Q} characters")
        ctx, refs = _checked_ctx(ctx), prompt.clean_refs(refs)
        self.recover()
        conf = self.app.conf()
        day = self._caps(conf)
        now = datetime.fromtimestamp(self.app.api.clock.now(), conf.tz())
        turn = {
            "id": store.new_turn_id(),
            "at": now.isoformat(timespec="seconds"),
            "q": question,
            "spoken": spoken,
            "ctx": ctx,
            "refs": refs,
            "window": None,
            "state": "running",
            "engine": "offline",
            "model": "",
            "answer": "",
            "chips": {},
            "highlights": [],
            "plans": [],
            "tools": [],
            "error": None,
            "cost_usd": None,
            "ms": 0,
            "banner": None,
            "notes": {},
            "runner": True,  # held by a lock while it runs, see liveness
        }
        ring, stop, seen = Ring(), threading.Event(), {}

        def check(thread: dict) -> None:
            self._admit(thread)
            turn["window"] = self._window(question, now, thread)
            seen.update(thread)

        lock = liveness.hold(self.app.api, turn["id"])
        try:
            with self._lock:
                added = self.app.store.add_turn(turn, check)
                self._rings[added["id"]], self._stops[added["id"]] = ring, stop
        except BaseException:
            lock.release()
            raise
        self.app.store.count(day, turns=1)
        changed(self.app, "turn", added["id"], "running")
        job = turnrun.Job(self.app, added, seen, ring, stop, now, day, engine)
        thread = threading.Thread(target=self._run, args=(job, lock), daemon=True)
        with self._lock:
            self._threads[added["id"]] = thread
        thread.start()
        if not wait:
            stream = f"/api/x/concierge/stream?turn={added['id']}"
            return {"turn": added["id"], "stream": stream}
        try:
            thread.join()
        except KeyboardInterrupt:
            stop.set()
            thread.join()
        return self.app.store.turn(added["id"])

    def _run(self, job: turnrun.Job, lock: liveness.Lock) -> None:
        try:
            job.run()
        finally:
            lock.release()
            with self._lock:
                self._stops.pop(job.turn["id"], None)
                self._threads.pop(job.turn["id"], None)
            job.ring.finish(self.app.api.clock.now())

    def shutdown(self) -> None:
        """The process stops: end its engines and keep their turns as interrupted."""
        self.closing.set()
        with self._lock:
            stops, threads = list(self._stops.values()), list(self._threads.values())
        for event in stops:
            event.set()
        proc.stop_all()
        deadline = time.monotonic() + SHUTDOWN_S
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))

    def retry(self, turn_id: str, *, via: str) -> dict[str, Any]:
        """The same question again, as a new turn."""
        turn = self.app.store.turn(turn_id)
        if turn["state"] == "running":
            raise Refused("busy", "one question at a time")
        spoken = turn.get("spoken") is True
        return self.ask(turn["q"], ctx=turn["ctx"], refs=turn["refs"], via=via, spoken=spoken)

    def stop(self, turn_id: str) -> dict[str, str]:
        with self._lock:
            event = self._stops.get(turn_id)
        if event is not None:
            event.set()
        return {"state": self.app.store.turn(turn_id)["state"]}

    def ring(self, turn_id: str) -> Ring | None:
        now = self.app.api.clock.now()
        with self._lock:
            for key, ring in list(self._rings.items()):
                if ring.done and now - ring.finished_at > RING_KEEP_S:
                    del self._rings[key]
            return self._rings.get(turn_id)

    def running(self) -> str | None:
        turns = self.app.store.thread()["turns"]
        return next((t["id"] for t in turns if t["state"] == "running"), None)

    def recover(self) -> None:
        """A running turn that no one runs any more (its process went) has failed. One without
        a runner's lock is given up after the longest a turn may take."""
        limit = self.app.conf().turn_timeout_s + STALE_EXTRA_S
        now = self.app.api.clock.now()

        with self._lock:
            mine = set(self._stops)  # read first: never hold this lock inside the store's

        def gone(turn: dict) -> bool:
            if turn.get("runner"):
                return not liveness.held(self.app.api, turn["id"])
            return now - parse(turn["at"]) > limit

        def change(thread: dict) -> dict | None:
            stale = [
                t
                for t in thread["turns"]
                if t["state"] == "running" and t["id"] not in mine and gone(t)
            ]
            for turn in stale:
                turn.update(state="failed", error=INTERRUPTED)
            return thread if stale else None

        self.app.store.update_thread(change)
