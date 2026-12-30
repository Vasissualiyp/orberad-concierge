"""The plans: propose, read, edit, re-plan, cancel, and the card as text.

The model never writes to the fleet: ``propose`` only stores a plan. ``planrun.confirm`` runs
one after a person's confirm. Every read-check-write happens inside the store's lock, which
serialises tabs and processes (docs/interfaces.md, 4.4). ``planrows`` says what a plan holds.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from collections.abc import Callable
from datetime import datetime
from typing import Any

from agentctl_core.kernel.clock import parse
from agentctl_core.kernel.errors import NotFound, Refused

from . import liveness, planrows, turns, words
from .fleet import FleetReader
from .planrows import ACTIONS, MAX_TITLE, MAX_WHY, TEXT_OF, bad, exclusion, risks

__all__ = ["CP_RE", "Plans", "digest", "exclusion", "risks"]

CP_RE = re.compile(r"cp-[0-9a-f]{10}")
EXPIRES_S = 15 * 60
KEEP_S, KEEP_MAX = 7 * 86400, 200
REPLANNABLE = ("proposed", "expired", "done", "partial", "failed")


def digest(plan: dict[str, Any]) -> str:
    """What a confirm names: the action, its parameters and the included rows as last seen."""
    rows = [[r["ref"], r["state_since"]] for r in plan["rows"] if r["include"]]
    body = {k: plan[k] for k in ("id", "rev", "action", "params")}
    text = json.dumps({**body, "rows": rows}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


UNSURE = "the server stopped, check it"
NOT_RUN = "not run"


def abandoned(plan: dict[str, Any]) -> dict[str, Any]:
    """A run that nobody carries on: finished rows keep their outcome, what was in work is
    unknown, the rest did not run. Nothing is continued."""
    rows, counts = [], {"done": 0, "skipped": 0, "failed": 0, "unknown": 0}
    for stored in plan["rows"]:
        row = dict(stored)
        if row["include"]:
            if row["status"] == "running":
                row.update(status="unknown", reason=UNSURE)
            elif row["status"] not in counts:
                row.update(status="skipped", reason=NOT_RUN)
            counts[row["status"]] += 1
        rows.append(row)
    state = "partial" if counts["done"] else "failed"
    return {**plan, "rows": rows, "state": state, "result": counts}


def stale(plan: dict[str, Any]) -> Refused:
    if plan["state"] == "expired":
        return Refused("stale", "the plan expired; re-plan")
    return Refused("stale", f"the plan is {plan['state']}")


def _check_rev(plan: dict[str, Any], rev: int) -> None:
    if rev != plan["rev"]:
        raise Refused("stale", "the plan changed meanwhile")


class Plans:
    def __init__(self, app: Any) -> None:
        self.app = app
        self.rings: dict[str, turns.Ring] = {}  # the runs of this process (``planrun``)

    # -- the store -------------------------------------------------------------------------

    def _now(self) -> float:
        return self.app.api.clock.now()

    def _iso(self, ts: float) -> str:
        return datetime.fromtimestamp(ts, self.app.conf().tz()).isoformat(timespec="seconds")

    def _store(self) -> Any:
        return self.app.api.store("plans")

    def _seen(self, plan: dict[str, Any]) -> dict[str, Any]:
        """As it is read: a proposed plan past its time is expired, and a running one whose
        process is gone has ended."""
        if plan["state"] == "proposed" and parse(plan["expires_at"]) <= self._now():
            return {**plan, "state": "expired"}
        running = plan["state"] == "running" and plan.get("runner")
        if running and not liveness.held(self.app.api, plan["id"]):
            return abandoned(plan)
        return plan

    def _prune(self, plans: dict[str, dict]) -> dict[str, dict]:
        now = self._now()
        kept = sorted(plans.values(), key=lambda p: parse(p["created"]))[-KEEP_MAX:]
        return {
            p["id"]: p
            for p in kept
            if p["state"] == "running" or now - parse(p["created"]) < KEEP_S
        }

    def mutate(self, plan_id: str, change: Callable[[dict], None]) -> dict[str, Any]:
        """``change`` the stored plan under the lock; if it raises, nothing is written."""
        if not CP_RE.fullmatch(str(plan_id)):
            raise NotFound("no such plan")
        out: dict[str, Any] = {}

        def update(data: dict) -> dict:
            plan = data.get("plans", {}).get(plan_id)
            if plan is None:
                raise NotFound("no such plan")
            plan = self._seen(plan)
            change(plan)
            data["plans"][plan_id] = plan
            data["plans"] = self._prune(data["plans"])
            out.update(plan)
            return data

        self._store().update(update)
        return out

    def get(self, plan_id: str) -> dict[str, Any]:
        found = None
        if CP_RE.fullmatch(str(plan_id)):
            found = self._store().read().get("plans", {}).get(plan_id)
        if found is None:
            raise NotFound("no such plan")
        seen = self._seen(found)
        if found["state"] == "running" and seen["state"] != "running":
            seen = self.mutate(plan_id, lambda plan: None)  # keep it, as read under the lock
            turns.changed(self.app, "plan", plan_id, seen["state"])
        return seen

    def ring(self, plan_id: str) -> turns.Ring | None:
        now = self._now()
        for key, ring in list(self.rings.items()):
            if ring.done and now - ring.finished_at > turns.RING_KEEP_S:
                self.rings.pop(key, None)
        return self.rings.get(plan_id)

    def open_ids(self, thread_id: str) -> list[str]:
        plans = self._store().read().get("plans", {}).values()
        found = sorted(plans, key=lambda p: parse(p["created"]))
        return [
            p["id"]
            for p in found
            if p["thread"] == thread_id and self._seen(p)["state"] == "proposed"
        ]

    # -- propose, edit, re-plan, cancel ----------------------------------------------------

    def caps(self) -> dict[str, int]:
        conf = self.app.conf()
        used = self.app.store.usage(turns.day_of(self.app, conf)[0])
        return {
            "steps_left_today": int(max(0, conf.plan_steps_per_day - used["plan_steps"])),
            "starts_left_today": int(max(0, conf.plan_starts_per_day - used["plan_starts"])),
        }

    def _fresh(self, plan: dict[str, Any]) -> None:
        """A new quarter of an hour, and everything that is derived from the plan."""
        now = self._now()
        plan.update(
            state="proposed",
            created=self._iso(now),
            expires_at=self._iso(now + EXPIRES_S),
            caps=self.caps(),
            result=None,
            cancel=False,
            confirmed=None,
        )

    def _derive(self, plan: dict[str, Any]) -> None:
        plan["confirm"] = planrows.confirm_line(plan)
        plan["digest"] = digest(plan)

    def propose(self, args: dict[str, Any], *, turn_id: str, thread_id: str) -> dict[str, Any]:
        """Check, choose the rows and store the plan. Nothing has run."""
        allowed = {"action", "title", "why", "selector", "params"}
        if not isinstance(args, dict) or set(args) - allowed:
            raise bad("a plan has action, title, why, selector and params")
        action = args.get("action")
        if action not in ACTIONS:
            raise bad(f"unknown action: use one of {', '.join(ACTIONS)}")
        title, why = args.get("title"), args.get("why") or ""
        if not isinstance(title, str) or not 0 < len(title) <= MAX_TITLE:
            raise bad(f"title is text of 1..{MAX_TITLE} characters")
        if not isinstance(why, str) or len(why) > MAX_WHY:
            raise bad(f"why is text of at most {MAX_WHY} characters")
        reader = FleetReader(self.app.booted)  # not the cached one: the fleet of this moment
        selector = args.get("selector")
        if action == "spawn" and selector:
            raise bad("spawn takes no selector")
        selector = None if action == "spawn" else planrows.clean_selector(selector or {})
        plan = {
            "id": "cp-" + secrets.token_hex(5),
            "rev": 1,
            "thread": thread_id,
            "turn": turn_id,
            "title": planrows.line(title, MAX_TITLE),
            "why": planrows.line(why, MAX_WHY),
            "action": action,
            "selector": selector,
            "params": planrows.clean_params(action, args.get("params"), reader),
            "warnings": [],
        }
        plan["rows"], plan["excluded"] = planrows.rows_of(plan, selector, reader)
        if not plan["rows"]:
            why = "; ".join(sorted({e["reason"] for e in plan["excluded"]})[:3])
            raise bad(f"no agent matches: {why}" if why else "no agent matches")
        self._fresh(plan)
        self._derive(plan)

        def add(data: dict) -> dict:
            data["plans"] = self._prune({**data.get("plans", {}), plan["id"]: plan})
            return data

        self._store().update(add)
        turns.changed(self.app, "plan", plan["id"], "proposed")
        return plan

    def edit(
        self,
        plan_id: str,
        *,
        rev: int,
        include: dict[str, bool] | None = None,
        text: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Untick rows, or change the message (send) or the hand-off's kind, model, note and
        old agent: a new revision, risks checked again."""

        def change(plan: dict) -> None:
            if plan["state"] != "proposed":
                raise stale(plan)
            _check_rev(plan, rev)
            self._edit_params(plan, text, params)
            if include:
                if set(include) - {r["ref"] for r in plan["rows"]}:
                    raise bad("include names a row the plan does not have")
                for row in plan["rows"]:
                    row["include"] = bool(include.get(row["ref"], row["include"]))
            if not any(r["include"] for r in plan["rows"]):
                raise bad("nothing is left to run: tick at least one agent")
            plan["rev"] += 1
            self._derive(plan)

        plan = self.mutate(plan_id, change)
        turns.changed(self.app, "plan", plan_id, plan["state"])
        return plan

    def _edit_params(self, plan: dict, text: str | None, params: dict | None) -> None:
        if text is not None:
            if plan["action"] != "send":
                raise bad("only a message can be edited")
            plan["params"] = planrows.clean_params("send", {"text": text}, self.app.reader)
        if params:
            allowed = planrows.PARAMS["handoff"]
            if plan["action"] != "handoff" or set(params) - allowed:
                raise bad("only a hand-off takes kind, model, note and mark_old")
            merged = {**plan["params"], **params}
            plan["params"] = planrows.clean_params("handoff", merged, self.app.reader)
        planrows.refresh_previews(plan)

    def replan(self, plan_id: str, *, rev: int) -> dict[str, Any]:
        """The same request against the fleet now: fresh states and a fresh quarter of an hour.
        After a run that did not do everything, only what did not run is offered again."""

        def change(plan: dict) -> None:
            if plan["state"] not in REPLANNABLE:
                raise stale(plan)
            _check_rev(plan, rev)
            selector = plan["selector"]
            unsure = {r["ref"] for r in plan["rows"] if r["status"] == "unknown"}
            unsure.update(plan.get("unsure") or ())
            if plan["state"] in ("partial", "failed") and plan["action"] != "spawn":
                left = [r["ref"] for r in plan["rows"] if r["include"] and r["status"] != "done"]
                selector = {"refs": left}
            now = FleetReader(self.app.booted)
            rows, excluded = planrows.rows_of(plan, selector, now)
            if not rows:
                raise bad("no agent can take part any more")
            for row in rows:
                row["include"] = row["ref"] not in unsure  # a person ticks these again
            plan.update(rows=rows, excluded=excluded, selector=selector, rev=plan["rev"] + 1)
            plan["unsure"] = sorted(unsure)
            self._fresh(plan)
            self._derive(plan)

        plan = self.mutate(plan_id, change)
        self.rings.pop(plan_id, None)  # the events of the run before
        turns.changed(self.app, "plan", plan_id, plan["state"])
        return plan

    def cancel(self, plan_id: str) -> dict[str, Any]:
        """A proposed plan is dropped; a running one starts no further row."""

        def change(plan: dict) -> None:
            if plan["state"] == "running":
                plan["cancel"] = True
            elif plan["state"] in ("proposed", "expired"):
                plan["state"] = "cancelled"
            else:
                raise stale(plan)

        plan = self.mutate(plan_id, change)
        turns.changed(self.app, "plan", plan_id, plan["state"])
        return plan

    # -- text (actl concierge plan show) ---------------------------------------------------

    def text(self, plan: dict[str, Any]) -> str:
        confirm = plan["confirm"]
        head = f"[{plan['id']} rev {plan['rev']} digest {plan['digest']}] {plan['state']}"
        lines = [f"{plan['title']} {head}", confirm["label"]]
        key = TEXT_OF.get(plan["action"])
        if key and plan["params"].get(key):
            shown = plan["params"][key]
            if plan["action"] == "send":
                shown = planrows.header(plan["id"]) + shown
            lines.append(f"{key}:\n    " + shown.replace("\n", "\n    "))
        if plan["action"] == "spawn":
            p = plan["params"]
            where = f"{p['kind']} on {p['host'] or 'this machine'} in {p['cwd']}"
            extra = [f"model {p['model']}"] if p["model"] else []
            extra += [f"group {p['group_name']}"] if p["group"] else []
            lines.append(", ".join([where, *extra]))
        if plan["action"] == "handoff":
            p = plan["params"]
            lines.append(
                f"to {p['kind'] or 'the same program'}, model {p['model'] or 'default'}"
                + (f", old agent marked {p['mark_old']}" if p["mark_old"] else "")
            )
        if confirm["risks"]:
            lines.append("risks: " + ", ".join(confirm["risks"]))
        included = [r for r in plan["rows"] if r["include"]]
        if plan["action"] == "kill":
            lines.append(f"STOPS {len(included)} AGENTS ({confirm['active_stops']} active)")
        if plan["action"] == "cleanup":
            lines.append(f"REMOVES {len(included)} AGENTS")
        lines += [_row_text(row) for row in plan["rows"]]
        if plan["excluded"]:
            out = (f"{e['sid'] or e['ref']} {e['reason']}" for e in plan["excluded"])
            lines.append("not included: " + "; ".join(out))
        if plan["state"] == "proposed":
            left = max(0, int(parse(plan["expires_at"]) - self._now()))
            lines.append(f"expires in {left // 60:02d}:{left % 60:02d}")
        return "\n".join(lines)


def _row_text(row: dict[str, Any]) -> str:
    mark = "x" if row["include"] else " "
    title = f'  "{row["title"]}"' if row.get("title") not in ("", None, row["name"]) else ""
    state = words.state(row["state"])
    out = f"[{mark}] {row['sid']} {row['name'] or '-'}{title}  {state}  {row['place']}"
    if row["host"]:
        out += f"  ({row['host']})"
    if row["status"]:
        out += f"  - {row['status']}" + (f": {row['reason']}" if row["reason"] else "")
    return out
