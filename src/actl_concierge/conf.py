"""The settings of ``[plugins.concierge]``: the schema core shows, and ``Conf``, what is in force.

Settings that name a program, its environment or a provider, and the switch that sends data to a
model, are read from the config files only (``x-file-only``); a saved value changes nothing. The
rest is read fresh: through the backend's ``settings()`` in a server (docs/interfaces.md, 11.4),
else from ``api.settings``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from datetime import tzinfo
from typing import Any

from agentctl_core.kernel import log
from agentctl_core.kernel.contrib import SettingsSchema

from . import when

_log = log.get("concierge")


def _rule(kind: str, default: Any, **extra: Any) -> dict[str, Any]:
    return {"type": kind, "default": default, **extra}


_STRINGS = {"items": {"type": "string"}}
_FILE_ONLY = {"x-file-only": True}

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "models_on": _rule("boolean", False, **_FILE_ONLY),
        "engine_order": _rule("array", ["claude", "opencode"], **_STRINGS),
        "claude_model": _rule("string", ""),
        "opencode_model": _rule("string", "", **_FILE_ONLY),
        "claude_command": _rule("array", [], **_STRINGS, **_FILE_ONLY),
        "opencode_command": _rule("array", [], **_STRINGS, **_FILE_ONLY),
        "turn_timeout_s": _rule("number", 180, minimum=20, maximum=900),
        "max_tool_calls": _rule("integer", 24, minimum=1, maximum=100),
        "budget_usd_turn": _rule("number", 0.5, minimum=0),
        "turns_per_day": _rule("integer", 200, minimum=1),
        "usd_per_day": _rule("number", 5, minimum=0),
        "plan_steps_per_day": _rule("integer", 300, minimum=0),
        "plan_starts_per_day": _rule("integer", 30, minimum=0),
        "tools_for_agents": _rule("boolean", False, **{"x-restart": True}),
        "timezone": _rule("string", ""),
        "archive_days": _rule("integer", 30, minimum=1),
        "archive_max": _rule("integer", 20, minimum=1),
        "promote_kind": _rule("string", "claude", enum=["claude", "opencode"]),
        "promote_model": _rule("string", ""),
    },
}

# Read from the config files only; ``env`` may hold provider keys and is in no schema.
FILE_ONLY = (*(n for n, r in SCHEMA["properties"].items() if r.get("x-file-only")), "env")
# What the concierge's own settings route may change.
EDITABLE = (
    "engine_order",
    "claude_model",
    "tools_for_agents",
    "timezone",
    "promote_kind",
    "promote_model",
)


def schemas() -> list[SettingsSchema]:
    return [SettingsSchema("concierge", "server", SCHEMA)]


def valid(name: str, value: Any) -> bool:
    """Whether ``value`` fits the schema's rule for ``name``."""
    rule = SCHEMA["properties"][name]
    kind = rule["type"]
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "string":
        return isinstance(value, str) and value in rule.get("enum", (value,))
    if kind == "array":
        return isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value)
    number = int if kind == "integer" else (int, float)
    if isinstance(value, bool) or not isinstance(value, number):
        return False
    return rule.get("minimum", value) <= value <= rule.get("maximum", value)


@dataclass(frozen=True)
class Conf:
    models_on: bool = False
    engine_order: tuple[str, ...] = ("claude", "opencode")
    claude_model: str = ""
    opencode_model: str = ""
    claude_command: tuple[str, ...] = ()
    opencode_command: tuple[str, ...] = ()
    turn_timeout_s: float = 180
    max_tool_calls: int = 24
    budget_usd_turn: float = 0.5
    turns_per_day: int = 200
    usd_per_day: float = 5
    plan_steps_per_day: int = 300
    plan_starts_per_day: int = 30
    tools_for_agents: bool = False
    timezone: str = ""
    archive_days: int = 30
    archive_max: int = 20
    promote_kind: str = "claude"
    promote_model: str = ""
    env: Mapping[str, str] = field(default_factory=dict)
    harness_claude: tuple[str, ...] = ("claude",)
    harness_opencode: tuple[str, ...] = ("opencode",)

    @classmethod
    def load(cls, api: Any, config: Any, backend: Any | None = None) -> Conf:
        saved = _saved(backend)
        out: dict[str, Any] = {}
        for item in fields(cls):
            name = item.name
            if name in FILE_ONLY:
                value = config.get(f"plugins.concierge.{name}", None)
            elif name in SCHEMA["properties"]:
                value = saved[name] if name in saved else api.settings.get(name, None)
            else:
                continue
            if value is None:
                continue
            if name == "env":
                ok = isinstance(value, Mapping) and all(isinstance(v, str) for v in value.values())
            else:
                ok = valid(name, value)
            if not ok:
                _log.warning("plugins.concierge.%s has a bad value; the default is used", name)
                continue
            out[name] = tuple(value) if isinstance(value, list) else value
        for engine in ("claude", "opencode"):
            command = config.get(f"harness.{engine}.command", None)
            if command:
                out[f"harness_{engine}"] = tuple(command)
        return cls(**out)

    def tz(self) -> tzinfo:
        try:
            return when.zone(self.timezone)
        except ValueError:
            _log.warning("unknown time zone %r; the system's is used", self.timezone)
            return when.zone("")

    def command(self, engine: str) -> list[str]:
        own = getattr(self, f"{engine}_command", ())
        return list(own or getattr(self, f"harness_{engine}", ()))


def _saved(backend: Any | None) -> Mapping[str, Any]:
    if backend is None:
        return {}
    try:
        return backend.settings()["values"].get("concierge", {})
    except Exception as error:
        _log.debug("no saved settings: %s", error)
        return {}
