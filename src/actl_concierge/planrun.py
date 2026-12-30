"""A person's confirm, and the run of the confirmed plan: the included rows, three at a time,
each checked again right before its step, all through ``core.backend`` with the confirming
person's ``Actor``, so core's rails apply too.

This is the only place where the concierge changes anything.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from agentctl_core.agents import rails
from agentctl_core.kernel import log, redact
from agentctl_core.kernel import text as ktext
from agentctl_core.kernel.errors import ActlError, RateLimited, Refused
from agentctl_core.model.types import Actor, Event, HandoffSpec, StartSpec

from . import engines, liveness, mentions, planrows, plans, turns, words
from .fleet import FleetReader

PARALLEL = 3
# cli-yes: `actl concierge plan confirm --yes` (a harmless plan, no prompt): tagged so the audit
# tells it from a typed answer
VIA = ("click", "key", "cli", "cli-yes")
REFUSALS = {
    "stale": "it changed meanwhile",
    "permission_pending": "waiting on a permission prompt",
}
CANCELLED = "cancelled"
LIMIT = "daily limit reached"
_log = log.get("concierge")


def _person(actor: Actor) -> None:
    if actor.agent is not None:
        raise Refused("inside_agent", "an agent cannot confirm a plan")
    if not rails.person(actor) or actor.role != "owner":
        raise Refused("human_only", "only a person can confirm a plan")


def _backend(app: Any) -> Any:
    backend = app.backend()
    if backend is None:
        raise Refused("unsupported", "plans cannot run here")
    return backend


def _room(app: Any, conf: Any, action: str) -> str:
    """The day, when its caps leave room for at least one step."""
    day, left = turns.day_of(app, conf)
    used = app.store.usage(day)
    over = None
    if used["plan_steps"] >= conf.plan_steps_per_day:
        over = "plan steps"
    elif action in planrows.STARTS and used["plan_starts"] >= conf.plan_starts_per_day:
        over = "agent starts"
    if over:
        error = RateLimited(left)
        error.args = (f"{LIMIT}: {over}",)
        raise error
    return day


def confirm(
    app: Any,
    plan_id: str,
    *,
    rev: int,
    digest: str,
    risk_ack: bool,
    actor: Actor,
    via: str,
    wait: bool = False,
) -> dict[str, Any]:
    """Claim the plan exactly as it was shown and run it, in a thread or (``wait``) here."""
    _person(actor)
    if via not in VIA:
        raise Refused("human_only", "a plan runs only after a click, a key or the command line")
    _backend(app)
    conf = app.conf()
    held: list[liveness.Lock] = []

    def claim(plan: dict) -> None:
        if plan["state"] != "proposed":
            raise plans.stale(plan)
        if rev != plan["rev"] or digest != plan["digest"] or digest != plans.digest(plan):
            raise Refused("stale", "the plan changed meanwhile")
        if not any(r["include"] for r in plan["rows"]):
            raise planrows.bad("nothing is left to run")
        for name in planrows.TEXT_OF.values():
            if token := mentions.found(plan["params"].get(name)):
                raise planrows.bad(mentions.refusal(f"params.{name}", token))
        line = planrows.confirm_line(plan)
        if (line["danger"] or line["risks"]) and risk_ack is not True:
            raise Refused("confirm_required", "acknowledge the risks first")
        _room(app, conf, plan["action"])
        lock = liveness.hold(app.api, plan_id)  # before anyone can read it as running
        if lock is None:
            raise Refused("stale", "the plan is running")
        held.append(lock)
        plan["runner"] = True
        plan["state"] = "running"
        plan["cancel"] = False
        plan["confirmed"] = {
            "at": app.plans._iso(app.api.clock.now()),
            "via": via,
            "surface": actor.surface,
            "device": actor.device,
        }
        app.plans.rings[plan_id] = turns.Ring()

    try:
        plan = app.plans.mutate(plan_id, claim)
        _record(app, plan, via)
        thread = threading.Thread(target=_carry, args=(app, plan_id, actor, held[0]), daemon=True)
        thread.start()
    except BaseException:
        for lock in held:
            lock.release()
        raise
    if not wait:
        return {"stream": f"/api/x/concierge/stream?plan={plan_id}"}
    try:
        thread.join()
    except KeyboardInterrupt:
        app.plans.cancel(plan_id)
        thread.join()
    return app.plans.get(plan_id)


def _carry(app: Any, plan_id: str, actor: Actor, lock: liveness.Lock) -> None:
    """The run, holding its lock until the outcome is stored."""
    try:
        run_rows(app, plan_id, actor)
    finally:
        lock.release()


def _record(app: Any, plan: dict[str, Any], via: str) -> None:
    """What was approved, for the audit: ids and counts, no text."""
    refs = [r["ref"] for r in plan["rows"] if r["include"]]
    data = {k: plan[k] for k in ("id", "rev", "digest", "action")}
    data.update(rows=len(refs), refs=refs[: planrows.MAX_ROWS], via=via)
    try:
        app.api.journal().append(Event("concierge.plan", data))
    except (OSError, ValueError) as error:
        _log.warning("cannot journal a confirm: %s", error)
    turns.changed(app, "plan", plan["id"], "running")


class Run:
    """One confirmed plan being carried out."""

    def __init__(self, app: Any, plan: dict[str, Any], actor: Actor) -> None:
        self.app, self.plan, self.actor = app, plan, actor
        self.backend = _backend(app)
        self.conf = app.conf()
        self.ring = app.plans.rings.setdefault(plan["id"], turns.Ring())
        self.todo = [(i, r) for i, r in enumerate(plan["rows"]) if r["include"]]

    def emit(self, i: int, row: dict[str, Any]) -> None:
        data = {"i": i, "status": row["status"]}
        for key in ("reason", "result"):
            if row.get(key):
                data[key] = row[key]
        self.ring.append("plan-step", data)

    def settle(
        self, i: int, row: dict, status: str, reason: str | None, result: Any = None
    ) -> None:
        """Keep a row's outcome: merged into the plan as it is stored now, so that a cancel
        made meanwhile survives."""
        row.update(status=status, reason=reason, result=result)

        def merge(plan: dict) -> None:
            plan["rows"][i].update(status=status, reason=reason, result=result)

        self.app.plans.mutate(self.plan["id"], merge)
        self.emit(i, row)

    def cancelled(self) -> bool:
        stored = self.app.plans.get(self.plan["id"])
        return bool(stored["cancel"]) or stored["state"] != "running"

    def charge(self) -> bool:
        """One step (and, for a start, one start) against the day's caps."""
        day = turns.day_of(self.app, self.conf)[0]
        adds = {"plan_steps": 1}
        limits = {"plan_steps": self.conf.plan_steps_per_day}
        if self.plan["action"] in planrows.STARTS:
            adds["plan_starts"] = 1
            limits["plan_starts"] = self.conf.plan_starts_per_day
        return self.app.store.charge(day, adds, limits)

    def refusal(self, row: dict[str, Any]) -> str | None:
        """Why this row may not run now; the fleet is read anew."""
        action = self.plan["action"]
        if action == "spawn":
            params = self.plan["params"]
            if engines.model_denied(params["kind"], params["model"] or ""):
                return "the model is denied by [models] deny"
            return None
        card = FleetReader(self.app.booted).card(row["ref"])
        if card is None or card.ref != row["ref"]:
            return "it is gone"
        if card.state_since != row["state_since"]:
            return f"it changed: was {words.state(row['state'])}, now {words.state(card.state)}"
        return planrows.exclusion(action, card)

    def step(self, i: int, row: dict[str, Any]) -> None:
        try:
            if self.cancelled():
                return self.settle(i, row, "skipped", CANCELLED)
            why = self.refusal(row)
            if why is None and not self.charge():
                why = LIMIT
            if why:
                return self.settle(i, row, "skipped", why)
            row["status"] = "running"
            self.emit(i, row)
            self.settle(i, row, *self.outcome(row))
        except Exception:
            _log.exception("a step of %s failed", self.plan["id"])
            self.settle(i, row, "failed", "internal error")

    def outcome(self, row: dict[str, Any]) -> tuple[str, str | None, Any]:
        """(status, reason, result) of the one call into the backend."""
        try:
            warning, result = self.act(row)
        except Refused as error:
            if error.code in REFUSALS:
                return "skipped", REFUSALS[error.code], None
            return "failed", _short(error), None
        except ActlError as error:
            return "failed", _short(error), None
        except NotImplementedError:
            return "failed", "not available on this server", None
        return "done", warning, result

    def act(self, row: dict[str, Any]) -> tuple[str | None, Any]:
        action, p = self.plan["action"], self.plan["params"]
        ref, since, actor = row["ref"], row["state_since"], self.actor
        if action == "send":
            text = planrows.header(self.plan["id"]) + p["text"]
            self.backend.act(ref, "send", {"text": text, "expect_since": since}, actor)
        elif action == "mark":
            self.backend.act(ref, "mark", {"state": p["state"]}, actor)
        elif action == "kill":
            # the confirm listed this agent by its short id, which core asks a kill to name
            args = {"expect_since": since, "confirm_sid": row["sid"]}
            self.backend.act(ref, "kill", args, actor)
        elif action == "cleanup":
            self.backend.delete(ref, since, actor)
        elif action == "handoff":
            spec = HandoffSpec(
                kind=p["kind"],
                model=p["model"],
                note=p["note"],
                mark_old=p["mark_old"],
                expect_since=since,
            )
            return None, _new(self.backend.handoff(ref, spec, actor)["card"])
        else:
            return self.spawn()
        return None, {"ref": ref}

    def spawn(self) -> tuple[str | None, Any]:
        p = self.plan["params"]
        spec = StartSpec(
            p["kind"],
            p["cwd"],
            self.actor,
            prompt=p["prompt"],
            host=p["host"],
            model=p["model"],
            refs={"concierge_plan": self.plan["id"]},
        )
        card = self.backend.start(spec)
        warning = None
        if p["group"]:
            try:
                args = {"ids": [card.ref], "group": p["group"]}
                self.backend.group_op("set", args, self.actor, None)
            except (ActlError, NotImplementedError) as error:
                warning = f"started, but not put in the group: {_short(error)}"
        return warning, _new(card)

    def move(self) -> None:
        """One registry write for every row that still matches."""
        ok = []
        cancelled = self.cancelled()
        for i, row in self.todo:
            why = CANCELLED if cancelled else self.refusal(row)
            if why is None and not self.charge():
                why = LIMIT
            if why:
                self.settle(i, row, "skipped", why)
            else:
                ok.append((i, row))
                row["status"] = "running"
                self.emit(i, row)
        if not ok:
            return
        status, reason = "done", None
        try:
            args = {"ids": [r["ref"] for _, r in ok], "group": self.plan["params"]["group"]}
            self.backend.group_op("set", args, self.actor, None)
        except Refused as error:
            status, reason = "failed", _short(error)
        except NotImplementedError:
            status, reason = "failed", "not available on this server"
        except ActlError as error:
            status, reason = "failed", _short(error)
        except Exception:
            _log.exception("the move of %s failed", self.plan["id"])
            status, reason = "failed", "internal error"
        for i, row in ok:
            result = {"ref": row["ref"]} if status == "done" else None
            self.settle(i, row, status, reason, result)

    def run(self) -> None:
        if self.plan["action"] == "move":
            self.move()
            return
        with ThreadPoolExecutor(PARALLEL) as pool:
            for future in [pool.submit(self.step, i, row) for i, row in self.todo]:
                future.result()

    def finish(self) -> dict[str, Any]:
        """The final state, whatever happened: the stream ends and the plan is free again."""
        counts = {"done": 0, "skipped": 0, "failed": 0}

        def close(plan: dict) -> None:
            for row in plan["rows"]:
                if row["include"]:
                    if row["status"] not in counts:
                        row.update(status="failed", reason="internal error")
                    counts[row["status"]] += 1
            total = sum(counts.values())
            state = "done" if counts["done"] == total else "partial"
            plan["state"] = state if counts["done"] else "failed"
            plan["result"] = dict(counts)

        try:
            plan = self.app.plans.mutate(self.plan["id"], close)
        finally:
            state = self.app.plans.get(self.plan["id"])["state"]
            self.ring.append("plan-result", {"state": state, **counts})
            self.ring.finish(self.app.api.clock.now())
        turns.changed(self.app, "plan", plan["id"], plan["state"])
        return plan


def _short(error: BaseException) -> str:
    return ktext.one_line(redact.text(planrows.visible(error)), 200)


def _new(card: Any) -> dict[str, str]:
    return {"ref": card.ref, "sid": card.sid}


def run_rows(app: Any, plan_id: str, actor: Actor) -> dict[str, Any]:
    """Run a plan that ``confirm`` claimed; returns it as it ended."""
    run = Run(app, app.plans.get(plan_id), actor)
    try:
        run.run()
    except Exception:
        _log.exception("the run of %s failed", plan_id)
    return run.finish()
