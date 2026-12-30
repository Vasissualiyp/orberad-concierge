"""The confirm path: every refusal, the check of each row before its step, and what reaches core."""

from __future__ import annotations

import json
import threading
from dataclasses import replace

import pytest
from agentctl_core.kernel.errors import ActlError, RateLimited, Refused
from agentctl_core.model.types import Actor, HandoffSpec, StartSpec

from actl_concierge import planrun
from planapp import ALICE, HERON, LYNX, OTTER, PERSON, WREN, Planned, by_ref


@pytest.fixture
def made():
    return Planned()


def send(made, *refs, text="status?"):
    return made.propose("send", list(refs or [ALICE]), params={"text": text})


def refused(made, code, plan, **kwargs):
    with pytest.raises(Refused) as error:
        made.confirm(plan, **kwargs)
    assert error.value.code == code, error.value.text
    assert made.writes() == []
    return error.value.text


@pytest.mark.parametrize(
    ("actor", "code"),
    [
        (Actor("plugin:concierge"), "human_only"),
        (Actor("plugin:other", human=True, via="click"), "human_only"),
        (Actor("mcp"), "human_only"),
        (Actor("web", device="d1"), "human_only"),  # no click and no key
        (Actor("web", human=True, via="click", role="viewer"), "human_only"),
        (Actor("cli", agent="box1/x"), "inside_agent"),
        (Actor("cli", human=True, agent="box1/x"), "inside_agent"),
    ],
)
def test_only_a_person_confirms(made, actor, code):
    plan = send(made)
    refused(made, code, plan, actor=actor)
    assert made.app.plans.get(plan["id"])["state"] == "proposed"


def test_via_must_be_a_persons(made):
    plan = send(made)
    with pytest.raises(Refused) as error:
        planrun.confirm(
            made.app, plan["id"], rev=1, digest=plan["digest"], risk_ack=True,
            actor=PERSON, via="mcp", wait=True,
        )  # fmt: skip
    assert error.value.code == "human_only" and made.writes() == []


def test_a_changed_plan_cannot_be_confirmed(made):
    plan = send(made, ALICE, HERON)
    made.app.plans.edit(plan["id"], rev=1, include={HERON: False})
    assert refused(made, "stale", plan) == "the plan changed meanwhile"  # old rev and digest
    assert refused(made, "stale", plan, rev=2) == "the plan changed meanwhile"  # old digest
    current = made.app.plans.get(plan["id"])
    assert refused(made, "stale", current, rev=1) == "the plan changed meanwhile"  # old rev


def test_a_plan_altered_in_the_store_cannot_be_confirmed(made):
    plan = send(made)

    def alter(data):
        data["plans"][plan["id"]]["params"]["text"] = "another errand"
        return data

    made.app.api.store("plans").update(alter)
    assert refused(made, "stale", plan) == "the plan changed meanwhile"


def test_an_expired_plan_cannot_be_confirmed(made):
    plan = send(made)
    made.backend.clock.advance(900)
    assert refused(made, "stale", plan) == "the plan expired; re-plan"


def test_a_plan_runs_once(made):
    plan = send(made)
    assert made.confirm(plan)["state"] == "done"
    with pytest.raises(Refused) as error:
        made.confirm(plan)
    assert error.value.code == "stale" and error.value.text == "the plan is done"
    assert len(made.writes()) == 1


