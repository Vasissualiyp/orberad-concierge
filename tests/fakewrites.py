"""The writes of the fake backend."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import Conflict, NotFound, Refused
from agentctl_core.model.types import (
    Actor,
    Card,
    HandoffSpec,
    Mark,
    Registry,
    StartSpec,
)

from fakecall import backend_call


class Writes:
    # -- backend writes

    @backend_call
    def act(self, ref: str, action: str, args: Mapping[str, Any], actor: Actor) -> dict[str, Any]:
        with self._lock:
            found = self._resolve(ref)
            rec = self._records[found]
            expect = args.get("expect_since")
            if expect is not None and expect != rec.state_since:
                raise Refused(
                    "stale",
                    "the agent has moved on since you looked",
                    state=rec.state,
                    state_since=rec.state_since,
                )
            stamp = iso(self._now())
            if action == "send":
                if rec.state == "dead":
                    raise Refused("dead", "the agent is dead")
                if rec.parent is not None:
                    raise Refused("subagent", "a subagent is controlled through its parent")
                if rec.state == "needs_permission":
                    raise Refused(
                        "permission_pending",
                        "the agent waits at a permission prompt; answer it first",
                    )
                text = args.get("text")
                if not isinstance(text, str):
                    raise Refused("bad_request", "text is required")
                extra: dict[str, Any] = {"sent": True}
                changes = {"last_prompt": text[:500], "last_event_at": stamp}
                if rec.state != "working":
                    changes.update(state="working", state_since=stamp)
                self._records[found] = replace(rec, rev=rec.rev + 1, **changes)
                self._rev += 1
                self._emit(
                    "agent.sent",
                    {"key": rec.key, "text": text[:200], "surface": actor.surface},
                    found,
                )
            elif action == "mark":
                state = args.get("state")
                if state not in (*("done", "idle", "working"), None):
                    raise Refused("bad_request", "state must be done, idle, working or null")
                mark = None if state is None else Mark(state, stamp, rec.state, rec.state_since)
                self._records[found] = replace(rec, rev=rec.rev + 1, mark=mark, last_event_at=stamp)
                self._rev += 1
                extra = {}
            elif action == "kill":
                sid, named = self._sids[found], args.get("confirm_sid")
                finished = self._card(found).word in ("done", "idle", "dead")
                if named != sid and (named is not None or not finished):
                    raise Refused("confirm_required", f"confirm by naming the agent: {sid}")
                self._records[found] = replace(
                    rec,
                    rev=rec.rev + 1,
                    state="dead",
                    state_since=stamp,
                    last_event_at=stamp,
                )
                self._rev += 1
                extra = {"killed": True}
            else:
                raise Refused("bad_request", f"unknown action {action!r}")
            card = self._card(found)
        self._emit("agent.changed", {"key": rec.key, "rev": rec.rev + 1}, found)
        return {"card": card, **extra}

    @backend_call
    def start(self, spec: StartSpec) -> Card:
        with self._lock:
            host = spec.host or "box1"
            title = (spec.prompt or "").splitlines()[0][:80] if spec.prompt else ""
            card = self._spawn(
                kind=spec.kind,
                host=host,
                cwd=spec.cwd,
                title=title,
                prompt=spec.prompt,
                model=spec.model,
                name=spec.name,
                refs=spec.refs,
                x=spec.x,
            )
        self._emit("agent.added", {"key": card.key, "rev": 1}, card.ref)
        return card

    @backend_call
    def handoff(self, ref: str, spec: HandoffSpec, actor: Actor) -> dict[str, Any]:
        with self._lock:
            found = self._resolve(ref)
            old = self._records[found]
            if spec.expect_since is not None and spec.expect_since != old.state_since:
                raise Refused(
                    "stale",
                    "the agent has moved on since you looked",
                    state=old.state,
                    state_since=old.state_since,
                )
            title = (spec.note or f"Handoff from {old.name or self._sids[found]}").splitlines()[0]
            new = self._spawn(
                kind=spec.kind or old.kind,
                host=spec.host or old.host,
                cwd=spec.cwd or old.cwd,
                title=title,
                prompt=spec.note or None,
                model=spec.model,
                name=None,
                refs=None,
                x=None,
            )
            group_id = self._assign.get(found)
            if group_id:
                self._assign[new.ref] = group_id
            stamp = iso(self._now())
            if spec.mark_old in ("done", "idle"):
                self._records[found] = replace(
                    old,
                    rev=old.rev + 1,
                    mark=Mark(spec.mark_old, stamp, old.state, old.state_since),
                )
                self._rev += 1
            old_card = self._card(found)
        self._emit("agent.handoff", {"key": old.key, "to": new.ref}, found)
        return {"card": new, "from": old_card}

    @backend_call
    def delete(self, ref: str, expect_since: str | None, actor: Actor) -> str:
        with self._lock:
            found = self._resolve(ref)
            rec = self._records[found]
            if expect_since is not None and expect_since != rec.state_since:
                raise Refused("stale", "the agent has moved on since you looked")
            if rec.state != "dead":
                raise Refused("alive", "the agent is still running; stop it first")
            if rec.parent is not None:
                raise Refused("subagent", "a subagent is deleted through its parent")
            del self._records[found]
            self._transcripts.pop(found, None)
            self._assign.pop(found, None)
            self._sids.pop(found, None)
            self._rev += 1
        self._emit("agent.removed", {"key": rec.key}, found)
        return found

    @backend_call
    def group_op(
        self, op: str, args: Mapping[str, Any], actor: Actor, expect_rev: int | None
    ) -> Registry:
        if op != "set":
            raise Refused("bad_request", f"unknown group operation {op!r}")
        if actor.role != "owner":
            raise Refused("viewer", "a viewer can only look")
        with self._lock:
            if expect_rev is not None and expect_rev != self._groups_rev:
                raise Conflict(self._groups_rev)
            ids = args.get("ids")
            if not isinstance(ids, (list, tuple)) or not ids:
                raise Refused("bad_request", "ids must be a list of agent refs")
            wanted = args.get("group")
            if wanted is None:
                raise Refused("bad_request", "group set needs a group")
            group = self._groups.get(wanted)
            if group is None:
                matches = [
                    g for g in self._groups.values() if g.name.lower() == str(wanted).lower()
                ]
                if not matches:
                    raise NotFound(f"no group {wanted!r}")
                group = matches[0]
            changed = False
            for text in ids:
                ref = self._resolve(str(text))
                if self._assign.get(ref) != group.id:
                    self._assign[ref] = group.id
                    changed = True
            if changed:
                self._groups_rev += 1
                self._rev += 1
            result = self._registry()
        if changed:
            self._emit("group.changed", {"rev": self._groups_rev})
        return result
