"""The process-wide handle that the plugin's lazy handlers and services reach.

The contributor sets it in ``on_ready``; routes, tools and commands call :func:`get` to reach the
same API, booted services, stores and long-lived objects. Tests build the same object through
``tests.fleetfix.make_app``.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from typing import Any

from orberad.kernel.errors import OrberadError


@dataclass
class App:
    """Everything a handler needs: the contributor's Api and the booted services."""

    api: Any
    booted: Any

    def backend(self) -> Any | None:
        """The core backend service, or None in a light boot."""
        return self.booted.services.get("core.backend")

    @cached_property
    def reader(self) -> Any:
        from .fleet import FleetReader

        return FleetReader(self.booted)

    @cached_property
    def store(self) -> Any:
        from .store import Store

        return Store(self.api)

    @cached_property
    def book(self) -> Any:
        from .turns import TurnBook

        return TurnBook(self)

    @cached_property
    def plans(self) -> Any:
        from .plans import Plans

        return Plans(self)

    def conf(self) -> Any:
        from .conf import Conf

        return Conf.load(self.api, self.booted.config, self.backend())


_APP: App | None = None


def set_app(app: App | None) -> None:
    """Set (or clear) the process-wide handle."""
    global _APP  # noqa: PLW0603
    _APP = app


def shutdown() -> None:
    """The process stops; only what was made has something to end."""
    if _APP is not None and "book" in _APP.__dict__:
        _APP.book.shutdown()


def get() -> App:
    """The handle of the booted plugin; refuses before boot."""
    if _APP is None:
        raise OrberadError("concierge is not booted")
    return _APP
