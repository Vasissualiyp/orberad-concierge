"""An app over the fake fleet for the plan tests, with the people who act in them."""

from __future__ import annotations

from typing import Any

from agentctl_core.model.types import Actor

from actl_concierge import planrun
from fleetfix import FakeBackend, make_app

ALICE = "box1/claude-a1b2c3d4e5f6"  # working
OTTER = "box1/claude-b2c3d4e5f6a1"  # waiting on a permission prompt
HERON = "box2/opencode-c3d4e5f6a1b2"  # done
LYNX = "box2/codex-d4e5f6a1b2c3"  # dead
WREN = "box1/claude-e5f6a1b2c3d4"  # asking a question
SUB = "box1/claude-sub-f6a1b2c3d4e5"
PERSON = Actor("web", human=True, device="d1", via="click")
WRITES = ("act", "start", "handoff", "delete", "group_op")


class Planned:
    def __init__(self, **settings: Any) -> None:
        self.backend = FakeBackend()
        self.app = make_app(
            backend=self.backend,
            settings={"timezone": "UTC", **settings},
            clock=self.backend.clock,
        )

    def propose(self, action: str, refs: list[str] | None = None, **more: Any) -> dict:
        args = {"action": action, "title": "a title", **more}
        if refs is not None:
            args["selector"] = {"refs": refs}
        return self.app.plans.propose(args, turn_id="ct-0000000000", thread_id="th-1")

    def confirm(self, plan: dict, actor: Actor = PERSON, **more: Any) -> dict:
        args = {"rev": plan["rev"], "digest": plan["digest"], "risk_ack": False, **more}
        return planrun.confirm(
            self.app, plan["id"], actor=actor, via=actor.via or "cli", wait=True, **args
        )

    def writes(self) -> list[tuple]:
        return [c for c in self.backend.calls if c[0] in WRITES]


def by_ref(plan: dict) -> dict[str, dict]:
    return {row["ref"]: row for row in plan["rows"]}
