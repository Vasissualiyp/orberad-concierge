from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest
from agentctl_core.kernel.errors import RateLimited, Refused

from actl_concierge import turnrun
from engineapp import Scripted
from fleetfix import NOW

ALICE = "box1/claude-a1b2c3d4e5f6"
GOOD = "Alice is working on the login page and nothing needs you."


class FakePlans:
    def __init__(self):
        self.proposed = []

    def propose(self, args, *, turn_id, thread_id):
        self.proposed.append((args, turn_id, thread_id))
        return {"id": "cp-0123456789", "title": args["title"], "state": "proposed", "rows": []}


@pytest.fixture
def made(tmp_path):
    return Scripted(tmp_path)


def types(made, turn):
    return [type for type, _ in made.events(turn)]


def of(made, turn, wanted):
    return [data for type, data in made.events(turn) if type == wanted]


def test_model_use_off_never_starts_a_process(tmp_path):
    made = Scripted(tmp_path, models_on=False)
    turn = made.ask("what happened since 1pm?")
    assert made.dumps() == [] and turn["engine"] == "offline" and turn["state"] == "done"
    assert turn["banner"] == turnrun.MODEL_OFF
    assert turn["window"]["phrase"] == "since 1pm"
    assert "[[L1]]" in turn["answer"] and turn["chips"]["L1"]["kind"] == "timeline"
    assert any(k.startswith("A:") for k in turn["chips"])
    assert types(made, turn)[0] == "turn" and types(made, turn)[-1] == "done"
    assert turn["cost_usd"] is None
    forced = made.ask("are the logs rotated?", engine="claude")
    assert made.dumps() == [] and forced["engine"] == "offline"


def test_offline_answers_about_need_and_topic(tmp_path):
    made = Scripted(tmp_path, models_on=False)
    turn = made.ask("Who needs me right now?")
    assert "need you" in turn["answer"] and "Needs you now: [[A:" in turn["answer"]
    assert turn["highlights"][0]["label"] == "Needs you"
    turn = made.ask("who is working on the login page?")
    assert turn["answer"].startswith("[[A:a1b2c]]")
    assert turn["highlights"][0]["targets"][0]["ref"] == ALICE
    turn = made.ask("What is each group working on?")
    assert "- demo-project:" in turn["answer"] and "- docs:" in turn["answer"]


def test_a_model_turn_streams_tools_links_and_highlights_in_order(made):
    made.script(
        [
            {"text": "Looking. ", "chunks": 2},
            {"tool": "find", "args": {"query": "login page"}},
            {"tool": "link", "args": {"kind": "agent", "ref": "a1b2c"}},
            {"tool": "highlight", "args": {"targets": [{"agent": "a1b2c"}]}},
            {
                "result": "[[L1]] is working on the login page; nothing else to report.",
                "cost": 0.04,
            },
        ]
    )
    turn = made.ask("who is on the login page?")
    assert turn["state"] == "done" and turn["engine"] == "claude" and turn["banner"] is None
    assert turn["answer"] == "[[L1]] is working on the login page; nothing else to report."
    assert turn["chips"]["L1"]["ref"] == ALICE
    assert turn["highlights"][0]["strength"] == "primary"
    assert [(t["name"], t["label"], t["ok"]) for t in turn["tools"]] == [
        ("find", "Searching topics", True),
        ("link", "Placing a link", True),
        ("highlight", "Highlighting", True),
    ]
    assert turn["cost_usd"] == 0.04 and turn["ms"] >= 0
    order = [t for t in types(made, turn) if t != "delta"]
    assert order == [
        "turn",
        "tool",
        "tool",
        "tool",
        "link",
        "tool",
        "tool",
        "highlight",
        "tool",
        "segment",
        "done",
    ]
    assert "".join(d["text"] for d in of(made, turn, "delta")) == "Looking. "
    assert of(made, turn, "segment")[0]["chips"]["L1"]["sid"] == "a1b2c"
    today = made.app.store.usage("2030-03-17")
    assert today["turns"] == 1 and today["usd"] == 0.04
    assert made.app.store.thread()["last_asked"] == turn["at"]
    events = [
        e for day in made.app.api.journal().days() for _, e in made.app.api.journal().read(day)
    ]
    assert {e.name for e in events} == {"concierge.changed"}
    assert "login" not in str([e.data for e in events])


def test_opencode_runs_a_turn_through_the_relay(tmp_path):
    made = Scripted(tmp_path, settings={"engine_order": ["opencode"]})
    made.script([{"tool": "groups"}, {"text": GOOD}, {"result": "", "cost": 0.02}])
    turn = made.ask("how are the groups?")
    assert turn["engine"] == "opencode" and turn["model"] == "example/small"
    assert turn["answer"] == GOOD and turn["cost_usd"] == 0.02
    assert [t["name"] for t in turn["tools"]] == ["groups"]


