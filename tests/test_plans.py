from __future__ import annotations

import pytest
from agentctl_core.agents import records
from agentctl_core.kernel.errors import NotFound, Refused

from actl_concierge import planrows, plans
from engineapp import Scripted
from planapp import ALICE, HERON, LYNX, OTTER, SUB, WREN, Planned, by_ref


@pytest.fixture
def made():
    return Planned()


def refused(code, fn, *args, **kwargs):
    with pytest.raises(Refused) as error:
        fn(*args, **kwargs)
    assert error.value.code == code, error.value.text
    return error.value.text


def reasons(plan):
    return {e["ref"]: e["reason"] for e in plan["excluded"]}


def test_a_group_takes_its_live_agents_and_says_who_is_left_out(made):
    plan = made.propose("send", selector={"group": "demo-project"}, params={"text": "status?"})
    assert list(by_ref(plan)) == [ALICE]
    assert reasons(plan) == {OTTER: "waiting on a permission prompt", SUB: "subagent"}
    assert plan["state"] == "proposed" and plan["rev"] == 1
    assert made.writes() == []  # nothing ran


def test_states_and_machine_narrow_the_choice(made):
    done = made.propose(
        "mark", selector={"states": ["done"], "host": "box2"}, params={"state": "idle"}
    )
    assert list(by_ref(done)) == [HERON] and done["confirm"]["label"] == "Mark 1 agent idle"
    gone = made.propose("cleanup", selector={"group": "g-docs"})
    assert list(by_ref(gone)) == [LYNX] and gone["confirm"]["danger"]
    assert gone["confirm"]["label"] == "Remove 1 ended agent"


def test_named_agents_outside_the_filters_are_listed(made):
    plan = made.propose(
        "mark",
        selector={"refs": [ALICE, HERON, "nobody"], "states": ["done"]},
        params={"state": None},
    )
    assert list(by_ref(plan)) == [HERON]
    assert reasons(plan) == {ALICE: "not in the chosen states", "nobody": "unknown agent"}


@pytest.mark.parametrize(
    ("action", "ref", "params", "reason"),
    [
        ("send", OTTER, {"text": "hi"}, "waiting on a permission prompt"),
        ("kill", OTTER, None, "waiting on a permission prompt"),
        ("handoff", OTTER, None, "waiting on a permission prompt"),
        ("send", WREN, {"text": "hi"}, "asking a question"),
        ("send", LYNX, {"text": "hi"}, "already ended"),
        ("kill", LYNX, None, "already ended"),
        ("cleanup", ALICE, None, "still running"),
        ("send", SUB, {"text": "hi"}, "subagent"),
        ("mark", SUB, {"state": "done"}, "subagent"),
    ],
)
def test_exclusions(made, action, ref, params, reason):
    plan = made.propose(action, [ref, HERON if action != "cleanup" else LYNX], params=params)
    assert reasons(plan)[ref] == reason and ref not in by_ref(plan)


def test_mark_and_move_may_include_a_waiting_agent(made):
    assert OTTER in by_ref(made.propose("mark", [OTTER], params={"state": "done"}))
    moved = made.propose("move", [OTTER], params={"group": "docs"})
    assert OTTER in by_ref(moved) and moved["params"] == {"group": "g-docs", "group_name": "docs"}
    assert moved["confirm"]["label"] == "Move 1 agent to docs"


def test_an_agent_without_a_state_time_cannot_be_stopped(made):
    card = made.app.reader.card(ALICE)
    from dataclasses import replace

    assert planrows.exclusion("kill", replace(card, state_since="")) == "state unknown"


def test_more_than_fifty_agents_are_refused(made):
    from agentctl_core.model.types import StartSpec

    for _ in range(50):
        made.backend.start(StartSpec("claude", "/srv/docs", made.app.api.actor))
    text = refused(
        "bad_request",
        made.propose,
        "mark",
        selector={"states": ["working"]},
        params={"state": "done"},
    )
    assert text == "too many agents (52); narrow it down"  # 50, alice and the subagent


