"""Plan cards, the command menu, the settings sheet and promotion over the fixture fleet: the
scripted engine proposes, the person confirms."""

from __future__ import annotations

import re
from datetime import datetime

import pytest
from orberad.web.fixture import agent_refs
from playwright.sync_api import expect

from viewsteps import SIZES, THEMES, WHO, ask, finished, hold

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("one_browser")]

REFS = agent_refs()
SEND = "Please write down what is left to do, in three short lines."
RISKY = "When the tests pass, git push the branch and open https://example.com/review."


def plan_of(action: str, title: str, refs=None, **params) -> list[dict]:
    args: dict = {"action": action, "title": title}
    if refs:
        args["selector"] = {"refs": [REFS[name] for name in refs]}
    if params:
        args["params"] = params
    return [
        {"tool": "propose_plan", "args": args},
        {"text": "I prepared a plan; nothing runs until you confirm it."},
        {"result": "", "cost": 0.04},
    ]


def proposed(app, view, steps) -> object:
    """Ask, and return the card of the plan the scripted engine proposed."""
    app.script(steps)
    before = view.locator(".cc-turn").count()
    ask(view, "please do it")
    finished(view, before + 1)
    card = view.locator(".cc-turn").last.locator(".cc-plan")
    expect(card.locator(".cc-pgo")).to_be_visible()
    return card


def overflowing(page, scope: str = ".cc-plan") -> list[str]:
    return page.evaluate(
        """(scope) => [...document.querySelectorAll(scope + ' *')]
          .filter((e) => !e.closest('pre, code, .cc-pplace'))
          .filter((e) => e.getBoundingClientRect().right
            > e.closest(scope).getBoundingClientRect().right + 1)
          .map((e) => e.className)""",
        scope,
    )


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("name,size", SIZES)
def test_a_send_plan_is_unticked_confirmed_and_summed_up(scripted, name, size, theme) -> None:
    with scripted.page(size, theme) as page:
        view = scripted.open(page, name == "phone")
        steps = plan_of("send", "Ask for notes", ["unseen", "marked", "permission"], text=SEND)
        card = proposed(scripted, view, steps)
        expect(card.locator(".cc-ptext pre")).to_contain_text("confirmed by the owner")
        expect(card.locator(".cc-ptext pre")).to_contain_text(SEND)
        expect(card.locator(".cc-prow")).to_have_count(2)
        expect(card.locator(".cc-pex summary")).to_have_text(
            "1 not included: 1 waiting on a permission prompt"
        )
        expect(card.locator(".cc-pexp")).to_contain_text(re.compile(r"expires in 1[45]:\d\d"))
        expect(card.locator(".cc-pgo")).to_have_text("Send to 2 agents")
        expect(card.locator(".cc-pack")).to_have_count(0)
        card.locator(".cc-pex summary").click()
        card.scroll_into_view_if_needed()
        assert overflowing(page) == []
        scripted.shot(page, f"plan-send-{name}-{theme}")
        card.locator(".cc-prow input").nth(1).click()
        expect(card).to_have_attribute("data-rev", "2")
        expect(card.locator(".cc-pgo")).to_have_text("Send to 1 agent")
        card.locator(".cc-pgo").click()
        expect(card.locator(".cc-pdet summary")).to_have_text("1 done")
        expect(card).to_have_attribute("data-state", "done")
        expect(card.locator(".cc-pst.done")).to_have_count(1)
        expect(page.locator(".toast", has_text="Ask for notes")).to_have_count(0)  # it is in view
        # found and scrolled in one step: the card draws again as the fleet changes
        card.locator(".cc-pdet summary").evaluate("(e) => e.scrollIntoView({block: 'nearest'})")
        scripted.shot(page, f"plan-done-{name}-{theme}")


def test_the_focus_stays_in_a_card_while_the_thread_is_read_again(scripted) -> None:
    with scripted.page() as page:
        view = scripted.open(page)
        held = hold(page, r".*/x/concierge/state(\?.*)?$")
        card = proposed(scripted, view, plan_of("send", "Ask for notes", ["marked"], text=SEND))
        go = card.locator(".cc-pgo")
        go.focus()
        with page.expect_response(re.compile(r"/x/concierge/state")):
            page.wait_for_timeout(200)
            assert held  # the end of a turn reads the thread again
            for route in held:
                route.continue_()
        page.wait_for_timeout(200)
        expect(go).to_be_focused()
        page.keyboard.press("Enter")
        expect(card.locator(".cc-pdet summary")).to_have_text("1 done")
        expect(card).to_be_focused()  # its button is gone, the place is kept


