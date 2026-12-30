"""opencode as an engine: ``run`` with JSON output, a private agent with every tool off but the
concierge's relay, an empty configuration directory of its own, the question on stdin."""

from __future__ import annotations

import json
import os
import shutil
import threading
from typing import Any

from . import RATE_RE, EngineResult, EngineSpec, Sink, Stream, conclude, detail, model_denied, proc

PREFIX = "concierge_"
_TOOLS = {"*": False, PREFIX + "*": True}


def _config(spec: EngineSpec) -> dict[str, Any]:
    """``OPENCODE_CONFIG_CONTENT``: every built-in tool denied, the relay allowed."""
    return {
        "agent": {
            "concierge": {
                "mode": "primary",
                "prompt": spec.system,
                "permission": {"*": "deny", PREFIX + "*": "allow"},
                "tools": _TOOLS,
            }
        },
        "mcp": {
            "concierge": {
                "type": "local",
                "command": spec.tool_argv,
                "environment": spec.tool_env,
                "enabled": True,
            }
        },
        "tools": _TOOLS,
        "share": "disabled",
        "autoupdate": False,
    }


def _tool(st: Stream, part: dict) -> None:
    call_id = str(part.get("id") or part.get("callID") or "")
    if not call_id:
        return
    name = str(part.get("tool") or part.get("name") or "").removeprefix(PREFIX)
    st.tool_start(call_id, name)
    state = part.get("state")
    status = state.get("status") if isinstance(state, dict) else None
    if status in ("completed", "error"):
        st.tool_end(call_id, status == "completed")


def _text(st: Stream, part: dict) -> None:
    """A part arrives whole, again and again as it grows: the delta is the growth."""
    ident, text = str(part.get("id") or ""), part["text"]
    known = st.parts.get(ident)
    if known is None:
        st.delta(("\n\n" if st.text else "") + text)
    elif text.startswith(known):
        st.delta(text[len(known) :])
    st.parts[ident] = text


def parse_line(line: str, st: Stream) -> None:
    """One line of ``--format json``; anything else is ignored."""
    try:
        obj = json.loads(line)
    except ValueError:
        return
    if not isinstance(obj, dict):
        return
    part = obj.get("part") if isinstance(obj.get("part"), dict) else obj
    kind = obj.get("type") or part.get("type")
    if kind == "text" and isinstance(part.get("text"), str):
        _text(st, part)
    elif kind in ("tool_use", "tool"):
        _tool(st, part)
    elif kind == "step_finish" and isinstance(part.get("cost"), (int, float)):
        st.cost = (st.cost or 0.0) + part["cost"]
    elif kind == "result":
        if isinstance(obj.get("total_cost_usd"), (int, float)):
            st.cost = obj["total_cost_usd"]
        if obj.get("is_error"):
            st.error = "engine_failed"
    elif kind == "error":
        said = json.dumps(obj.get("error"))
        st.error = "rate_limited" if RATE_RE.search(said) else "engine_failed"
        st.detail = detail(said)


class OpencodeEngine:
    id = "opencode"
    label = "opencode"

    def available(self, conf: Any) -> str | None:
        command = conf.command("opencode")
        if not command or shutil.which(command[0]) is None:
            return "opencode is not installed"
        if not conf.opencode_model:
            return "no opencode model is chosen: set opencode_model in config.toml"
        return model_denied("opencode", conf.opencode_model)

    def argv(self, spec: EngineSpec) -> list[str]:
        """``--standalone``: a private server, never the person's background service.
        ``--archived``: the session does not appear in the person's session lists."""
        return [
            *(spec.command or ("opencode",)),
            "run",
            "--standalone",
            "--archived",
            "--agent",
            "concierge",
            "--model",
            spec.model,
            "--format",
            "json",
            "--title",
            "concierge",
        ]

    def env(self, spec: EngineSpec) -> dict[str, str]:
        """The person's own opencode configuration and MCP servers are not loaded, nor a
        project's: no file in a directory above the working one, and no CLAUDE.md."""
        return {
            **spec.env,
            "XDG_CONFIG_HOME": os.path.join(spec.workdir, "config"),
            "OPENCODE_CONFIG_CONTENT": json.dumps(_config(spec)),
            "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
            "OPENCODE_DISABLE_CLAUDE_CODE": "1",
            "PWD": spec.workdir,  # opencode reads $PWD, not the working directory
        }

    def run(self, spec: EngineSpec, sink: Sink, stop: threading.Event) -> EngineResult:
        stream = Stream(sink, spec.max_tool_calls)

        def on_line(line: str) -> bool:
            parse_line(line, stream)
            return not stream.too_many

        try:
            code, stderr = proc.run(
                self.argv(spec),
                stdin=spec.prompt.encode(),
                env=self.env(spec),
                cwd=spec.workdir,
                timeout_s=spec.timeout_s,
                stop=stop,
                on_line=on_line,
            )
        except OSError as error:
            return EngineResult("", error="engine_failed", detail=detail(error))
        stream.done = bool(stream.text.strip())  # no closing line: an answer is one that has text
        result = conclude(stream, code, stderr, stop)
        if code == 0 and not stream.text.strip() and result.error == "engine_failed":
            result.detail = detail(stderr) or "it answered nothing"
        return result
