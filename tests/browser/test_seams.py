"""What other plugins add to the page, and the ways of a person that the other tests do not take:
touch, reduced motion, a highlight that ends, a spoken question."""

from __future__ import annotations

import re

import pytest
from orberad.testing import browser
from orberad.web.fixture import agent_refs
from playwright.sync_api import expect

from viewsteps import WHO, ask, finished, keep_turns

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("one_browser")]


def test_another_plugin_adds_a_control_to_the_box_and_to_a_turn(seamed) -> None:
    with seamed.page() as page:
        view = seamed.open(page)
        view.locator(".cc-comp").get_by_role("button", name="Say").click()
        expect(view.locator(".cc-ta")).to_have_value("spoken words")
        ask(view, WHO)
        finished(view)
        view.locator(".cc-turn").get_by_role("button", name="Send on").click()
        ((question, thread),) = page.evaluate("() => window.seen")
        assert question == WHO and thread.startswith("th-")


def test_a_quiet_control_shows_with_the_turns_hover_or_focus(seamed) -> None:
    with seamed.page() as page:
        view = seamed.open(page)
        ask(view, WHO)
        finished(view)
        control = view.locator(".cc-turn").get_by_role("button", name="Send on")
        expect(control).to_have_css("opacity", "1")
        control.evaluate("(e) => e.classList.add('cc-quiet')")
        page.mouse.move(0, 0)
        view.locator(".cc-ta").focus()
        expect(control).to_have_css("opacity", "0")
        view.locator(".cc-turn .cc-q").hover()
        expect(control).to_have_css("opacity", "1")
        page.mouse.move(0, 0)
        expect(control).to_have_css("opacity", "0")
        control.focus()
        expect(control).to_have_css("opacity", "1")


def test_a_quiet_control_always_shows_where_there_is_no_hover(seamed) -> None:
    with seamed.page(browser.PHONE) as page:
        view = seamed.open(page, phone=True)
        ask(view, WHO)
        finished(view)
        control = view.locator(".cc-turn").get_by_role("button", name="Send on")
        control.evaluate("(e) => e.classList.add('cc-quiet')")
        view.locator(".cc-ta").focus()
        expect(control).to_have_css("opacity", "1")


def test_a_spoken_question_says_so(app) -> None:
    with app.page() as page:
        view = app.open(page)
        seen = page.evaluate(
            """async () => {
              const { services, events } = await import('@orberad/sdk');
              const seen = [];
              events.on('concierge.turn', (d) => seen.push([d.state, d.spoken]));
              await services.require('concierge').ask('what did I miss?', {
                via: 'click', spoken: true });
              await new Promise((done) => setTimeout(done, 1500));
              return seen;
            }"""
        )
        assert seen == [["running", True], ["done", True]]
        finished(view)
        state = page.evaluate("() => fetch('/api/x/concierge/state').then((r) => r.json())")
        assert state["thread"]["turns"][-1]["spoken"] is True


def test_a_long_press_opens_the_menu_and_follows_nothing(app) -> None:
    with app.page(browser.PHONE, has_touch=True) as page:
        view = app.open(page, phone=True)
        ask(view, WHO)
        finished(view)
        chip = view.locator(".cc-chip[data-kind=agent]").first
        chip.scroll_into_view_if_needed()
        box = chip.bounding_box()
        point = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
        touch = page.context.new_cdp_session(page)
        touch.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
        page.wait_for_timeout(700)
        touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        expect(page.get_by_role("menu", name="Commands")).to_be_visible()
        expect(page).to_have_url(re.compile(r"/app/dock/concierge"))


def test_reduced_motion_stops_the_cursor(scripted) -> None:
    scripted.script([{"text": "Looking at the records.\n"}, {"sleep": 30}])
    with scripted.page() as page:
        view = scripted.open(page)
        ask(view, "what is everybody doing?")
        cursor = view.locator(".cc-cursor")
        expect(cursor).to_be_visible()
        animation = "(e) => getComputedStyle(e).animationName"
        assert cursor.evaluate(animation) != "none"
        page.emulate_media(reduced_motion="reduce")
        assert cursor.evaluate(animation) == "none"
        view.locator(".cc-stop").click()
        expect(view.locator(".cc-stopped")).to_be_visible()


def test_stop_pressed_before_the_server_answered_is_sent_after(scripted) -> None:
    scripted.script([{"text": "Looking.\n"}, {"sleep": 30}])
    with scripted.page() as page:
        held = []

        def hold(route) -> None:
            held.append(route)

        page.route(re.compile(r".*/api/x/concierge/ask$"), hold)
        view = scripted.open(page)
        ask(view, "what is everybody doing?")
        view.locator(".cc-ta").press("Escape")
        held[0].continue_()
        expect(view.locator(".cc-stopped")).to_be_visible()


