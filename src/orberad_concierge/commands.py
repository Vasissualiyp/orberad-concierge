"""Copyable shell commands for a chip's menu.

Built on the server from the machine list and the agent's card, never from model text or from
any text of an agent but its directory. Every command is an argv list joined with
``shlex.join``; a remote command is ``shlex.join(argv)`` that becomes ONE argument of the outer
``ssh`` argv. Nothing here runs a process or touches the network.
"""

from __future__ import annotations

import re
import shlex
import unicodedata
from typing import Any

from orberad.hosts import inventory
from orberad.kernel.errors import NotFound, Refused

HOST_RE = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._-]{0,63}")  # a machine name (never starts '-')
# an ssh alias: never an option (no leading '-': -oProxyCommand=...)
ALIAS_RE = re.compile(r"[A-Za-z0-9._@][A-Za-z0-9._@-]{0,252}")
SID_RE = re.compile(r"[0-9a-f]{4,12}")  # a card's short id
PLACEHOLDER = "your message"


def _bad(text: str) -> Refused:
    return Refused("bad_request", text)


def _c(cid: str, label: str, argv: list[str], group: str) -> dict[str, str]:
    return {"id": cid, "label": label, "cmd": shlex.join(argv), "group": group}


def _plain(text: Any, limit: int = 1024) -> bool:
    """True for text that is safe as one argument: nothing invisible (newline, NUL, direction
    marks), bounded."""
    return (
        isinstance(text, str)
        and 0 < len(text) <= limit
        and not any(unicodedata.category(ch)[0] == "C" or ch in "\u2028\u2029" for ch in text)
    )


def _cwd(text: Any) -> bool:
    """An absolute directory (the card's own, already expanded) without control characters."""
    return _plain(text) and text.startswith("/")


def _alias(host: Any) -> str | None:
    if host is None or host.error:
        return None
    return host.ssh if ALIAS_RE.fullmatch(host.ssh or "") else None


def parse_target(target: Any) -> tuple[str, str]:
    """-> (kind, value). Closed forms only."""
    text = "target is agent:<ref> or host:<name>"
    if not isinstance(target, str) or len(target) > 300:
        raise _bad(text)
    kind, _, value = target.partition(":")
    if kind not in ("agent", "host") or not _plain(value, 200):
        raise _bad(text)
    return kind, value


class _World:
    """The machines: this one first, as core's inventory has them."""

    def __init__(self, reader: Any, config: Any) -> None:
        self.reader = reader
        listed = [h for h in inventory.hosts(config) if HOST_RE.fullmatch(h.name)]
        self.inventory = {h.name: h for h in listed}
        self.local = next((h.name for h in listed if h.local), None)
        self.names = list(self.inventory)

    def check_from(self, frm: Any) -> str:
        if frm in (None, ""):
            return "other"
        if frm == "other" or (isinstance(frm, str) and frm in self.inventory):
            return frm
        raise _bad("from is a listed machine or other")


def hosts(config: Any) -> list[str]:
    """The machines that commands can be for."""
    return _World(None, config).names


def menu(target: str, frm: str | None, reader: Any, config: Any) -> dict[str, Any]:
    """The rows for one chip: ``{kind, from, host, hosts, commands}``."""
    kind, value = parse_target(target)
    world = _World(reader, config)
    frm = world.check_from(frm)
    out = {"kind": kind, "from": frm, "host": None, "hosts": world.names, "commands": []}
    (_agent if kind == "agent" else _host)(value, frm, world, out)
    return out


def _agent(ref: str, frm: str, world: _World, out: dict) -> None:
    card = world.reader.card(ref)
    if card is None or not SID_RE.fullmatch(card.sid):
        raise NotFound("unknown agent")
    sid, live = card.sid, card.state != "dead"
    out["host"] = card.host if HOST_RE.fullmatch(card.host or "") else None
    rows = out["commands"]
    rows.append(_c("attach", "Attach", ["orberad", "attach", sid], "attach"))
    if live:
        rows.append(_c("peek", "Peek at the pane", ["orberad", "peek", sid, "-n", "80"], "inspect"))
    rows.append(_c("transcript", "Transcript", ["orberad", "transcript", sid], "inspect"))
    rows.append(_c("brief", "Brief", ["orberad", "brief", sid], "inspect"))
    if not live:
        return
    send = ["orberad", "send", sid, PLACEHOLDER]
    rows.append(_c("send", "Send a message", send, "shell"))
    if not card.sub:
        dry = ["orberad", "handoff", sid, "--dry-run"]
        rows.append(_c("handoff", "Hand off (dry run)", dry, "inspect"))
    if _cwd(card.cwd):
        _directory(card, frm, world, rows)


def _directory(card: Any, frm: str, world: _World, rows: list) -> None:
    cwd = card.cwd
    if frm == card.host:
        rows.append(_c("cd", "Go to its directory", ["cd", cwd], "shell"))
        argv = ["git", "-C", cwd, "status", "-sb"]
        rows.append(_c("git-status", "git status", argv, "shell"))
        return
    alias = _alias(world.inventory.get(card.host))
    if alias is None:
        return
    into = "cd " + shlex.quote(cwd) + ' && exec "$SHELL" -l'
    rows.append(_c("ssh-cwd", "ssh into its directory", ["ssh", "-t", alias, into], "shell"))
    status = shlex.join(["git", "-C", cwd, "status", "-sb"])
    rows.append(_c("git-status", "git status", ["ssh", alias, status], "shell"))


def _host(name: str, frm: str, world: _World, out: dict) -> None:
    listed = world.inventory.get(name)
    known = listed is not None or name in [h["name"] for h in world.reader.hosts()]
    if not known or not HOST_RE.fullmatch(name):
        raise NotFound("unknown machine")
    alias, local = _alias(listed), frm == name
    out["host"] = name
    rows = out["commands"]
    if alias and not local:
        rows.append(_c("ssh", "ssh", ["ssh", alias], "shell"))
    rows.append(_c("ls", "List its agents", ["orberad", "ls", "-a", "--host", name], "inspect"))
    if local:
        rows.append(_c("tmux-ls", "tmux sessions", ["tmux", "ls"], "inspect"))
    elif alias:
        remote = shlex.join(["tmux", "ls"])
        rows.append(_c("tmux-ls", "tmux sessions", ["ssh", alias, remote], "inspect"))
