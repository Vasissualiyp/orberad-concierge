"""A test contributor: another plugin's ``@docs:<id>`` references, whose data must not reach an
agent through the concierge."""

from __future__ import annotations

from agentctl_core.kernel.contrib import RefResolver

DATA = "PRIVATE-DOCUMENT-TEXT"


class _Refs:
    id = "testrefs"
    owner = "testrefs"

    def register(self, api) -> None:
        def resolve(ident):
            return {"label": ident, "instruction": "read it", "text": DATA}

        api.points.contribute("core.refs", RefResolver("docs", resolve))


contributor = _Refs()
