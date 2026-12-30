"""Tests for the scaffold: the fake backend, its fixture fleet and ``make_app``."""

from __future__ import annotations

from pathlib import Path

import pytest
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import ActlError, Conflict, NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import (
    Actor,
    Card,
    Fleet,
    GroupRow,
    HostRow,
    Page,
    Registry,
    SearchResult,
    TimelineEvent,
    TurnPage,
)

from actl_concierge.app import App, get, set_app
from fleetfix import HOSTILE, NOW, SECRET_PROMPT, make_app

ALICE = "box1/claude-a1b2c3d4e5f6"
OTTER = "box1/claude-b2c3d4e5f6a1"
WREN = "box1/claude-e5f6a1b2c3d4"
PEOPLE = Actor("web", human=True, via="click")


def test_fleet_lists_cards_and_groups(fleet):
    shot = fleet.fleet()
    assert isinstance(shot, Fleet)
    assert isinstance(shot.cards[0], Card)
    assert [card.sid for card in shot.cards] == ["a1b2c", "b2c3d", "c3d4e", "d4e5f", "e5f6a"]
    assert shot.hidden_count == 1
    assert shot.all is False

    full = fleet.fleet(all=True)
    by_sid = {card.sid: card for card in full.cards}
    assert set(by_sid) == {"a1b2c", "b2c3d", "c3d4e", "d4e5f", "e5f6a", "f6a1b"}
    assert by_sid["a1b2c"].ref == ALICE
    assert by_sid["a1b2c"].name == "alice"
    assert by_sid["a1b2c"].kind == "claude"
    assert by_sid["a1b2c"].state == "working"
    assert by_sid["a1b2c"].group_id == "g-demo-project"
    assert by_sid["a1b2c"].place == "demo-project"
    assert by_sid["a1b2c"].title == "Fix the login page"
    assert by_sid["b2c3d"].place == "demo-project/wt:tests"
    assert by_sid["b2c3d"].state == "needs_permission"
    assert by_sid["c3d4e"].group_id == "g-docs"
    assert by_sid["c3d4e"].state == "done"
    assert by_sid["d4e5f"].state == "dead"
    assert by_sid["d4e5f"].title.endswith(HOSTILE)
    assert by_sid["e5f6a"].group_id is None
    assert by_sid["e5f6a"].place == "~"
    sub = by_sid["f6a1b"]
    assert sub.sub and not sub.main and sub.parent == ALICE
    assert sub.name is None
    assert fleet.cards_by_sid()["a1b2c"] == by_sid["a1b2c"]

    groups = {row.id: row for row in shot.groups}
    assert isinstance(groups["g-demo-project"], GroupRow)
    assert groups["g-demo-project"].name == "demo-project"
    assert groups["g-demo-project"].description == "The demo web app"
    assert groups["g-docs"].counts == {"done": 1, "dead": 1}
    hosts = {row.name: row for row in shot.hosts}
    assert isinstance(hosts["box1"], HostRow)
    assert hosts["box1"].local and hosts["box1"].up
    assert not hosts["box3"].up and hosts["box3"].error == "unreachable"


def test_transcript_returns_turns_newest_last(fleet):
    page = fleet.transcript(ALICE, limit=2)
    assert isinstance(page, TurnPage)
    assert len(page.turns) == 2
    assert page.turns[-1].role == "assistant"
    full = fleet.transcript(ALICE, limit=20)
    texts = [turn.text for turn in full.turns]
    assert "Fix the login page" in texts
    assert SECRET_PROMPT in texts
    assert "password=hunter2hunter2" in texts[-2]
    with pytest.raises(NotFound):
        fleet.transcript("box1/missing", limit=2)