def test_a_plan_is_proposed_through_the_tool_only(made):
    made.app.plans = FakePlans()
    args = {"action": "mark", "title": "Mark it", "params": {"state": "done"}}
    made.script([{"tool": "propose_plan", "args": args}, {"result": "Proposed.", "cost": 0}])
    turn = made.ask("mark alice done")
    assert turn["plans"] == ["cp-0123456789"] and turn["answer"] == "Proposed."
    assert made.app.plans.proposed[0][1:] == (turn["id"], made.app.store.thread()["id"])
    assert of(made, turn, "plan")[0]["plan"]["id"] == "cp-0123456789"
    assert [c for c in made.backend.calls if c[0] in ("act", "start", "handoff", "delete")] == []


def test_without_plans_the_tool_says_so(made):
    made.script(
        [
            {"tool": "propose_plan", "args": {"action": "mark", "title": "t"}},
            {"text": GOOD},
            {"result": GOOD},
        ]
    )
    turn = made.ask("mark it")
    result = next(d["result"] for d in made.dumps() if "tool" in d)
    assert result["isError"] and turn["plans"] == [] and turn["state"] == "done"


def test_a_tool_call_ends_as_failed_with_a_reason_the_model_can_read(made):
    made.script(
        [
            {"tool": "link", "args": {"kind": "agent", "ref": "ghost"}},
            {"text": GOOD},
            {"result": GOOD},
        ]
    )
    turn = made.ask("link it")
    assert turn["tools"][0]["ok"] is False
    result = next(d["result"] for d in made.dumps() if "tool" in d)
    assert "unknown agent" in result["content"][0]["text"]


def test_one_question_at_a_time_and_stop(made):
    made.script([{"text": "half of it"}, {"sleep": 30}])
    first = made.app.book.ask("count the spoons", via="click")
    with pytest.raises(Refused) as error:
        made.app.book.ask("another", via="click")
    assert error.value.code == "busy"
    ring = made.app.book.ring(first["turn"])
    wait_for(lambda: any(type == "delta" for _, type, _ in ring.since(0)))
    assert made.app.book.stop(first["turn"]) == {"state": "running"}
    wait_for(lambda: ring.done)
    turn = made.app.store.turn(first["turn"])
    assert turn["state"] == "stopped" and turn["answer"] == "half of it" and turn["error"] is None
    assert "error" not in [type for _, type, _ in ring.since(0)]
    assert made.app.book.stop(first["turn"]) == {"state": "stopped"}


def wait_for(check, seconds=15):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def test_stop_before_the_engine_exists_starts_nothing(made, monkeypatch):
    gate = threading.Event()
    original = turnrun.Job._preface
    monkeypatch.setattr(
        turnrun.Job, "_preface", lambda self, conf: gate.wait(10) and original(self, conf)
    )
    first = made.app.book.ask("stop me", via="click")
    made.app.book.stop(first["turn"])
    gate.set()
    wait_for(lambda: made.app.book.ring(first["turn"]).done)
    assert made.app.store.turn(first["turn"])["state"] == "stopped"
    assert made.dumps() == []


def test_rate_limit_before_text_tries_the_next_engine_once(made):
    made.script({"claude": [{"rate_limit": True}], "opencode": [{"text": GOOD}, {"result": ""}]})
    turn = made.ask("good day to you")
    assert made.runs() == ["claude", "opencode"]
    assert turn["engine"] == "opencode" and turn["state"] == "done" and turn["answer"] == GOOD
    assert [d["engine"] for d in of(made, turn, "turn")] == ["claude", "opencode"]


def test_rate_limit_on_both_engines_fails_after_two_runs(made):
    made.script([{"rate_limit": True}])
    turn = made.ask("good day to you")
    assert made.runs() == ["claude", "opencode"]
    assert turn["state"] == "failed" and turn["error"]["code"] == "rate_limited"


def test_rate_limit_after_text_fails_the_turn(made):
    made.script([{"text": "partial"}, {"rate_limit": True}])
    turn = made.ask("good day to you")
    assert made.runs() == ["claude"] and turn["state"] == "failed"
    assert turn["answer"] == "partial" and turn["error"]["code"] == "rate_limited"
    assert of(made, turn, "error") == [turn["error"]]


@pytest.mark.parametrize(
    "steps,code,message",
    [
        ([{"budget": True}], "budget", "The model reached its budget for one question."),
        ([{"exit": 3}], "engine_failed", "The model engine failed:"),
    ],
)
def test_failures_are_said_plainly_and_get_the_records(made, steps, code, message):
    made.script(steps)
    turn = made.ask("good day to you")
    assert turn["state"] == "failed" and turn["error"]["code"] == code
    assert turn["error"]["message"].startswith(message)
    assert turn["answer"].startswith("From the records:\n")


