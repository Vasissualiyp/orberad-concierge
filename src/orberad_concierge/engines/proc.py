"""Running an engine's process: the question on stdin, its own process group, a scrubbed
environment, and a time limit and Stop that end the whole group."""

from __future__ import annotations

import atexit
import contextlib
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping

SAFE_ENV = (
    "HOME",
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "USER",
    "LOGNAME",
    "TZ",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "XDG_STATE_HOME",
    "SSL_CERT_FILE",
    "NIX_SSL_CERT_FILE",
)
GRACE_S = 2.0
STDERR_KEEP = 4096
_running: set[subprocess.Popen] = set()


def scrubbed_env(extra: Mapping[str, str]) -> dict[str, str]:
    """Only SAFE_ENV of this process, then ``extra``. Nothing that would make the engine look
    like an agent (no ORBERAD_*, no TMUX*)."""
    env = {name: os.environ[name] for name in SAFE_ENV if name in os.environ}
    env.update(extra)
    return env


def _signal(process: subprocess.Popen, number: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, number)


def stop_all() -> None:
    """End every engine of this process at once: the process itself is going."""
    for process in list(_running):
        _signal(process, signal.SIGKILL)


atexit.register(stop_all)


def _end(process: subprocess.Popen) -> None:
    """SIGTERM to the group, SIGKILL after the grace time."""
    _signal(process, signal.SIGTERM)
    deadline = time.monotonic() + GRACE_S
    while time.monotonic() < deadline and process.poll() is None:
        time.sleep(0.02)
    _signal(process, signal.SIGKILL)


def _feed(process: subprocess.Popen, data: bytes) -> None:
    try:
        process.stdin.write(data)
        process.stdin.close()
    except (OSError, ValueError):
        pass


def _drain(stream, tail: bytearray) -> None:
    for chunk in iter(lambda: stream.read1(4096), b""):
        tail.extend(chunk)
        del tail[:-STDERR_KEEP]


def run(
    argv: list[str],
    *,
    stdin: bytes,
    env: Mapping[str, str],
    cwd: str,
    timeout_s: float,
    stop: threading.Event,
    on_line: Callable[[str], bool],
) -> tuple[int | None, str]:
    """(exit code, or None when it was ended here; the end of stderr). ``on_line`` returns False
    to end early. Nothing is started when ``stop`` is already set. OSError when it cannot start."""
    if stop.is_set():
        return None, ""
    process = subprocess.Popen(  # noqa: S603 - argv from the config, no shell
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=dict(env),
        start_new_session=True,
    )
    _running.add(process)
    tail, finished, killed = bytearray(), threading.Event(), threading.Event()
    deadline = time.monotonic() + timeout_s

    def watch() -> None:
        exited = None
        while not finished.wait(0.05):
            if process.poll() is not None:
                exited = exited or time.monotonic()
            late = exited is not None and time.monotonic() - exited > GRACE_S
            if stop.is_set() or time.monotonic() > deadline or late:
                if exited is None:
                    killed.set()
                _end(process)  # also ends a child that holds the pipe open
                return

    threads = [
        threading.Thread(target=_feed, args=(process, stdin), daemon=True),
        threading.Thread(target=_drain, args=(process.stderr, tail), daemon=True),
        threading.Thread(target=watch, daemon=True),
    ]
    for thread in threads:
        thread.start()
    try:
        for raw in iter(process.stdout.readline, b""):
            if not on_line(raw.decode("utf-8", errors="replace")):
                killed.set()
                break
        while not killed.is_set() and process.poll() is None:
            if stop.is_set() or time.monotonic() > deadline:
                killed.set()
                break
            time.sleep(0.02)
    finally:
        finished.set()
        _end(process)  # nothing of the group outlives the question
        process.wait()
        for thread in threads:
            thread.join(GRACE_S)
        process.stdout.close()
        process.stderr.close()
        _running.discard(process)
    code = None if killed.is_set() else process.returncode
    return code, tail.decode("utf-8", errors="replace")
