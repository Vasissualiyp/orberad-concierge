"""An app over the fake fleet whose engines are the scripted fake, and helpers to read what the
fake saw."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from fleetfix import FakeBackend, make_app

FAKE = str(Path(__file__).resolve().parent / "fakeengine.py")


class Scripted:
    """``app`` with model use on; ``script(steps)`` sets what the fake does next."""

    def __init__(self, tmp_path: Path, settings: dict | None = None, **plugin: Any) -> None:
        self.script_file = tmp_path / "script.json"
        self.dump_file = tmp_path / "dump.jsonl"
        env = {"CC_FAKE_SCRIPT": str(self.script_file), "CC_FAKE_DUMP": str(self.dump_file)}
        command = [sys.executable, FAKE]
        config = {
            "models_on": True,
            "claude_command": command,
            "opencode_command": command,
            "opencode_model": "example/small",
            "env": env,
            **plugin,
        }
        self.backend = FakeBackend()
        self.app = make_app(
            backend=self.backend,
            settings={"timezone": "UTC", **(settings or {})},
            config={"plugins": {"concierge": config}},
        )
        self.script([{"text": "A fine and complete answer."}, {"result": "", "cost": 0.04}])

    def script(self, steps: Any) -> None:
        self.script_file.write_text(json.dumps(steps), encoding="utf-8")

    def dumps(self) -> list[dict]:
        if not self.dump_file.exists():
            return []
        lines = self.dump_file.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    def runs(self) -> list[str]:
        return [d["run"] for d in self.dumps() if "run" in d]

    def ask(self, text: str, **kwargs: Any) -> dict:
        return self.app.book.ask(text, via="click", wait=True, **kwargs)

    def events(self, turn: dict) -> list[tuple[str, dict]]:
        return [(type, data) for _, type, data in self.app.book.ring(turn["id"]).since(0)]
