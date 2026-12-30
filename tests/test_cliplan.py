from __future__ import annotations

import io
import json

import pytest
from agentctl_core.agents import rails
from agentctl_core.cli import main
from agentctl_core.kernel.errors import Refused

from actl_concierge import app, cli, cliplan
from planapp import ALICE, HERON, LYNX, Planned


@pytest.fixture
def made(monkeypatch):
    planned = Planned()
    app.set_app(planned.app)
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    yield planned
    app.set_app(None)


def run(*argv):
    parser = main.argparse.ArgumentParser(exit_on_error=True)
    cli.Command.configure(parser)
    args = parser.parse_args([a for a in argv if a != "--json"])
    args.json = "--json" in argv
    out = io.StringIO()
    return cli.Command.run(args, out), out.getvalue()


def terminal(monkeypatch, on, answer=""):
    asked = []
    monkeypatch.setattr(cliplan, "_terminal", lambda: on)
    monkeypatch.setattr("builtins.input", lambda text="": asked.append(text) or answer)
    return asked


def state(made, plan):
    return made.app.plans.get(plan["id"])["state"]


def send(made, text="status?"):
    return made.propose("send", [ALICE], params={"text": text})


def test_show(made):
    plan = send(made)
    code, out = run("plan", "show", plan["id"])
    assert code == 0 and plan["id"] in out and plan["digest"] in out
    assert json.loads(run("plan", "show", plan["id"], "--json")[1])["id"] == plan["id"]


def test_confirm_inside_an_agent_is_refused(made, monkeypatch):
    plan = send(made)
    terminal(monkeypatch, True, "yes")
    monkeypatch.setenv("ACTL_AGENT", "x")
    with pytest.raises(Refused) as error:
        run("plan", "confirm", plan["id"], "--yes")
    assert error.value.code == "inside_agent"
    assert state(made, plan) == "proposed" and made.writes() == []


def test_a_process_under_a_harness_is_an_agent_too(made, monkeypatch):
    plan = send(made)
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: True)
    with pytest.raises(Refused, match="agents use"):
        run("plan", "confirm", plan["id"], "--yes")
    assert made.writes() == []


@pytest.mark.parametrize("kind", ["kill", "cleanup", "risky"])
def test_a_sensitive_plan_needs_a_terminal_even_with_yes(made, monkeypatch, kind):
    plan = {
        "kill": lambda: made.propose("kill", [ALICE]),
        "cleanup": lambda: made.propose("cleanup", [LYNX]),
        "risky": lambda: send(made, "push the new pages when they are checked"),
    }[kind]()
    terminal(monkeypatch, False)
    for argv in (("--yes",), ()):
        with pytest.raises(Refused) as error:
            run("plan", "confirm", plan["id"], *argv)
        assert error.value.code == "confirm_required"
    assert state(made, plan) == "proposed" and made.writes() == []


@pytest.mark.parametrize("answer", ["", "n", "y", "YES", "yes, go"])
def test_only_the_word_yes_confirms_a_sensitive_plan(made, monkeypatch, capsys, answer):
    plan = send(made, "push the new pages when they are checked")
    asked = terminal(monkeypatch, True, answer)
    code, out = run("plan", "confirm", plan["id"], "--yes")
    assert code == 1 and "cancelled" in capsys.readouterr().err
    assert asked == ["Type yes to Send to 1 agent: "]
    assert (
        "push the new pages when they are checked" in out and "risks: push" in out
    )  # shown before the question
    assert state(made, plan) == "proposed" and made.writes() == []


def test_yes_typed_runs_a_kill(made, monkeypatch):
    plan = made.propose("kill", [ALICE, HERON])
    terminal(monkeypatch, True, "yes")
    code, out = run("plan", "confirm", plan["id"])
    assert code == 0 and "STOPS 2 AGENTS" in out
    assert made.app.plans.get(plan["id"])["confirmed"]["via"] == "cli"
    assert all(c[1][3].surface == "cli" and c[1][3].human for c in made.writes())


def test_a_harmless_plan_asks_on_a_terminal(made, monkeypatch):
    plan = send(made)
    asked = terminal(monkeypatch, True, "n")
    assert run("plan", "confirm", plan["id"])[0] == 1 and state(made, plan) == "proposed"
    assert asked == ["Send to 1 agent? [y/N] "]
    terminal(monkeypatch, True, "y")
    assert run("plan", "confirm", plan["id"])[0] == 0 and state(made, plan) == "done"
    assert made.app.plans.get(plan["id"])["confirmed"]["via"] == "cli"


def test_without_a_terminal_a_harmless_plan_needs_yes(made, monkeypatch, capsys):
    plan = send(made)
    asked = terminal(monkeypatch, False)
    assert run("plan", "confirm", plan["id"])[0] == 2 and state(made, plan) == "proposed"
    assert "--yes" in capsys.readouterr().err
    code, out = run("plan", "confirm", plan["id"], "--yes", "--json")
    assert code == 0 and json.loads(out)["state"] == "done" and asked == []
    assert made.app.plans.get(plan["id"])["confirmed"]["via"] == "cli-yes"


def test_a_partial_run_exits_one_and_an_old_plan_is_refused(made, monkeypatch):
    plan = made.propose("send", [ALICE, HERON], params={"text": "hi"})
    made.backend.set_state(ALICE, "idle")
    terminal(monkeypatch, False)
    assert run("plan", "confirm", plan["id"], "--yes")[0] == 1
    with pytest.raises(Refused, match="partial"):
        run("plan", "confirm", plan["id"], "--yes")


def test_what_changed_after_the_print_is_not_run(made, monkeypatch):
    plan = send(made, "push the new pages when they are checked")

    def edit_then_yes(_text=""):
        made.app.plans.edit(plan["id"], rev=1, text="push the old pages too")
        return "yes"

    monkeypatch.setattr(cliplan, "_terminal", lambda: True)
    monkeypatch.setattr("builtins.input", edit_then_yes)
    with pytest.raises(Refused, match="changed meanwhile"):
        run("plan", "confirm", plan["id"])
    assert made.writes() == []
