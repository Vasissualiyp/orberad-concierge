"""The relay an engine starts as its MCP server: MCP over stdio on one side, the turn's unix
socket on the other.

A standalone script (``python -I toolserver.py``) with the standard library only. It knows no
tool: it lists and calls what the process that runs the turn offers, with the turn's key, read
from a file for every call. The socket's and the key file's paths come in the environment.
"""

from __future__ import annotations

import json
import os
import socket
import sys

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_VERSION = "2025-06-18"
ANSWER_MAX = 4 * 1024 * 1024
TIMEOUT_S = 120.0


def ask(method: str, params: dict | None = None) -> dict:
    """One request over the socket; {"error": text} when the turn cannot be reached."""
    try:
        with open(os.environ["ORBERAD_CC_KEY_FILE"], encoding="ascii") as handle:
            key = handle.read().strip()
        request = {"key": key, "method": method}
        if params is not None:
            request["params"] = params
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(TIMEOUT_S)
            sock.connect(os.environ["ORBERAD_CC_SOCKET"])
            sock.sendall(json.dumps(request).encode() + b"\n")
            with sock.makefile("rb") as stream:
                line = stream.readline(ANSWER_MAX)
        answer = json.loads(line)
        if not isinstance(answer, dict):
            raise ValueError("not an answer")
        return answer
    except (OSError, ValueError, KeyError):
        return {"error": "this concierge turn is over"}


def _result(method: str, params: dict) -> dict:
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {
            "protocolVersion": asked if asked in VERSIONS else DEFAULT_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "concierge", "version": "1"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        answer = ask(method)
        if "error" in answer:
            raise LookupError(answer["error"])
        return answer
    if method == "tools/call":
        answer = ask(method, params)
        if "error" in answer:
            text = [{"type": "text", "text": str(answer["error"])}]
            return {"content": text, "isError": True}
        return answer
    raise NotImplementedError(method)


def reply(line: str) -> dict | None:
    """The answer to one JSON-RPC line; None for a notification."""
    try:
        message = json.loads(line)
        method = message["method"]
    except (ValueError, KeyError, TypeError):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32700, "message": "parse error"},
        }
    if "id" not in message or str(method).startswith("notifications/"):
        return None
    out = {"jsonrpc": "2.0", "id": message["id"]}
    params = message.get("params")
    try:
        out["result"] = _result(method, params if isinstance(params, dict) else {})
    except LookupError as error:
        out["error"] = {"code": -32000, "message": str(error)}
    except NotImplementedError:
        out["error"] = {"code": -32601, "message": "method not found"}
    return out


def main() -> int:
    for line in sys.stdin:
        if not line.strip():
            continue
        answer = reply(line)
        if answer is not None:
            sys.stdout.write(json.dumps(answer) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
