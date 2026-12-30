"""Tokens that the server would replace with data: no text of a plan holds one."""

from __future__ import annotations

import pytest
from agentctl_core.kernel.errors import Refused

from actl_concierge import mentions, promote
from planapp import ALICE, Planned


@pytest.mark.parametrize(
    "text",
    ["see @docs:ab12", "@note:a/b.c, then", "(@x-y:1)", "a\n@secret-store:k"],
)
def test_a_token_of_another_prefix_is_found(text):
    assert mentions.found(text)
    assert mentions.found(mentions.defuse(text)) is None


@pytest.mark.parametrize(
    "text",
    ["ask @agent:a1b2c", "@group:docs", "alice@example.com:22", "@ docs:ab", "@docs: none", ""],
)
def test_what_the_server_leaves_alone_stays(text):
    assert mentions.found(text) is None and mentions.defuse(text) == text


@pytest.mark.parametrize(
    ("action", "params"),
    [
        ("send", {"text": "read @docs:ab12"}),
        ("handoff", {"note": "read @docs:ab12"}),
        ("spawn", {"prompt": "read @docs:ab12", "cwd": "/tmp"}),
    ],
)
def test_a_proposal_that_holds_one_is_refused(action, params):
    made = Planned()
    with pytest.raises(Refused) as error:
        made.propose(action, None if action == "spawn" else [ALICE], params=params)
    assert "@docs:ab12" in error.value.text and "Write out" in error.value.text


def test_an_edit_and_a_stored_plan_are_checked_again():
    made = Planned()
    plan = made.propose("send", [ALICE], params={"text": "status?"})
    with pytest.raises(Refused) as error:
        made.app.plans.edit(plan["id"], rev=1, text="and @docs:ab12")
    assert "@docs:ab12" in error.value.text
    made.app.plans.mutate(plan["id"], lambda p: p["params"].update(text="and @docs:ab12"))
    with pytest.raises(Refused):
        made.confirm(made.app.plans.get(plan["id"]))
    assert made.writes() == []


def test_the_prompt_of_a_promoted_agent_holds_no_token():
    thread = {"summary": "@docs:s1", "turns": [{"q": "@docs:q1", "answer": "@docs:a1"}]}
    text = promote.prompt_text(thread)
    assert "@ docs:q1" in text and mentions.found(text) is None
