"""The Claude CLI as an engine: print mode with stream-json output, no built-in tools, no
settings of the person, only the concierge's relay as MCP server, the question on stdin."""

from __future__ import annotations

import json
import shutil
import threading
from typing import Any

from . import RATE_RE, EngineResult, EngineSpec, Sink, Stream, conclude, detail, model_denied, proc

PREFIX = "mcp__concierge__"


def _text(obj: Any) -> dict:
    return obj if isinstance(obj, dict) else {}


def _tool(st: Stream, block: dict) -> None:
    if block.get("type") == "tool_use" and block.get("id"):
        st.tool_start(str(block["id"]), str(block.get("name") or "").removeprefix(PREFIX))


def _stream_event(st: Stream, event: dict) -> None:
    if event.get("type") == "content_block_delta":
        delta = _text(event.get("delta"))
        if delta.get("type") == "text_delta" and delta.get("text"):
            st.deltas = True
            st.delta(str(delta["text"]))
    elif event.get("type") == "content_block_start":
        _tool(st, _text(event.get("content_block")))


def _result(st: Stream, obj: dict) -> None:
    st.done = True
    cost = obj.get("total_cost_usd")
    st.cost = float(cost) if isinstance(cost, (int, float)) else None
    text = str(obj.get("result") or "")
    if obj.get("subtype") == "error_max_budget_usd":
        st.error = "budget"
    elif obj.get("is_error"):
        st.error = "rate_limited" if RATE_RE.search(text) else "engine_failed"
        st.detail = detail(text or obj.get("subtype"))
    elif text.strip():
        st.final = text  # the last message, without the "let me look" chatter


def parse_line(line: str, st: Stream) -> None:
    """One line of stream-json; anything else is ignored."""
    try:
        obj = json.loads(line)
    except ValueError:
        return
    if not isinstance(obj, dict):
        return
    kind = obj.get("type")
    if kind == "stream_event":
        _stream_event(st, _text(obj.get("event")))
    elif kind in ("assistant", "user"):
        # a tool_use arrives twice with partial messages (content_block_start, then the message)
        for block in _text(obj.get("message")).get("content") or []:
            if not isinstance(block, dict):
                continue
            if kind == "user" and block.get("type") == "tool_result":
                st.tool_end(str(block.get("tool_use_id")), not block.get("is_error"))
            elif kind == "assistant" and block.get("type") == "text" and not st.deltas:
                st.delta(str(block.get("text") or ""))
            elif kind == "assistant":
                _tool(st, block)
    elif kind == "result":
        _result(st, obj)


class ClaudeEngine:
    id = "claude"
    label = "Claude"

    def available(self, conf: Any) -> str | None:
        command = conf.command("claude")
        if not command or shutil.which(command[0]) is None:
            return "claude is not installed"
        return model_denied("claude", conf.claude_model)

    def argv(self, spec: EngineSpec) -> list[str]:
        """The question travels on stdin, never here; the system text is ours and public."""
        server = {
            "command": spec.tool_argv[0],
            "args": spec.tool_argv[1:],
            "env": spec.tool_env,
        }
        return [
            *(spec.command or ("claude",)),
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--mcp-config",
            json.dumps({"mcpServers": {"concierge": server}}),
            "--strict-mcp-config",
            "--tools",
            "",
            "--allowedTools",
            PREFIX + "*",
            "--no-session-persistence",
            "--disable-slash-commands",
            "--setting-sources",
            "",
            "--append-system-prompt",
            spec.system,
            *(["--model", spec.model] if spec.model else []),
            *(["--max-budget-usd", f"{spec.budget_usd:.2f}"] if spec.budget_usd > 0 else []),
        ]

    def run(self, spec: EngineSpec, sink: Sink, stop: threading.Event) -> EngineResult:
        stream = Stream(sink, spec.max_tool_calls)

        def on_line(line: str) -> bool:
            parse_line(line, stream)
            return not stream.too_many

        try:
            code, stderr = proc.run(
                self.argv(spec),
                stdin=spec.prompt.encode(),
                env=spec.env,
                cwd=spec.workdir,
                timeout_s=spec.timeout_s,
                stop=stop,
                on_line=on_line,
            )
        except OSError as error:
            return EngineResult("", error="engine_failed", detail=detail(error))
        return conclude(stream, code, stderr, stop)