@pytest.mark.parametrize(
    "args",
    [
        {"action": "answer", "title": "t"},
        {"action": "send", "title": ""},
        {"action": "send", "title": "t", "params": {"text": "x"}},  # nobody named
        {"action": "send", "title": "t", "selector": {"refs": [ALICE]}, "params": {"text": ""}},
        {
            "action": "send",
            "title": "t",
            "selector": {"refs": [ALICE]},
            "params": {"text": "x" * 4001},
        },
        {
            "action": "send",
            "title": "t",
            "selector": {"refs": [ALICE]},
            "params": {"text": "x", "force": True},
        },
        {"action": "kill", "title": "t", "selector": {"refs": [ALICE]}, "params": {"x": 1}},
        {"action": "mark", "title": "t", "selector": {"refs": [ALICE]}},
        {
            "action": "move",
            "title": "t",
            "selector": {"refs": [ALICE]},
            "params": {"group": "nowhere"},
        },
        {"action": "send", "title": "t", "selector": {"all": True}, "params": {"text": "x"}},
        {"action": "send", "title": "t", "selector": {"group": "nowhere"}, "params": {"text": "x"}},
        {"action": "spawn", "title": "t", "params": {"prompt": "x", "cwd": "relative"}},
        {"action": "spawn", "title": "t", "params": {"prompt": "x", "cwd": "/a\nb"}},
        {"action": "spawn", "title": "t", "params": {"prompt": "x", "cwd": "/a", "kind": "sh"}},
        {
            "action": "spawn",
            "title": "t",
            "params": {"prompt": "x", "cwd": "/a", "host": "elsewhere"},
        },
        {
            "action": "spawn",
            "title": "t",
            "params": {"prompt": "x", "cwd": "/a", "model": "--yolo"},
        },
        {
            "action": "spawn",
            "title": "t",
            "selector": {"refs": [ALICE]},
            "params": {"prompt": "x", "cwd": "/a"},
        },
    ],
)
def test_bad_proposals_are_refused_and_nothing_is_stored(made, args):
    refused("bad_request", made.app.plans.propose, args, turn_id="ct-1", thread_id="th-1")
    assert made.app.plans.open_ids("th-1") == []


@pytest.mark.parametrize(
    ("text", "flags"),
    [
        ("please git push --force", ["push", "force"]),
        ("after merging, rebase it", ["merge", "rebase"]),
        ("git reset --hard", ["reset --hard"]),
        ("rm -rf build", ["rm -rf"]),
        ("delete the table, then drop it", ["delete", "drop"]),
        ("use password=hunter2hunter2", ["credentials"]),
        ("sudo make install, see https://example.com", ["sudo", "url"]),
        ("pu\u200bsh it", ["push"]),  # an invisible character hides nothing
        ("summarise what you did", []),
    ],
)
def test_risks_of_each_text_an_agent_would_get(made, text, flags):
    send = made.propose("send", [ALICE], params={"text": text})
    spawn = made.propose("spawn", params={"prompt": text, "cwd": "/srv/docs"})
    handoff = made.propose("handoff", [ALICE], params={"note": text})
    for plan in (send, spawn, handoff):
        assert plan["confirm"]["risks"] == flags, plan["action"]


def test_what_is_shown_is_what_would_be_sent(made):
    plan = made.propose("send", [ALICE], params={"text": "a\x1b[2Jb\u202ec\x00 password=hunter2x"})
    assert plan["params"]["text"].startswith("abc password=")
    assert "hunter2x" not in str(plan)
    shown = by_ref(plan)[ALICE]["preview"]["text"]
    assert (
        shown == f"[concierge plan {plan['id']}, confirmed by the owner]\n" + plan["params"]["text"]
    )


def test_the_digest_names_revision_rows_states_and_parameters(made):
    plan = made.propose("send", [ALICE, HERON], params={"text": "one"})
    base = plans.digest(plan)
    assert plan["digest"] == base and len(base) == 16
    for change in (
        {"rev": 2},
        {"params": {"text": "two"}},
        {"rows": [{**plan["rows"][0], "include": False}, plan["rows"][1]]},
        {"rows": [{**plan["rows"][0], "state_since": "later"}, plan["rows"][1]]},
        {"action": "kill"},
    ):
        assert plans.digest({**plan, **change}) != base, change


def test_edit_bumps_the_revision_and_checks_risks_again(made):
    plan = made.propose("send", [ALICE, HERON], params={"text": "first"})
    edited = made.app.plans.edit(plan["id"], rev=1, include={HERON: False}, text="push it")
    assert edited["rev"] == 2 and edited["confirm"]["risks"] == ["push"]
    assert [r["include"] for r in edited["rows"]] == [True, False]
    assert edited["confirm"]["label"] == "Send to 1 agent" and edited["digest"] != plan["digest"]
    assert by_ref(edited)[ALICE]["preview"]["text"].endswith("push it")
    assert refused("stale", made.app.plans.edit, plan["id"], rev=1, text="x") == (
        "the plan changed meanwhile"
    )
    refused("bad_request", made.app.plans.edit, plan["id"], rev=2, include={ALICE: False})
    refused("bad_request", made.app.plans.edit, plan["id"], rev=2, include={"new": True})
    refused("bad_request", made.app.plans.edit, plan["id"], rev=2, params={"note": "x"})
    assert made.app.plans.get(plan["id"])["rev"] == 2


def test_edit_of_a_hand_off_note(made):
    plan = made.propose("handoff", [ALICE], params={"note": "begin at the third shelf"})
    assert plan["confirm"]["risks"] == []
    edited = made.app.plans.edit(
        plan["id"],
        rev=1,
        params={"note": "and push the result", "kind": "codex", "mark_old": "done"},
    )
    assert edited["confirm"]["risks"] == ["push"] and edited["params"]["kind"] == "codex"
    refused("bad_request", made.app.plans.edit, plan["id"], rev=2, text="x")


