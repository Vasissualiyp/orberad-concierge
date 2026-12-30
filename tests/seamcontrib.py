"""A second plugin for the browser tests: it adds a control to the concierge's box and one under a
finished turn."""

from __future__ import annotations

from pathlib import Path

from agentctl_core.kernel.contrib import AssetBundle


class _Contributor:
    id = "seamtest"
    owner = "seamtest"
    requires = ("concierge",)
    optional = ()

    def register(self, api) -> None:
        directory = str(Path(__file__).resolve().parent / "seamplugin")
        api.points.contribute(
            "core.assets", AssetBundle("seamtest", directory, entries=("index.js",))
        )


contributor = _Contributor()
