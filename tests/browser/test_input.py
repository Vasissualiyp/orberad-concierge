"""What goes into the box: typing, drops, the service of other plugins, being offline."""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import expect

from viewsteps import SIZES, ask, finished

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("one_browser")]


@pytest.mark.parametrize("name,size", SIZES)
def test_enter_sends_on_a_desktop_and_breaks_the_line_on_a_phone(app, name, size) -> None:
    with app.page(size) as page:
        view = app.open(page, name == "phone")
        box = view.locator(".cc-ta")
        box.fill("x" * 3000)
        expect(view.locator(".cc-count")).to_contain_text("3000")
        box.fill("who needs me")
        expect(view.locator(".cc-count")).to_be_hidden()
        box.press("Shift+Enter")
        expect(box).to_have_value("who needs me\n")
        box.press("Enter")
        if name == "phone":
            expect(box).to_have_value("who needs me\n\n")
            expect(view.locator(".cc-turn")).to_have_count(0)
        else:
            finished(view)
            expect(box).to_have_value("")


def test_a_dropped_agent_card_becomes_a_reference(app) -> None:
    with app.page() as page:
        view = app.open(page)
        card = page.locator(".card-row [data-ref]").first
        ref = card.get_attribute("data-ref")
        start = card.bounding_box()
        end = view.locator(".cc-log").bounding_box()
        page.mouse.move(start["x"] + 30, start["y"] + 10)
        page.mouse.down()
        page.mouse.move(start["x"] + 80, start["y"] + 40, steps=4)
        page.mouse.move(end["x"] + end["width"] / 2, end["y"] + end["height"] / 2, steps=8)
        expect(view.locator(".cc-veil")).to_be_visible()
        expect(view).to_have_class(re.compile("drop-over"))
        app.shot(page, "veil-desktop-light")
        page.mouse.up()
        expect(view.locator(".cc-dchip")).to_have_count(1)
        expect(view.locator(".cc-veil")).to_be_hidden()
        app.shot(page, "dropchip-desktop-light")
        sent = []
        page.on("request", lambda r: sent.append(r.post_data) if "/ask" in r.url else None)
        ask(view, "what is it doing?")
        finished(view)
        assert json.loads(sent[0])["refs"] == [{"kind": "agent", "id": ref}]
        expect(view.locator(".cc-dchip")).to_have_count(0)


def test_a_dropped_chip_is_removed_by_the_keyboard(app) -> None:
    with app.page() as page:
        view = app.open(page)
        page.evaluate(
            """() => document.querySelector('.cc-view').dispatchEvent(new CustomEvent(
              'orberad:concierge-drop', {bubbles: true,
                detail: {kind: 'group', payload: {id: 'g-1', name: 'docs'}}}))"""
        )
        chip = view.locator(".cc-dchip")
        expect(chip).to_contain_text("docs")
        chip.focus()
        page.keyboard.press("Delete")
        expect(chip).to_have_count(0)


def test_offline_says_that_nothing_is_sent(app) -> None:
    with app.page(allow=[r"Failed to load resource", r"ERR_INTERNET_DISCONNECTED"]) as page:
        view = app.open(page)
        view.locator(".cc-ta").fill("hello")
        page.context.set_offline(True)
        expect(view.locator(".cc-note")).to_have_text("You are offline: nothing was sent.")
        expect(view.locator(".cc-send")).to_be_disabled()
        page.context.set_offline(False)
        expect(view.locator(".cc-send")).to_be_enabled()


def test_the_service_that_other_plugins_use(app) -> None:
    with app.page() as page:
        view = app.open(page)
        found = page.evaluate(
            """async () => {
              const { services, events } = await import('@orberad/sdk');
              const service = services.require('concierge', '>=1.0,<2');
              const seen = [];
              events.on('concierge.turn', (d) => seen.push(d.state));
              service.insert('hello ');
              const text = service.text().value;
              const off = service.beforeSend(async () => service.insert('world'));
              service.submit('click');
              await new Promise((done) => setTimeout(done, 1500));
              off();
              const turns = await (await fetch('/api/x/concierge/state')).json();
              const turn = turns.thread.turns.at(-1);
              const segments = await service.segments(turn.id);
              return { text, q: turn.q, seen, segments, confirm: service.openConfirm() };
            }"""
        )
        assert found["text"] == "hello "
        assert found["q"] == "hello world"
        assert found["seen"] == ["running", "done"]
        assert found["segments"][0]["text"] and "[[" not in found["segments"][0]["text"]
        assert found["confirm"] is None
        finished(view)


def test_the_view_as_a_workspace_panel(app) -> None:
    root = {"type": "panel", "id": "p-1", "panel": "concierge", "state": {}}
    body = {"name": "Demo", "root": root, "expect_rev": 0}
    made = app.server.session.post("/api/workspaces/w-demo", body)
    assert made.status == 200, made.body
    with app.page() as page:
        page.goto(app.url("/app/workspaces/w-demo"))
        view = page.locator(".wsp[data-type=concierge] .cc-view")
        expect(page.get_by_role("button", name="New topic")).to_be_visible()
        ask(view, "who needs me right now?")
        finished(view)
        app.shot(page, "panel-desktop-light")
