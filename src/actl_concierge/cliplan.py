"""``actl concierge plan show ID`` and ``plan confirm ID``.

A confirm is a person's: never inside an agent. A plan that stops or removes agents, or whose
text is flagged, is confirmed on a terminal by typing ``yes``; ``--yes`` applies only to a
harmless one.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, TextIO

from agentctl_core.kernel.errors import Refused

from . import app, cli, planrun


def configure(sub: Any) -> None:
    plan = sub.add_parser("plan", help="show or confirm a proposed plan")
    actions = plan.add_subparsers(dest="plan_action", metavar="ACTION", required=True)
    actions.add_parser("show", help="the plan as text").add_argument("id", metavar="ID")
    confirm = actions.add_parser("confirm", help="run it, after you have read it")
    confirm.add_argument("id", metavar="ID")
    confirm.add_argument("--yes", action="store_true", help="do not ask (harmless plans only)")


def _terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _ask(question: str) -> str:
    try:
        return input(question).strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def _show(args: argparse.Namespace, out: TextIO, handle: Any) -> int:
    plan = handle.plans.get(args.id)
    print(json.dumps(plan) if args.json else handle.plans.text(plan), file=out)
    return 0


def _confirm(args: argparse.Namespace, out: TextIO, handle: Any) -> int:
    actor = cli.person()
    plan = handle.plans.get(args.id)
    # what is printed goes to stderr with --json, so that stdout holds the one object
    shown = sys.stderr if args.json else out
    print(handle.plans.text(plan), file=shown, flush=True)
    if plan["state"] != "proposed":
        raise Refused("stale", f"the plan is {plan['state']}")
    line = plan["confirm"]
    sensitive = line["danger"] or bool(line["risks"])
    via = "cli"
    if sensitive:
        if not _terminal():
            why = (
                "mentions: " + ", ".join(line["risks"])
                if line["risks"]
                else "stops or removes agents"
            )
            raise Refused(
                "confirm_required",
                f"this plan {why}: confirm it on a terminal (--yes is not enough)",
            )
        if _ask(f"Type yes to {line['label']}: ") != "yes":
            return _cancelled()
    elif args.yes:
        via = "cli-yes"
    elif not _terminal():
        print("confirm needs a terminal or --yes", file=sys.stderr)
        return cli.EXIT_USAGE
    elif _ask(f"{line['label']}? [y/N] ").lower() not in ("y", "yes"):
        return _cancelled()
    done = planrun.confirm(
        handle,
        plan["id"],
        rev=plan["rev"],
        digest=plan["digest"],  # the one printed above
        risk_ack=sensitive,
        actor=actor,
        via=via,
        wait=True,
    )
    print(json.dumps(done) if args.json else handle.plans.text(done), file=out)
    return 0 if done["state"] == "done" else 1


def _cancelled() -> int:
    print("cancelled", file=sys.stderr)
    return 1


def run(args: argparse.Namespace, out: TextIO) -> int:
    action = _confirm if args.plan_action == "confirm" else _show
    return action(args, out, app.get())
