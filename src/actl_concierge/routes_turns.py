"""The web routes of the thread, the questions, the archive and the settings. Owner only; what
starts something or changes settings needs a person's click or key."""

from __future__ import annotations

import re
from typing import Any

from agentctl_core.kernel import log
from agentctl_core.kernel.contrib import Policy
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.web.http import Response

from . import app, commands, conf, engines, promote, store, turns, when

MODEL_RE = re.compile(r"[A-Za-z0-9._:/@-]{0,80}")
_log = log.get("concierge")


def _body(req: Any, *allowed: str) -> dict[str, Any]:
    body = req.json
    if not isinstance(body, dict):
        raise Refused("bad_request", "the body is a JSON object")
    unknown = sorted(set(body) - set(allowed))
    if unknown:
        raise Refused("bad_request", f"unexpected fields: {', '.join(unknown)}")
    return body


def _person(req: Any) -> str:
    """The policy checks it too: only a person, never an agent."""
    if req.actor.agent is not None:
        raise Refused("inside_agent", "an agent cannot do this")
    if not req.actor.human:
        raise Refused("human_only", "this needs a person's click or key")
    return req.actor.via or "click"


def _turn_id(req: Any) -> str:
    ident = req.params["id"]
    if not store.CT_RE.fullmatch(ident):
        raise NotFound("no such turn")
    return ident


def avail(handle: Any) -> dict[str, Any]:
    """The engine the next question would use, and why not a better one."""
    settings = handle.conf()
    if not settings.models_on:
        return {"engine": "offline", "model": "", "reason": "model use is off"}
    chain, reasons, _ = engines.usable(engines.registry(handle.booted), settings)
    if chain:
        engine, model = chain[0]
        return {"engine": engine.id, "model": model, "reason": None}
    return {"engine": "offline", "model": "", "reason": "; ".join(reasons) or None}


def _check_alive(handle: Any) -> None:
    """A promoted agent that is gone returns the concierge to quick mode."""
    try:
        promote.check_alive(handle)
    except Exception:
        _log.exception("cannot check the promoted agent")


def _settings(settings: Any) -> dict[str, Any]:
    out = {name: getattr(settings, name) for name in (*conf.EDITABLE, "models_on")}
    out["opencode_model"] = settings.opencode_model
    out["engine_order"] = list(settings.engine_order)
    return out


def state_of(handle: Any, before: int | None = None) -> dict[str, Any]:
    handle.book.recover()
    _check_alive(handle)
    settings = handle.conf()
    view = handle.store.view(before=before)
    day, _ = turns.day_of(handle, settings)
    caps = {
        "turns": settings.turns_per_day,
        "usd": settings.usd_per_day,
        "plan_steps": settings.plan_steps_per_day,
        "plan_starts": settings.plan_starts_per_day,
    }
    return {
        "thread": view,
        "running": handle.book.running(),
        "avail": avail(handle),
        "settings": _settings(settings),
        "today": {**handle.store.usage(day), "caps": caps},
        "plans_open": handle.plans.open_ids(view["id"]),
        "command_hosts": commands.hosts(handle.booted.config),
    }


def state(req: Any) -> dict[str, Any]:
    before = req.arg("before")
    if before is not None and not (before.isascii() and before.isdigit() and len(before) < 10):
        raise Refused("bad_request", "before is a number")
    return state_of(app.get(), None if before is None else int(before))


def ask(req: Any) -> Response:
    body = _body(req, "text", "ctx", "refs", "via", "spoken")
    if "spoken" in body and body["spoken"] is not True:
        raise Refused("bad_request", "spoken is true or left out")
    via = _person(req)
    out = app.get().book.ask(
        body.get("text"),
        ctx=body.get("ctx"),
        refs=body.get("refs"),
        via=via,
        spoken="spoken" in body,
    )
    return Response.json(out, 202)


def stop(req: Any) -> dict[str, str]:
    _body(req, "via")
    return app.get().book.stop(_turn_id(req))


