"""A spoken question: marked as such, a short voice, and a catch-up without a model."""

from __future__ import annotations

import time

from engineapp import Scripted
from orberad_concierge import links, prompt
from orberad_concierge.engines import offline


def system_of(made) -> str:
    argv = next(d["argv"] for d in made.dumps() if "argv" in d)
    return argv[argv.index("--append-system-prompt") + 1]


DUMPED = [{"text": "A fine and complete answer."}, {"dump": True}, {"result": "", "cost": 0}]


def test_a_spoken_question_asks_the_model_for_a_short_answer(tmp_path):
    made = Scripted(tmp_path)
    made.script(DUMPED)
    turn = made.ask("what is the parser agent doing?", spoken=True)
    assert turn["spoken"] is True and turn["engine"] == "claude"
    assert system_of(made).endswith(prompt.VOICE)
    (announced,) = [data for type, data in made.events(turn) if type == "turn"]
    assert announced["spoken"] is True


def test_a_typed_question_does_not(tmp_path):
    made = Scripted(tmp_path)
    made.script(DUMPED)
    turn = made.ask("what happened since 1pm?")
    assert turn["spoken"] is False and turn["engine"] == "claude"
    assert "Voice mode" not in system_of(made)


def test_a_spoken_catch_up_is_answered_from_the_records(tmp_path):
    made = Scripted(tmp_path)
    turn = made.ask("what did I miss?", spoken=True)
    assert turn["engine"] == "offline" and turn["banner"] is None and turn["answer"]
    assert made.dumps() == [] and turn["plans"] == []
    again = made.app.book.retry(turn["id"], via="click")
    while made.app.store.turn(again["turn"])["state"] == "running":
        time.sleep(0.02)
    stored = made.app.store.turn(again["turn"])
    assert stored["spoken"] is True


def test_what_is_heard_first_is_who_needs_the_person(tmp_path):
    """Another plugin speaks the beginning, about 60 words: full sentences, needs first."""
    made = Scripted(tmp_path)
    for question in ("what did I miss?", "what needs me?", "what happened since 1pm?"):
        turn = made.ask(question, spoken=True)
        heard = links.plain(turn["answer"], turn["chips"]).split("\n")[0]
        assert heard.startswith("2 agents need you: [otter] and [wren]. [heron] has finished. ")
        assert heard.endswith("I cannot reach box3.") and len(heard.split()) <= 60
        assert not set("*#`→") & set(heard)
        assert "\n- " in turn["answer"]  # the records follow, for the screen
        typed = made.ask(question, engine="offline")
        assert "I cannot reach" not in typed["answer"]


def test_that_nobody_needs_the_person_is_said_once(tmp_path, monkeypatch):
    monkeypatch.setattr(offline, "NEEDS_STATES", frozenset())
    monkeypatch.setattr(offline.activity, "NEEDS_STATES", frozenset())
    made = Scripted(tmp_path)
    for question in ("what did I miss?", "what needs me?", "what happened since 1pm?"):
        spoken = made.ask(question, spoken=True)["answer"]
        assert spoken.startswith("Nobody needs you right now. ")
        assert spoken.count("Nobody needs you") == 1 and "\n- " in spoken
        typed = made.ask(question, engine="offline")["answer"]
        assert typed.count("Nobody needs you") == 1


def test_the_spoken_sentences():
    said = offline.spoken_text
    assert said([], [], []) == "Nobody needs you right now. Nothing happened in that time."
    assert said(["a1"], [("a1", "error")], []) == "@agent:a1 needs you."
    many = said([f"n{i}" for i in range(5)], [("w1", "working")], ["box1", "box2"])
    assert many == (
        "5 agents need you: @agent:n0, @agent:n1, @agent:n2 and 2 more. 1 agent is working. "
        "I cannot reach box1 and box2."
    )
    rows = [("d1", "done"), ("d2", "done"), ("w1", "working"), ("w2", "background")]
    assert said([], rows, []) == (
        "Nobody needs you right now. 2 agents have finished: @agent:d1 and @agent:d2. "
        "2 agents are working."
    )
