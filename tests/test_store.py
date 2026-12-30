from __future__ import annotations

import stat

import pytest
from orberad.kernel.errors import NotFound, Refused

from fleetfix import NOW, make_app
from orberad_concierge import store
from orberad_concierge.conf import Conf

TOKEN = "ghp_" + "A1b2C3d4E5" * 4


def turn(q="is the mirror open", answer="It is open. Bring a badge.", state="done", ident=None):
    return {
        "id": ident or store.new_turn_id(),
        "at": "2030-03-17T12:00:00+00:00",
        "q": q,
        "answer": answer,
        "state": state,
        "chips": {},
    }


@pytest.fixture
def made():
    return make_app()


def test_files_are_private(made):
    made.store.add_turn(turn())
    path = made.api.store("thread").path
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_new_topic_archives_and_starts_fresh(made):
    made.store.add_turn(turn("is the gate shut"))
    old = made.store.thread()["id"]
    new = made.store.new_topic()
    assert new["id"] != old and new["turns"] == []
    assert made.store.archives()[0] == {
        **made.store.archives()[0],
        "id": old,
        "title": "is the gate shut",
        "turns": 1,
    }
    assert made.store.archive(old)["turns"][0]["q"] == "is the gate shut"
    made.store.new_topic()  # an empty thread leaves no archive
    assert len(made.store.archives()) == 1


def test_new_topic_is_refused_while_a_question_runs(made):
    made.store.add_turn(turn(state="running"))
    with pytest.raises(Refused, match="one question at a time"):
        made.store.new_topic()


def test_old_turns_fold_into_the_summary_deterministically(made):
    for number in range(61):
        made.store.add_turn(turn(f"question {number}", "The bell rang once. Then it was quiet."))
    thread = made.store.thread()
    assert len(thread["turns"]) == 41 and thread["turns"][0]["seq"] == 21
    lines = thread["summary"].split("\n")
    assert len(lines) == 20 and lines[0] == "Q: question 0 → The bell rang once."
    for number in range(61, 400):
        made.store.add_turn(turn(f"question {number} " + "x" * 80))
    assert len(made.store.thread()["summary"]) <= store.SUMMARY_MAX


def test_archives_are_pruned_by_age_and_count(made):
    for _ in range(4):
        made.store.add_turn(turn())
        made.store.new_topic()
        made.api.clock.advance(60)
    made.store.prune(Conf(archive_max=2), made.api.clock.now())
    assert len(made.store.archives()) == 2
    made.store.prune(Conf(archive_days=1), made.api.clock.now() + 2 * 86400)
    assert made.store.archives() == []


def test_delete_one_or_all(made):
    for _ in range(3):
        made.store.add_turn(turn())
        made.store.new_topic()
    first = made.store.archives()[0]["id"]
    assert made.store.delete_archive(first) == 1
    assert made.store.delete_archive(None) == 2
    for bad in (first, "th-000000-abcdef", "../thread"):
        with pytest.raises(NotFound):
            made.store.delete_archive(bad)
    assert made.store.thread()["id"]


def test_notes_on_live_and_archived_turns(made):
    ident = made.store.add_turn(turn())["id"]
    made.store.note(ident, "voice", "spoken " + TOKEN)
    made.store.new_topic()
    out = made.store.note(ident, "escalate", "handed on")
    assert set(out["notes"]) == {"voice", "escalate"}
    assert TOKEN not in str(out)
    with pytest.raises(NotFound):
        made.store.note("ct-0000000000", "voice", "x")


def test_usage_keeps_fourteen_days(made):
    for day in range(1, 21):
        made.store.count(f"2030-03-{day:02}", turns=1, usd=0.5)
    made.store.count("2030-03-20", turns=1)
    assert made.store.usage("2030-03-20")["turns"] == 2
    assert made.store.usage("2030-03-01")["turns"] == 0
    assert len(made.api.store("usage").read()["days"]) == store.USAGE_DAYS
    assert made.store.usage("2030-03-07")["usd"] == 0.5


def test_question_and_answer_are_redacted_and_capped_on_store(made):
    ident = made.store.add_turn(turn("token " + TOKEN, "x", state="running"))["id"]
    made.store.patch_turn(ident, {"answer": TOKEN + " " + "y " * 15000, "state": "done"})
    text = made.api.store("thread").path.read_text()
    assert TOKEN not in text
    assert len(made.store.turn(ident)["answer"]) == store.MAX_ANSWER
    assert made.api.clock.now() == NOW


def test_view_pages_backwards(made):
    for number in range(5):
        made.store.add_turn(turn(f"q{number}"))
    last = made.store.view(limit=2)
    assert [t["q"] for t in last["turns"]] == ["q3", "q4"] and last["more"]
    older = made.store.view(before=last["turns"][0]["seq"], limit=20)
    assert [t["q"] for t in older["turns"]] == ["q0", "q1", "q2"] and not older["more"]