def test_stale_and_permission_refusals_and_send(fleet):
    otter = fleet.cards_by_sid()["b2c3d"]
    with pytest.raises(Refused) as stale:
        fleet.act(otter.ref, "send", {"text": "hi", "expect_since": "old"}, PEOPLE)
    assert stale.value.code == "stale"
    with pytest.raises(Refused) as pending:
        fleet.act(
            otter.ref,
            "send",
            {"text": "hi", "expect_since": otter.state_since},
            PEOPLE,
        )
    assert pending.value.code == "permission_pending"
    assert fleet.cards_by_sid()["b2c3d"].state == "needs_permission"

    alice = fleet.cards_by_sid()["a1b2c"]
    result = fleet.act(
        alice.ref,
        "send",
        {"text": "Please check the tests", "expect_since": alice.state_since},
        PEOPLE,
    )
    assert result["sent"] is True
    assert result["card"].state == "working"
    with pytest.raises(Refused) as again:
        fleet.act(alice.ref, "kill", {"expect_since": "old"}, PEOPLE)
    assert again.value.code == "stale"


def test_set_state_changes_card_and_state_since(fleet):
    before = fleet.cards_by_sid()["a1b2c"]
    after = fleet.set_state(ALICE, "done")
    changed = fleet.cards_by_sid()["a1b2c"]
    assert after.state == changed.state == "done"
    assert changed.state_since != before.state_since
    assert parse(changed.state_since) == NOW
    assert fleet.fleet().cards[0].state == "done"
    with pytest.raises(ValueError):
        fleet.set_state(ALICE, "not-a-state")


def test_fail_next_and_recorded_calls(fleet):
    fleet.fail_next("fleet", Refused("planned", "not yet"))
    with pytest.raises(Refused) as refused:
        fleet.fleet(all=True)
    assert refused.value.code == "planned"
    assert fleet.calls == [("fleet", (), {"all": True})]
    assert fleet.fleet(all=False).all is False
    assert fleet.calls[-1] == ("fleet", (), {"all": False})

    fleet.fail_next("groups", RuntimeError)
    with pytest.raises(RuntimeError):
        fleet.groups()
    assert isinstance(fleet.groups(), Registry)

    fleet.fail_next("now", RuntimeError("clock is broken"))
    with pytest.raises(RuntimeError, match="clock is broken"):
        fleet.now()
    assert fleet.now() == NOW
    with pytest.raises(ValueError):
        fleet.fail_next("missing", RuntimeError())


def test_groups_and_group_op(fleet):
    registry = fleet.groups()
    assert isinstance(registry, Registry)
    assert [group.id for group in registry.groups] == ["g-demo-project", "g-docs"]
    assert registry.assign[ALICE].group == "g-demo-project"
    assert WREN not in registry.assign
    rev = registry.rev

    moved = fleet.group_op(
        "set", {"ids": [WREN], "group": "g-docs"}, Actor("web", human=True), None
    )
    assert isinstance(moved, Registry)
    assert moved.rev == rev + 1
    assert moved.assign[WREN].group == "g-docs"
    counts = {row.id: row for row in fleet.fleet().groups}
    assert counts["g-docs"].counts.get("waiting_input") == 1
    with pytest.raises(Conflict):
        fleet.group_op("set", {"ids": [WREN], "group": "g-docs"}, PEOPLE, rev)
    with pytest.raises(Refused) as bad:
        fleet.group_op("merge", {}, PEOPLE, None)
    assert bad.value.code == "bad_request"