def test_an_expired_plan_reads_so_and_can_be_planned_again(made):
    plan = made.propose("mark", [ALICE], params={"state": "done"})
    made.backend.clock.advance(901)
    assert made.app.plans.get(plan["id"])["state"] == "expired"
    assert made.app.plans.open_ids("th-1") == []
    assert refused("stale", made.app.plans.edit, plan["id"], rev=1) == "the plan expired; re-plan"
    made.backend.set_state(ALICE, "idle")
    again = made.app.plans.replan(plan["id"], rev=1)
    assert again["state"] == "proposed" and again["rev"] == 2
    assert by_ref(again)[ALICE]["state_since"] != by_ref(plan)[ALICE]["state_since"]
    assert made.app.plans.open_ids("th-1") == [plan["id"]]
    refused("stale", made.app.plans.replan, plan["id"], rev=1)


def test_cancel(made):
    plan = made.propose("mark", [ALICE], params={"state": "done"})
    assert made.app.plans.cancel(plan["id"])["state"] == "cancelled"
    assert refused("stale", made.app.plans.cancel, plan["id"]) == "the plan is cancelled"
    refused("stale", made.confirm, plan)
    refused("stale", made.app.plans.replan, plan["id"], rev=1)


def test_unknown_plans_are_not_found(made):
    for ident in ("cp-0000000000", "nonsense", "../thread"):
        with pytest.raises(NotFound):
            made.app.plans.get(ident)
        with pytest.raises(NotFound):
            made.app.plans.cancel(ident)


def test_old_plans_go(made):
    old = made.propose("mark", [ALICE], params={"state": "done"})
    made.backend.clock.advance(plans.KEEP_S + 1)
    new = made.propose("mark", [ALICE], params={"state": "done"})
    with pytest.raises(NotFound):
        made.app.plans.get(old["id"])
    assert made.app.plans.get(new["id"])["id"] == new["id"]


def test_the_card_as_text(made):
    plan = made.propose(
        "send", selector={"group": "demo-project"}, params={"text": "then push\nand stop"}
    )
    text = made.app.plans.text(plan)
    head = text.splitlines()[0]
    assert head == f"a title [{plan['id']} rev 1 digest {plan['digest']}] proposed"
    assert "Send to 1 agent" in text and "    then push\n    and stop" in text
    assert (
        "risks: push" in text
        and '[x] a1b2c alice  "Fix the login page"  working  demo-project' in text
    )
    assert "not included: b2c3d waiting on a permission prompt" in text
    assert text.endswith("expires in 15:00")
    stops = made.app.plans.text(made.propose("kill", [ALICE, HERON]))
    assert "STOPS 2 AGENTS (1 active)" in stops


def test_a_hostile_agent_name_cannot_write_to_the_terminal(made):
    from dataclasses import replace

    record = made.backend._records[ALICE]
    made.backend._records[ALICE] = replace(record, name="\x1b]0;x\x07al\u202eice\nrm")
    plan = made.propose("mark", [ALICE], params={"state": "done"})
    text = made.app.plans.text(plan)
    assert "\x1b" not in text and "\u202e" not in text and "alice rm" in text


def test_denied_models_are_refused(made, isolated):
    (isolated / "config").mkdir(parents=True, exist_ok=True)
    (isolated / "config" / "config.toml").write_text('[models]\ndeny = ["big-*"]\n')
    records.use(None)
    for action, refs, params in (
        ("handoff", [ALICE], {"model": "big-one"}),
        ("spawn", None, {"prompt": "x", "cwd": "/srv/docs", "model": "big-one"}),
    ):
        text = refused("bad_request", made.propose, action, refs, params=params)
        assert text == "the model is denied by [models] deny"


def test_a_spawn_like_another_agent(made):
    plan = made.propose("spawn", params={"prompt": "write docs", "like": HERON, "group": "docs"})
    assert plan["params"] == {
        "prompt": "write docs",
        "cwd": "/srv/docs",
        "kind": "opencode",
        "model": None,
        "host": "box2",
        "group": "g-docs",
        "group_name": "docs",
    }
    assert [r["ref"] for r in plan["rows"]] == ["new"]
    assert plan["confirm"]["label"] == "Start 1 agent"
    assert "opencode on box2 in /srv/docs, group docs" in made.app.plans.text(plan)


def test_the_engine_proposes_and_nothing_runs(tmp_path):
    scripted = Scripted(tmp_path)
    args = {
        "action": "send",
        "title": "Ask for status",
        "selector": {"group": "demo-project"},
        "params": {"text": "status?"},
    }
    scripted.script(
        [{"tool": "propose_plan", "args": args}, {"result": "I proposed it.", "cost": 0}]
    )
    turn = scripted.ask("ask everyone for their status")
    (plan_id,) = turn["plans"]
    plan = scripted.app.plans.get(plan_id)
    assert plan["turn"] == turn["id"] and plan["state"] == "proposed"
    assert [e for e, _ in scripted.events(turn)].count("plan") == 1
    result = next(d for d in scripted.dumps() if "tool" in d)["result"]["content"][0]["text"]
    assert "waiting on a permission prompt" in result and "proposed only" in result
    assert not [c for c in scripted.backend.calls if c[0] in ("act", "start", "delete")]
