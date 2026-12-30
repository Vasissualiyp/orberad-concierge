"""The page over a real server: real agents in the list and in the graph, a chip that leads to
one, and a plan confirmed on its card."""

from __future__ import annotations

import re

import pytest
from agentctl_core.auth.pairing import Pairing
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import browser
from agentctl_core.web.cmd import new_pairing
from playwright.sync_api import expect

from realserver import Real, until
from viewsteps import SIZES, THEMES, ask, finished

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("one_browser")]


@pytest.fixture
def real(tmp_path, isolated, real_tmux_bin):
    made = Real(tmp_path)
    made.start()
    try:
        yield made
        assert "Traceback" not in made.server.stderr, made.server.stderr
    finally:
        made.stop()


def link(real) -> str:
    pairing = Pairing(Paths.from_env({"ACTL_HOME": str(real.home)}))
    return new_pairing(pairing, real.server.url.rstrip("/"), name="", role="owner")["link"]


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("name,size", SIZES)
def test_ask_highlight_follow_and_confirm(real, name, size, theme) -> None:
    alice = real.agent("tidy the parser and write down what is left to do", name="alice")
    bob = real.agent("check the links of the documentation pages")
    ref, sid = alice["ref"], alice["sid"]
    steps = [
        {"tool": "highlight", "args": {"targets": [{"agent": ref}], "label": "parser"}},
        {
            "tool": "propose_plan",
            "args": {
                "action": "kill",
                "title": "Stop the two that are done",
                "selector": {"refs": [ref, bob["ref"]]},
            },
        },
        {"text": f"The parser is with @agent:{sid}. I prepared a plan; you confirm it."},
        {"result": "", "cost": 0.04},
    ]
    real.script(steps)
    phone = name == "phone"
    with browser.browser_page("chromium", size, theme) as page:
        watch = browser.watch_console(page)
        browser.paired_page(real.server, page, link(real))
        url = real.server.url.rstrip("/")
        if phone:
            page.goto(url + "/app/dock/concierge")
        else:
            page.locator(".dock-tab[data-dock=concierge]").click()
        view = page.locator(".cc-view")
        ask(view, "who is on the parser? then stop the two that are done")
        finished(view)
        expect(view.locator(".cc-hl")).to_contain_text("1 highlighted (parser)")
        card = view.locator(".cc-plan")
        rows = card.locator(".cc-prow")
        expect(rows).to_have_count(2)
        # which agents would be stopped: name and title, not only an id
        expect(rows.nth(0)).to_contain_text("alice")
        expect(rows.nth(0).locator(".cc-ptitle")).to_contain_text("tidy the parser")
        expect(rows.nth(1)).to_contain_text("check the links")
        real_shot(page, card, f"real-plan-{name}-{theme}")
        if not phone:
            badge = page.locator(".card-row .badge[title^='Highlighted by']")
            expect(badge).to_have_count(1)
            page.evaluate("() => localStorage.setItem('actl.view', JSON.stringify('graph'))")
            page.reload()
            expect(page.locator(".graph-svg circle.cc-ring")).to_have_count(1)
            view = page.locator(".cc-view")
            card = view.locator(".cc-plan")
            real_shot(page, view, f"real-graph-{theme}")
        card.get_by_label("I understand").check()
        card.locator(".cc-pgo").click()
        expect(card.locator(".cc-pdet summary")).to_have_text("2 done")
        until(lambda: real.in_state(ref, "dead") and real.in_state(bob["ref"], "dead"))
        chip = view.locator(".cc-seg .cc-chip[data-kind=agent]").first
        chip.click()
        expect(page).to_have_url(re.compile(re.escape("/app/agents/box1/")))
        expect(page.locator(".chat-head")).to_be_visible()
        browser.assert_clean(watch)


def real_shot(page, target, name: str) -> None:
    from pathlib import Path

    shots = Path(__file__).resolve().parent / "shots"
    shots.mkdir(exist_ok=True)
    target.scroll_into_view_if_needed()
    page.evaluate("() => document.fonts.ready")
    page.wait_for_timeout(300)
    page.screenshot(path=shots / f"{name}.png")
