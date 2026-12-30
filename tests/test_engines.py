from __future__ import annotations

import json
import os
import sys
import threading
import time
from dataclasses import replace

import pytest

from conftest import REPO
from engineapp import FAKE
from orberad_concierge import engines
from orberad_concierge.engines import claude, opencode, proc
from orberad_concierge.engines.claude import ClaudeEngine
from orberad_concierge.engines.opencode import OpencodeEngine

RELAY = {"tool_argv": [sys.executable, "-I", "relay.py"], "tool_env": {"ORBERAD_CC_SOCKET": "s"}}


class Sink:
    def __init__(self):
        self.text, self.tools = "", []

    def delta(self, text):
        self.text += text

    def tool(self, call_id, name, state, ok=None):
        self.tools.append((call_id, name, state, ok))


def spec(tmp_path, steps=None, **kwargs):
    env = {"CC_FAKE_DUMP": str(tmp_path / "dump")}
    if steps is not None:
        script = tmp_path / "script.json"
        script.write_text(json.dumps(steps))
        env["CC_FAKE_SCRIPT"] = str(script)
    values = {
        "system": "SYS",
        "prompt": "the quiet question",
        "model": "",
        "workdir": str(tmp_path),
        "env": proc.scrubbed_env(env),
        "timeout_s": 20,
        "budget_usd": 0.5,
        "max_tool_calls": 24,
        "command": (sys.executable, FAKE),
        **RELAY,
    }
    return engines.EngineSpec(**{**values, **kwargs})


def run(engine, made, stop=None):
    sink = Sink()
    return engine.run(made, sink, stop or threading.Event()), sink


def dumped(tmp_path):
    lines = (tmp_path / "dump").read_text().splitlines()
    return [json.loads(line) for line in lines]


def parsed(module, lines, **kwargs):
    stream = engines.Stream(Sink(), **kwargs)
    for line in lines:
        module.parse_line(line if isinstance(line, str) else json.dumps(line), stream)
    return stream


def event(**inner):
    return {"type": "stream_event", "event": inner}


def delta(text):
    return event(type="content_block_delta", delta={"type": "text_delta", "text": text})


def test_claude_argv_is_strict_and_has_no_prompt(tmp_path):
    argv = ClaudeEngine().argv(spec(tmp_path, model="small", command=("claude",)))
    assert argv[0] == "claude" and "the quiet question" not in " ".join(argv)
    for flag in (
        "--strict-mcp-config",
        "--include-partial-messages",
        "--no-session-persistence",
        "--disable-slash-commands",
        "stream-json",
    ):
        assert flag in argv
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--allowedTools") + 1] == "mcp__concierge__*"
    assert argv[argv.index("--model") + 1] == "small"
    assert argv[argv.index("--max-budget-usd") + 1] == "0.50"
    assert argv[argv.index("--append-system-prompt") + 1] == "SYS"
    server = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]["concierge"]
    assert server["command"] == sys.executable and server["env"] == {"ORBERAD_CC_SOCKET": "s"}
    bare = ClaudeEngine().argv(spec(tmp_path, budget_usd=0))
    assert "--model" not in bare and "--max-budget-usd" not in bare


def test_opencode_argv_and_environment_deny_every_tool_but_the_relay(tmp_path):
    made = spec(tmp_path, model="example/small", command=("opencode",))
    engine = OpencodeEngine()
    argv = engine.argv(made)
    assert argv[:2] == ["opencode", "run"] and "--standalone" in argv
    assert argv[argv.index("--model") + 1] == "example/small"
    assert "the quiet question" not in " ".join(argv)
    assert "--archived" in argv
    env = engine.env(made)
    # nothing is read from a project or a directory above the working one
    assert env["OPENCODE_DISABLE_PROJECT_CONFIG"] == env["OPENCODE_DISABLE_CLAUDE_CODE"] == "1"
    assert env["XDG_CONFIG_HOME"] == str(tmp_path / "config") and env["PWD"] == str(tmp_path)
    config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert config["tools"] == {"*": False, "concierge_*": True}
    agent = config["agent"]["concierge"]
    assert agent["prompt"] == "SYS" and agent["tools"]["*"] is False
    assert agent["permission"] == {"*": "deny", "concierge_*": "allow"}
    assert config["mcp"]["concierge"]["environment"] == {"ORBERAD_CC_SOCKET": "s"}
    assert config["share"] == "disabled" and config["autoupdate"] is False


