"""``actl concierge``: ask about the fleet, read the thread, start a new topic, forget the
archives; ``plan`` is in ``cliplan``. An agent may only read."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from typing import Any, TextIO

from agentctl_core.agents import rails
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor

from . import app, engines, links, routes_turns

EXIT_USAGE = 2
EXIT_STOPPED = 130
THREAD_LIMIT = 20


def person() -> Actor:
    """The owner at this command line; an agent is refused."""
    actor = rails.cli_actor()
    if actor.agent is not None:
        raise Refused(
            "inside_agent", "the concierge is the owner's; agents use the concierge_* tools"
        )
    return actor


def _forced(handle: Any, ident: str) -> str:
    """An engine asked for by name must exist and be usable now."""
    engine = engines.registry(handle.booted).get(ident)
    if engine is None:
        raise Refused("bad_request", f"there is no engine {ident}")
    conf = handle.conf()
    why = engine.available(conf)
    if why is None and ident != "offline" and not conf.models_on:
        why = "model use is off (models_on in the config file)"
    if why is not None:
        raise Refused("unsupported", why)
    return ident


def _ask(args: argparse.Namespace, out: TextIO, handle: Any) -> int:
    person()
    engine = _forced(handle, args.engine) if args.engine else None
    turn = handle.book.ask(" ".join(args.text), via="cli", wait=True, engine=engine)
    if args.json:
        print(json.dumps(turn), file=out)
    else:
        _print_answer(turn, out, handle)
    for line in (turn["banner"], (turn["error"] or {}).get("message")):
        if line:
            print(line, file=sys.stderr)
    return {"done": 0, "stopped": EXIT_STOPPED}.get(turn["state"], 1)


def _print_answer(turn: dict, out: TextIO, handle: Any) -> None:
    print(links.plain(turn["answer"], turn["chips"]) or "Stopped.", file=out)
    marked = [
        t.get("sid") or t.get("name") for h in turn["highlights"] for t in h.get("targets", [])
    ]
    if marked:
        print("→ highlighted: " + ", ".join(dict.fromkeys(marked)), file=out)
    for plan_id in turn["plans"]:
        try:
            title = handle.plans.get(plan_id)["title"]
        except Exception:
            title = ""
        print(f"plan {plan_id}: {title} (actl concierge plan show {plan_id})", file=out)


def thread_text(view: dict) -> str:
    started = view["started"]
    lines = [f"thread {view['id']} - {view['title'] or '(new)'} (started {started})"]
    if view["summary"]:
        lines.append(f"earlier: {view['summary']}")
    if not view["turns"]:
        lines.append("no questions yet")
    for turn in view["turns"]:
        at = datetime.fromisoformat(turn["at"]).strftime("%Y-%m-%d %H:%M")
        engine = turn["engine"] + (f"/{turn['model']}" if turn["model"] else "")
        cost = "" if turn["cost_usd"] is None else f", ${turn['cost_usd']:.2f}"
        lines.append(f"#{turn['seq']} {at} [{engine}{cost}] {turn['state']}")
        lines.append(f"Q: {turn['q']}")
        lines.append(f"A: {links.plain(turn['answer'], turn['chips'])}")
        if turn["plans"]:
            lines.append("plans: " + ", ".join(turn["plans"]))
        if turn["error"]:
            lines.append(f"error: {turn['error']['message']}")
    return "\n".join(lines)


def _thread(args: argparse.Namespace, out: TextIO, handle: Any) -> int:
    handle.book.recover()
    view = handle.store.view(limit=args.limit)
    print(json.dumps(view) if args.json else thread_text(view), file=out)
    return 0


def _confirmed(args: argparse.Namespace, what: str) -> bool:
    if not args.yes:
        print(f"{what}: pass --yes", file=sys.stderr)
    return args.yes


def _topic(args: argparse.Namespace, out: TextIO, handle: Any) -> int:
    person()
    if not _confirmed(args, "a new topic archives the current thread"):
        return EXIT_USAGE
    handle.store.new_topic()
    handle.store.prune(handle.conf(), handle.api.clock.now())
    view = routes_turns.state_of(handle)["thread"]
    print(json.dumps(view) if args.json else thread_text(view), file=out)
    return 0


def _forget(args: argparse.Namespace, out: TextIO, handle: Any) -> int:
    person()
    if not _confirmed(args, "this deletes every earlier conversation"):
        return EXIT_USAGE
    count = handle.store.delete_archive(None)
    text = json.dumps({"deleted": count}) if args.json else f"deleted {count}"
    print(text, file=out)
    return 0


COMMANDS = {"ask": _ask, "thread": _thread, "topic": _topic, "forget": _forget}


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="action", metavar="ACTION", required=True)
        ask = sub.add_parser("ask", help="ask about the fleet")
        ask.add_argument("text", nargs="+", metavar="TEXT")
        ask.add_argument("--engine", metavar="ID", help="claude, opencode or offline")
        thread = sub.add_parser("thread", help="the current thread")
        thread.add_argument("--limit", type=int, default=THREAD_LIMIT)
        for name, help in (("topic", "start a new topic"), ("forget", "delete the archives")):
            sub.add_parser(name, help=help).add_argument("--yes", action="store_true")
        from . import cliplan  # it imports this module

        cliplan.configure(sub)

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        if args.action == "plan":
            from . import cliplan

            return cliplan.run(args, out)
        return COMMANDS[args.action](args, out, app.get())
