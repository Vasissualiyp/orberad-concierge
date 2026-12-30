"""Small builders the tests share: an app over the fake fleet, and cards."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.clock import iso
from agentctl_core.model.types import Card

from fleetfix import NOW, FakeBackend, make_app

ALICE = "box1/claude-a1b2c3d4e5f6"
OTTER = "box1/claude-b2c3d4e5f6a1"
HERON = "box2/opencode-c3d4e5f6a1b2"
LYNX = "box2/codex-d4e5f6a1b2c3"
WREN = "box1/claude-e5f6a1b2c3d4"
SUB = "box1/claude-sub-f6a1b2c3d4e5"


def app_over(backend: FakeBackend, **kwargs: Any):
    return make_app(backend=backend, **kwargs)


def card(ref: str, state: str = "working", last: float = NOW, **kwargs: Any) -> Card:
    host, _, key = ref.partition("/")
    values: dict[str, Any] = {
        "ref": ref,
        "host": host,
        "key": key,
        "sid": key[-5:],
        "kind": "claude",
        "state": state,
        "word": state,
        "state_since": iso(last),
        "last_event_at": iso(last),
    }
    return Card(**{**values, **kwargs})
