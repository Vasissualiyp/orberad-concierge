from __future__ import annotations

import pytest
from orberad.kernel.errors import NotFound, Refused

from fleetfix import make_app
from orberad_concierge import app
from orberad_concierge.services import Threads
from orberad_concierge.store import new_turn_id


@pytest.fixture
def made():
    handle = make_app()
    app.set_app(handle)
    yield handle
    app.set_app(None)


def add(made, number, state="done"):
    return made.store.add_turn(
        {
            "id": new_turn_id(),
            "at": "2030-03-17T12:00:00+00:00",
            "q": f"q{number}",
            "answer": "see [[A:a1b2c]] " + "x" * 5000,
            "chips": {"A:a1b2c": {"label": "alice"}},
            "tools": [{"name": "find"}],
            "state": state,
            "engine": "offline",
            "error": None,
        }
    )["id"]


def test_finished_turns_up_to_one_capped(made):
    ids = [add(made, n) for n in range(15)]
    add(made, 99, "running")
    out = Threads().turns()
    assert [t["q"] for t in out] == [f"q{n}" for n in range(9, 15)]
    assert out[-1]["answer"].startswith("see [alice]") and len(out[-1]["answer"]) == 4000
    assert out[-1]["tools"] == [{"name": "find", "ok": None}]
    assert len(Threads().turns(n=50)) == 12 and len(Threads().turns(n=0)) == 1
    assert [t["id"] for t in Threads().turns(upto=ids[2], n=2)] == ids[1:3]
    with pytest.raises(NotFound):
        Threads().turns(upto="ct-0000000000")
    with pytest.raises(NotFound):
        Threads().turns("th-000000-000000")


def test_notes_live_and_archived(made):
    ident = add(made, 1)
    Threads().note(ident, "concierge-voice", "spoken")
    thread = made.store.thread()["id"]
    made.store.new_topic()
    out = Threads().note(ident, "concierge-escalate", "handed on")
    assert set(out["notes"]) == {"concierge-voice", "concierge-escalate"}
    assert Threads().notes(ident) == out["notes"]
    assert [t["id"] for t in Threads().turns(thread)] == [ident]
    for owner in ("", "A", "a b", "x" * 60, None):
        with pytest.raises(Refused):
            Threads().note(ident, owner, "x")
    with pytest.raises(Refused):
        Threads().note(ident, "voice", {"a": 1})
    with pytest.raises(NotFound):
        Threads().notes("ct-0000000000")


def test_a_turn_says_whether_it_was_spoken_and_what_failed(made):
    add(made, 1)
    made.store.patch_turn(
        made.store.thread()["turns"][-1]["id"],
        {"spoken": True, "error": {"code": "timeout", "message": "The model took too long."}},
    )
    (turn,) = Threads().turns(n=1)
    assert turn["spoken"] is True and turn["error"] == "timeout"


def test_a_plugin_can_ask_whether_the_thread_is_an_agent(made):
    assert Threads().promoted() is False
    promoted = {"ref": "box1/claude-000001", "sid": "000001", "at": "2030-03-17T12:00:00+00:00"}
    made.store.update_thread(lambda t: {**t, "promoted": promoted})
    assert Threads().promoted() is True
    made.store.update_thread(lambda t: {**t, "promoted": None})
    assert Threads().promoted() is False