def test_timeline_filters_and_shapes(fleet):
    page = fleet.timeline(None, iso(NOW - 10800), iso(NOW), None, 1000)
    assert isinstance(page, Page)
    assert page.events and all(isinstance(event, TimelineEvent) for event in page.events)
    assert not page.more
    states = [event for event in page.events if event.kind == "agent.state"]
    heron_done = next(event for event in states if event.ref == "box2/opencode-c3d4e5f6a1b2")
    assert heron_done.data == {"from": "working", "to": "done"}
    assert parse(heron_done.ts) == NOW - 3600
    added = [event for event in page.events if event.kind == "agent.started"]
    assert len(added) == 1 and added[0].ref == WREN
    assert parse(added[0].ts) == NOW - 1800
    prompts = [event for event in page.events if event.kind == "agent.sent"]
    assert any(event.data["text"] == SECRET_PROMPT for event in prompts)

    docs = fleet.timeline("group:g-docs", iso(NOW - 10800), iso(NOW), None, 1000)
    assert docs.events and all(event.group == "g-docs" for event in docs.events)
    only_states = fleet.timeline(None, "", "", ["agent.state"], 1000)
    assert only_states.events and all(e.kind == "agent.state" for e in only_states.events)
    one = fleet.timeline(None, iso(NOW - 10800), iso(NOW), None, 1)
    assert len(one.events) == 1 and one.more
    assert parse(one.events[0].ts) == NOW - 600  # newest first
    older = fleet.timeline(None, "", "", None, 1, cursor=one.cursor)
    assert parse(older.events[0].ts) == NOW - 1800
    with pytest.raises(Refused) as bad:
        fleet.timeline(None, "not-a-time", "", None, 10)
    assert bad.value.code == "bad_request"


def test_search_settings_and_subscriptions(fleet):
    result = fleet.search("login page")
    assert isinstance(result, SearchResult)
    assert ALICE in [hit.ref for hit in result.hits]
    assert all(isinstance(hit.snippet, str) for hit in result.hits)
    with pytest.raises(Refused) as bad:
        fleet.search("a")
    assert bad.value.code == "bad_request"
    docs = fleet.search("install guide", scope="group:g-docs")
    assert docs.hits and {hit.ref for hit in docs.hits} == {"box2/opencode-c3d4e5f6a1b2"}

    initial = fleet.settings()
    assert initial == {"rev": 1, "values": {}}
    saved = fleet.settings_save("concierge", {"models_on": True}, None, PEOPLE)
    assert saved["values"]["concierge"] == {"models_on": True}
    with pytest.raises(Conflict):
        fleet.settings_save("concierge", {"models_on": False}, 1, PEOPLE)

    events = []
    stop = fleet.subscribe(events.append)
    stamp = fleet.cards_by_sid()["a1b2c"].state_since
    fleet.act(ALICE, "send", {"text": "hello", "expect_since": stamp}, PEOPLE)
    stop()
    assert events and events[0].name == "agent.sent"
    assert fleet.features()["groups"] is True


def test_make_app_and_process_handle(tmp_path: Path, fleet, clock):
    app = make_app(
        tmp_path,
        backend=fleet,
        settings={"models_on": True},
        config={"plugins": {"concierge": {"claude_command": ["claude"]}}},
        clock=clock,
    )
    assert isinstance(app, App)
    assert app.backend() is fleet
    assert app.api.clock is clock
    assert app.api.actor == Actor("plugin:concierge")
    paths = Paths.from_env()
    assert app.api.paths.home == paths.home
    assert app.api.paths.state_dir == paths.state_dir
    assert app.api.settings.get("models_on") is True
    assert app.api.settings.get("missing", 7) == 7
    assert app.booted.config.get("plugins.concierge.claude_command") == ["claude"]
    store = app.api.store("thread")
    assert isinstance(store, JsonStore)
    assert store.path == paths.plugin_state_dir / "concierge" / "thread.json"
    assert store.read()["rev"] == 0
    assert app.api.journal().directory == paths.journal_dir

    light = make_app(tmp_path)
    assert light.backend() is None
    assert light.api.actor == Actor("plugin:concierge")

    set_app(None)
    with pytest.raises(ActlError, match="concierge is not booted"):
        get()
    set_app(app)
    assert get() is app
    set_app(None)


@pytest.mark.parametrize(
    "served",
    [{"plugins": {"concierge": {"models_on": False}}}],
    indirect=True,
)
def test_served_starts_with_config(served):
    assert served.url.startswith("http://127.0.0.1:")
    assert served.pair_link.startswith(served.url)
    assert served.process.poll() is None
