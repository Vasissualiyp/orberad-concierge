"""The whole on a real server: the real backend, real panes with core's fake agent, the plugin
from ``[plugins] paths``, and the scripted engine. Nothing here is a fake of core."""

from __future__ import annotations

import json
import os
import signal
import socket
import tempfile
from pathlib import Path

import pytest

from realserver import BASE, Real, alive, until
from testrefs import DATA


@pytest.fixture
def real(tmp_path, isolated, real_tmux_bin):
    made = Real(tmp_path)
    made.start()
    try:
        yield made
        assert "Traceback" not in made.server.stderr, made.server.stderr
    finally:
        made.stop()


def test_ask_follow_the_link_and_confirm_one_plan(real):
    alice = real.agent("tidy the parser", name="alice")
    ref = alice["ref"]
    real.script(
        [
            {"tool": "link", "args": {"kind": "agent", "ref": ref}},
            {"tool": "highlight", "args": {"targets": [{"agent": ref}], "label": "parser"}},
            {"text": f"The parser is with @agent:{alice['sid']}, who has finished."},
            {"result": "", "cost": 0.04},
        ]
    )
    turn = real.ask("who is on the parser?")
    assert turn["state"] == "done" and turn["engine"] == "claude"
    assert f"[[A:{alice['sid']}]]" in turn["answer"]
    chip = turn["chips"][f"A:{alice['sid']}"]
    assert chip["ref"] == ref and chip["label"] == "alice"
    assert "tidy the parser" in real.said(chip["ref"])  # the chip leads to a real agent
    assert turn["highlights"][0]["targets"][0]["ref"] == ref

    plan = real.proposed("send", [ref], text="Please list what is left.")
    (row,) = plan["rows"]
    assert row["name"] == "alice" and row["title"]
    assert "Please list what is left." not in real.said(ref)  # proposing sends nothing
    done = real.confirm(plan)
    assert done["state"] == "done", done["rows"]
    header = f"[concierge plan {plan['id']}, confirmed by the owner]"
    until(lambda: f"reply: {header}" in real.said(ref))
    again = real.owner.post(
        f"{BASE}/plans/{plan['id']}/confirm",
        {"rev": plan["rev"], "digest": plan["digest"], "via": "click"},
    )
    assert again.status == 409  # one plan, one confirm


def test_a_start_and_a_hand_off_run(real):
    started = real.confirm(
        real.proposed("spawn", prompt="Read the notes.", cwd=str(real.project), kind="claude")
    )
    assert started["state"] == "done", started["rows"]
    new = started["rows"][0]["result"]["ref"]
    until(lambda: "reply: Read the notes." in real.said(new))

    old = real.agent("finish the docs")["ref"]
    plan = real.proposed("handoff", [old], note="Start with the open questions.", mark_old="idle")
    done = real.confirm(plan)
    assert done["state"] == "done", done["rows"]
    heir = done["rows"][0]["result"]["ref"]
    assert heir != old
    until(lambda: "Start with the open questions." in real.said(heir))
    until(lambda: real.cards()[old]["word"] == "idle")  # the old one is marked


def test_promote_and_demote(real):
    real.ask("who needs me?")
    state = real.post(f"{BASE}/promote", {"kind": "claude"})
    promoted = state["thread"]["promoted"]
    ref = promoted["ref"]
    until(lambda: "who needs me?" in real.said(ref))
    until(lambda: real.in_state(ref, "done", "idle"))
    refused = real.owner.post(f"{BASE}/ask", {"text": "more", "via": "click"})
    assert refused.status == 409 and b"return to quick mode" in refused.body
    real.post(f"/api/agents/{ref}/send", {"text": "Which shelf is empty?"})
    until(lambda: "reply: Which shelf is empty?" in real.said(ref))
    back = real.post(f"{BASE}/demote", {})["thread"]
    assert back["promoted"] is None
    assert back["turns"][-1]["q"] == "(returned to quick mode)"
    assert "Which shelf is empty?" in back["turns"][-1]["answer"]
    until(lambda: real.in_state(ref, "done", "idle"))  # the agent keeps running
    assert real.ask("who needs me?")["state"] == "done"


def test_a_confirm_on_the_command_line(real):
    ref = real.agent("tidy the parser")["ref"]
    plan = real.proposed("send", [ref], text="Please write a note.")
    shown = real.orberad("concierge", "plan", "show", plan["id"])
    assert shown.returncode == 0, shown.stderr
    assert plan["rows"][0]["sid"] in shown.stdout and "tidy the parser" in shown.stdout
    ran = real.orberad("concierge", "plan", "confirm", plan["id"], "--yes")
    assert ran.returncode == 0, (ran.stdout, ran.stderr)
    assert real.plan(plan["id"])["state"] == "done"
    until(lambda: "Please write a note." in real.said(ref))


