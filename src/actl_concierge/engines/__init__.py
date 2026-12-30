"""The model engines: the types, the registry point ``concierge.engines`` and the built-in ones."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Any, Protocol

from agentctl_core.agents import models
from agentctl_core.kernel import redact
from agentctl_core.kernel import text as ktext
from agentctl_core.kernel.errors import Refused

POINT = "concierge.engines"
_ID_RE = re.compile(r"[a-z][a-z0-9-]{1,30}")
RATE_RE = re.compile(r"rate.?limit|usage limit|429|overloaded", re.I)


@dataclass(frozen=True)
class EngineSpec:
    system: str
    prompt: str
    model: str
    tool_argv: list[str]  # how the engine starts the relay (toolserver)
    tool_env: dict[str, str]
    workdir: str  # an empty private directory
    env: dict[str, str]  # scrubbed (proc.scrubbed_env)
    timeout_s: float
    budget_usd: float
    max_tool_calls: int
    command: tuple[str, ...] = ()  # the engine's program from the config files


@dataclass
class EngineResult:
    text: str
    cost_usd: float | None = None
    # None | "rate_limited" | "budget" | "timeout" | "stopped" | "too_many_tools" | "engine_failed"
    error: str | None = None
    detail: str = ""  # one line for the person, redacted


class Sink(Protocol):
    def delta(self, text: str) -> None: ...

    def tool(self, call_id: str, name: str, state: str, ok: bool | None = None) -> None: ...


class Engine(Protocol):
    """``id``, ``label``; ``available`` answers None or why it cannot be used; ``run`` runs one
    question and gives the answer's pieces to ``sink``."""

    id: str
    label: str

    def available(self, conf: Any) -> str | None: ...

    def run(self, spec: EngineSpec, sink: Sink, stop: threading.Event) -> EngineResult: ...


def detail(text: Any) -> str:
    return ktext.one_line(redact.text(str(text or "")), 200)


def model_denied(kind: str, model: str) -> str | None:
    """Why ``[models] deny`` (aliases resolved) refuses the model, or None."""
    if not model:
        return None
    try:
        models.resolve(kind, model)
    except Refused:
        return "the model is denied by [models] deny"
    return None


def resolved(kind: str, model: str) -> str:
    """The model an alias stands for; "" is the program's own default."""
    return (models.resolve(kind, model) or "") if model else ""


@dataclass
class Stream:
    """What an engine's output has said so far; the parsers fill it."""

    sink: Sink
    max_tool_calls: int = 24
    text: str = ""  # streamed or kept text
    final: str = ""  # the last message, which replaces the streamed text
    tools: set[str] = field(default_factory=set)
    ended: set[str] = field(default_factory=set)
    deltas: bool = False  # pieces of text came while it was written
    parts: dict[str, str] = field(default_factory=dict)  # opencode: text so far, by part id
    cost: float | None = None
    error: str | None = None
    detail: str = ""
    done: bool = False  # the engine said it is finished

    def delta(self, text: str) -> None:
        if text:
            self.text += text
            self.sink.delta(text)

    def tool_start(self, call_id: str, name: str) -> None:
        if call_id not in self.tools:
            self.tools.add(call_id)
            self.sink.tool(call_id, name, "start")

    def tool_end(self, call_id: str, ok: bool) -> None:
        if call_id in self.tools and call_id not in self.ended:
            self.ended.add(call_id)
            self.sink.tool(call_id, "", "end", ok)

    @property
    def too_many(self) -> bool:
        return len(self.tools) > self.max_tool_calls


def conclude(stream: Stream, code: int | None, stderr: str, stop: threading.Event) -> EngineResult:
    """The result of a finished (or ended) engine process."""
    text = stream.final if stream.final.strip() else stream.text
    error, why = stream.error, stream.detail
    if stop.is_set():
        error, why = "stopped", ""
    elif stream.too_many:
        error, why = "too_many_tools", ""
    elif code is None:
        error, why = "timeout", ""
    elif error is None and (code != 0 or not stream.done):
        error = "rate_limited" if RATE_RE.search(stderr) else "engine_failed"
        why = detail(stderr) or "the engine ended without an answer"
    return EngineResult(text, stream.cost, error, why)


def usable(found: dict[str, Any], conf: Any) -> tuple[list[tuple[Any, str]], list[str], bool]:
    """``engine_order`` up to "offline": the engines that can answer now with their models, why
    the others cannot, and whether the order names "offline"."""
    models = {"claude": conf.claude_model, "opencode": conf.opencode_model}
    chain, reasons = [], []
    for name in conf.engine_order:
        if name == "offline":
            return chain, reasons, True
        engine = found.get(name)
        why = f"there is no engine {name}" if engine is None else engine.available(conf)
        if why is None:
            chain.append((engine, models.get(name, "")))
        else:
            reasons.append(why)
    return chain, reasons, False


def define(api: Any) -> None:
    api.points.define(
        POINT, None, key="id", validate=_check, doc="Engines that answer the concierge's questions."
    )


def _check(item: Any, owner: str) -> None:
    ident = getattr(item, "id", None)
    if not isinstance(ident, str) or not _ID_RE.fullmatch(ident):
        raise ValueError(f"{owner}: an engine needs an id like {_ID_RE.pattern}")
    if not isinstance(getattr(item, "label", None), str):
        raise ValueError(f"{owner}: engine {ident}: label is text")
    if not all(callable(getattr(item, name, None)) for name in ("available", "run")):
        raise ValueError(f"{owner}: engine {ident}: available and run are functions")


def builtin() -> list[Any]:
    from .claude import ClaudeEngine
    from .offline import OfflineEngine
    from .opencode import OpencodeEngine

    return [ClaudeEngine(), OpencodeEngine(), OfflineEngine()]


def registry(booted: Any) -> dict[str, Any]:
    points = getattr(booted, "points", None)
    items = points.items(POINT) if points is not None else builtin()
    return {item.id: item for item in items}
