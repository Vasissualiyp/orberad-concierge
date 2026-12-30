"""``activity`` over the fixture fleet and its timeline."""

from __future__ import annotations

import datetime
import json

import pytest
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.types import TimelineEvent

from actl_concierge import activity
from fleetfix import NOW
from helpers import ALICE, HERON, OTTER, SUB, WREN, app_over

AT = datetime.datetime.fromtimestamp(NOW, datetime.UTC)


def run(fleet, **kwargs):
    app = app_over(fleet)
    kwargs.setdefault("since", iso(NOW - 10800))
    kwargs.setdefault("until", None)
    return activity.activity(app.reader, app.booted, now=AT, **kwargs)


def by_ref(out):
    return {a["ref"]: a for a in out["agents"]}


def add(fleet, offset, kind, ref, data):
    host = ref.partition("/")[0]
    fleet._timeline.append(TimelineEvent(iso(NOW + offset), kind, ref, host, None, data, "x"))


def test_requires_offset(fleet):
    with pytest.raises(ValueError, match="offset"):
        run(fleet, since="2030-03-17T13:00:00")
    with pytest.raises(ValueError, match="offset"):
        run(fleet, until="2030-03-17T15:00:00")


def test_window_caps_30_days(fleet):
    with pytest.raises(ValueError, match="30 days"):
        run(fleet, since=iso(NOW - 40 * 86400), until=iso(NOW - 100))
    with pytest.raises(ValueError, match="future"):
        run(fleet, until=iso(NOW + 900))


def test_agents_groups_needs_and_hosts_from_the_fixture(fleet):
    out = run(fleet)
    agents = by_ref(out)
    a = agents[ALICE]
    assert (a["sid"], a["name"], a["group"], a["host"]) == (
        "a1b2c",
        "alice",
        "demo-project",
        "box1",
    )
    assert a["prompts"][0]["text"] == "Fix the login page"
    assert a["prompts"][0]["at"] == "2030-03-17T15:16:40+00:00"
    assert "hunter2hunter2" not in json.dumps(out)
    assert agents[HERON]["changes"] == [{"at": "2030-03-17T16:46:40+00:00", "to": "done"}]
    assert agents[WREN]["started"] is True and agents[WREN]["ended"] is False
    lasts = [x["last_at"] for x in out["agents"]]
    assert lasts == sorted(lasts, reverse=True)
    groups = {g["id"]: g for g in out["groups"]}
    assert groups["g-demo-project"] == {
        "id": "g-demo-project",
        "name": "demo-project",
        "agents": 2,
        "finished": 0,
        "failed": 0,
        "needs_now": 1,
    }
    assert groups["g-docs"]["finished"] == 1 and groups["g-docs"]["failed"] == 1
    assert sorted(out["needs_you_now"]) == ["b2c3d", "e5f6a"]
    assert out["hosts_down"] == ["box3"]
    assert out["truncated"] is False
    assert out["window"]["label"] == "14:46–17:46 today"
    assert out["window"]["tz"] == "+00:00"


def test_needs_you_now_does_not_depend_on_the_window(fleet):
    out = run(fleet, since=iso(NOW - 60))
    assert out["agents"] == [] and sorted(out["needs_you_now"]) == ["b2c3d", "e5f6a"]


def test_scope_agent_over_group_and_unknown(fleet):
    out = run(fleet, agent="alice", group="docs")
    assert list(by_ref(out)) == [ALICE] and out["needs_you_now"] == []
    out = run(fleet, group="docs")
    assert set(by_ref(out)) <= {HERON, "box2/codex-d4e5f6a1b2c3"} and out["agents"]
    with pytest.raises(NotFound):
        run(fleet, agent="nobody")
    with pytest.raises(NotFound):
        run(fleet, group="nothing")


def test_include_chooses_what_is_listed(fleet):
    out = run(fleet, include=["states"])
    assert all(a["prompts"] == [] and a["started"] is False for a in out["agents"])
    assert out["groups"] == []


def test_state_changes_only_meaningful_targets(fleet):
    fleet._timeline.clear()
    add(fleet, -1000, "agent.state", ALICE, {"from": "idle", "to": "working"})
    add(fleet, -500, "agent.state", ALICE, {"from": "working", "to": "limited"})
    changes = run(fleet)["agents"][0]["changes"]
    assert [c["to"] for c in changes] == ["limited"]


def test_subagents_dropped(fleet):
    add(fleet, -900, "agent.sent", SUB, {"text": "y"})
    add(fleet, -900, "agent.sent", OTTER, {"text": "x"})
    refs = set(by_ref(run(fleet)))
    assert OTTER in refs and SUB not in refs


def test_redacts_and_caps_24k(fleet):
    secret = "ghp_" + "A1b2C3d4E5" * 4
    fleet._timeline.clear()
    for i in range(400):
        add(fleet, -i, "agent.sent", f"box1/claude-{i:012d}", {"text": f"{secret} " + "w" * 100})
    out = run(fleet)
    blob = json.dumps(out, ensure_ascii=False)
    assert "A1b2C3d4E5" not in blob
    assert len(blob) <= 24000 and out["truncated"] is True
    assert out["agents"][0]["ref"] == "box1/claude-000000000000"  # the newest stay
    assert out["agents"][0]["sid"] and out["agents"][0]["state_now"] is None
