"""The concierge view over the fixture fleet: desktop and phone, light and dark."""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import expect

from viewsteps import SIZES, THEMES, WHO, ask, finished, keep_turns

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("one_browser")]


def overflowing(page) -> list[str]:
    return page.evaluate(
        """() => [...document.querySelectorAll('.cc-view *')]
          .filter((e) => !e.closest('pre'))
          .filter((e) => e.getBoundingClientRect().right > innerWidth + 1)
          .map((e) => e.className)"""
    )


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("name,size", SIZES)
def test_empty_thread_and_the_examples_fill_the_box(app, name, size, theme) -> None:
    phone = name == "phone"
    with app.page(size, theme) as page:
        view = app.open(page, phone)
        expect(view.locator(".cc-empty h3")).to_have_text("Ask anything about your fleet")
        examples = view.locator(".cc-ex")
        expect(examples).to_have_count(3)
        expect(view.locator(".cc-eng")).to_have_text("Offline: records only")
        app.shot(page, f"empty-{name}-{theme}")
        examples.nth(1).click()
        expect(view.locator(".cc-ta")).to_have_value("Who needs me right now?")
        expect(view.locator(".cc-turn")).to_have_count(0)  # filling never sends


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("name,size", SIZES)
def test_answer_with_chips_highlights_and_a_window(app, name, size, theme) -> None:
    phone = name == "phone"
    with app.page(size, theme) as page:
        view = app.open(page, phone)
        ask(view, WHO)
        finished(view)
        chips = view.locator(".cc-chip[data-kind=agent]")
        expect(chips.first).to_be_visible()
        expect(view.locator(".cc-banner")).to_contain_text("Model use is off")
        expect(view.locator(".cc-hl")).to_contain_text(re.compile(r"\d+ highlighted \(Needs you\)"))
        app.shot(page, f"answer-{name}-{theme}")
        ask(view, "what happened since 1pm?")
        finished(view, 2)
        last = view.locator(".cc-turn").last
        expect(last.locator(".cc-win")).to_contain_text(re.compile(r"13:00"))
        expect(last.locator(".cc-chip[data-kind=timeline]")).to_be_visible()
        assert overflowing(page) == []
        app.shot(page, f"window-{name}-{theme}")
        view.locator(".cc-hl button", has_text="Clear").click()
        expect(view.locator(".cc-hl")).to_be_hidden()


@pytest.mark.parametrize("name,size", SIZES)
def test_a_chip_opens_the_agents_chat(app, name, size) -> None:
    with app.page(size) as page:
        view = app.open(page, name == "phone")
        ask(view, WHO)
        finished(view)
        chip = view.locator(".cc-chip[data-kind=agent]").first
        label = chip.inner_text()
        chip.click()
        expect(page).to_have_url(re.compile(r"/app/agents/box\d/"))
        expect(page.locator(".chat-head")).to_be_visible()
        if name == "desktop":
            # the dock stays beside the chat, and the next question is about that agent
            expect(view.locator(".cc-about")).to_contain_text("About:")
            expect(view.locator(".cc-about .cc-chip")).to_have_text(label)
            app.shot(page, "chat-beside-desktop-light")
            sent = []
            page.on("request", lambda r: sent.append(r.post_data) if "/ask" in r.url else None)
            ask(view, "what is this one doing?")
            finished(view, 2)
            assert json.loads(sent[0])["ctx"]["agent"].startswith("box")
            view.locator(".cc-about .cc-x").click()
            expect(view.locator(".cc-about")).to_be_hidden()


def test_a_group_chip_highlights_its_members_and_the_list_shows_a_badge(app) -> None:
    with app.page() as page:
        view = app.open(page)
        ask(view, "who is working on the parser?")
        finished(view)
        expect(view.locator(".cc-hl")).to_be_visible()
        expect(page.locator(".card-row .badge[title^='Highlighted by']").first).to_be_visible()
        app.shot(page, "highlight-list-desktop-light")
        view.locator(".cc-hl button", has_text="Frame").click()
        view.locator(".cc-hl button", has_text="Clear").click()
        expect(page.locator(".card-row .badge[title^='Highlighted by']")).to_have_count(0)


