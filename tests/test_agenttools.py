"""The three tools an agent may use: when they exist, their arguments and their rates."""

from __future__ import annotations

import pytest
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.errors import RateLimited, Refused
from agentctl_core.mcp import schema
from agentctl_core.mcp.identity import Caller
from agentctl_core.model.types import Actor

from actl_concierge import agenttools, app, node
from fleetfix import NOW, FakeBackend
from helpers import ALICE, app_over


def caller(ref=ALICE):
    return Caller(Actor("mcp", human=False, agent=ref or "unknown"), ref, None)


@pytest.fixture
def booted():
    agenttools._rates.clear()
    clock = FakeClock(NOW)
    handle = app_over(FakeBackend(), clock=clock, settings={"timezone": "UTC"})
    app.set_app(handle)
    yield handle, clock
    app.set_app(None)


class Api:
    def __init__(self, settings):
        self.settings = settings


def test_no_tools_until_the_owner_turns_them_on():
    assert agenttools.items(Api({})) == []
    assert agenttools.items(Api({"tools_for_agents": "yes"})) == []
    tools = agenttools.items(Api({"tools_for_agents": True}))
    assert [t.name for t in tools] == ["concierge_when", "concierge_activity", "concierge_find"]
    assert {t.rails for t in tools} == {"read"}
    for tool in tools:
        schema.validate_schema(tool.schema)
        assert tool.schema["additionalProperties"] is False and tool.description


def test_when(booted):
    window = agenttools.handle_when({"phrase": "since 1pm"}, caller())
    assert window["since"] == "2030-03-17T13:00:00+00:00"
    with pytest.raises(Refused) as bad:
        agenttools.handle_when({"phrase": "gibberish"}, caller())
    assert bad.value.code == "bad_request" and "cannot read that time" in str(bad.value)


def test_bad_arguments_are_bad_request(booted):
    handle, _ = booted
    with pytest.raises(Refused) as bad:
        agenttools.handle_activity({"since": "2030-03-17T13:00:00"}, caller())
    assert bad.value.code == "bad_request" and "offset" in str(bad.value)
    with pytest.raises(Refused):
        agenttools.handle_find({"query": "  a  b "[:4]}, caller())
    handle.api.settings._values["timezone"] = "Nowhere/Land"
    with pytest.raises(Refused, match="unknown time zone"):
        agenttools.handle_when({"phrase": "today"}, caller())


def test_activity_and_find_answer(booted):
    out = agenttools.handle_activity({"since": iso(NOW - 3600)}, caller())
    assert out["agents"] and out["hosts_down"] == ["box3"]
    out = agenttools.handle_find({"query": "login page"}, caller())
    assert out["candidates"][0]["ref"] == ALICE


def test_activity_rate_per_caller(booted):
    _, clock = booted
    args = {"since": iso(NOW - 3600), "until": iso(NOW)}
    for _ in range(20):
        agenttools.handle_activity(args, caller())
    with pytest.raises(RateLimited) as limited:
        agenttools.handle_activity(args, caller())
    assert 0 < limited.value.retry_after <= 601
    agenttools.handle_activity(args, caller(None))  # another caller has its own window
    clock.advance(601)
    args = {"since": iso(NOW), "until": iso(NOW + 601)}
    agenttools.handle_activity(args, caller())


def test_deep_find_rate_and_plain_find_is_free(booted):
    for _ in range(6):
        agenttools.handle_find({"query": "login page", "deep": True}, caller())
    with pytest.raises(RateLimited):
        agenttools.handle_find({"query": "login page", "deep": True}, caller())
    agenttools.handle_find({"query": "login page"}, caller())


def test_node_entry_contributes_the_tools_and_sets_the_handle():
    seen, ready = [], []

    class Points:
        def contribute(self, point, item):
            seen.append((point, item.name))

    class NodeApi(Api):
        points = Points()

        def on_ready(self, fn):
            ready.append(fn)

    node.contributor.register(NodeApi({"tools_for_agents": True}))
    assert [p for p, _ in seen] == ["core.mcp_tools"] * 3
    app.set_app(None)
    ready[0]("booted")
    assert app.get().booted == "booted"
    app.set_app(None)
