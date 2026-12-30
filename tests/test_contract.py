"""The plugin as the base sees it: it checks clean, boots without touching anything, declares what
it says it declares, and every route needs a session."""

from __future__ import annotations

import json
import subprocess
import sys

from agentctl_core.testing import plugins
from agentctl_core.testing.web import HttpSession, InProcessServer

from actl_concierge import app, contributor, routes_plans, routes_turns
from conftest import REPO
from test_real import call, mcp_env


def test_the_base_finds_nothing_wrong(isolated):
    assert plugins.contract(REPO) == []
    app.set_app(None)


def test_boot_writes_nothing_and_starts_no_process(isolated, monkeypatch):
    started = []
    real = subprocess.Popen

    def watched(argv, *args, **kwargs):
        started.append(argv)
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", watched)
    booted = plugins.boot_with(REPO, home=isolated, backend="real")
    assert plugins.report_of(booted, "concierge").status == "ok"
    assert not (booted.paths.plugin_state_dir / "concierge").exists()
    assert not [a for a in started if "claude" in str(a) or "opencode" in str(a)]
    app.set_app(None)


def test_what_is_declared(isolated):
    booted = plugins.boot_with(REPO, home=isolated)
    rates = {r.name: r.per_minute for r in booted.points.items("core.rate_limits")}
    assert rates["concierge"] == 20 and rates["concierge-confirm"] == 6
    (bundle,) = [b for b in booted.points.items("core.assets") if b.owner == "concierge"]
    assert bundle.entries == ("index.js",) and bundle.css == ("concierge.css",)
    assert (REPO / "src" / "actl_concierge" / "static" / "index.js").is_file()
    assert booted.services.get("concierge.threads") is not None
    assert "concierge.turns" in [w.id for w in booted.points.items("core.workers")]
    engines = [e.id for e in booted.points.items("concierge.engines")]
    assert engines == ["claude", "opencode", "offline"]
    app.set_app(None)


def test_every_route_needs_a_session(isolated):
    with InProcessServer([contributor]) as server:
        stranger = HttpSession(server.url)
        for method, pattern, *_ in (*routes_turns.ROUTES, *routes_plans.ROUTES):
            path = pattern.replace("{id}", "cp-0000000000")
            if method == "GET":
                assert stranger.get(path).status == 401, path
            else:
                assert stranger.post(path, {"via": "click"}).status in (401, 403), path
    app.set_app(None)


def test_the_command_line_and_the_tools(isolated):
    env = mcp_env(isolated, "")
    thread = subprocess.run(
        [sys.executable, "-m", "agentctl_core", "concierge", "thread", "--json"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert thread.returncode == 0, thread.stderr
    assert json.loads(thread.stdout)["turns"] == []
    answers, _ = call(env, {"method": "tools/list"})
    assert not [t for t in answers[0]["tools"] if t["name"].startswith("concierge")]