@pytest.mark.parametrize("theme", THEMES)
def test_rings_in_the_graph(app, theme) -> None:
    with app.page(theme=theme) as page:
        view = app.open(page)
        ask(view, WHO)
        finished(view)
        page.evaluate("() => localStorage.setItem('orberad.view', JSON.stringify('graph'))")
        page.reload()
        view = page.locator(".cc-view")
        expect(page.locator(".graph-svg circle.cc-ring").first).to_be_attached()
        expect(view.locator(".cc-hl")).to_be_visible()
        view.locator(".cc-hl button", has_text="Frame").click()
        page.wait_for_timeout(500)
        app.shot(page, f"graph-desktop-{theme}")
        view.locator(".cc-hl button", has_text="Clear").click()
        expect(page.locator(".graph-svg circle.cc-ring")).to_have_count(0)


HOSTILE = "<img src=x onerror=alert(1)> [x](javascript:alert(1)) <script>alert(2)</script>"
ANSWER = (
    "**Two things** happened in the `demo-project` group:\n\n- the parser is being tidied\n"
    "- the docs wait for a reply\n\n" + HOSTILE + "\n\n```\n<b>code</b>\n```"
)


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("name,size", SIZES)
def test_an_answer_is_text_never_markup(scripted, name, size, theme) -> None:
    scripted.script([{"text": ANSWER, "chunks": 4}, {"result": "", "cost": 0.04}])
    with scripted.page(size, theme) as page:
        dialogs = []
        page.on("dialog", lambda d: dialogs.append(d.message))
        view = scripted.open(page, name == "phone")
        ask(view, "tell me about the group")
        finished(view)
        expect(view.locator(".cc-seg")).to_contain_text(HOSTILE)
        expect(view.locator(".cc-seg img, .cc-seg script, .cc-seg a, .cc-seg b")).to_have_count(0)
        expect(view.locator(".cc-seg strong")).to_have_text("Two things")
        expect(view.locator(".cc-seg li")).to_have_count(2)
        expect(view.locator(".cc-seg pre")).to_have_text("<b>code</b>")
        assert dialogs == []
        assert overflowing(page) == []
        scripted.shot(page, f"markdown-{name}-{theme}")


@pytest.mark.parametrize("name,size", SIZES)
def test_stop_ends_a_running_turn_and_retry_asks_again(scripted, name, size) -> None:
    scripted.script([{"text": "Looking at the records.\n"}, {"sleep": 30}])
    with scripted.page(size) as page:
        view = scripted.open(page, name == "phone")
        ask(view, "what is everybody doing?")
        expect(view.locator(".cc-stop")).to_be_visible()
        expect(view.locator(".cc-seg")).to_contain_text("Looking at the records.")
        expect(view.locator(".cc-cursor")).to_be_visible()
        scripted.shot(page, f"running-{name}-light")
        if name == "desktop":
            view.locator(".cc-ta").press("Escape")
        else:
            view.locator(".cc-stop").click()
        expect(view.locator(".cc-stopped")).to_be_visible()
        scripted.script([{"text": "Now it is finished and complete."}, {"result": "", "cost": 0}])
        view.locator(".cc-retry").click()
        expect(view.locator(".cc-turn")).to_have_count(2)
        expect(view.locator(".cc-turn").last).to_contain_text("Now it is finished")


def test_the_steps_of_a_model_answer(scripted) -> None:
    scripted.script(
        [
            {"tool": "agents", "args": {}},
            {"text": "I looked at the whole fleet and all is well."},
            {"result": "", "cost": 0.04},
        ]
    )
    with scripted.page() as page:
        view = scripted.open(page)
        ask(view, "are they all awake?")
        finished(view)
        summary = view.locator(".cc-acts summary")
        expect(summary).to_contain_text(re.compile(r"1 step · [\d.]+ s · \$0\.04"))
        summary.click()
        expect(view.locator(".cc-acts li")).to_contain_text("Listing agents")
        scripted.shot(page, "steps-desktop-light")


