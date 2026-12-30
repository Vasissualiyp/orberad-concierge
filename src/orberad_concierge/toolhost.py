"""The server side of the per-turn relay: a private directory, a unix socket and a one-turn key.

The directory has two parts: ``work``, where the engine runs and which holds nothing of the
relay, and beside it ``relay`` with the socket and the key.

The key is 32 random bytes in a 0600 file, compared in constant time, and dead when the turn
ends: the file and the socket are removed and the key is forgotten. Processes of the same user
can read it while the turn runs; what they gain is the turn's read tools and proposals that a
person still has to confirm.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import secrets
import shutil
import socket
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from orberad.kernel import log

from . import enginetools

LINE_MAX = 1024 * 1024
SOCKET_PATH_MAX = 100  # the system's limit for a unix socket's path is a little above
CONNECT_TIMEOUT_S = 30.0
OVER = enginetools.OVER
RELAY = Path(__file__).resolve().parent / "toolserver.py"
_log = log.get("concierge")


def _error(text: str) -> bytes:
    return json.dumps({"error": text}).encode() + b"\n"


class ToolHost:
    def __init__(self, tools: Any) -> None:
        self._tools = tools
        self._key: str | None = None
        self._socket: socket.socket | None = None
        self._root = ""
        self.workdir = ""
        self.argv: list[str] = []
        self.env: dict[str, str] = {}

    def __enter__(self) -> ToolHost:
        self._root = tempfile.mkdtemp(prefix="orberad-cc-")
        if len(os.path.join(self._root, "relay", "t.sock")) > SOCKET_PATH_MAX:
            os.rmdir(self._root)
            self._root = tempfile.mkdtemp(prefix="orberad-cc-", dir="/tmp")
        self.workdir = os.path.join(self._root, "work")
        try:
            self._open()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def _open(self) -> None:
        self._key = secrets.token_hex(32)
        relay = os.path.join(self._root, "relay")
        os.mkdir(relay, 0o700)
        os.mkdir(self.workdir, 0o700)
        key_file = os.path.join(relay, "key")
        with os.fdopen(os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
            out.write(self._key)
        os.mkdir(os.path.join(self.workdir, "config"), 0o700)
        path = os.path.join(relay, "t.sock")
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._socket.bind(path)
        os.chmod(path, 0o600)
        self._socket.listen(4)
        self.argv = [sys.executable, "-I", str(RELAY)]
        self.env = {"ORBERAD_CC_SOCKET": path, "ORBERAD_CC_KEY_FILE": key_file}
        threading.Thread(target=self._accept, args=(self._socket,), daemon=True).start()

    def __exit__(self, *exc: object) -> None:
        self._key = None
        if self._socket is not None:
            with contextlib.suppress(OSError):
                self._socket.shutdown(socket.SHUT_RDWR)  # wakes the accept thread
            self._socket.close()
            self._socket = None
        shutil.rmtree(self._root, ignore_errors=True)

    def _accept(self, server: socket.socket) -> None:
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection: socket.socket) -> None:
        try:
            with connection, connection.makefile("rb") as stream:
                connection.settimeout(CONNECT_TIMEOUT_S)
                while True:
                    line = stream.readline(LINE_MAX + 1)
                    if not line:
                        return
                    answer = self.handle(line)
                    connection.sendall(answer)
                    if len(line) > LINE_MAX or answer == _error(OVER):
                        return
        except OSError:
            return

    def handle(self, line: bytes) -> bytes:
        """One request line to one answer line."""
        if len(line) > LINE_MAX:
            return _error("too large")
        try:
            request = json.loads(line)
            given = str(request["key"]).encode()
        except (ValueError, KeyError, TypeError):
            return _error(OVER)
        key = self._key
        if key is None or not hmac.compare_digest(given, key.encode()):
            return _error(OVER)
        method = request.get("method")
        if method == "tools/list":
            return json.dumps({"tools": enginetools.TOOLS}).encode() + b"\n"
        params = request.get("params")
        if method != "tools/call" or not isinstance(params, dict):
            return _error("unknown method")
        arguments = params.get("arguments")
        result = self._tools.call(
            str(params.get("name")), arguments if isinstance(arguments, dict) else {}
        )
        return json.dumps(result).encode() + b"\n"
