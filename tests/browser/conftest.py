"""Browser pages over a real `actl web serve --fixture` with the plugin (the test contributor).
Every page's console must stay clean. Pictures go to `tests/browser/shots/`."""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api")

from agentctl_core.auth.pairing import Pairing
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import browser
from agentctl_core.testing.web import ServerProcess, pair
from agentctl_core.web.cmd import new_pairing

from tomlfix import write_config

REPO = Path(__file__).resolve().parents[2]
SHOTS = Path(__file__).resolve().parent / "shots"
FAKE = str(REPO / "tests" / "fakeengine.py")
# what the browser says about a request that the test makes fail on purpose
REFUSED = r"Failed to load resource"


class App:
    def __init__(self, server: ServerProcess, home: Path, script: Path) -> None:
        self.server, self.home, self.script_file = server, home, script
        self.watches: list[Any] = []

    def script(self, steps: Any) -> None:
        self.script_file.write_text(json.dumps(steps), encoding="utf-8")

    def link(self, role: str = "owner") -> str:
        pairing = Pairing(Paths.from_env({"ACTL_HOME": str(self.home)}))
        return new_pairing(pairing, self.server.url.rstrip("/"), name="", role=role)["link"]

    def url(self, path: str) -> str:
        return self.server.url.rstrip("/") + path

    @contextmanager
    def page(self, size=browser.DESKTOP, theme="light", link=None, allow=(), **options):
        with browser.browser_page("chromium", size, theme, **options) as page:
            watch = browser.watch_console(page)
            for pattern in allow:
                watch.allow(pattern)
            self.watches.append(watch)
            browser.paired_page(self.server, page, link or self.link())
            yield page
            browser.assert_clean(watch)

    def open(self, page, phone: bool = False):
        """The concierge: its dock, or on a phone its page. Returns the view."""
        if phone:
            page.goto(self.url("/app/dock/concierge"))
        else:
            page.locator(".dock-tab[data-dock=concierge]").click()
        view = page.locator(".cc-view")
        view.locator(".cc-ta").wait_for()
        view.locator(".cc-eng").filter(has_text=re.compile(r"\w")).wait_for()
        return view

    def shot(self, page, name: str) -> None:
        SHOTS.mkdir(exist_ok=True)
        page.evaluate("() => document.fonts.ready")
        page.wait_for_timeout(250)
        page.screenshot(path=SHOTS / f"{name}.png")


@pytest.fixture(scope="module")
def one_browser():
    with browser.shared_browsers():
        yield


def serve(tmp_path: Path, plugin: dict[str, Any], extra: tuple = ()) -> Iterator[App]:
    home = tmp_path / "actl"
    script = tmp_path / "script.json"
    script.write_text("[]", encoding="utf-8")
    settings = {"timezone": "UTC", **plugin}
    if plugin.get("models_on"):
        command = [sys.executable, FAKE]
        env = {"CC_FAKE_SCRIPT": str(script)}
        settings.update(claude_command=command, opencode_command=command, env=env)
    hosts = [{"name": "box2", "mode": "off"}]  # listed for the commands, never reached
    write_config(home, {"hosts": hosts, "plugins": {"concierge": settings}})
    environment = {
        "ACTL_HOME": str(home),
        "ACTL_HOST_NAME": "box1",
        "ACTL_CONTRIB": ",".join(("actl_concierge:contributor", *extra)),
        "PYTHONPATH": os.pathsep.join((str(REPO / "src"), str(REPO / "tests"))),
    }
    with ServerProcess("--fixture", env=environment) as server:
        server.session = pair(server.url, server.pair_link)
        yield App(server, home, script)
        assert "Traceback" not in server.stderr, server.stderr


@pytest.fixture
def app(tmp_path: Path) -> Iterator[App]:
    """Model use off: answers come from the fixture fleet's records."""
    yield from serve(tmp_path, {})


@pytest.fixture
def scripted(tmp_path: Path) -> Iterator[App]:
    """Model use on, with the scripted stand-in for the engine."""
    yield from serve(tmp_path, {"models_on": True, "engine_order": ["claude"]})


@pytest.fixture
def seamed(tmp_path: Path) -> Iterator[App]:
    """A second plugin adds its controls through the concierge's points."""
    yield from serve(tmp_path, {}, extra=("seamcontrib:contributor",))
