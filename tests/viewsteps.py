"""Steps and sizes shared by the browser tests of the view."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from agentctl_core.kernel.clock import SystemClock
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore, ensure_dir
from agentctl_core.testing import browser
from playwright.sync_api import expect

from actl_concierge.store import Store

SIZES = [("desktop", browser.DESKTOP), ("phone", browser.PHONE)]
THEMES = ["light", "dark"]
WHO = "who needs me right now?"


def ask(view, text: str) -> None:
    box = view.locator(".cc-ta")
    box.fill(text)
    view.locator(".cc-send").click()


def finished(view, turns: int = 1) -> None:
    expect(view.locator(".cc-turn")).to_have_count(turns)
    expect(view.locator(".cc-turn.running")).to_have_count(0)
    expect(view.locator(".cc-send")).to_be_visible()


def keep_turns(home: Path, questions: list[str]) -> None:
    """Questions already answered, written to the store: more than a minute's rate allows."""
    paths = Paths.from_env({"ACTL_HOME": str(home)})
    state = paths.plugin_state_dir / "concierge"
    ensure_dir(state)
    api = SimpleNamespace(clock=SystemClock(), store=lambda n: JsonStore(state / f"{n}.json"))
    store = Store(api)
    for number, question in enumerate(questions):
        at = datetime.now(UTC).isoformat(timespec="seconds")
        turn = {
            "id": f"ct-{number:010x}",
            "at": at,
            "q": question,
            "state": "done",
            "answer": "Ok.",
        }
        store.add_turn(turn)


def hold(page, pattern: str) -> list:
    """The requests that match wait in the list until the test lets them go."""
    held: list = []

    def keep(route) -> None:
        held.append(route)

    page.route(re.compile(pattern), keep)
    return held
