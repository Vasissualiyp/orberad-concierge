#!/usr/bin/env python3
"""A stand-in for the ``claude`` program in the panes of a test: core's fake agent, started with
claude's arguments, reporting its hooks as claude does and keeping a log in claude's shape. No
model. ``[harness.claude] command`` names it."""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import subprocess
import sys
import uuid

from agentctl_core.harness.fake import agent
from agentctl_core.kernel import clock


class Claude(agent.FakeAgent):
    def emit(self, event, **payload):
        data = {
            "session_id": self.session_id,
            "transcript_path": self.log,
            "cwd": os.getcwd(),
            "hook_event_name": event,
            **payload,
        }
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
            subprocess.run(
                [*self.hook, "claude", event],
                input=json.dumps(data).encode(),
                stdout=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )

    def row(self, role, body, *, final=True, turn=""):
        ident = turn or str(uuid.uuid4())
        content = body if role == "user" else [{"type": "text", "text": body}]
        line = {
            "type": role,
            "uuid": ident,
            "sessionId": self.session_id,
            "timestamp": clock.iso(),
            "message": {"id": ident, "role": role, "content": content},
        }
        with open(self.log, "a", encoding="utf-8") as out:
            out.write(json.dumps(line) + "\n")
        return ident


def main() -> int:
    argv = sys.argv[1:]
    prompt = argv[argv.index("--") + 1] if "--" in argv else None
    with open(argv[argv.index("--settings") + 1], encoding="utf-8") as handle:
        command = json.load(handle)["hooks"]["Stop"][0]["hooks"][0]["command"]
    key = os.environ["ACTL_AGENT"]
    log = os.path.join(os.environ["HOME"], f"{key}.jsonl")
    options = ["--key", key, "--hook", json.dumps(shlex.split(command)[:-2]), "--log", log]
    parsed = agent.parse_args(options)
    parsed.prompt = prompt
    if os.isatty(sys.stdin.fileno()):
        agent.long_lines(sys.stdin.fileno())
    Claude(parsed).start(prompt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
