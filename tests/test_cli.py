from __future__ import annotations

import io
import json
import os
import threading

import pytest
from agentctl_core import builtin
from agentctl_core.agents import rails
from agentctl_core.cli import main
from agentctl_core.kernel import config
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.paths import Paths

from actl_concierge import app, cli, contributor, turnrun
from engineapp import Scripted


@pytest.fixture
def made(tmp_path, monkeypatch):
    """A scripted app as the booted one; the tests stand in for a person at a terminal."""
    scripted = Scripted(tmp_path, models_on=False)
    app.set_app(scripted.app)
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    yield scripted
    app.set_app(None)


def run(*argv):
    parser = main.argparse.ArgumentParser(exit_on_error=True)
    cli.Command.configure(parser)
    args = parser.parse_args([a for a in argv if a != "--json"])
    args.json = "--json" in argv
    out = io.StringIO()
    return cli.Command.run(args, out), out.getvalue()


def test_ask_prints_the_answer_and_the_banner(made, capsys):
    code, out = run("ask", "who", "needs", "me")
    assert code == 0 and "need you" in out and "[[" not in out
    assert "→ highlighted: " in out
    assert turnrun.MODEL_OFF in capsys.readouterr().err
    assert made.dumps() == []
    code, out = run("ask", "who needs me", "--json")
    assert json.loads(out)["state"] == "done"


def test_thread_text_and_limit(made):
    assert "no questions yet" in run("thread")[1]
    run("ask", "where is the adapter")
    run("ask", "where is the cable")
    code, out = run("thread", "--limit", "1")
    assert code == 0 and "Q: where is the cable" in out and "where is the adapter\nA:" not in out
    assert out.startswith("thread th-") and "[offline]" in out
    view = json.loads(run("thread", "--json")[1])
    assert [t["q"] for t in view["turns"]] == ["where is the adapter", "where is the cable"]


def test_topic_and_forget_need_yes(made, capsys):
    run("ask", "hello")
    assert run("topic")[0] == 2 and "pass --yes" in capsys.readouterr().err
    code, out = run("topic", "--yes")
    assert code == 0 and "no questions yet" in out
    assert run("forget")[0] == 2
    assert json.loads(run("forget", "--yes", "--json")[1]) == {"deleted": 1}


def test_an_agent_may_read_but_not_ask_or_delete(made, monkeypatch):
    monkeypatch.setenv("ACTL_AGENT", "x")
    for argv in (("ask", "q"), ("topic", "--yes"), ("forget", "--yes")):
        with pytest.raises(Exception) as error:
            run(*argv)
        assert error.value.code == "inside_agent"
    assert run("thread")[0] == 0
    assert made.app.store.thread()["turns"] == []


def test_a_forced_engine_must_be_usable(made):
    for engine, code in (("nothing", "bad_request"), ("claude", "unsupported")):
        with pytest.raises(Exception) as error:
            run("ask", "q", "--engine", engine)
        assert error.value.code == code
    assert run("ask", "q", "--engine", "offline")[0] == 0
    assert made.dumps() == []


def test_ctrl_c_stops_and_exits_130(tmp_path, monkeypatch, made):
    scripted = Scripted(tmp_path)
    scripted.script([{"text": "half"}, {"sleep": 30}])
    app.set_app(scripted.app)
    real_join, pressed = threading.Thread.join, []

    def join(thread, timeout=None):
        if timeout is None and not pressed and thread._target == scripted.app.book._run:
            pressed.append(True)
            raise KeyboardInterrupt
        real_join(thread, timeout)

    monkeypatch.setattr(threading.Thread, "join", join)
    code, _ = run("ask", "slow")
    assert code == 130 and pressed
    assert scripted.app.store.thread()["turns"][0]["state"] == "stopped"


def test_ask_through_the_dispatcher_of_the_base(isolated, monkeypatch, capsys):
    """A booted command line with the real backend: offline answer, banner on stderr, exit 0."""
    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    paths = Paths.from_env()
    settings = config.load(paths)
    found = builtin.contributors(config=settings, env=dict(os.environ))
    booted = boot([*found, contributor], paths=paths, config=settings, surface="cli")
    out = io.StringIO()
    try:
        code = main.run(["concierge", "ask", "who", "needs", "me"], booted, out, io.StringIO())
    finally:
        app.set_app(None)
    assert code == 0 and "0 agents" in out.getvalue()
    assert turnrun.MODEL_OFF in capsys.readouterr().err