def test_a_highlight_ends_after_half_an_hour(app) -> None:
    with app.page() as page:
        page.clock.install()
        page.reload()
        view = app.open(page)
        ask(view, WHO)
        finished(view)
        expect(view.locator(".cc-hl")).to_be_visible()
        page.clock.fast_forward("29:00")
        expect(view.locator(".cc-hl")).to_be_visible()
        page.clock.fast_forward("02:00")
        expect(view.locator(".cc-hl")).to_be_hidden()
        expect(page.locator(".card-row .badge[title^='Highlighted by']")).to_have_count(0)


def test_a_comma_stays_on_the_line_of_its_chip(app) -> None:
    with app.page(browser.PHONE) as page:
        view = app.open(page, phone=True)
        ask(view, WHO)
        finished(view)
        kept = view.locator(".cc-keep")
        assert kept.count() >= 3
        apart = """(e) => {
          const range = document.createRange();
          range.selectNodeContents(e.lastChild);
          const mark = range.getBoundingClientRect(), chip = e.firstChild.getBoundingClientRect();
          return mark.top >= chip.bottom || mark.bottom <= chip.top;
        }"""
        assert not [n for n in range(kept.count()) if kept.nth(n).evaluate(apart)]


def test_a_question_asked_elsewhere_appears(app) -> None:
    with app.page() as page:
        view = app.open(page)
        # not through this view: another device, as far as the view can tell
        page.evaluate(
            """async () => {
              const { api } = await import('@orberad/sdk');
              const body = { text: 'who needs me right now?', via: 'click' };
              await api.post('/api/x/concierge/ask', body, { via: 'click' });
            }"""
        )
        expect(view.locator(".cc-turn")).to_contain_text("who needs me right now?")
        finished(view)


def test_old_turns_are_folded_into_a_summary(app) -> None:
    keep_turns(app.home, [f"question number {n}" for n in range(61)])
    with app.page() as page:
        view = app.open(page)
        fold = view.locator(".cc-summary")
        expect(fold.locator("summary")).to_have_text("Earlier conversation (summary)")
        expect(fold.locator("p")).to_be_hidden()
        fold.locator("summary").click()
        expect(fold.locator("p")).to_contain_text("question number 0")


def service(page, call: str):
    return page.evaluate(
        "async () => (await import('@orberad/sdk')).services.get('concierge', '>=1.1,<2')." + call
    )


def test_other_plugins_set_the_box_and_press_stop(scripted) -> None:
    scripted.script([{"text": "Looking.\n"}, {"sleep": 30}])
    with scripted.page() as page:
        view = scripted.open(page)
        view.locator(".cc-ta").fill("a draft")
        view.get_by_role("button", name="Settings").focus()
        service(page, "set('what is everybody doing?', {focus: false})")
        expect(view.locator(".cc-ta")).to_have_value("what is everybody doing?")
        expect(view.locator(".cc-ta")).not_to_be_focused()
        assert service(page, "promoted()") is False
        service(page, "submit('click')")
        expect(view.locator(".cc-turn.running")).to_have_count(1)
        service(page, "stop()")
        expect(view.locator(".cc-stopped")).to_be_visible()


def test_the_open_plans_are_those_the_server_has(scripted) -> None:
    refs = agent_refs()
    with scripted.page() as page:
        view = scripted.open(page)
        assert service(page, "openPlans()") == []
        assert service(page, "openConfirm()") is None
        for number, names in enumerate((["marked", "unseen"], ["marked"]), 1):
            args = {
                "action": "mark" if number == 1 else "kill",
                "title": f"Plan {number}",
                "selector": {"refs": [refs[name] for name in names]},
                "params": {"state": "done"} if number == 1 else {},
            }
            scripted.script([{"tool": "propose_plan", "args": args}, {"text": "A plan for you."}])
            ask(view, f"plan number {number}")
            finished(view, number)
            expect(view.locator(".cc-pgo")).to_have_count(number)
        first, second = view.locator(".cc-plan").all()
        first.locator(".cc-prow input").first.click()
        expect(first).to_have_attribute("data-rev", "2")
        one = {"id": first.get_attribute("data-plan"), "title": "Plan 1", "agents": 1}
        two = {"id": second.get_attribute("data-plan"), "title": "Plan 2", "agents": 1}
        assert service(page, "openPlans()") == [one, two]
        # stopping an agent needs its tick on the card: the sheet is not a way around it
        assert service(page, "openConfirm()") == one
        page.locator("dialog[open]").get_by_role("button", name="Cancel").click()
        second.get_by_label("I understand").check()
        assert service(page, "openConfirm()") == two
        page.locator("dialog[open]").get_by_role("button", name="Cancel").click()
        second.get_by_role("button", name="Cancel").click()
        expect(second).to_have_attribute("data-state", "cancelled")
        assert service(page, "openPlans()") == [one]
