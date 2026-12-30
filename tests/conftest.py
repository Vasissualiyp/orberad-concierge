"""Shared test fixtures: isolation, a fake fleet and a real fixture server.

Every test gets its own ACTL_HOME, HOME and XDG roots under ``tmp_path`` with ambient ACTL and
TMUX variables cleared. ``fleet`` is a fresh ``FakeBackend``; ``clock`` is a ``FakeClock``; and
``served`` starts the core web server with the fixture backend, the Concierge contributor and an
optional ``config.toml`` built from the indirect parametrisation.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest
from agentctl_core.agents import records
from agentctl_core.hosts import fleet as hosts_fleet
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.testing.web import ServerProcess

from fleetfix import FakeBackend
from tomlfix import write_config

REPO = Path(__file__).resolve().parent.parent
pytest_plugins = ["agentctl_core.testing.isolation"]


@pytest.fixture(autouse=True)
def turns_end(tmp_path):
    """A turn still writes for a moment after it reads as ended; let it, before the test's
    directory goes."""
    yield
    for thread in threading.enumerate():
        if thread.name.endswith("(_run)"):
            thread.join(timeout=10)


@pytest.fixture(autouse=True)
def fresh_core(isolated: Path) -> Iterator[None]:
    """Core keeps a context and a fleet cache per process: each test starts with none."""
    restore = records.use(None)
    hosts_fleet.forget()
    yield
    restore()
    hosts_fleet.forget()


@pytest.fixture
def fleet() -> FakeBackend:
    return FakeBackend()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(1_900_000_000.0)


@pytest.fixture
def served(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[ServerProcess]:
    data = getattr(request, "param", None)
    config = {} if data is None else data
    if not isinstance(config, Mapping):
        raise TypeError("served config must be a mapping")
    home = tmp_path / "actl"
    write_config(home, config)
    env = {
        "ACTL_HOME": str(home),
        "ACTL_CONTRIB": "actl_concierge:contributor",
        "PYTHONPATH": os.pathsep.join((str(REPO / "src"), str(REPO / "tests"))),
    }
    server = ServerProcess("--fixture", "--clock", "manual", env=env)
    try:
        yield server
    finally:
        server.stop()