def test_scrubbed_env_drops_what_would_make_the_engine_an_agent(monkeypatch):
    for name in (
        "ORBERAD_AGENT",
        "ORBERAD_HOME",
        "TMUX",
        "TMUX_PANE",
        "ANTHROPIC_API_KEY",
        "SECRET",
    ):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("LANG", "C.UTF-8")
    env = proc.scrubbed_env({"MY_KEY": "k"})
    assert env["MY_KEY"] == "k" and env["LANG"] == "C.UTF-8" and env["PATH"]
    assert set(env) <= set(proc.SAFE_ENV) | {"MY_KEY"}


def test_claude_lines_deltas_tools_result_and_cost():
    use = {"type": "tool_use", "id": "t1", "name": "mcp__concierge__find"}
    st = parsed(
        claude,
        [
            "not json",
            {"type": "system", "session_id": "s"},
            delta("First the list. "),
            event(type="content_block_start", content_block=use),
            {"type": "assistant", "message": {"content": [use]}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "again"}]}},
            {
                "type": "user",
                "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]},
            },
            delta("Six."),
            {"type": "result", "result": "Six.", "total_cost_usd": 0.04, "subtype": "success"},
        ],
    )
    assert st.sink.tools == [("t1", "find", "start", None), ("t1", "", "end", True)]
    assert st.text == "First the list. Six." and st.final == "Six."
    assert st.cost == 0.04 and st.done and st.error is None


def test_claude_text_of_the_message_is_kept_when_no_delta_came():
    message = {"content": [{"type": "text", "text": "All in one piece."}]}
    st = parsed(claude, [{"type": "assistant", "message": message}])
    assert st.text == "All in one piece." and not st.done


@pytest.mark.parametrize(
    "line,error",
    [
        ({"type": "result", "is_error": True, "subtype": "error_max_budget_usd"}, "budget"),
        ({"type": "result", "is_error": True, "result": "Usage limit reached"}, "rate_limited"),
        ({"type": "result", "is_error": True, "result": "it fell over"}, "engine_failed"),
    ],
)
def test_claude_failures(line, error):
    assert parsed(claude, [line]).error == error


def test_opencode_lines_parts_grow_tools_cost_and_errors():
    def text(ident, value):
        return {"type": "text", "part": {"id": ident, "text": value}}

    def tool(status):
        part = {"id": "c1", "tool": "concierge_find", "state": {"status": status}}
        return {"type": "tool_use", "part": part}

    st = parsed(
        opencode,
        [
            text("a", "First "),
            text("a", "First the list."),
            tool("running"),
            tool("completed"),
            text("b", "Six are awake."),
            {"type": "step_finish", "part": {"cost": 0.01}},
            {"type": "step_finish", "part": {"cost": 0.02}},
        ],
    )
    assert st.sink.text == "First the list.\n\nSix are awake."
    assert st.sink.tools == [("c1", "find", "start", None), ("c1", "", "end", True)]
    assert st.cost == pytest.approx(0.03)
    bad = {"type": "error", "error": {"name": "APIError", "data": {"message": "429"}}}
    assert parsed(opencode, [bad]).error == "rate_limited"
    assert parsed(opencode, [{"type": "error", "error": {"name": "x"}}]).error == "engine_failed"


@pytest.mark.parametrize("engine", [ClaudeEngine(), OpencodeEngine()])
def test_the_question_reaches_the_program_on_stdin(tmp_path, engine):
    steps = [{"dump": True}, {"text": "ok then"}, {"result": "ok then", "cost": 0.1}]
    result, _ = run(engine, spec(tmp_path, steps, model="example/m"))
    assert result.error is None and result.text == "ok then" and result.cost_usd == 0.1
    seen = next(d for d in dumped(tmp_path) if "stdin" in d)
    assert seen["stdin"] == "the quiet question"
    assert "the quiet question" not in " ".join(seen["argv"])
    assert seen["cwd"] == str(tmp_path)


