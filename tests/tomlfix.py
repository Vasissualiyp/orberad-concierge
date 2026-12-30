"""Writing a config.toml for a test server."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def _toml_key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    raise TypeError(f"cannot write {type(value).__name__} to TOML")


def _toml_table(lines: list[str], data: Mapping[str, Any], prefix: tuple[str, ...]) -> None:
    scalars: list[tuple[str, Any]] = []
    tables: list[tuple[str, Mapping[str, Any]]] = []
    arrays: list[tuple[str, list[Mapping[str, Any]]]] = []
    for key, value in data.items():
        if isinstance(value, Mapping):
            tables.append((str(key), value))
        elif (
            isinstance(value, (list, tuple))
            and value
            and all(isinstance(item, Mapping) for item in value)
        ):
            arrays.append((str(key), list(value)))
        else:
            scalars.append((str(key), value))
    if prefix:
        lines.append("[" + ".".join(_toml_key(part) for part in prefix) + "]")
    for key, value in scalars:
        lines.append(f"{_toml_key(key)} = {_toml_value(value)}")
    for key, value in tables:
        lines.append("")
        _toml_table(lines, value, (*prefix, key))
    for key, items in arrays:
        name = ".".join(_toml_key(part) for part in (*prefix, key))
        for item in items:
            lines.append("")
            lines.append(f"[[{name}]]")
            for field, value in item.items():
                lines.append(f"{_toml_key(str(field))} = {_toml_value(value)}")


def write_config(home: Path, data: Mapping[str, Any]) -> None:
    lines: list[str] = []
    _toml_table(lines, data, ())
    text = "\n".join(lines).lstrip("\n")
    path = home / "config" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + ("\n" if text else ""), encoding="utf-8")