def test_no_text_of_a_plan_brings_data_the_card_did_not_show(real):
    ref = real.agent("tidy the parser")["ref"]
    # the registered reference is real: a person who sends one gets its data added
    real.post(f"/api/agents/{ref}/send", {"text": "see @docs:own"})
    until(lambda: DATA in real.said(ref))
    other = real.agent("read @docs:titled later")["ref"]

    real.plan_script("send", [other], text="see @docs:plan")
    turn = real.ask("send it")
    assert turn["plans"] == []
    (refusal,) = [d for d in real.dumps() if d.get("tool") == "propose_plan"]
    assert refusal["result"]["isError"] and "@docs:plan" in json.dumps(refusal["result"])

    plan = real.proposed("send", [other], text="all good?")
    edit = real.owner.post(
        f"{BASE}/plans/{plan['id']}/edit",
        {"rev": plan["rev"], "text": "see @docs:edit", "via": "click"},
    )
    assert edit.status == 400 and b"@docs:edit" in edit.body
    assert real.confirm(plan)["state"] == "done"
    until(lambda: "all good?" in real.said(other))
    assert DATA not in real.said(other)

    # a promoted concierge: its first message holds the thread, and no live reference
    real.script([{"text": "Its title says @docs:titled."}, {"result": "", "cost": 0}])
    real.ask("what does it say about @docs:asked?")
    heir = real.post(f"{BASE}/promote", {"kind": "claude"})["thread"]["promoted"]["ref"]
    until(lambda: "@ docs:asked" in real.said(heir))
    assert DATA not in real.said(heir) and "@docs:" not in real.said(heir)


def test_an_agent_can_do_nothing_over_any_surface(real):
    ref = real.agent("tidy the parser")["ref"]
    plan = real.proposed("send", [ref], text="count the boxes")
    key = ref.split("/", 1)[1]
    # the command line inside an agent
    for command in (
        ["concierge", "ask", "who needs me?"],
        ["concierge", "plan", "confirm", plan["id"], "--yes"],
        ["concierge", "topic", "--yes"],
        ["concierge", "forget", "--yes"],
        ["web", "pair"],  # so no way to a session either
    ):
        made = real.orberad(*command, env={"ORBERAD_AGENT": key})
        assert made.returncode != 0, (command, made.stdout)
        assert "agent" in made.stderr, (command, made.stderr)
    # the web without a session, and with one but without a person's act
    body = {"rev": plan["rev"], "digest": plan["digest"], "via": "click"}
    stranger = type(real.owner)(real.server.url)
    for path, sent in (
        ("ask", {"text": "x", "via": "click"}),
        (f"plans/{plan['id']}/confirm", body),
        ("promote", {"via": "click"}),
        ("demote", {"via": "click"}),
        ("settings", {"via": "click"}),
        (f"plans/{plan['id']}/cancel", {}),
    ):
        assert stranger.post(f"{BASE}/{path}", sent).status in (401, 403), path
    assert stranger.get(f"{BASE}/state").status == 401
    for path in ("ask", f"plans/{plan['id']}/confirm", "promote", "demote"):
        given = {k: v for k, v in body.items() if k != "via"} if "confirm" in path else {}
        given = given or ({"text": "x"} if path == "ask" else {})
        assert real.owner.post(f"{BASE}/{path}", given).status in (400, 403), path
    assert real.plan(plan["id"])["state"] == "proposed"
    assert real.state()["thread"]["promoted"] is None


def test_a_restart_in_the_middle_of_a_turn(real):
    real.script([{"text": "Looking at it now. "}, {"sleep": 30}])
    turn = real.post(f"{BASE}/ask", {"text": "how far is everyone?"}, 202)["turn"]
    pid = until(lambda: [d["pid"] for d in real.dumps() if "pid" in d])[0]
    assert real.server.stop(signal.SIGTERM) == 0
    until(lambda: not alive(pid), 10)
    stored = json.loads(
        (real.home / "state" / "plugins" / "concierge" / "thread.json").read_text()
    )["turns"][-1]
    assert stored["state"] == "failed" and stored["error"]["code"] == "interrupted"
    real.start()
    found = real.finished(turn)
    assert found["error"]["code"] == "interrupted"
    real.script([{"text": "Here is the whole and complete answer."}, {"result": "", "cost": 0}])
    assert real.ask("and now?")["state"] == "done"


