"""A small neutral fleet and fake backend for the tests (``fakebackend``, ``fleetdata``), and
``make_app`` to build the plugin's handle over them.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agentctl_core.kernel import log as klog
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import (
    Actor,
)

from fakebackend import FakeBackend
from fleetdata import HOSTILE, NOW, SECRET_PROMPT

__all__ = ["HOSTILE", "NOW", "SECRET_PROMPT", "FakeBackend", "make_app"]


class _Settings:
    """A tiny read-only settings view with ``get(name, default)``."""

    def __init__(self, values: Mapping[str, Any] | None = None) -> None:
        self._values = dict(values or {})

    def get(self, name: str, default: Any = None) -> Any:
        return copy.deepcopy(self._values.get(name, default))

    def section(self, dotted: str) -> Mapping[str, Any]:
        value = self._values.get(dotted, {})
        return value if isinstance(value, dict) else {}


class _Services:
    """Only the backend service is provided in a test app."""

    def __init__(self, backend: Any | None) -> None:
        self._backend = backend

    def get(self, name: str, spec: str = "", default: Any = None) -> Any:
        del spec
        if name == "core.backend":
            return self._backend
        return default


class _Booted:
    def __init__(
        self,
        config: Mapping[str, Any],
        backend: Any | None,
        paths: Paths,
        clock: Any,
    ) -> None:
        self.config = Config(dict(config or {}))
        self.services = _Services(backend)
        self.paths = paths
        self.clock = clock


class _Api:
    def __init__(
        self,
        *,
        paths: Paths,
        settings: Mapping[str, Any] | None,
        clock: Any,
        actor: Actor,
    ) -> None:
        self.paths = paths
        self.settings = _Settings(settings)
        self.clock = clock
        self.actor = actor
        self.owner = "concierge"
        self.log = klog.get("concierge")
        self._state_dir = paths.plugin_state_dir / "concierge"

    def store(self, name: str) -> JsonStore:
        return JsonStore(self._state_dir / f"{name}.json")

    def journal(self) -> Journal:
        return Journal(self.paths.journal_dir)


def make_app(
    tmp_path: Path | None = None,
    backend: Any | None = None,
    settings: Mapping[str, Any] | None = None,
    config: Mapping[str, Any] | None = None,
    clock: Any | None = None,
) -> Any:
    """Build an ``App`` over a fake api and booted object for tests."""
    del tmp_path
    from actl_concierge.app import App

    paths = Paths.from_env()
    tick = clock or FakeClock(NOW)
    api = _Api(paths=paths, settings=settings, clock=tick, actor=Actor("plugin:concierge"))
    return App(api=api, booted=_Booted(config or {}, backend, paths, tick))
