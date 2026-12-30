"""The log of the concierge: at its end while it grows by itself, still while a person reads."""

from __future__ import annotations

import pytest
from agentctl_core.web.fixture import agent_refs
from playwright.sync_api import expect

from viewsteps import SIZES, ask, finished, hold, keep_turns

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("one_browser")]

REFS = agent_refs()
KEPT = 14
STEPS = [
    {
        "tool": "propose_plan",
        "args": {
            "action": "send",
            "title": "Ask for a list",
            "selector": {"refs": [REFS["unseen"], REFS["marked"]]},
            "params": {"text": "List the open points.\n\nOne line for each point, please."},
        },
    },
    {"text": "I prepared a plan; nothing runs until you confirm it."},
    {"result": "", "cost": 0.04},
]
CARD = r".*/x/concierge/plan\.js(\?.*)?$"  # read when the first plan is drawn


def top(log) -> float:
    return log.evaluate("(e) => e.scrollTop")


def gap(log) -> float:
    return log.evaluate("(e) => e.scrollHeight - e.scrollTop - e.clientHeight")


def asked(app, page, phone: bool) -> tuple:
    """A full log and a question whose plan card is still loading: (view, log, held requests)."""
    keep_turns(app.home, [f"note {number}" for number in range(KEPT)])
    app.script(STEPS)
    held = hold(page, CARD)
    view = app.open(page, phone)
    log = view.get_by_role("log")
    expect(view.locator(".cc-turn")).to_have_count(KEPT)
    ask(view, "please make a list")
    finished(view, KEPT + 1)
    page.wait_for_timeout(300)
    assert held and gap(log) < 2
    return view, log, held


@pytest.mark.parametrize("name,size", SIZES)
def test_a_plan_that_arrives_late_is_in_view(scripted, name, size) -> None:
    with scripted.page(size) as page:
        view, log, held = asked(scripted, page, name == "phone")
        for route in held:
            route.continue_()
        go = view.locator(".cc-pgo")
        expect(go).to_be_in_viewport(ratio=1)
        assert gap(log) < 2
        scripted.shot(page, f"plan-late-{name}-light")
        # the log gets smaller: the message box grows
        view.locator(".cc-ta").fill("one\ntwo\nthree\nfour")
        expect(go).to_be_in_viewport(ratio=1)


@pytest.mark.parametrize("name,size", SIZES)
def test_a_reader_who_scrolled_up_is_left_there(scripted, name, size) -> None:
    with scripted.page(size) as page:
        view, log, held = asked(scripted, page, name == "phone")
        log.hover()
        page.mouse.wheel(0, -300)
        page.wait_for_timeout(300)
        before = top(log)
        assert gap(log) > 200
        for route in held:
            route.continue_()
        expect(view.locator(".cc-pgo")).to_have_count(1)
        page.wait_for_timeout(300)
        assert top(log) == before
        # back at the end it follows again
        page.mouse.wheel(0, 5000)
        page.wait_for_timeout(300)
        view.locator(".cc-turn").last.evaluate("(e) => (e.style.paddingBottom = '200px')")
        page.wait_for_timeout(200)
        assert gap(log) < 2


def test_nothing_jumps_while_a_person_works_in_a_card(scripted) -> None:
    with scripted.page(SIZES[1][1]) as page:
        view, log, held = asked(scripted, page, True)
        for route in held:
            route.continue_()
        card = view.locator(".cc-plan")
        expect(card.locator(".cc-pgo")).to_be_in_viewport(ratio=1)

        def grows(by: int) -> None:
            before = top(log)
            view.locator(".cc-turn").last.evaluate(
                "(e, by) => (e.style.paddingBottom = by)", f"{by}px"
            )
            page.wait_for_timeout(200)
            assert top(log) == before

        before = top(log)
        view.locator(".cc-acts summary").last.click()  # opened by hand: it stays under the finger
        page.wait_for_timeout(200)
        assert top(log) == before
        log.evaluate("(e) => (e.scrollTop = e.scrollHeight)")
        page.wait_for_timeout(200)
        card.locator(".cc-prow input").first.click()
        grows(150)
        log.evaluate("(e) => (e.scrollTop = e.scrollHeight)")
        page.wait_for_timeout(200)
        card.get_by_role("button", name="Edit", exact=True).click()
        page.wait_for_timeout(200)
        grows(300)