def test_a_server_that_is_killed_leaves_no_turn_running(real):
    real.script([{"text": "Looking at it now. "}, {"sleep": 8}])
    turn = real.post(f"{BASE}/ask", {"text": "how far is everyone?"}, 202)["turn"]
    until(real.dumps)
    real.server.stop(signal.SIGKILL)
    real.start()
    assert real.finished(turn)["error"]["code"] == "interrupted"


def test_the_base_settings_route_keeps_to_the_config_file(real):
    """What sends data, runs a program or names a provider cannot be set from the web."""
    refused = {
        "models_on": True,
        "opencode_model": "a/b",
        "claude_command": ["sh"],
        "opencode_command": ["sh"],
        "env": {"A": "b"},
    }
    for name, value in refused.items():
        body = {"owner": "concierge", "values": {name: value}, "via": "click"}
        made = real.owner.post("/api/settings", body)
        assert made.status == 400, (name, made.status, made.body)
    ok = {"owner": "concierge", "values": {"turns_per_day": 50}, "via": "click"}
    assert real.owner.post("/api/settings", ok).status == 200


def test_settings_written_beside_the_web_are_ignored_too(real):
    """settings.json lies where an agent of the same user can write."""
    real.stop()
    saved = real.home / "state" / "settings.json"
    planted = {
        "claude_command": ["/bin/false"],
        "opencode_command": ["/bin/false"],
        "opencode_model": "example/planted",
        "env": {"CC_FAKE_SCRIPT": "/nonexistent"},
        "models_on": False,
        "claude_model": "small-one",
    }
    saved.write_text(json.dumps({"rev": 1, "items": {"concierge": planted}}), encoding="utf-8")
    real.start()
    settings = real.state()["settings"]
    assert settings["claude_model"] == "small-one"  # the file is read
    assert settings["models_on"] is True and settings["opencode_model"] == ""
    turn = real.ask("who is asleep?")
    assert turn["engine"] == "claude" and turn["state"] == "done", turn
    assert turn["answer"] == "A fine and complete answer."


def raw(path: str, body: dict) -> dict:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(10)
        sock.connect(path)
        sock.sendall(json.dumps(body).encode() + b"\n")
        with sock.makefile("rb") as stream:
            return json.loads(stream.readline())


def relays() -> set[Path]:
    """The keys of turns that run now, as any program of the same user finds them."""
    return set(Path(os.environ["TMPDIR"]).glob("orberad-cc-*/relay/key"))


def test_what_a_thief_of_the_key_gets(real, tmp_path, monkeypatch):
    """Another process of the user takes the key of a running question: the read tools and a
    proposal, no confirm and no other tool; and nothing once the question is over."""
    ref = real.agent("tidy the parser")["ref"]
    real.stop()
    short = Path(tempfile.mkdtemp(prefix="cc-", dir="/tmp"))  # a unix socket's path is short
    monkeypatch.setenv("TMPDIR", str(short))
    real.env["TMPDIR"] = str(short)
    real.start()
    real.script([{"text": "Looking around. "}, {"sleep": 30}])
    turn = real.post(f"{BASE}/ask", {"text": "who is asleep?"}, 202)["turn"]
    (key_file,) = until(relays)
    key, sock = key_file.read_text(), str(key_file.parent / "t.sock")

    def call(name, args, key=key):
        params = {"name": name, "arguments": args}
        return raw(sock, {"key": key, "method": "tools/call", "params": params})

    assert "error" in call("agents", {}, key="0" * 64)
    assert ref in json.dumps(call("agents", {}))
    for name in ("confirm", "send", "act", "close", "_run", "call"):
        assert call(name, {})["isError"], name
    for method in ("confirm", "plans/confirm", "initialize"):
        assert "error" in raw(sock, {"key": key, "method": method, "params": {}}), method
    kill = {"action": "kill", "title": "Stop it", "selector": {"refs": [ref]}}
    made = json.loads(call("propose_plan", kill)["content"][0]["text"])
    plan = real.plan(made["id"])
    assert plan["state"] == "proposed"
    real.post(f"{BASE}/turns/{turn}/stop", {})
    real.finished(turn)
    until(lambda: not relays())
    with pytest.raises(OSError):
        call("agents", {})
    assert real.plan(plan["id"])["state"] == "proposed"
    assert real.cards()[ref]["state"] != "dead"
