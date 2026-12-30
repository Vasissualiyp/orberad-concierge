from __future__ import annotations

import contextlib
import json
import os
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from orberad_concierge import enginetools, toolhost
from orberad_concierge.toolhost import OVER, ToolHost


class Tools:
    def __init__(self):
        self.calls = []

    def call(self, name, args):
        self.calls.append((name, args))
        return {"content": [{"type": "text", "text": "ran " + name}], "isError": False}


class Relay:
    def __init__(self, host):
        self.process = subprocess.Popen(
            host.argv,
            env={**host.env, "PATH": os.environ["PATH"]},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def send(self, line):
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()

    def rpc(self, method, params=None, ident=1):
        message = {"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {}}
        self.send(json.dumps(message))
        return json.loads(self.process.stdout.readline())

    def close(self):
        self.process.stdin.close()
        assert self.process.wait(10) == 0
        self.process.stdout.close()


def request(host, **body):
    return json.loads(host.handle(json.dumps(body).encode()))


def test_the_relay_lists_and_calls_through_the_socket():
    tools = Tools()
    with ToolHost(tools) as host:
        assert host.argv[:2] == [sys.executable, "-I"]
        assert set(host.env) == {"ORBERAD_CC_SOCKET", "ORBERAD_CC_KEY_FILE"}
        relay = Relay(host)
        hello = relay.rpc("initialize", {"protocolVersion": "2025-11-25"})["result"]
        assert hello["protocolVersion"] == "2025-11-25"
        assert relay.rpc("initialize", {"protocolVersion": "x"})["result"]["protocolVersion"] == (
            "2025-06-18"
        )
        relay.send(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        listed = relay.rpc("tools/list", ident=7)
        assert listed["id"] == 7
        names = [t["name"] for t in listed["result"]["tools"]]
        assert names == [t["name"] for t in enginetools.TOOLS]
        called = relay.rpc("tools/call", {"name": "groups", "arguments": {}})["result"]
        assert called["content"][0]["text"] == "ran groups"
        assert relay.rpc("ping")["result"] == {}
        assert relay.rpc("resources/list")["error"]["code"] == -32601
        relay.send("not json")
        assert json.loads(relay.process.stdout.readline())["error"]["code"] == -32700
        relay.close()
    assert tools.calls == [("groups", {})]


def test_there_are_nine_tools_and_none_changes_an_agent():
    names = [t["name"] for t in enginetools.TOOLS]
    assert names == [
        "when",
        "activity",
        "find",
        "agents",
        "agent",
        "groups",
        "link",
        "highlight",
        "propose_plan",
    ]
    for tool in enginetools.TOOLS:
        assert tool["inputSchema"]["additionalProperties"] is False


def test_key_socket_and_directory_are_private():
    with ToolHost(Tools()) as host:
        assert stat.S_IMODE(os.stat(host.workdir).st_mode) == 0o700
        for name in ("ORBERAD_CC_KEY_FILE", "ORBERAD_CC_SOCKET"):
            assert stat.S_IMODE(os.stat(host.env[name]).st_mode) == 0o600
        assert os.listdir(os.path.join(host.workdir, "config")) == []
        with open(host.env["ORBERAD_CC_KEY_FILE"]) as key_file:
            key = key_file.read()
        assert len(key) == 64 and key not in json.dumps(host.env) + " ".join(host.argv)


def test_a_wrong_key_is_refused():
    tools = Tools()
    with ToolHost(tools) as host:
        call = {"name": "groups", "arguments": {}}
        for key in ("0" * 64, "", "é", None):
            assert request(host, key=key, method="tools/call", params=call) == {"error": OVER}
        assert json.loads(host.handle(b"junk")) == {"error": OVER}
        assert json.loads(host.handle(b"[1]")) == {"error": OVER}
    assert tools.calls == []


def test_the_key_of_a_finished_turn_is_dead():
    tools = Tools()
    with ToolHost(tools) as host:
        with open(host.env["ORBERAD_CC_KEY_FILE"]) as key_file:
            key = key_file.read()
        relay = Relay(host)
        assert "result" in relay.rpc("tools/list")
    assert not os.path.exists(host.workdir)
    answer = request(host, key=key, method="tools/call", params={"name": "groups"})
    assert answer == {"error": OVER}
    assert relay.rpc("tools/list")["error"] == {"code": -32000, "message": OVER}
    refused = relay.rpc("tools/call", {"name": "groups", "arguments": {}})["result"]
    assert refused["isError"] and refused["content"][0]["text"] == OVER
    relay.close()
    assert tools.calls == []


def test_oversized_lines_and_unknown_methods():
    with ToolHost(Tools()) as host:
        with open(host.env["ORBERAD_CC_KEY_FILE"]) as key_file:
            key = key_file.read()
        assert request(host, key=key, method="shell") == {"error": "unknown method"}
        assert request(host, key=key, method="tools/call") == {"error": "unknown method"}
        big = b"x" * (2 * toolhost.LINE_MAX)
        assert json.loads(host.handle(big)) == {"error": "too large"}
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(10)
            sock.connect(host.env["ORBERAD_CC_SOCKET"])
            with contextlib.suppress(OSError):  # it may close before all of it is sent
                sock.sendall(big)
            with sock.makefile("rb") as stream, contextlib.suppress(ConnectionResetError):
                assert json.loads(stream.readline()) == {"error": "too large"}


@pytest.mark.parametrize("name", ["toolserver.py"])
def test_the_relay_imports_nothing_of_the_plugin(name):
    source = (toolhost.RELAY.parent / name).read_text()
    assert "orberad_concierge" not in source and "orberad" not in source
    assert "from ." not in source


def test_the_engines_directory_holds_nothing_of_the_relay():
    with toolhost.ToolHost(object()) as host:
        work = Path(host.workdir)
        key, sock = Path(host.env["ORBERAD_CC_KEY_FILE"]), Path(host.env["ORBERAD_CC_SOCKET"])
        assert sorted(p.name for p in work.iterdir()) == ["config"]
        assert not key.is_relative_to(work) and not sock.is_relative_to(work)
        assert key.parent == sock.parent and key.parent.parent == work.parent
        assert stat.S_IMODE(key.parent.stat().st_mode) == 0o700
    assert not work.parent.exists()
