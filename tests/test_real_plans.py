"""Plans against the real core: the real backend's own rails, on records without a pane."""

from __future__ import annotations

import datetime

from agentctl_core import groups
from agentctl_core.model.types import Actor
from agentctl_core.testing import plugins

from actl_concierge import app, planrun
from conftest import REPO
from test_real import REF, seed

PERSON = Actor("web", human=True, device="d1", via="click")


def test_move_mark_and_cleanup_through_the_real_backend(isolated):
    booted = plugins.boot_with(REPO, home=isolated, backend="real")
    seed(booted.paths, datetime.datetime.now(datetime.UTC).timestamp())
    registry = groups.apply("new", PERSON, None, name="docs")
    handle = app.App(api=_api(booted), booted=booted)

    def carry(action, refs=(REF,), **params):
        args = {"action": action, "title": "t", "selector": {"refs": list(refs)}}
        if params:
            args["params"] = params
        plan = handle.plans.propose(args, turn_id="ct-0000000000", thread_id="th-1")
        done = planrun.confirm(
            handle, plan["id"], rev=1, digest=plan["digest"], risk_ack=True,
            actor=PERSON, via="click", wait=True,
        )  # fmt: skip
        assert done["state"] == "done", done["rows"]
        return done

    carry("move", group="docs")
    group = next(g for g in registry.groups if g.name == "docs")
    assert groups.view().assign[REF].group == group.id
    carry("mark", state="idle")
    carry("kill")
    carry("cleanup")
    assert handle.backend().fleet(all=True).cards == ()


def _api(booted):
    """The contributor's Api of the booted plugin."""
    from fleetfix import make_app

    api = make_app(settings={"timezone": "UTC"}, clock=booted.clock).api
    api.paths = booted.paths
    return api
