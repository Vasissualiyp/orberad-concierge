"""Answers that come in another order than they were asked for: the card of a plan must be there."""

from __future__ import annotations

import re

import pytest
from agentctl_core.web.fixture import agent_refs
from playwright.sync_api import expect

from viewsteps import ask, finished

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("one_browser")]

PLAN = {
    "action": "send",
    "title": "Ask for notes",
    "selector": {"refs": [agent_refs()["marked"]]},
    "params": {"text": "Please write down what is left to do."},
}


def slow_plan(app, before: float, after: float = 0) -> None:
    app.script(
        [
            {"sleep": before},
            {"tool": "propose_plan", "args": PLAN},
            {"sleep": after},
            {"text": "I prepared a plan; nothing runs until you confirm it."},
            {"result": "", "cost": 0.04},
        ]
    )


def test_a_plan_has_its_card_when_the_turn_was_drawn_before_ask_was_answered(scripted) -> None:
    """The change event can be faster than the answer of the ask: the turn is drawn from the
    stored thread, and only then followed."""
    slow_plan(scripted, 2.0)
    with scripted.page() as page:
        view = scripted.open(page)
        kept: list = []
        page.route(re.compile(r".*/x/concierge/ask$"), lambda r: kept.append((r, r.fetch())))
        ask(view, "please do it")
        expect(view.locator(".cc-turn")).to_have_count(1)
        ((route, response),) = kept
        route.fulfill(response=response)
        finished(view)
        expect(view.locator(".cc-plan .cc-pgo")).to_be_visible()


def test_a_plan_has_its_card_when_the_page_was_loaded_during_the_turn(scripted) -> None:
    slow_plan(scripted, 3.0)
    with scripted.page() as page:
        view = scripted.open(page)
        ask(view, "please do it")
        expect(view.locator(".cc-turn.running")).to_have_count(1)
        page.reload()
        view = page.locator(".cc-view")
        expect(view.locator(".cc-turn.running")).to_have_count(1)
        finished(view)
        expect(view.locator(".cc-plan .cc-pgo")).to_be_visible()


def test_a_thread_read_before_the_end_of_a_turn_does_not_replace_what_came_after(scripted) -> None:
    slow_plan(scripted, 0.1, after=1.5)
    with scripted.page() as page:
        view = scripted.open(page)
        ask(view, "please do it")
        kept: list = []
        state = re.compile(r".*/x/concierge/state(\?.*)?$")
        page.route(state, lambda r: kept.append((r, r.fetch())))
        card = view.locator(".cc-plan")
        expect(card.locator(".cc-pgo")).to_be_visible()  # the plan's change reads the thread
        expect(view.locator(".cc-turn.running")).to_have_count(1)
        finished(view)
        page.wait_for_timeout(300)
        assert len(kept) >= 2 and kept[0][1].json()["running"]
        card.evaluate("(e) => (e.dataset.mine = 'yes')")
        for route, response in reversed(kept):  # the oldest answer comes last
            route.fulfill(response=response)
        page.wait_for_timeout(500)
        expect(card).to_have_attribute("data-mine", "yes")
        expect(view.locator(".cc-turn.running")).to_have_count(0)