def test_a_result_out_of_view_is_said_in_a_toast(scripted) -> None:
    with scripted.page() as page:
        view = scripted.open(page)
        card = proposed(scripted, view, plan_of("send", "Ask for notes", ["marked"], text=SEND))
        held = hold(page, r".*/plans/[^/]+/confirm$")
        card.locator(".cc-pgo").click()
        expect(card.locator(".cc-pgo")).to_be_disabled()
        # the person scrolls on while it runs
        card.evaluate("(e) => (e.style.marginBottom = '4000px')")
        view.get_by_role("log").evaluate("(e) => (e.scrollTop = e.scrollHeight)")
        held[0].continue_()
        expect(page.locator(".toast", has_text="Ask for notes: 1 done")).to_be_visible()


def test_every_row_unticked_is_refused_and_said(scripted) -> None:
    with scripted.page(allow=[r"400 \(Bad Request\)"]) as page:
        view = scripted.open(page)
        card = proposed(scripted, view, plan_of("send", "One", ["marked"], text=SEND))
        card.locator(".cc-prow input").click()
        expect(card.locator(".cc-err")).to_contain_text("keep at least one agent ticked")
        expect(card.locator(".cc-prow input")).to_be_checked()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("name,size", SIZES)
def test_a_kill_plan_needs_i_understand(scripted, name, size, theme) -> None:
    with scripted.page(size, theme) as page:
        view = scripted.open(page, name == "phone")
        card = proposed(scripted, view, plan_of("kill", "Stop two", ["stream", "background"]))
        expect(card.locator(".cc-pstop")).to_have_text(
            re.compile(r"^Stops 2 agents \(\d active\)$")
        )
        go = card.locator(".cc-pgo")
        expect(go).to_be_disabled()
        expect(go).to_have_class(re.compile("danger"))
        card.scroll_into_view_if_needed()
        assert overflowing(page) == []
        scripted.shot(page, f"plan-kill-{name}-{theme}")
        card.get_by_label("I understand").check()
        expect(go).to_be_enabled()
        go.focus()
        page.keyboard.press("Enter")
        expect(card.locator(".cc-pdet summary")).to_have_text("2 done")


@pytest.mark.parametrize("name,size", SIZES)
def test_risky_text_needs_the_acknowledgement(scripted, name, size) -> None:
    with scripted.page(size, "dark") as page:
        view = scripted.open(page, name == "phone")
        card = proposed(scripted, view, plan_of("send", "Ship it", ["marked"], text=RISKY))
        expect(card.locator(".cc-pflags")).to_have_text("It mentions: push, a URL")
        expect(card.locator(".cc-pgo")).to_be_disabled()
        card.scroll_into_view_if_needed()
        scripted.shot(page, f"plan-risk-{name}-dark")
        card.get_by_label("I have read this text").check()
        card.locator(".cc-pgo").click()
        expect(card).to_have_attribute("data-state", "done")


def test_an_edit_elsewhere_refuses_the_old_confirm(scripted) -> None:
    allow = [r"409 \(Conflict\)"]
    with scripted.page() as page, scripted.page(allow=allow) as other:
        view = scripted.open(page)
        card = proposed(scripted, view, plan_of("send", "Notes", ["marked"], text=SEND))
        old = scripted.open(other).locator(".cc-plan")
        expect(old.locator(".cc-pgo")).to_be_enabled()
        card.locator(".cc-pedit-open").click()
        card.locator(".cc-peditor textarea").fill("Only one line, please.")
        scripted.shot(page, "plan-edit-desktop-light")
        card.get_by_role("button", name="Save changes").click()
        expect(card).to_have_attribute("data-rev", "2")
        expect(card.locator(".cc-ptext pre")).to_contain_text("Only one line, please.")
        expect(old).to_have_attribute("data-rev", "1")  # never swapped under the eyes
        old.locator(".cc-pgo").click()
        expect(old.locator(".cc-err")).to_have_text(
            "The plan changed meanwhile. Review it again or Re-plan."
        )
        expect(old).to_have_attribute("data-rev", "2")
        expect(old.locator(".cc-ptext pre")).to_contain_text("Only one line, please.")
        old.locator(".cc-pgo").click()
        expect(old).to_have_attribute("data-state", "done")
        expect(card).to_have_attribute("data-state", "done")  # the first page follows


def test_cancel_drops_a_plan(scripted) -> None:
    with scripted.page() as page:
        view = scripted.open(page)
        card = proposed(scripted, view, plan_of("mark", "Mark it", ["marked"], state="done"))
        expect(card.locator(".cc-pa")).to_have_text("→ done")
        card.get_by_role("button", name="Cancel").click()
        expect(card.locator(".cc-pdet summary")).to_have_text("Cancelled")
        expect(card.locator(".cc-pgo")).to_have_count(0)


