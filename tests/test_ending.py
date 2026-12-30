"""What happens to a turn and to a plan when the process that runs them stops or is gone."""

from __future__ import annotations

import os
import threading
import time

import pytest
from agentctl_core.kernel.errors import Refused

from actl_concierge import liveness, turnrun
from engineapp import Scripted
from planapp import ALICE, HERON, PERSON, WREN, Planned, by_ref


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def waiting(condition) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_shutting_down_ends_the_engine_and_keeps_the_turn_as_interrupted(tmp_path):
    made = Scripted(tmp_path)
    made.script([{"text": "Looking "}, {"sleep": 30}])
    ack = made.app.book.ask("what is new with the parser?", via="click")
    waiting(lambda: made.dumps() and "pid" in made.dumps()[0])
    pid = made.dumps()[0]["pid"]
    made.app.book.shutdown()
    turn = made.app.store.turn(ack["turn"])
    assert turn["state"] == "failed" and turn["error"]["code"] == "interrupted"
    waiting(lambda: not alive(pid))


def test_a_turn_whose_runner_is_gone_is_interrupted_at_once(tmp_path):
    made = Scripted(tmp_path)
    turn = made.ask("good day to you")
    made.app.store.patch_turn(turn["id"], {"state": "running"})
    lock = liveness.hold(made.app.api, turn["id"])  # someone else still runs it
    made.app.book.recover()
    assert made.app.store.turn(turn["id"])["state"] == "running"
    lock.release()
    made.app.book.recover()
    assert made.app.store.turn(turn["id"])["error"]["code"] == "interrupted"


class Ring:
    def __init__(self):
        self.sent = []

    def append(self, type, data):
        self.sent.append(data["text"])


@pytest.mark.parametrize(
    "secret",
    [
        "sk-ant-api03-" + "x1Y2" * 10,
        "password: hunter2hunter2",
        "https://alice:hunter2hunter2@example.com/x",
        "Authorization: Bearer abcdefgh12345678abcdefgh",
    ],
)
@pytest.mark.parametrize("size", [1, 3, 7])
def test_a_secret_that_comes_in_pieces_never_leaves(secret, size):
    ring = Ring()
    sink = turnrun.TurnSink(ring)
    text = f"Here it is {secret} and that was it. "
    for at in range(0, len(text), size):
        sink.delta(text[at : at + size])
        shown = "".join(ring.sent)
        assert "hunter2" not in shown and "x1Y2" not in shown and "abcdefgh" not in shown
    assert "‹redacted" in "".join(ring.sent) and "that was it." in "".join(ring.sent)
    assert "‹redacted" in sink.text


def test_an_unfinished_word_is_held_back_only_up_to_a_limit():
    ring = Ring()
    sink = turnrun.TurnSink(ring)
    sink.delta("so " + "a" * (turnrun.HOLD_MAX + 50))
    assert len("".join(ring.sent)) == len("so ") + 50


def abandon(made, plan, statuses: dict) -> None:
    """The plan as a run left it that stopped there: these rows, and no one holds its lock."""

    def change(stored):
        stored.update(state="running", runner=True)
        for row in stored["rows"]:
            row["status"] = statuses.get(row["ref"])

    made.app.plans.mutate(plan["id"], change)


def test_a_run_that_stopped_is_read_as_ended_and_nothing_is_continued():
    made = Planned()
    plan = made.propose("mark", [ALICE, HERON, WREN], params={"state": "idle"})
    lock = liveness.hold(made.app.api, plan["id"])
    abandon(made, plan, {ALICE: "done", HERON: "running"})
    assert made.app.plans.get(plan["id"])["state"] == "running"  # held: it still runs
    lock.release()
    found = made.app.plans.get(plan["id"])
    rows = by_ref(found)
    assert found["state"] == "partial"
    assert rows[ALICE]["status"] == "done"
    assert (rows[HERON]["status"], rows[HERON]["reason"]) == (
        "unknown",
        "the server stopped, check it",
    )
    assert (rows[WREN]["status"], rows[WREN]["reason"]) == ("skipped", "not run")
    assert found["result"] == {"done": 1, "skipped": 1, "failed": 0, "unknown": 1}
    assert made.writes() == []
    assert "unknown: the server stopped, check it" in made.app.plans.text(found)

    again = made.app.plans.replan(plan["id"], rev=found["rev"])
    ticks = {r["ref"]: r["include"] for r in again["rows"]}
    assert ticks == {HERON: False, WREN: True}
    once_more = made.app.plans.replan(plan["id"], rev=again["rev"])
    assert {r["ref"]: r["include"] for r in once_more["rows"]} == ticks


def test_a_run_of_nothing_finished_is_failed():
    made = Planned()
    plan = made.propose("mark", [ALICE], params={"state": "idle"})
    abandon(made, plan, {})
    assert made.app.plans.get(plan["id"])["state"] == "failed"


def test_a_confirmed_plan_frees_its_lock_and_a_running_one_is_not_confirmed_twice():
    made = Planned()
    plan = made.propose("mark", [ALICE], params={"state": "idle"})
    held = liveness.hold(made.app.api, plan["id"])
    with pytest.raises(Refused):
        made.confirm(plan, PERSON)
    held.release()
    assert made.confirm(made.app.plans.get(plan["id"]))["state"] == "done"
    assert not liveness.held(made.app.api, plan["id"])


def test_a_reader_does_not_keep_a_runner_from_its_lock():
    """Asking whether something runs takes the lock for an instant; a confirm then must not be
    told that the plan runs already."""
    made = Planned()
    api, stop, wrong = made.app.api, threading.Event(), []
    first = liveness.hold(api, "cp-1")
    first.release()

    def ask():
        while not stop.is_set():
            liveness.held(api, "cp-1")

    readers = [threading.Thread(target=ask) for _ in range(4)]
    for thread in readers:
        thread.start()
    try:
        for _ in range(200):
            lock = liveness.hold(api, "cp-1")
            if lock is None or not liveness.held(api, "cp-1"):
                wrong.append(lock)
            if lock:
                lock.release()
    finally:
        stop.set()
        for thread in readers:
            thread.join(10)
    assert wrong == []


def test_a_lock_is_never_taken_on_a_file_that_was_removed(monkeypatch):
    """The holder removes the file before it unlocks: who had opened it must start again."""
    made = Planned()
    api = made.app.api
    old = liveness.hold(api, "cp-2")
    real, went = liveness.fcntl.flock, []

    def flock(fd, how):
        if not went:
            went.append(True)
            old.release()  # between the open and the lock of the second one
        real(fd, how)

    monkeypatch.setattr(liveness.fcntl, "flock", flock)
    lock = liveness.hold(api, "cp-2")
    assert lock is not None and liveness.held(api, "cp-2")
    assert liveness.hold(api, "cp-2") is None
    lock.release()
