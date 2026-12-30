"""The web routes of the plans, the chip menu and promotion. Owner only; a confirm, a
promotion and a return need a person's click or key."""

from __future__ import annotations

import re
from typing import Any

from agentctl_core.kernel.contrib import Policy
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.web.http import Response

from . import app, commands, planrun, plans, promote, routes_turns

DIGEST_RE = re.compile(r"[0-9a-f]{16}")


def _plan_id(req: Any) -> str:
    ident = req.params["id"]
    if not plans.CP_RE.fullmatch(ident):
        raise NotFound("no such plan")
    return ident


def _rev(body: dict[str, Any]) -> int:
    rev = body.get("rev")
    if not isinstance(rev, int) or isinstance(rev, bool):
        raise Refused("bad_request", "rev is a number")
    return rev


def plan(req: Any) -> dict[str, Any]:
    return app.get().plans.get(_plan_id(req))


def edit(req: Any) -> dict[str, Any]:
    body = routes_turns._body(req, "rev", "include", "text", "params", "via")
    include, text, params = body.get("include"), body.get("text"), body.get("params")
    ticks = include is None or (
        isinstance(include, dict)
        and len(include) <= 50
        and all(isinstance(v, bool) for v in include.values())
    )
    if not ticks:
        raise Refused("bad_request", "include is an object of ref and true or false")
    if text is not None and not isinstance(text, str):
        raise Refused("bad_request", "text is text")
    if params is not None and not isinstance(params, dict):
        raise Refused("bad_request", "params is an object")
    return app.get().plans.edit(
        _plan_id(req), rev=_rev(body), include=include, text=text, params=params
    )


def replan(req: Any) -> dict[str, Any]:
    body = routes_turns._body(req, "rev", "via")
    return app.get().plans.replan(_plan_id(req), rev=_rev(body))


def cancel(req: Any) -> dict[str, Any]:
    routes_turns._body(req, "via")
    return app.get().plans.cancel(_plan_id(req))


def confirm(req: Any) -> Response:
    body = routes_turns._body(req, "rev", "digest", "risk_ack", "via")
    via = routes_turns._person(req)
    rev, digest, ack = _rev(body), body.get("digest"), body.get("risk_ack", False)
    if not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest):
        raise Refused("bad_request", "digest is the plan's 16 characters")
    if not isinstance(ack, bool):
        raise Refused("bad_request", "risk_ack is true or false")
    out = planrun.confirm(
        app.get(),
        _plan_id(req),
        rev=rev,
        digest=digest,
        risk_ack=ack,
        actor=req.actor,
        via=via,
    )
    return Response.json(out, 202)


def menu(req: Any) -> dict[str, Any]:
    handle = app.get()
    target, frm = req.arg("target"), req.arg("from")
    return commands.menu(target, frm, handle.reader, handle.booted.config)


def promote_route(req: Any) -> dict[str, Any]:
    body = routes_turns._body(req, "via", "kind", "model")
    routes_turns._person(req)
    kind, model = body.get("kind"), body.get("model")
    if not all(v is None or isinstance(v, str) for v in (kind, model)):
        raise Refused("bad_request", "kind and model are text")
    handle = app.get()
    promote.promote(handle, kind=kind, model=model, actor=req.actor)
    return routes_turns.state_of(handle)


def demote_route(req: Any) -> dict[str, Any]:
    routes_turns._body(req, "via")
    routes_turns._person(req)
    handle = app.get()
    promote.demote(handle, actor=req.actor)
    return routes_turns.state_of(handle)


_HERE = f"{__package__}.routes_plans"
_BASE = "/api/x/concierge"
_ACT = Policy(role="owner", rate="concierge")
# (method, path, target, policy): the contributor makes routes of them
ROUTES: tuple[tuple[str, str, str, Policy], ...] = (
    ("GET", f"{_BASE}/plans/{{id}}", f"{_HERE}:plan", Policy(role="owner")),
    ("POST", f"{_BASE}/plans/{{id}}/edit", f"{_HERE}:edit", _ACT),
    ("POST", f"{_BASE}/plans/{{id}}/replan", f"{_HERE}:replan", _ACT),
    ("POST", f"{_BASE}/plans/{{id}}/cancel", f"{_HERE}:cancel", _ACT),
    (
        "POST",
        f"{_BASE}/plans/{{id}}/confirm",
        f"{_HERE}:confirm",
        Policy(role="owner", human=True, rate="concierge-confirm", audit="concierge.plan.confirm"),
    ),
    ("GET", f"{_BASE}/commands", f"{_HERE}:menu", Policy(role="owner")),
    (
        "POST",
        f"{_BASE}/promote",
        f"{_HERE}:promote_route",
        Policy(role="owner", human=True, audit="concierge.promote"),
    ),
    ("POST", f"{_BASE}/demote", f"{_HERE}:demote_route", Policy(role="owner", human=True)),
)
