"""Who still runs a turn or a plan: the runner holds a lock on a file of its own until the
outcome is stored. The system frees the lock when the process goes, however it goes, so "nobody
holds it" means that the work has ended, for the web server and the command line alike.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import time
from pathlib import Path
from typing import Any

from agentctl_core.kernel.store import ensure_dir

WAIT_S = 0.2


def _path(api: Any, name: str) -> Path:
    return Path(api.paths.plugin_state_dir) / "concierge" / "run" / f"{name}.lock"


class Lock:
    """Held from :func:`hold` to :meth:`release`."""

    def __init__(self, path: Path, fd: int) -> None:
        self._path, self._fd = path, fd

    def release(self) -> None:
        if self._fd < 0:
            return
        with contextlib.suppress(OSError):
            self._path.unlink()  # before unlocking: an absent file is a free one
        os.close(self._fd)
        self._fd = -1


def _try(path: Path) -> Lock | None:
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if os.path.samestat(os.fstat(fd), os.stat(path)):
            return Lock(path, fd)
    except OSError:  # locked by another, or removed since it was opened
        pass
    os.close(fd)
    return None


def hold(api: Any, name: str) -> Lock | None:
    """The lock of ``name``, or None when someone else holds it. It is tried for a moment: a
    reader that asks :func:`held` has the lock too, for as long as that takes."""
    path = _path(api, name)
    ensure_dir(path.parent)
    deadline = time.monotonic() + WAIT_S
    while (lock := _try(path)) is None and time.monotonic() < deadline:
        time.sleep(0.005)
    return lock


def held(api: Any, name: str) -> bool:
    try:
        fd = os.open(_path(api, name), os.O_RDWR)
    except FileNotFoundError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)  # two readers are not in each other's way
    except OSError:
        return True
    finally:
        os.close(fd)  # also frees the lock this took
    return False