@pytest.mark.parametrize("name,size", SIZES)
def test_an_expired_plan_is_planned_again(scripted, name, size) -> None:
    with scripted.page(size) as page:
        page.clock.install()
        page.reload()
        view = scripted.open(page, name == "phone")
        card = proposed(scripted, view, plan_of("send", "Notes", ["marked"], text=SEND))
        page.clock.fast_forward("16:00")
        expect(card.locator(".cc-pexp")).to_have_text("expired")
        again = card.locator(".cc-pacts .btn")
        expect(again).to_have_text("Re-plan")
        card.scroll_into_view_if_needed()
        scripted.shot(page, f"plan-expired-{name}-light")
        page.clock.set_system_time(datetime.now().astimezone())
        again.click()
        expect(card).to_have_attribute("data-rev", "2")
        expect(card.locator(".cc-pgo")).to_have_text("Send to 1 agent")


def test_a_hand_off_is_edited(scripted) -> None:
    with scripted.page() as page:
        view = scripted.open(page)
        card = proposed(scripted, view, plan_of("handoff", "Pass it on", ["marked"]))
        expect(card.locator(".cc-pa")).to_have_text("→ same program · default model")
        card.locator(".cc-pedit-open").click()
        card.get_by_label("Hand off to").select_option("claude")
        card.get_by_label("Note for the new agent").fill("Start with the open questions.")
        card.get_by_label("Old agent after").select_option("done")
        card.get_by_role("button", name="Save changes").click()
        expect(card.locator(".cc-pa")).to_have_text(
            "→ claude · default model · mark the old one done"
        )
        expect(card.locator(".cc-ptext pre")).to_have_text("Start with the open questions.")
        card.locator(".cc-pgo").click()
        expect(card.locator(".cc-pdet summary")).to_have_text("1 done")
        expect(card.locator(".cc-pr3 .cc-chip")).to_be_visible()  # the new agent


def test_the_open_confirm_of_the_service_only_opens_the_question(scripted) -> None:
    with scripted.page() as page:
        view = scripted.open(page)
        card = proposed(scripted, view, plan_of("send", "Notes", ["marked"], text=SEND))
        call = """async () => (await import('@orberad/sdk')).services
          .require('concierge').openConfirm()"""
        shown = {"id": card.get_attribute("data-plan"), "title": "Notes", "agents": 1}
        assert page.evaluate(call) == shown
        dialog = page.locator("dialog[open]")
        expect(dialog).to_contain_text("Send to 1 agent. 1 agent.")
        expect(dialog).to_contain_text(SEND)  # the whole text that would be sent
        dialog.get_by_role("button", name="Cancel").click()
        expect(card).to_have_attribute("data-state", "proposed")
        page.evaluate(call)
        page.locator("dialog[open]").get_by_role("button", name="Send to 1 agent").click()
        expect(card).to_have_attribute("data-state", "done")


def test_a_start_plan_offers_quick_chat_when_it_is_there(scripted) -> None:
    with scripted.page() as page:
        view = scripted.open(page)
        page.evaluate(
            """async () => (await import('@orberad/sdk')).services.provide(
              'quickchat', {open: (x) => (window.opened = x)}, '1.0.0')"""
        )
        prompt = "Read the docs and list what is missing."
        steps = plan_of("spawn", "A new one", prompt=prompt, cwd="/home/alice/src/demo-project")
        card = proposed(scripted, view, steps)
        expect(card.locator(".cc-pnew")).to_have_text("new agent")
        card.get_by_role("button", name="Open in Quick chat").click()
        assert page.evaluate("() => window.opened") == {"text": prompt}
        card.locator(".cc-pgo").click()
        expect(card.locator(".cc-pdet summary")).to_have_text("1 done")


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("name,size", SIZES)
def test_the_command_menu_copies(scripted, name, size, theme) -> None:
    phone = name == "phone"
    with scripted.page(size, theme) as page:
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        view = scripted.open(page, phone)
        card = proposed(scripted, view, plan_of("send", "Notes", ["marked"], text=SEND))
        chip = card.locator(".cc-prow .cc-chip")
        chip.click(button="right")
        menu = page.get_by_role("menu", name="Commands")
        items = menu.get_by_role("menuitem")
        expect(items.first).to_be_focused()
        expect(items.first).to_contain_text("orberad attach")
        scripted.shot(page, f"menu-{name}-{theme}")
        page.keyboard.press("ArrowDown")
        expect(items.nth(1)).to_be_focused()
        page.keyboard.press("Home")
        page.keyboard.press("Enter")
        expect(menu).to_have_count(0)
        assert page.evaluate("() => navigator.clipboard.readText()").startswith("orberad attach ")
        chip.focus()
        page.keyboard.press("Shift+F10")
        expect(items.first).to_be_focused()
        menu.get_by_label("Commands are for").select_option("box2")
        expect(items.first).to_be_focused()
        assert page.evaluate("() => localStorage.getItem('orberad.concierge.from')") == "box2"
        page.keyboard.press("Escape")
        expect(menu).to_have_count(0)
        if not phone:
            expect(chip).to_be_focused()
            chip.click(button="right")
            menu.get_by_role("menuitem", name="Copy link").click()
            link = page.evaluate("() => navigator.clipboard.readText()")
            assert re.search(r"/app/agents/box\d/", link)


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("name,size", SIZES)
def test_the_settings_sheet(scripted, name, size, theme) -> None:
    with scripted.page(size, theme) as page:
        view = scripted.open(page, name == "phone")
        view.get_by_role("button", name="Settings").click()
        sheet = page.locator("dialog.sheet[open]")
        expect(sheet).to_contain_text("Nothing is sent while model use is off.")
        expect(sheet.locator(".cc-fixed").first).to_contain_text("on")
        expect(sheet.locator(".cc-fixed").first).to_contain_text("in config.toml")
        expect(sheet.get_by_label("Model use")).to_have_count(0)  # not switched from the web
        scripted.shot(page, f"settings-{name}-{theme}")
        sheet.get_by_label("Claude model").fill("some-model")
        sheet.get_by_label("Claude model").blur()
        expect(page.locator(".toast", has_text="Saved").first).to_be_visible()
        state = "() => fetch('/api/x/concierge/state').then((r) => r.json())"
        assert page.evaluate(state)["settings"]["claude_model"] == "some-model"
        sheet.get_by_label("Frame highlighted agents automatically").uncheck()
        assert page.evaluate("() => localStorage.getItem('orberad.concierge.frame')") == "false"
        sheet.get_by_text("Continue as a real agent", exact=True).last.scroll_into_view_if_needed()
        assert overflowing(page, ".sheet-body") == []
        scripted.shot(page, f"settings-end-{name}-{theme}")


