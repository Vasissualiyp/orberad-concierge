"""The entry of the light boot (the MCP server, node calls): only the agents' tools.

Standard library and core only (docs/plugin-authors.md, "Other machines").
"""

from __future__ import annotations

from . import agenttools, app


class _Contributor:
    id = "concierge"
    owner = "concierge"

    def register(self, api) -> None:
        for tool in agenttools.items(api):
            api.points.contribute("core.mcp_tools", tool)
        api.on_ready(lambda booted: app.set_app(app.App(api=api, booted=booted)))


contributor = _Contributor()
