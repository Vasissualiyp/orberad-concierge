"""A real `orberad web serve` with the real backend: a home of its own, the plugin from
``[plugins] paths``, core's fake agent in real panes and the scripted engine."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from orberad.testing import plugins
from orberad.testing.web import PERSON, ServerProcess, pair

from tomlfix import write_config

REPO = Path(__file__).resolve().parent.parent
TESTS = REPO / "tests"
BASE = "/api/x/concierge"


def until(condition, seconds: float = 30.0):
    deadline = time.monotonic() + seconds
    while True:
        found = condition()
        if found:
            return found
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.05)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class Real:
    def __init__(self, root: Path) -> None:
        self.home = root / "orberad"
        self.project = root / "demo-project"
        self.project.mkdir(parents=True)
        self.script_file = root / "script.json"
        self.dump_file = root / "dump.jsonl"
        self.script([{"text": "A fine and complete answer."}, {"result": "", "cost": 0.04}])
        plugins.home_with(REPO, self.home)  # [plugins] paths, as a person would add it
        engine = [sys.executable, str(TESTS / "fakeengine.py")]
        write_config(
            self.home,
            {
                "plugins": {
                    "concierge": {
                        "models_on": True,
                        "engine_order": ["claude"],
                        "claude_command": engine,
                        "timezone": "UTC",
                        "env": {
                            "CC_FAKE_SCRIPT": str(self.script_file),
                            "CC_FAKE_DUMP": str(self.dump_file),
                        },
                    }
                },
                "harness": {
                    "fake": {"work_s": 0.05},
                    "claude": {
                        "command": [sys.executable, str(TESTS / "fakeclaude.py")],
                        "pretrust": False,
                    },
                },
            },
        )
        self.env = {
            "ORBERAD_HOME": str(self.home),
            "ORBERAD_HOST_NAME": "box1",
            "ORBERAD_CONTRIB": "testrefs:contributor",
            "PYTHONPATH": str(TESTS),
        }
        self.server: Any = None
        self.owner: Any = None

    def start(self) -> None:
        """The first start pairs the owner; a restart is on the same port, so the session
        stays."""
        port = None if self.server is None else self.server.port
        self.server = ServerProcess(env=self.env, port=port)
        if self.owner is None:
            self.owner = pair(self.server.url, self.server.pair_link)

    def stop(self) -> None:
        if self.server is not None:
            self.server.stop()

    # -- the scripted engine ---------------------------------------------------------------

    def script(self, steps: list) -> None:
        self.script_file.write_text(json.dumps(steps), encoding="utf-8")

    def plan_script(self, action: str, refs=None, **params) -> None:
        args: dict = {"action": action, "title": "a plan"}
        if refs:
            args["selector"] = {"refs": refs}
        if params:
            args["params"] = params
        self.script(
            [
                {"tool": "propose_plan", "args": args},
                {"text": "I prepared a plan; nothing runs until you confirm it."},
                {"result": "", "cost": 0},
            ]
        )

    def dumps(self) -> list[dict]:
        if not self.dump_file.exists():
            return []
        lines = self.dump_file.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    # -- what a person does ------------------------------------------------------------------

    def get(self, path: str) -> Any:
        made = self.owner.get(path)
        assert made.status == 200, (path, made.body)
        return made.json()

    def post(self, path: str, body: dict, status: int = 200) -> Any:
        made = self.owner.post(path, {"via": "click", **body})
        assert made.status == status, (path, made.status, made.body)
        return made.json()

    def state(self) -> dict:
        return self.get(f"{BASE}/state")

    def ask(self, text: str, **more) -> dict:
        """The turn, finished."""
        turn = self.post(f"{BASE}/ask", {"text": text, **more}, 202)["turn"]
        return self.finished(turn)

    def finished(self, turn_id: str) -> dict:
        def done():
            turns = self.state()["thread"]["turns"]
            return next((t for t in turns if t["id"] == turn_id and t["state"] != "running"), None)

        return until(done)

    def plan(self, plan_id: str) -> dict:
        return self.get(f"{BASE}/plans/{plan_id}")

    def confirm(self, plan: dict, **more) -> dict:
        body = {"rev": plan["rev"], "digest": plan["digest"], **more}
        self.post(f"{BASE}/plans/{plan['id']}/confirm", body, 202)
        return self.ended(plan["id"])

    def ended(self, plan_id: str) -> dict:
        def done():
            found = self.plan(plan_id)
            return found if found["state"] != "running" else None

        return until(done)

    def proposed(self, action: str, refs=None, **params) -> dict:
        self.plan_script(action, refs, **params)
        turn = self.ask(f"please {action}")
        (plan_id,) = turn["plans"]
        return self.plan(plan_id)

    # -- the fleet ---------------------------------------------------------------------------

    def cards(self) -> dict[str, dict]:
        return {c["ref"]: c for c in self.get("/api/fleet?all=1")["cards"]}

    def agent(self, prompt: str, name: str = "") -> dict:
        """A fake agent in a pane of its own, after it has answered its first message."""
        body = {"kind": "fake", "cwd": str(self.project), "prompt": prompt}
        if name:
            body["name"] = name
        ref = self.post("/api/new", body)["card"]["ref"]
        return until(lambda: self.in_state(ref, "done", "idle"))

    def in_state(self, ref: str, *states: str) -> dict | None:
        card = self.cards().get(ref)
        return card if card and card["state"] in states else None

    def said(self, ref: str) -> str:
        """Everything of the agent's conversation, both sides."""
        page = self.get(f"/api/agents/{ref}/transcript?limit=50")
        return "\n".join(t.get("text") or "" for t in page["turns"])

    def orberad(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        """The command line as the person at it: the tests may run inside an agent."""
        return subprocess.run(
            [sys.executable, "-P", "-c", PERSON, *args],
            env={**os.environ, **self.env, **(env or {})},
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