def test_time_limit_fails_the_turn_and_keeps_what_streamed(made, monkeypatch):
    short = replace(made.app.conf(), turn_timeout_s=1.5)
    monkeypatch.setattr(made.app, "conf", lambda: short)
    made.script([{"text": "thinking"}, {"sleep": 30}])
    turn = made.ask("count the forks")
    assert turn["state"] == "failed" and turn["answer"] == "thinking"
    assert turn["error"] == {
        "code": "timeout",
        "message": "The model took too long (over 1.5 s).",
    }


@pytest.mark.parametrize("answer", ["", "[[L7]] @agent:a1b2c"])
def test_an_empty_or_chip_only_answer_gets_the_records(made, answer):
    made.script([{"result": answer, "cost": 0}])
    turn = made.ask("are the logs rotated?")
    assert turn["state"] == "done" and "From the records:\n5 agents:" in turn["answer"]
    assert "[[L7]]" not in turn["answer"]


def test_a_substantive_answer_is_left_alone(made):
    made.script([{"result": GOOD}])
    assert made.ask("who moved since 1pm?")["answer"] == GOOD


def test_a_follow_up_reuses_the_window(made):
    made.script([{"result": GOOD}])
    first = made.ask("who moved since 1pm?")
    made.app.api.clock.advance(600)
    second = made.ask("and in which order?")
    assert second["window"] == first["window"]
    made.app.api.clock.advance(3600)
    assert made.ask("and now?")["window"] is None


def test_daily_caps(tmp_path):
    made = Scripted(tmp_path, settings={"turns_per_day": 2, "usd_per_day": 1})
    made.script([{"result": GOOD, "cost": 1.5}])
    made.ask("one badge")
    with pytest.raises(RateLimited) as error:
        made.ask("two lamps")
    assert "daily limit reached: model cost" in str(error.value)
    assert 0 < error.value.retry_after <= 86400
    made.app.api.clock.advance(86400)
    made.script([{"result": GOOD, "cost": 0}])
    made.ask("one")
    made.ask("two")
    with pytest.raises(RateLimited, match="questions"):
        made.ask("three")


def test_a_denied_model_answers_offline_with_the_reason(tmp_path, isolated):
    (isolated / "config").mkdir(parents=True, exist_ok=True)
    (isolated / "config" / "config.toml").write_text('[models]\ndeny = ["example/*"]\n')
    made = Scripted(tmp_path, settings={"engine_order": ["opencode"]})
    turn = made.ask("who needs me?")
    assert turn["engine"] == "offline" and made.dumps() == []
    assert "denied by [models] deny" in turn["banner"]


def test_a_turn_that_was_interrupted_is_recovered(made):
    made.app.store.add_turn(
        {"id": "ct-0000000001", "at": "2030-03-17T12:00:00+00:00", "q": "q", "state": "running"}
    )
    made.app.book.recover()
    turn = made.app.store.turn("ct-0000000001")
    assert turn["state"] == "failed" and turn["error"]["code"] == "interrupted"
    made.ask("again")


def test_a_fresh_running_turn_of_another_process_stays(made):
    at = "2030-03-17T17:46:00+00:00"
    made.app.store.add_turn({"id": "ct-0000000001", "at": at, "q": "q", "state": "running"})
    assert made.app.api.clock.now() == NOW
    made.app.book.recover()
    assert made.app.store.turn("ct-0000000001")["state"] == "running"
    with pytest.raises(Refused, match="one question at a time"):
        made.ask("again")


def test_a_promoted_concierge_takes_no_question(made):
    made.app.store.update_thread(lambda t: {**t, "promoted": {"ref": "x", "sid": "c1d2e3"}})
    with pytest.raises(Refused, match="runs as agent c1d2e3"):
        made.ask("hello")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"text": ""},
        {"text": "x" * 4001},
        {"text": "q", "ctx": {"route": "Agents!"}},
        {"text": "q", "ctx": {"other": "x"}},
        {"text": "q", "ctx": {"agent": "a" * 201}},
        {"text": "q", "refs": [{"kind": "host", "id": "box1"}]},
    ],
)
def test_bad_questions_are_refused(made, kwargs):
    text = kwargs.pop("text")
    with pytest.raises(Refused) as error:
        made.app.book.ask(text, via="click", **kwargs)
    assert error.value.code == "bad_request" and made.dumps() == []


def test_retry_asks_the_same_again(made):
    made.script([{"result": GOOD}])
    first = made.ask("good day to you", ctx={"route": "agents"})
    out = made.app.book.retry(first["id"], via="click")
    wait_for(lambda: made.app.book.ring(out["turn"]).done)
    again = made.app.store.turn(out["turn"])
    assert again["id"] != first["id"] and again["q"] == first["q"] and again["ctx"] == first["ctx"]
