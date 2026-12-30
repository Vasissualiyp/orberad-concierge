"""The Concierge plugin of agentctl-core: a chat about the whole fleet that answers with links
and proposes plans, which run only after a person's confirm.

This module only declares. What a route, a command or a service does is imported when it is
first used, and nothing is read, written or started at boot.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

__version__ = "0.2.0"

QUESTIONS_PER_MINUTE = 20
CONFIRMS_PER_MINUTE = 6


def _until_stopped(stop: Any) -> None:
    """A worker of the web server: when it stops, the engines that run for it end with it."""
    from . import app

    stop.wait()
    app.shutdown()


class _Contributor:
    id = "concierge"
    owner = "concierge"

    def register(self, api: Any) -> None:
        from agentctl_core.kernel.contrib import (
            AssetBundle,
            CliCommand,
            PanelType,
            RateCategory,
            Route,
            SseEvent,
            Worker,
        )
        from agentctl_core.kernel.lazy import lazy

        from . import agenttools, app, conf, engines, routes_plans, routes_turns, services

        engines.define(api)
        for engine in engines.builtin():
            api.points.contribute("concierge.engines", engine)
        for schema in conf.schemas():
            api.points.contribute("core.settings", schema)
        for method, path, target, policy in (*routes_turns.ROUTES, *routes_plans.ROUTES):
            api.points.contribute("core.routes", Route(method, path, lazy(target), policy))
        command = CliCommand(
            "concierge", "ask about the fleet, read and confirm plans", f"{__name__}.cli:Command"
        )
        api.points.contribute("core.cli", command)
        for name, per_minute in (
            ("concierge", QUESTIONS_PER_MINUTE),
            ("concierge-confirm", CONFIRMS_PER_MINUTE),
        ):
            api.points.contribute("core.rate_limits", RateCategory(name, per_minute))
        event = SseEvent(
            "concierge.changed",
            "all",
            lambda e: {k: e.data.get(k) for k in ("what", "id", "state")},
            "owner",
        )
        api.points.contribute("core.sse_events", event)
        api.points.contribute("core.panel_types", PanelType("concierge", lambda state: {}))
        bundle = AssetBundle(
            "concierge",
            str(Path(__file__).resolve().parent / "static"),
            entries=("index.js",),
            css=("concierge.css",),
        )
        api.points.contribute("core.assets", bundle)
        for tool in agenttools.items(api):
            api.points.contribute("core.mcp_tools", tool)
        api.points.contribute("core.workers", Worker("concierge.turns", _until_stopped))
        api.services.provide("concierge.threads", services.Threads(), version="1.0")
        api.on_ready(lambda booted: app.set_app(app.App(api=api, booted=booted)))


contributor = _Contributor()