@pytest.mark.parametrize("name,size", SIZES)
def test_earlier_conversations_are_read_and_deleted(app, name, size) -> None:
    with app.page(size) as page:
        view = app.open(page, name == "phone")
        for _ in range(2):
            ask(view, WHO)
            finished(view)
            view.get_by_role("button", name="New topic").click()
            page.locator("dialog[open]").get_by_role("button", name="New topic").click()
            expect(view.locator(".cc-empty")).to_be_visible()
        view.get_by_role("button", name="Settings").click()
        page.get_by_role("button", name="Earlier conversations").click()
        rows = page.locator(".cc-arow")
        expect(rows).to_have_count(2)
        app.shot(page, f"archive-list-{name}-light")
        rows.first.click()
        kept = page.locator(".cc-readonly")
        expect(kept.locator(".cc-q")).to_have_text(WHO)
        expect(kept.locator(".cc-retry:visible")).to_have_count(0)
        app.shot(page, f"archive-one-{name}-light")
        page.locator("dialog[open]").get_by_role("button", name="Back", exact=True).click()
        page.get_by_role("button", name=f"Delete {WHO}").first.click()
        expect(rows).to_have_count(1)
        page.get_by_role("button", name="Delete all").click()
        page.locator("dialog.dialog[open]").get_by_role("button", name="Delete all").click()
        expect(page.locator(".cc-archlist")).to_have_text("No earlier conversations.")
        page.get_by_role("button", name="Back to settings").click()
        expect(page.locator(".cc-set")).to_be_visible()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("name,size", SIZES)
def test_promote_shows_the_agent_bar_and_returns(app, name, size, theme) -> None:
    phone = name == "phone"
    with app.page(size, theme) as page:
        view = app.open(page, phone)
        ask(view, WHO)
        finished(view)
        view.get_by_role("button", name="Settings").click()
        page.get_by_role("button", name="Continue as a real agent").click()
        dialog = page.locator("dialog.dialog[open]")
        expect(dialog).to_contain_text("It never answers other agents’ permission prompts.")
        dialog.get_by_role("button", name="Start the agent").click()
        bar = view.locator(".cc-agentbar")
        expect(bar).to_contain_text(re.compile(r"Agent \w+"))
        expect(bar).to_contain_text("working")
        expect(view.locator(".cc-ta")).to_be_disabled()
        expect(view.locator(".cc-note")).to_contain_text("open its chat to talk to it")
        app.shot(page, f"agentbar-{name}-{theme}")
        bar.get_by_role("button", name="Return to quick mode").click()
        page.locator("dialog.dialog[open]").get_by_role(
            "button", name="Return to quick mode"
        ).click()
        expect(bar).to_be_hidden()
        expect(view.locator(".cc-ta")).to_be_enabled()
        expect(view.locator(".cc-q").last).to_have_text("(returned to quick mode)")
