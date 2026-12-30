"""The fleet reader over the backend and over core's snapshot and registry."""

from __future__ import annotations

from dataclasses import replace

from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Refused

from actl_concierge import fleet as module
from fleetfix import NOW, FakeBackend
from helpers import ALICE, LYNX, SUB, app_over, card


def test_cards_groups_and_hosts(fleet):
    reader = app_over(fleet).reader
    assert SUB not in [c.ref for c in reader.cards()]
    assert SUB in [c.ref for c in reader.cards(include_sub=True)]
    assert LYNX not in [c.ref for c in reader.cards(include_dead=False)]
    assert reader.group("g-docs")["name"] == "docs"
    assert reader.group("Demo-Project")["id"] == "g-demo-project"
    assert reader.group("nothing") is None
    assert reader.group("Demo-Project")["description"] == "The demo web app"
    assert [h["up"] for h in reader.hosts()] == [True, True, False]
    assert reader.hosts()[2] == {"name": "box3", "up": False, "error": "unreachable"}


def test_card_by_ref_key_sid_and_name(fleet):
    reader = app_over(fleet).reader
    for text in (ALICE, "claude-a1b2c3d4e5f6", "a1b2c", "alice"):
        assert reader.card(text).ref == ALICE
    assert reader.card("nobody") is None
    assert reader.card("") is None


def test_ambiguity_is_none_and_a_live_agent_wins():
    class Two(FakeBackend):
        def fleet(self, *, all=False):
            base = super().fleet(all=all)
            cards = (
                card("box1/a", name="twin", sid="1"),
                card("box1/b", name="twin", sid="2"),
                card("box1/c", name="one", state="dead", sid="3"),
                card("box1/d", name="one", sid="4"),
            )
            return replace(base, cards=cards)

    reader = app_over(Two()).reader
    assert reader.card("twin") is None
    assert reader.card("one").ref == "box1/d"


def test_one_fleet_for_two_seconds(fleet):
    clock = FakeClock(NOW)
    reader = app_over(fleet, clock=clock).reader
    reader.cards()
    reader.hosts()
    assert [c[0] for c in fleet.calls] == ["fleet"]
    clock.advance(2.5)
    reader.cards()
    assert [c[0] for c in fleet.calls] == ["fleet", "fleet"]


def test_light_boot_reads_snapshot_and_registry(monkeypatch, fleet):
    registry = fleet.groups()
    shot = fleet.fleet(all=True)
    bare = replace(shot, cards=tuple(replace(c, group_id=None) for c in shot.cards), groups=())
    asked = []

    def snapshot(**kwargs):
        asked.append(kwargs)
        return bare

    monkeypatch.setattr(module.hosts_fleet, "snapshot", snapshot)
    monkeypatch.setattr(module.groups, "view", lambda: registry)
    reader = app_over(None).reader
    assert reader.backend() is None
    assert reader.card("alice").group_id == "g-demo-project"
    assert reader.group("docs")["counts"]["done"] == 1
    assert asked == [{"all": True}]


def test_transcript_and_search_are_redacted_and_never_raise(fleet):
    reader = app_over(fleet).reader
    turns = reader.transcript(ALICE, limit=3)
    assert [t["role"] for t in turns] == ["assistant", "user", "assistant"]
    assert "hunter2hunter2" not in str(turns)
    hits = reader.search("login")
    assert ALICE in [h["ref"] for h in hits] and "hunter2hunter2" not in str(hits)
    fleet.fail_next("transcript", Refused("unsupported", "no"))
    assert reader.transcript(ALICE) == []
    assert reader.transcript("box1/missing") == []
    assert reader.search("a") == []


def test_light_boot_search_and_transcript_go_through_routing(monkeypatch, fleet):
    monkeypatch.setattr(module.route, "search", lambda q, limit: fleet.search(q, limit=limit))
    monkeypatch.setattr(
        module.route, "transcript", lambda ref, actor, limit: fleet.transcript(ref, limit=limit)
    )
    reader = app_over(None).reader
    assert reader.search("install guide")
    assert reader.transcript(ALICE, limit=1)[0]["role"] == "assistant"