def retry(req: Any) -> Response:
    _body(req, "via")
    out = app.get().book.retry(_turn_id(req), via=_person(req))
    return Response.json(out, 202)


def topic(req: Any) -> dict[str, Any]:
    _body(req, "via")
    _person(req)
    handle = app.get()
    handle.store.new_topic()
    settings = handle.conf()
    handle.store.prune(settings, handle.api.clock.now())
    turns.changed(handle, "topic", handle.store.thread()["id"], "new")
    return state_of(handle)


def archives(req: Any) -> dict[str, Any]:
    return {"archives": app.get().store.archives()}


def archive(req: Any) -> dict[str, Any]:
    return app.get().store.archive(req.params["id"])


def delete_archive(req: Any) -> dict[str, int]:
    _body(req, "via")
    _person(req)
    ident = req.params["id"]
    return {"deleted": app.get().store.delete_archive(None if ident == "all" else ident)}


def _checked_patch(handle: Any, patch: dict[str, Any]) -> None:
    for name, value in patch.items():
        if not conf.valid(name, value):
            raise Refused("bad_request", f"bad value of {name}")
        if name == "engine_order" and set(value) - set(engines.registry(handle.booted)):
            raise Refused("bad_request", "engine_order names an engine that does not exist")
        if name.endswith("_model"):
            if not MODEL_RE.fullmatch(value):
                raise Refused("bad_request", f"{name} is not a model name")
            kind = patch.get("promote_kind", handle.conf().promote_kind)
            if engines.model_denied("claude" if name == "claude_model" else kind, value):
                raise Refused("denied_model", f"{value} is denied by [models] deny")
        if name == "timezone":
            try:
                when.zone(value)
            except ValueError as error:
                raise Refused("bad_request", str(error)) from None


def save_settings(req: Any) -> dict[str, Any]:
    body = _body(req, "via", *conf.EDITABLE)
    _person(req)
    patch = {k: v for k, v in body.items() if k != "via"}
    handle = app.get()
    _checked_patch(handle, patch)
    if patch:
        req.app.backend.settings_save("concierge", patch, None, req.actor)
    return {"settings": _settings(handle.conf()), "avail": avail(handle)}


_READ = Policy(role="owner")
_ACT = Policy(role="owner", rate="concierge")
_PERSON = Policy(role="owner", human=True)
_HERE = f"{__package__}.routes_turns"
_BASE = "/api/x/concierge"
# (method, path, target, policy): the contributor makes routes of them
ROUTES: tuple[tuple[str, str, str, Policy], ...] = (
    ("GET", f"{_BASE}/state", f"{_HERE}:state", _READ),
    (
        "POST",
        f"{_BASE}/ask",
        f"{_HERE}:ask",
        Policy(role="owner", human=True, rate="concierge", max_body=65536),
    ),
    ("POST", f"{_BASE}/turns/{{id}}/stop", f"{_HERE}:stop", _ACT),
    (
        "POST",
        f"{_BASE}/turns/{{id}}/retry",
        f"{_HERE}:retry",
        Policy(role="owner", human=True, rate="concierge"),
    ),
    ("POST", f"{_BASE}/topic", f"{_HERE}:topic", _PERSON),
    ("GET", f"{_BASE}/archive", f"{_HERE}:archives", _READ),
    ("GET", f"{_BASE}/archive/{{id}}", f"{_HERE}:archive", _READ),
    (
        "POST",
        f"{_BASE}/archive/{{id}}/delete",
        f"{_HERE}:delete_archive",
        Policy(role="owner", human=True, audit="concierge.archive.delete"),
    ),
    (
        "POST",
        f"{_BASE}/settings",
        f"{_HERE}:save_settings",
        Policy(role="owner", human=True, audit="concierge.settings"),
    ),
    (
        "GET",
        f"{_BASE}/stream",
        f"{__package__}.stream:stream",
        Policy(role="owner", body="none", stream=True),
    ),
)