def test_no_closing_line_and_no_answer_are_failures(tmp_path):
    result, _ = run(ClaudeEngine(), spec(tmp_path, [{"text": "half"}]))
    assert result.error == "engine_failed" and result.text == "half"
    result, _ = run(OpencodeEngine(), spec(tmp_path, [], model="example/m"))
    assert result.error == "engine_failed"
    result, _ = run(ClaudeEngine(), spec(tmp_path, [{"exit": 3}]))
    assert result.error == "engine_failed"
    result, _ = run(ClaudeEngine(), spec(tmp_path, command=("/nonexistent/claude",)))
    assert result.error == "engine_failed"


def test_too_many_tool_calls_ends_the_process(tmp_path):
    message = {
        "type": "assistant",
        "message": {
            "content": [{"type": "tool_use", "id": f"t{i}", "name": "find"} for i in range(3)]
        },
    }
    script = tmp_path / "many.py"
    script.write_text(f"import time\nprint({json.dumps(message)!r}, flush=True)\ntime.sleep(30)\n")
    made = spec(tmp_path, command=(sys.executable, str(script)), max_tool_calls=2)
    started = time.monotonic()
    result, _ = run(ClaudeEngine(), made)
    assert result.error == "too_many_tools" and time.monotonic() - started < 10


def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_time_limit_ends_the_whole_group(tmp_path):
    script = tmp_path / "spawns.py"
    script.write_text(
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "print(child.pid, flush=True)\n"
        "time.sleep(30)\n"
    )
    seen = []
    code, _ = proc.run(
        [sys.executable, str(script)],
        stdin=b"",
        env=proc.scrubbed_env({}),
        cwd=str(tmp_path),
        timeout_s=1.5,
        stop=threading.Event(),
        on_line=lambda line: seen.append(int(line)) or True,
    )
    assert code is None and seen
    for _ in range(100):
        if gone(seen[0]):
            return
        time.sleep(0.05)
    pytest.fail("the child of the engine is still running")


def test_timeout_and_stop_are_named(tmp_path):
    steps = [{"text": "thinking"}, {"sleep": 30}]
    result, _ = run(ClaudeEngine(), spec(tmp_path, steps, timeout_s=1.5))
    assert result.error == "timeout" and result.text == "thinking"
    stop = threading.Event()
    threading.Timer(1.0, stop.set).start()
    result, _ = run(ClaudeEngine(), spec(tmp_path, steps), stop)
    assert result.error == "stopped" and result.text == "thinking"


def test_stop_before_the_process_exists_starts_nothing(tmp_path):
    stop = threading.Event()
    stop.set()
    result, _ = run(ClaudeEngine(), spec(tmp_path, []), stop)
    assert result.error == "stopped" and not (tmp_path / "dump").exists()


def test_availability(tmp_path):
    from orberad_concierge.conf import Conf

    missing = Conf(claude_command=("/no/such",), opencode_command=("/no/such",))
    assert ClaudeEngine().available(missing) == "claude is not installed"
    assert OpencodeEngine().available(missing) == "opencode is not installed"
    here = Conf(claude_command=(sys.executable,), opencode_command=(sys.executable,))
    assert ClaudeEngine().available(here) is None
    assert "opencode_model in config.toml" in OpencodeEngine().available(here)
    assert OpencodeEngine().available(replace(here, opencode_model="example/m")) is None


def test_the_registry_checks_what_others_contribute():
    for engine in engines.builtin():
        engines._check(engine, "concierge")
    for bad in (type("E", (), {"id": "X", "label": "x"})(), type("E", (), {"id": "ok"})()):
        with pytest.raises(ValueError):
            engines._check(bad, "other")
    assert REPO.exists()