def test_confirm_against_confirm_has_one_winner(made):
    plan = send(made, ALICE, HERON)
    gate, results = threading.Barrier(4), []

    def tap():
        gate.wait()
        try:
            made.confirm(plan)
            results.append("ran")
        except Refused as error:
            results.append(error.code)

    threads = [threading.Thread(target=tap) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(results) == ["ran", "stale", "stale", "stale"]
    assert len(made.writes()) == 2  # one run of the two rows


@pytest.mark.parametrize("action", ["kill", "cleanup"])
def test_stopping_and_removing_need_the_acknowledgement(made, action):
    refs = [ALICE, HERON] if action == "kill" else [LYNX]
    plan = made.propose(action, refs)
    assert plan["confirm"]["danger"] and [r["ref"] for r in plan["rows"]] == refs  # all listed
    for ack in (False, None, "yes", 1):
        assert refused(made, "confirm_required", plan, risk_ack=ack)
    assert made.confirm(plan, risk_ack=True)["state"] == "done"


def test_a_risky_text_needs_the_acknowledgement(made):
    plan = send(made, text="push the new pages when they are checked")
    refused(made, "confirm_required", plan)
    assert made.confirm(plan, risk_ack=True)["state"] == "done"


def test_send_goes_with_the_header_the_state_seen_and_the_person(made):
    plan = send(made)
    since = by_ref(plan)[ALICE]["state_since"]
    done = made.confirm(plan)
    ((name, args, _),) = made.writes()
    text = f"[concierge plan {plan['id']}, confirmed by the owner]\nstatus?"
    assert name == "act" and args == (ALICE, "send", {"text": text, "expect_since": since}, PERSON)
    assert done["confirmed"]["via"] == "click" and done["confirmed"]["device"] == "d1"
    assert done["result"] == {"done": 1, "skipped": 0, "failed": 0}


def test_mark_kill_and_cleanup_reach_core_as_the_person(made):
    made.confirm(made.propose("mark", [OTTER], params={"state": "done"}))
    kill = made.propose("kill", [ALICE])
    row = by_ref(kill)[ALICE]
    assert made.confirm(kill, risk_ack=True)["state"] == "done"
    gone = made.propose("cleanup", [LYNX])
    since = by_ref(gone)[LYNX]["state_since"]
    assert made.confirm(gone, risk_ack=True)["state"] == "done"
    mark, stop, delete = made.writes()
    assert mark[1] == (OTTER, "mark", {"state": "done"}, PERSON)
    args = {"expect_since": row["state_since"], "confirm_sid": "a1b2c"}
    assert stop[1] == (ALICE, "kill", args, PERSON)
    assert delete[0] == "delete" and delete[1] == (LYNX, since, PERSON)


def test_hand_off(made):
    plan = made.propose(
        "handoff",
        [ALICE],
        params={"note": "begin at the third shelf", "kind": "codex", "mark_old": "done"},
    )
    since = by_ref(plan)[ALICE]["state_since"]
    done = made.confirm(plan)
    ((name, args, _),) = made.writes()
    spec = HandoffSpec(
        kind="codex", note="begin at the third shelf", mark_old="done", expect_since=since
    )
    assert name == "handoff" and args == (ALICE, spec, PERSON)
    assert by_ref(done)[ALICE]["result"]["ref"].startswith("box1/codex-")


def test_spawn_starts_and_joins_the_group(made):
    plan = made.propose(
        "spawn", params={"prompt": "write docs", "cwd": "/srv/docs", "group": "docs"}
    )
    done = made.confirm(plan)
    start, group = made.writes()
    spec = StartSpec(
        "claude", "/srv/docs", PERSON, prompt="write docs", refs={"concierge_plan": plan["id"]}
    )
    assert start[0] == "start" and start[1] == (spec,)
    ref = done["rows"][0]["result"]["ref"]
    assert group[1] == ("set", {"ids": [ref], "group": "g-docs"}, PERSON, None)
    assert done["state"] == "done"


def test_a_spawn_that_cannot_join_the_group_is_done_with_a_warning(made):
    plan = made.propose("spawn", params={"prompt": "x", "cwd": "/srv", "group": "docs"})
    made.backend.fail_next("group_op", Refused("host_down", "box2 is switched off"))
    done = made.confirm(plan)
    assert done["rows"][0]["status"] == "done"
    assert done["rows"][0]["reason"] == ("started, but not put in the group: box2 is switched off")


def test_a_move_is_one_write_for_the_rows_that_still_match(made):
    plan = made.propose("move", [ALICE, HERON, WREN], params={"group": "docs"})
    made.backend.set_state(WREN, "working")
    done = made.confirm(plan)
    ((name, args, _),) = made.writes()
    assert name == "group_op"
    assert args == ("set", {"ids": [ALICE, HERON], "group": "g-docs"}, PERSON, None)
    assert by_ref(done)[WREN]["reason"] == "it changed: was waiting for you, now working"
    assert done["state"] == "partial"


def test_a_move_that_fails_fails_every_row(made):
    plan = made.propose("move", [ALICE, HERON], params={"group": "docs"})
    made.backend.fail_next("group_op", NotImplementedError())
    done = made.confirm(plan)
    assert {r["reason"] for r in done["rows"]} == {"not available on this server"}
    assert done["state"] == "failed"


def test_an_agent_that_moved_on_is_skipped(made):
    plan = send(made, ALICE, HERON)
    made.backend.set_state(ALICE, "done")
    done = made.confirm(plan)
    assert by_ref(done)[ALICE]["status"] == "skipped"
    assert by_ref(done)[ALICE]["reason"] == "it changed: was working, now done"
    assert by_ref(done)[HERON]["status"] == "done" and done["state"] == "partial"
    assert [c[1][0] for c in made.writes()] == [HERON]


def test_a_new_permission_prompt_skips_even_with_the_same_state_time(made):
    plan = send(made)
    record = made.backend._records[ALICE]
    made.backend._records[ALICE] = replace(record, state="needs_permission")
    done = made.confirm(plan)
    assert done["rows"][0]["reason"] == "waiting on a permission prompt"
    assert done["state"] == "failed" and made.writes() == []


def test_a_vanished_agent_is_skipped(made):
    plan = send(made)
    del made.backend._records[ALICE]
    assert made.confirm(plan)["rows"][0]["reason"] == "it is gone"


@pytest.mark.parametrize(
    ("error", "status", "reason"),
    [
        (Refused("stale", "moved"), "skipped", "it changed meanwhile"),
        (Refused("permission_pending", "p"), "skipped", "waiting on a permission prompt"),
        (Refused("dead", "the agent is dead"), "failed", "the agent is dead"),
        (ActlError("pane is gone\npassword=hunter2hunter2 " + "x" * 300), "failed", None),
        (NotImplementedError(), "failed", "not available on this server"),
        (RuntimeError("a wire came loose"), "failed", "internal error"),
    ],
)
def test_what_core_refuses_is_the_rows_outcome(made, error, status, reason):
    plan = send(made)
    made.backend.fail_next("act", error)
    done = made.confirm(plan)
    row = done["rows"][0]
    assert row["status"] == status and done["state"] == "failed"
    if reason is None:
        assert len(row["reason"]) <= 200 and "hunter2" not in row["reason"]
        assert "\n" not in row["reason"]
    else:
        assert row["reason"] == reason


def test_at_most_three_rows_run_at_once(made):
    for _ in range(8):
        made.backend.start(StartSpec("claude", "/srv/docs", PERSON))
    plan = made.propose("send", selector={"states": ["working"]}, params={"text": "hi"})
    made.backend.delay = 0.05
    made.backend.max_in_flight = 0
    lock, live, peak = threading.Lock(), [0], [0]
    act = made.backend.act

    def counted(*args):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        try:
            return act(*args)
        finally:
            with lock:
                live[0] -= 1

    made.backend.act = counted
    done = made.confirm(plan)
    assert done["state"] == "done" and len(done["rows"]) == 9
    assert peak[0] == 3
    assert all(c[1][3] == PERSON for c in made.writes() if c[0] == "act")


def test_cancel_stops_the_rows_not_started_and_survives_the_runner(made):
    for _ in range(6):
        made.backend.start(StartSpec("claude", "/srv/docs", PERSON))
    plan = made.propose("mark", selector={"states": ["working"]}, params={"state": "done"})
    made.backend.calls.clear()
    started, release = threading.Semaphore(0), threading.Event()
    act = made.backend.act

    def held(*args):
        started.release()
        assert release.wait(10)
        return act(*args)

    made.backend.act = held
    out = {}
    runner = threading.Thread(target=lambda: out.update(plan=made.confirm(plan)))
    runner.start()
    for _ in range(planrun.PARALLEL):
        assert started.acquire(timeout=10)
    assert made.app.plans.cancel(plan["id"])["state"] == "running"
    release.set()
    runner.join(10)
    after = out["plan"]
    assert after["cancel"] is True and after["state"] == "partial"
    assert after["result"] == {"done": 3, "skipped": 4, "failed": 0}
    assert {r["reason"] for r in after["rows"] if r["status"] == "skipped"} == {"cancelled"}
    assert len(made.writes()) == 3


def test_the_daily_steps_end_mid_plan(made):
    made = Planned(plan_steps_per_day=1)
    plan = send(made, ALICE, HERON)
    done = made.confirm(plan)
    assert sorted(r["status"] for r in done["rows"]) == ["done", "skipped"]
    assert [r["reason"] for r in done["rows"] if r["status"] == "skipped"] == [
        "daily limit reached"
    ]
    assert len(made.writes()) == 1
    again = send(made, HERON)
    with pytest.raises(RateLimited) as error:
        made.confirm(again)
    assert str(error.value) == "daily limit reached: plan steps" and error.value.retry_after > 0
    assert made.app.plans.get(again["id"])["state"] == "proposed"
    assert again["caps"]["steps_left_today"] == 0


def test_the_daily_starts(made):
    made = Planned(plan_starts_per_day=0)
    plan = made.propose("handoff", [ALICE])
    with pytest.raises(RateLimited, match="agent starts"):
        made.confirm(plan)
    assert made.writes() == []
    assert made.confirm(send(made))["state"] == "done"  # a message starts nothing


def test_the_ring_the_journal_and_the_counts(made):
    plan = send(made, ALICE, HERON, text="please push")
    made.confirm(plan, risk_ack=True)
    events = made.app.plans.ring(plan["id"]).since(0)
    assert [e for _, e, _ in events[:-1]] == ["plan-step"] * 4
    assert sorted((d["i"], d["status"]) for _, _, d in events[:-1]) == [
        (0, "done"),
        (0, "running"),
        (1, "done"),
        (1, "running"),
    ]
    assert events[-1][1:] == (
        "plan-result",
        {"state": "done", "done": 2, "skipped": 0, "failed": 0},
    )
    assert made.app.plans.ring(plan["id"]).done
    journal = made.app.api.paths.journal_dir
    lines = [
        json.loads(line)
        for path in journal.rglob("*")
        if path.is_file()
        for line in path.read_text().splitlines()
    ]
    found = [line for line in lines if "concierge.plan" in line.values()]
    assert len(found) == 1 and found[0]["data"]["refs"] == [ALICE, HERON]
    assert found[0]["data"]["digest"] == plan["digest"] and found[0]["data"]["via"] == "click"
    assert "push" not in json.dumps(found)
    day = "2030-03-17"
    assert made.app.store.usage(day)["plan_steps"] == 2


def test_after_a_partial_run_only_the_rest_is_offered_again(made):
    plan = send(made, ALICE, HERON)
    made.backend.set_state(ALICE, "idle")
    done = made.confirm(plan)
    again = made.app.plans.replan(plan["id"], rev=done["rev"])
    assert [r["ref"] for r in again["rows"]] == [ALICE] and again["state"] == "proposed"
    assert made.app.plans.ring(plan["id"]) is None
    assert made.confirm(again)["state"] == "done"
    assert [c[1][0] for c in made.writes()] == [HERON, ALICE]


def test_a_done_plan_can_be_planned_again_and_needs_a_new_confirm(made):
    plan = send(made)
    done = made.confirm(plan)
    made.backend.set_state(ALICE, "idle")
    again = made.app.plans.replan(plan["id"], rev=done["rev"])
    assert again["state"] == "proposed" and again["confirmed"] is None and again["result"] is None
    assert len(made.writes()) == 1
    with pytest.raises(Refused):
        made.confirm(plan)
