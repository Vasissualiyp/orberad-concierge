#!/usr/bin/env python3
"""A scripted stand-in for both engine CLIs; no model. Claude's stream-json when ``--output-format``
is given, opencode's JSON lines for ``run``. It reads the whole prompt from stdin and then does the
steps of the JSON file named by CC_FAKE_SCRIPT; what it saw goes to CC_FAKE_DUMP.

Steps: {"text", "chunks"}, {"tool", "args"} (through the real relay), {"sleep"}, {"rate_limit"},
{"budget"}, {"result", "cost"}, {"exit"}, {"dump"}. Without a script it answers "fake answer".
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

CLAUDE = "--output-format" in sys.argv


def say(obj: dict) -> None:
    print(json.dumps(obj), flush=True)


def dump(entry: dict) -> None:
    path = os.environ.get("CC_FAKE_DUMP")
    if path:
        with open(path, "a", encoding="utf-8") as out:
            out.write(json.dumps(entry) + "\n")


def relay() -> tuple[list[str], dict]:
    if CLAUDE:
        config = json.loads(sys.argv[sys.argv.index("--mcp-config") + 1])
        server = config["mcpServers"]["concierge"]
        return [server["command"], *server["args"]], server["env"]
    server = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])["mcp"]["concierge"]
    return server["command"], server["environment"]


def rpc(process: subprocess.Popen, ident: int, method: str, params: dict) -> dict:
    message = {"jsonrpc": "2.0", "id": ident, "method": method, "params": params}
    process.stdin.write(json.dumps(message) + "\n")
    process.stdin.flush()
    return json.loads(process.stdout.readline())


def call_tool(number: int, name: str, args: dict) -> None:
    argv, env = relay()
    call_id = f"t{number}"
    if CLAUDE:
        block = {"type": "tool_use", "id": call_id, "name": f"mcp__concierge__{name}"}
        event = {"type": "content_block_start", "content_block": block}
        say({"type": "stream_event", "event": event})
    pipe = subprocess.PIPE
    with subprocess.Popen(argv, stdin=pipe, stdout=pipe, env={**os.environ, **env}, text=True) as p:
        rpc(p, 1, "initialize", {"protocolVersion": "2025-06-18"})
        answer = rpc(p, 2, "tools/call", {"name": name, "arguments": args})
    result = answer.get("result", {"isError": True, "content": []})
    dump({"tool": name, "result": result})
    failed = bool(result.get("isError"))
    if CLAUDE:
        block = {"type": "tool_result", "tool_use_id": call_id, "is_error": failed}
        say({"type": "user", "message": {"content": [block]}})
    else:
        state = {"status": "error" if failed else "completed"}
        say(
            {
                "type": "tool_use",
                "part": {"id": call_id, "tool": f"concierge_{name}", "state": state},
            }
        )


def text(step: dict, number: int) -> None:
    whole, chunks = step["text"], step.get("chunks", 1)
    size = max(1, -(-len(whole) // chunks))
    pieces = [whole[i : i + size] for i in range(0, len(whole), size)]
    for index, piece in enumerate(pieces):
        if CLAUDE:
            delta = {"type": "text_delta", "text": piece}
            event = {"type": "content_block_delta", "delta": delta}
            say({"type": "stream_event", "event": event})
        else:
            part = {"id": f"p{number}", "text": "".join(pieces[: index + 1])}
            say({"type": "text", "part": part})


def final(result: str, cost: float, **more) -> None:
    if CLAUDE:
        say({"type": "result", "result": result, "total_cost_usd": cost, **more})
    else:
        if more.get("is_error"):
            say({"type": "error", "error": {"message": result}})
        say({"type": "step_finish", "part": {"cost": cost}})


def main() -> int:
    prompt = sys.stdin.read()
    script = os.environ.get("CC_FAKE_SCRIPT")
    steps = [{"text": "fake answer"}, {"result": "fake answer", "cost": 0}]
    if script:
        with open(script, encoding="utf-8") as handle:
            steps = json.load(handle)
    if isinstance(steps, dict):  # a script per engine
        steps = steps["claude" if CLAUDE else "opencode"]
    dump({"run": "claude" if CLAUDE else "opencode", "pid": os.getpid()})
    for number, step in enumerate(steps):
        if "text" in step:
            text(step, number)
        elif "tool" in step:
            call_tool(number, step["tool"], step.get("args", {}))
        elif "sleep" in step:
            time.sleep(step["sleep"])
        elif "rate_limit" in step:
            final("429 rate limit", 0, is_error=True, subtype="error")
        elif "budget" in step:
            final("", step.get("cost", 0.5), is_error=True, subtype="error_max_budget_usd")
        elif "result" in step:
            final(step["result"], step.get("cost", 0.0), is_error=False, subtype="success")
        elif "exit" in step:
            return step["exit"]
        elif "dump" in step:
            keep = ("ORBERAD", "TMUX", "CC_", "XDG_CONFIG", "OPENCODE")
            env = {k: v for k, v in os.environ.items() if k.startswith(keep)}
            dump({"argv": sys.argv, "stdin": prompt, "env": env, "cwd": os.getcwd()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
