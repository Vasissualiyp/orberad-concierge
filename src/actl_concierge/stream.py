"""``GET /api/x/concierge/stream``: the events of one turn or one plan as server-sent events,
from ``Last-Event-ID`` (or ``?after=``) until it is done."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.web.http import HttpError, Response

from . import app, store

STREAMS_PER_DEVICE = 4
POLL_S = 0.1
KEEPALIVE_S = 15.0
_open: dict[str, int] = {}


def frame(seq: int, type: str, data: Any) -> bytes:
    return f"id: {seq}\nevent: {type}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode()


def _after(req: Any) -> int:
    value = req.headers.get("last-event-id") or req.arg("after") or "0"
    return int(value) if value.isascii() and value.isdigit() and len(value) < 10 else 0


async def _follow(ring: Any, seq: int) -> AsyncIterator[bytes]:
    quiet = 0.0
    while True:
        done = ring.done
        found = ring.since(seq)
        for number, type, data in found:
            seq = number  # where to go on from
            yield frame(number, type, data)
        if done:
            return
        quiet = 0.0 if found else quiet + POLL_S
        if quiet >= KEEPALIVE_S:
            quiet = 0.0
            yield b": keepalive\n\n"
        await asyncio.sleep(POLL_S)


async def _once(frames: Iterator[tuple[str, dict]]) -> AsyncIterator[bytes]:
    for seq, (type, data) in enumerate(frames, 1):
        yield frame(seq, type, data)


async def _counted(device: str, body: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    _open[device] = _open.get(device, 0) + 1
    try:
        async for part in body:
            yield part
    finally:
        _open[device] -= 1
        if _open[device] <= 0:
            del _open[device]


def _turn(handle: Any, turn_id: str, seq: int) -> AsyncIterator[bytes]:
    if not store.CT_RE.fullmatch(turn_id):
        raise NotFound("no such turn")
    ring = handle.book.ring(turn_id)
    if ring is not None:
        return _follow(ring, seq)
    turn = handle.store.turn(turn_id)  # another process, or long ago
    return _once([("snapshot", {"turn": turn}), ("done", {"state": turn["state"]})])


def _plan(handle: Any, plan_id: str, seq: int) -> AsyncIterator[bytes]:
    ring = handle.plans.ring(plan_id)
    if ring is not None:
        return _follow(ring, seq)
    return _once([("snapshot", {"plan": handle.plans.get(plan_id)})])


async def stream(req: Any) -> Response:
    handle = app.get()
    device = req.actor.device or req.client
    if _open.get(device, 0) >= STREAMS_PER_DEVICE:
        raise HttpError(429, "rate_limited", "too many open streams")
    turn_id, plan_id = req.arg("turn"), req.arg("plan")
    if bool(turn_id) == bool(plan_id):
        raise Refused("bad_request", "give turn or plan")
    source, ident = (_turn, turn_id) if turn_id else (_plan, plan_id)
    return Response.sse(_counted(device, source(handle, ident, _after(req))))
