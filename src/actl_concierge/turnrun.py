"""One turn from question to stored answer: choose the engine, run it behind the relay (or
answer from the records), put the answer in order, store it and tell the open views.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from agentctl_core.kernel import log, redact

from . import catchup, engines, links, prompt
from .engines import proc
from .enginetools import LABELS, TurnTools
from .toolhost import ToolHost

MODEL_OFF = "Model use is off: answered from the fleet's records."
NO_ENGINE = "No model engine is available: "
RECORDS = "From the records:\n"
FALLBACKS = 1
HOLD_MAX = 1000  # an unfinished word longer than this is not held back any further
_log = log.get("concierge")


def error_text(code: str, timeout_s: float, detail: str) -> str:
    return {
        "timeout": f"The model took too long (over {timeout_s:g} s).",
        "budget": "The model reached its budget for one question.",
        "too_many_tools": "The model made too many tool calls.",
        "rate_limited": "The model engine is rate limited.",
    }.get(code, f"The model engine failed: {detail}".rstrip(": "))


def _finished(text: str) -> int:
    """How much of ``text`` ends in whole words: the last one may still grow."""
    end = len(text)
    while end and not text[end - 1].isspace() and len(text) - end < HOLD_MAX:
        end -= 1
    return end


@dataclass
class TurnSink:
    """Puts an engine's pieces on the turn's ring and keeps its tool calls."""

    ring: Any
    raw: str = ""
    sent: str = ""  # what the views have been given so far
    tools: list[dict] = field(default_factory=list)
    open: dict[str, tuple[int, float]] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return redact.text(self.raw)

    def delta(self, text: str) -> None:
        """A secret may arrive in pieces, so what leaves is the redaction of everything so far,
        up to the last finished word. The final text of the answer replaces all of it."""
        self.raw += text
        clean = redact.text(self.raw[: _finished(self.raw)])
        if len(clean) > len(self.sent) and clean.startswith(self.sent):
            piece, self.sent = clean[len(self.sent) :], clean
            self.ring.append("delta", {"seg": 0, "text": piece})

    def tool(self, call_id: str, name: str, state: str, ok: bool | None = None) -> None:
        if state == "start":
            self.open[call_id] = (len(self.tools), time.monotonic())
            label = LABELS.get(name, name[:40])
            self.tools.append({"name": name[:40], "label": label, "ok": None, "ms": 0})
        if call_id not in self.open:
            return
        index, started = self.open[call_id]
        row = self.tools[index]
        event = {"id": call_id, "name": row["name"], "label": row["label"], "state": state}
        if state == "end":
            row["ok"] = bool(ok)
            row["ms"] = round((time.monotonic() - started) * 1000)
            event.update(ok=row["ok"], ms=row["ms"])
        self.ring.append("tool", event)


@dataclass
class Job:
    app: Any
    turn: dict
    thread: dict  # as it was before this turn
    ring: Any
    stop: threading.Event
    now: datetime
    day: str
    forced: str | None = None

    def emit(self, type: str, data: dict) -> None:
        self.ring.append(type, data)

    def run(self) -> None:
        from .turns import changed

        started = time.monotonic()
        patch: dict[str, Any]
        try:
            patch = self._answer()
        except Exception:
            _log.exception("the turn %s failed", self.turn["id"])
            patch = self._failed("engine_failed", "internal error")
        if self.app.book.closing.is_set() and patch["state"] != "done":
            from .turns import INTERRUPTED

            patch.update(state="failed", error=dict(INTERRUPTED))
        patch["ms"] = round((time.monotonic() - started) * 1000)
        error = patch.get("error")
        if error:
            self.emit("error", error)
        self.app.store.patch_turn(self.turn["id"], patch)
        self.app.store.update_thread(lambda t: {**t, "last_asked": self.turn["at"]})
        if patch.get("cost_usd"):
            self.app.store.count(self.day, usd=patch["cost_usd"])
        changed(self.app, "turn", self.turn["id"], patch["state"])
        keys = ("state", "cost_usd", "ms", "banner")
        self.emit("done", {k: patch.get(k) for k in keys})

    def _failed(self, code: str, detail: str, timeout_s: float = 0) -> dict[str, Any]:
        message = error_text(code, timeout_s, detail)
        return {"state": "failed", "error": {"code": code, "message": message}}

    def _chain(self, conf: Any) -> tuple[list[tuple[Any, str]], str | None]:
        """[(engine, model)] to try in order, and the banner when it is the offline one."""
        found = engines.registry(self.app.booted)
        offline = found["offline"]
        models = {"claude": conf.claude_model, "opencode": conf.opencode_model}
        if self.forced == "offline":
            return [(offline, "")], None
        if not conf.models_on:  # nothing reaches a model, whatever was asked for
            return [(offline, "")], MODEL_OFF
        if self.turn["spoken"] and catchup.is_catchup(self.turn["q"], self.now):
            return [(offline, "")], None
        if self.forced:
            return [(found[self.forced], models.get(self.forced, ""))], None
        chain, reasons, offline_listed = engines.usable(found, conf)
        if chain:
            return chain, None
        return [(offline, "")], None if offline_listed else NO_ENGINE + "; ".join(reasons)

    def _announce(self, engine: str, model: str) -> None:
        self.turn.update(engine=engine, model=model)
        data = {k: self.turn[k] for k in ("id", "engine", "model", "window", "spoken")}
        self.emit("turn", {**data, "state": "running"})

    def _answer(self) -> dict[str, Any]:
        conf = self.app.conf()
        chain, banner = self._chain(conf)
        last = self.thread.get("last_asked")
        last = datetime.fromisoformat(last) if last else None
        ident = {"id": self.turn["id"], "thread": self.thread["id"]}
        tools = TurnTools(self.app, ident, self.emit, self.now, last)
        try:
            if chain[0][0].id == "offline":
                patch = self._offline_turn(chain[0][0], last)
            else:
                patch = self._model_turn(chain, conf, tools, last)
        finally:
            tools.close()
        return {**patch, "banner": banner}

    def _finish(self, raw: str, chips: dict, highlights: list) -> dict[str, Any]:
        text, used = links.finalize(raw, chips, self.app.reader)
        self.emit("segment", {"seg": 0, "text": text, "chips": used})
        return {
            "engine": self.turn["engine"],
            "model": self.turn["model"],
            "answer": text,
            "chips": used,
            "highlights": highlights,
        }

    def _offline(self, engine: Any, last: datetime | None, first: int) -> tuple[str, dict, list]:
        return engine.answer(
            self.turn["q"],
            reader=self.app.reader,
            booted=self.app.booted,
            now=self.now,
            last_asked=last,
            window=self.turn["window"],
            first=first,
            spoken=self.turn["spoken"],
        )

    def _send(self, chips: dict, highlights: list) -> None:
        for ident, chip in chips.items():
            self.emit("link", {"id": ident, "target": chip, "label": chip["label"]})
        for item in highlights:
            self.emit("highlight", item)

    def _offline_turn(self, engine: Any, last: datetime | None) -> dict[str, Any]:
        self._announce("offline", "")
        if self.stop.is_set():
            return {**self._finish("", {}, []), "state": "stopped"}
        text, chips, highlights = self._offline(engine, last, 1)
        self.emit("delta", {"seg": 0, "text": redact.text(text)})
        self._send(chips, highlights)
        return {**self._finish(text, chips, highlights), "state": "done"}

    def _spec(
        self, engine: Any, model: str, conf: Any, host: ToolHost, text: str
    ) -> engines.EngineSpec:
        return engines.EngineSpec(
            system=f"{prompt.SYSTEM}\n\n{prompt.VOICE}" if self.turn["spoken"] else prompt.SYSTEM,
            prompt=text,
            model=engines.resolved(engine.id, model),
            tool_argv=host.argv,
            tool_env=host.env,
            workdir=host.workdir,
            env=proc.scrubbed_env(conf.env),
            timeout_s=conf.turn_timeout_s,
            budget_usd=conf.budget_usd_turn,
            max_tool_calls=conf.max_tool_calls,
            command=tuple(conf.command(engine.id)),
        )

    def _preface(self, conf: Any) -> str:
        reader = self.app.reader
        return prompt.build(
            question=self.turn["q"],
            now=self.now,
            tz_label=getattr(self.now.tzinfo, "key", None) or str(self.now.tzinfo),
            window=self.turn["window"],
            thread=self.thread,
            ctx=self.turn["ctx"],
            refs_block=prompt.refs_block(self.turn["refs"], reader),
            digest=prompt.digest(reader),
            reader=reader,
        )

    def _engine_run(
        self, engine: Any, model: str, conf: Any, tools: TurnTools, text: str, sink: TurnSink
    ) -> engines.EngineResult:
        try:
            with ToolHost(tools) as host:
                return engine.run(self._spec(engine, model, conf, host, text), sink, self.stop)
        except Exception:
            _log.exception("the engine %s failed", engine.id)
            return engines.EngineResult("", error="engine_failed", detail="internal error")

    def _model_turn(
        self, chain: list, conf: Any, tools: TurnTools, last: datetime | None
    ) -> dict[str, Any]:
        text = self._preface(conf)
        sink, cost = TurnSink(self.ring), None
        for index, (engine, model) in enumerate(chain[: FALLBACKS + 1]):
            self._announce(engine.id, model)
            result = self._engine_run(engine, model, conf, tools, text, sink)
            if result.cost_usd is not None:
                cost = (cost or 0.0) + result.cost_usd
            if result.error != "rate_limited" or sink.text:
                break
            _log.info("%s is rate limited (engine %d of the order)", engine.id, index + 1)
        tools.close()  # before its links and plans are read
        answer = result.text or sink.text
        state, error = "done", None
        if result.error == "stopped" or self.stop.is_set():
            state = "stopped"
        elif result.error:
            failed = self._failed(result.error, result.detail, conf.turn_timeout_s)
            state, error = failed["state"], failed["error"]
        chips, highlights = dict(tools.links), list(tools.highlights)
        short = state == "done" and links.thin(answer) and not tools.plan_ids
        if short or (state == "failed" and not answer.strip()):
            offline = engines.registry(self.app.booted)["offline"]
            records, more, marked = self._offline(offline, last, len(chips) + 1)
            answer = f"{answer.rstrip()}\n\n{RECORDS}{records}".lstrip()
            self._send(more, marked)
            chips.update(more)
            highlights = highlights or marked
        return {
            **self._finish(answer, chips, highlights),
            "state": state,
            "error": error,
            "plans": tools.plan_ids,
            "tools": sink.tools,
            "cost_usd": None if cost is None else round(cost, 4),
        }
