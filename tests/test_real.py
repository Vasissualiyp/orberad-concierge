"""Against the real core, not the fakes: the real backend over an empty machine with records and
a journal of its own, and the MCP server as an agent gets it."""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.records import RecordStore
from agentctl_core.model.types import Agent, Event
from agentctl_core.testing import plugins

from actl_concierge import activity, app, history, topics
from actl_concierge.fleet import FleetReader
from conftest import REPO

KEY = "claude-a1b2c3d4e5f6"
REF = f"box1/{KEY}"
CONFIG = '[plugins.concierge]\ntools_for_agents = true\ntimezone = "UTC"\n'


def seed(paths, now):
    """One finished agent and what happened to it, written as core writes them."""
    paths.ensure()
    record = Agent(
        key=KEY,
        host="box1",
        kind="claude",
        rev=1,
        state="done",
        state_since=iso(now - 60),
        source="hook",
        cwd="/srv/demo-project",
        task="Fix the login page",
        name="alice",
        started_at=iso(now - 600),
        last_event_at=iso(now - 60),
    )
    RecordStore(paths, host="box1", journal=Journal(paths.journal_dir)).create(record)
    journal = Journal(paths.journal_dir)
    for offset, name, data in (
        (-500, "agent.sent", {"text": "Fix the login page", "surface": "cli"}),
        (-60, "agent.changed", {"from": "working", "to": "done", "event": "stop"}),
    ):
        journal.append(Event(name, data, REF, iso(now + offset), "test"))


def test_real_backend_reads_fleet_history_and_activity(isolated, monkeypatch):
    booted = plugins.boot_with(REPO, home=isolated, backend="real")
    assert plugins.report_of(booted, "concierge").status == "ok"
    now = datetime.datetime.now(datetime.UTC)
    seed(booted.paths, now.timestamp())
    reader = FleetReader(booted)
    assert reader.backend() is not None
    assert reader.card("alice").ref == REF
    found, _ = history.events(booted, None, now.timestamp() - 3600, now.timestamp() + 1)
    assert {e.kind for e in found} == {"prompt", "state", "start"}
    out = activity.activity(
        reader,
        booted,
        since=iso(now.timestamp() - 3600),
        until=None,
        now=now + datetime.timedelta(seconds=1),
    )
    assert out["agents"][0]["changes"][0]["to"] == "done"
    assert topics.find(reader, booted, "login page")["candidates"][0]["ref"] == REF
    app.set_app(None)


def call(env, *requests):
    lines = "".join(
        json.dumps({"jsonrpc": "2.0", "id": i, **r}) + "\n" for i, r in enumerate(requests)
    )
    done = subprocess.run(
        [sys.executable, "-m", "agentctl_core", "mcp"],
        input=lines,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    answers = [json.loads(line) for line in done.stdout.splitlines()]
    return {a["id"]: a["result"] for a in answers}, done.stderr


def mcp_env(home, config):
    plugins.home_with(REPO, home)
    (home / "config" / "config.toml").write_text(config, encoding="utf-8")
    env = {**os.environ, "ACTL_HOME": str(home), "ACTL_HOST_NAME": "box1"}
    env.pop("PYTHONPATH", None)
    return env


def tool(name, **arguments):
    return {"method": "tools/call", "params": {"name": name, "arguments": arguments}}


def test_the_mcp_server_offers_the_tools_only_when_on(isolated):
    env = mcp_env(isolated, "")
    answers, _ = call(env, {"method": "tools/list"})
    assert not [t for t in answers[0]["tools"] if t["name"].startswith("concierge")]


def test_the_mcp_server_answers_from_the_real_records_and_journal(isolated):
    env = mcp_env(isolated, CONFIG)
    now = datetime.datetime.now(datetime.UTC).timestamp()
    seed(Paths.from_env({"ACTL_HOME": str(isolated)}), now)
    answers, stderr = call(
        env,
        {"method": "tools/list"},
        tool("concierge_when", phrase="last hour"),
        tool("concierge_activity", since=iso(now - 3600)),
        tool("concierge_find", query="login page", deep=True),
    )
    names = [t["name"] for t in answers[0]["tools"] if t["name"].startswith("concierge")]
    assert names == ["concierge_activity", "concierge_find", "concierge_when"], stderr
    assert not any(answers[i]["isError"] for i in (1, 2, 3)), answers
    happened = json.loads(answers[2]["content"][0]["text"])
    assert happened["agents"][0]["name"] == "alice"
    assert happened["agents"][0]["changes"][0]["to"] == "done"
    assert json.loads(answers[3]["content"][0]["text"])["candidates"][0]["ref"] == REF
