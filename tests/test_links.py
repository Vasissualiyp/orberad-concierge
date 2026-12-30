from __future__ import annotations

from datetime import UTC, datetime

import pytest
from orberad.kernel.errors import Refused

from fleetfix import NOW, FakeBackend, make_app
from orberad_concierge import links
from orberad_concierge.fleet import FleetReader

AT = datetime.fromtimestamp(NOW, UTC)
ALICE = "box1/claude-a1b2c3d4e5f6"
TOKEN = "ghp_" + "A1b2C3d4E5" * 4
SINCE, UNTIL = "2030-03-17T13:00:00+00:00", "2030-03-17T15:00:00+00:00"


@pytest.fixture
def reader():
    return FleetReader(make_app(backend=FakeBackend()).booted)


def link(reader, **args):
    return links.link(args, reader, AT)


def test_each_kind_makes_a_chip(reader):
    assert link(reader, kind="agent", ref="a1b2c") == {
        "kind": "agent",
        "ref": ALICE,
        "sid": "a1b2c",
        "label": "alice",
    }
    assert link(reader, kind="group", id="Docs")["id"] == "g-docs"
    assert link(reader, kind="settings")["kind"] == "settings"
    chip = link(reader, kind="timeline", since=SINCE, until=UNTIL, scope="group:docs")
    assert chip["scope"] == "group:g-docs" and chip["label"]
    assert link(reader, kind="timeline", since=SINCE, until=UNTIL)["scope"] is None
    assert link(reader, kind="timeline", since=SINCE, until=UNTIL, scope="alice")["scope"] == ALICE


@pytest.mark.parametrize(
    "args,field",
    [
        ({"kind": "shell"}, "kind"),
        ({"kind": "agent", "ref": "nobody"}, "ref"),
        ({"kind": "agent", "ref": "../../etc"}, "ref"),
        ({"kind": "group", "id": "g-nowhere"}, "id"),
        ({"kind": "timeline", "since": SINCE}, "since"),
        ({"kind": "timeline", "since": "2030-03-17T13:00:00", "until": UNTIL}, "offset"),
        ({"kind": "timeline", "since": "garbage+00:00", "until": UNTIL}, "since"),
        ({"kind": "timeline", "since": UNTIL, "until": SINCE}, "since"),
        ({"kind": "timeline", "since": SINCE, "until": UNTIL, "scope": "group:x"}, "id"),
        ({"kind": "timeline", "since": SINCE, "until": UNTIL, "scope": 3}, "scope"),
    ],
)
def test_a_target_outside_the_vocabulary_is_refused(reader, args, field):
    with pytest.raises(Refused, match=field):
        links.link(args, reader, AT)


def test_labels_are_redacted_and_capped(reader):
    chip = link(reader, kind="agent", ref="alice", label="see\n" + TOKEN + " x" * 100)
    assert TOKEN not in chip["label"] and len(chip["label"]) <= 60 and "\n" not in chip["label"]


def test_highlight_drops_unknown_targets_and_downgrades(reader):
    out = links.highlight(
        {"targets": [{"agent": "alice"}, {"group": "docs"}, {"agent": "ghost"}, "x"]},
        reader,
        downgrade=True,
    )
    assert [t["kind"] for t in out["targets"]] == ["agent", "group"]
    assert out["strength"] == "candidate" and out["mode"] == "replace"
    assert out["unknown"] == ["ghost", "?"]
    label = links.highlight(
        {"targets": [{"agent": "alice"}], "label": TOKEN}, reader, downgrade=False
    )["label"]
    assert TOKEN not in label


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"targets": []},
        {"targets": [{"agent": "a1b2c"}] * 31},
        {"targets": [{"agent": "ghost"}]},
        {"targets": [{"agent": "alice"}], "mode": "toggle"},
        {"targets": [{"agent": "alice"}], "strength": "certain"},
    ],
)
def test_bad_highlights_are_refused(reader, args):
    with pytest.raises(Refused):
        links.highlight(args, reader, downgrade=False)


def test_stray_double_bracket_tokens_never_reach_the_owner():
    chips = {"L1": {"label": "x"}}
    text = "a [[highlight]] b [[link]] c [[propose_plan]] d [[L1]] e [[L9]]"
    assert links.strip_stray_tokens(text, chips) == "a  b  c  d [[L1]] e "
    assert links.strip_stray_tokens("x [[highlight]] highlight(a) [[L2]]") == "x  highlight(a) "
    assert "[[" not in links.strip_stray_tokens("[[[[x]]L9]]")


def test_finalize_converts_mentions_and_keeps_only_used_chips(reader):
    chips = {"L1": {"kind": "settings", "label": "s"}, "L2": {"kind": "settings", "label": "t"}}
    text, used = links.finalize(
        'see [[L1]], @agent:a1b2c, @group:"docs" and @group:demo-project. [[L9]] [[foo]] '
        "@agent:ffffff @group:nowhere\x00\x1b",
        chips,
        reader,
    )
    assert text == (
        "see [[L1]], [[A:a1b2c]], [[G:g-docs]] and [[G:g-demo-project]].   "
        "@agent:ffffff @group:nowhere"
    )
    assert set(used) == {"L1", "A:a1b2c", "G:g-docs", "G:g-demo-project"}
    assert used["A:a1b2c"]["ref"] == ALICE


def test_finalize_resolves_a_token_the_model_wrote_itself(reader):
    text, used = links.finalize("[[A:a1b2c]] [[G:g-docs]] [[A:eeeeee]]", {}, reader)
    assert text == "[[A:a1b2c]] [[G:g-docs]] " and set(used) == {"A:a1b2c", "G:g-docs"}


def test_finalize_redacts_and_caps_without_cutting_a_token(reader):
    text, _ = links.finalize("x" * 19995 + " [[A:a1b2c]]", {}, reader)
    assert len(text) <= links.ANSWER_MAX and "[[" not in text
    assert TOKEN not in links.finalize(TOKEN, {}, reader)[0]


def test_plain_names_the_chips():
    assert links.plain("ask [[A:a1b2c]] now", {"A:a1b2c": {"label": "alice"}}) == "ask [alice] now"


def test_has_substance():
    assert not links.has_substance(
        "The highlight shows both of them: @agent:c1d2e3 and @agent:c4d5e6."
    )
    assert not links.has_substance(
        "The highlight is on @agent:c1d2e3 now, press its button to open the chat. [[highlight]]"
    )
    assert links.has_substance(
        "@agent:c1d2e3 has rerun every check on the branch and stopped for lunch."
    )


def test_thin():
    assert links.thin("") and links.thin("[[A:a1b2c]] [[L1]]")
    assert links.thin("Highlighted: @agent:c1d2e3 and @agent:c4d5e6, both in your list.")
    assert not links.thin("Nobody needs you right now.")