MENU_STUB = """export async function openMenu(info) {
  (window.menus ||= []).push({ target: info.target, route: info.route, phone: info.phone });
}
"""


def test_the_menu_of_a_chip_by_right_click_and_by_keyboard(app) -> None:
    with app.page() as page:
        page.route(
            re.compile(r".*/menu\.js(\?.*)?$"),
            lambda r: (
                r.fulfill(body=MENU_STUB, content_type="text/javascript")
                if "concierge" in r.request.url
                else r.fallback()
            ),
        )
        view = app.open(page)
        ask(view, WHO)
        finished(view)
        chip = view.locator(".cc-chip[data-kind=agent]").first
        chip.click(button="right")
        chip.focus()
        page.keyboard.press("Shift+F10")
        page.wait_for_function("() => (window.menus || []).length === 2")
        found = page.evaluate("() => window.menus")
        assert [m["target"].split(":")[0] for m in found] == ["agent", "agent"]
        assert found[0]["route"].startswith("/app/agents/")


def test_a_question_asked_elsewhere_appears(app) -> None:
    with app.page() as page:
        view = app.open(page)
        made = app.server.session.post("/api/x/concierge/ask", {"text": WHO, "via": "click"})
        assert made.status == 202, made.body
        finished(view)
        expect(view.locator(".cc-q")).to_have_text(WHO)


def test_new_topic_archives_the_thread(app) -> None:
    with app.page() as page:
        view = app.open(page)
        ask(view, WHO)
        finished(view)
        view.get_by_role("button", name="New topic").click()
        page.get_by_role("button", name="New topic").last.click()
        expect(view.locator(".cc-empty")).to_be_visible()
        expect(view.locator(".cc-hl")).to_be_hidden()


def test_older_questions_load_on_demand(app) -> None:
    keep_turns(app.home, [f"note {number}" for number in range(22)])
    with app.page() as page:
        view = app.open(page)
        expect(view.locator(".cc-turn")).to_have_count(20)
        view.locator(".cc-older").click()
        expect(view.locator(".cc-turn")).to_have_count(22)
        expect(view.locator(".cc-q").first).to_have_text("note 0")


@pytest.mark.parametrize("name,size", SIZES)
def test_a_viewer_is_told_that_only_the_owner_may(app, name, size) -> None:
    link = app.link(role="viewer")
    with app.page(size, link=link, allow=[r"403 \(Forbidden\)"]) as page:
        if name == "phone":
            page.goto(app.url("/app/dock/concierge"))
        else:
            page.locator(".dock-tab[data-dock=concierge]").click()
        view = page.locator(".cc-view")
        expect(view).to_contain_text("Only the owner can use the concierge.")
        expect(view.locator(".cc-ta")).to_be_hidden()
        app.shot(page, f"viewer-{name}-light")


def test_the_keyboard_goes_header_log_composer(app) -> None:
    with app.page() as page:
        view = app.open(page)
        for name in ("New topic", "Settings"):
            expect(view.get_by_role("button", name=name)).to_be_visible()
        expect(view.get_by_role("log")).to_be_visible()
        expect(view.get_by_role("textbox", name="Ask the concierge")).to_be_visible()
        expect(page.get_by_role("region", name="Concierge", exact=True).first).to_be_visible()
        view.get_by_role("button", name="Settings").focus()
        page.keyboard.press("Tab")
        expect(view.get_by_role("log")).to_be_focused()
        for _ in range(4):
            page.keyboard.press("Tab")
        expect(view.get_by_role("textbox")).to_be_focused()
        view.get_by_role("textbox").fill("")
        view.get_by_role("log").focus()
        page.keyboard.press("c")  # closes the dock
        expect(view).to_have_count(0)


def test_a_timeline_chip_opens_the_timeline(app) -> None:
    with app.page() as page:
        view = app.open(page)
        ask(view, "what happened since 1pm?")
        finished(view)
        view.locator(".cc-chip[data-kind=timeline]").click()
        expect(page).to_have_url(re.compile(r"/app/timeline"))
