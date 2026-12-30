"""The timeline adapter: the backend source, the light source, kinds and data."""

from __future__ import annotations

from agentctl_core.kernel.clock import iso, parse
from agentctl_core.model.types import Page, TimelineEvent

from actl_concierge import history
from fleetfix import NOW, FakeBackend
from helpers import ALICE, app_over


def test_backend_events_come_oldest_first_with_only_the_needed_data(fleet):
    booted = app_over(fleet).booted
    found, truncated = history.events(booted, None, NOW - 10800, NOW)
    assert not truncated
    assert [e.ts for e in found] == sorted(e.ts for e in found)
    assert {e.kind for e in found} == {"state", "prompt", "start"}
    assert found[0].ts == NOW - 9000 and found[0].data == {"text": "Fix the login page"}
    assert all(e.data == {} for e in found if e.kind == "start")
    assert "hunter2hunter2" not in str(found)
    name, args, _ = fleet.calls[-1]
    assert name == "timeline" and args[1:3] == (iso(NOW - 10800), iso(NOW))


def test_the_limit_keeps_the_newest_and_says_so(fleet):
    found, truncated = history.events(app_over(fleet).booted, None, NOW - 10800, NOW, 2)
    assert truncated and [e.ts for e in found] == [NOW - 1800, NOW - 600]


def test_group_scope(fleet):
    found, _ = history.events(app_over(fleet).booted, "group:g-docs", NOW - 10800, NOW)
    assert found and ALICE not in [e.ref for e in found]


def test_light_boot_asks_cores_timeline(monkeypatch):
    seen = []
    events = (
        TimelineEvent(iso(NOW - 5), "agent.handoff", ALICE, "box1", None, {"to": "box1/x"}, "2"),
        TimelineEvent(iso(NOW - 9), "agent.message", ALICE, "box1", None, {}, "1"),
        TimelineEvent(iso(NOW - 10), "agent.deleted", ALICE, "box1", None, {}, "0"),
    )

    def query(scope, window, kinds, limit):
        seen.append((scope, window, kinds, limit))
        return Page(events)

    monkeypatch.setattr(history.timeline, "query", query)
    booted = app_over(None).booted
    found, truncated = history.events(booted, ALICE, NOW - 100, NOW, 50)
    assert [(e.kind, e.data) for e in found] == [("end", {}), ("handoff", {"to": "box1/x"})]
    assert not truncated and parse(seen[0][1][0]) == NOW - 100
    assert seen[0][0] == ALICE and seen[0][3] == 50
    assert set(seen[0][2]) == set(history.KIND_MAP)


def test_a_fake_backend_is_the_source_when_there_is_one(monkeypatch):
    monkeypatch.setattr(history.timeline, "query", lambda *a: (_ for _ in ()).throw(AssertionError))
    assert history.events(app_over(FakeBackend()).booted, None, NOW - 10800, NOW)[0]
