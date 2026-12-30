"""A plain catch-up question ("what happened", "anything need me since 1pm"): a spoken one is
answered from the records, without a model."""

from __future__ import annotations

import re
from datetime import datetime

from . import when

_BASE = re.compile(
    r"^(?:what\s+(?:happened|did i miss|is new)|what['’]s new"
    r"|any\s+(?:updates|news)"
    r"|catch me up"
    r"|brief me"
    r"|(?:does\s+)?anything\s+need me"
    r"|what\s+needs\s+me"
    r"|status(?:\s+update)?)(.*)$"
)
_TAIL = re.compile(
    r"^(?:since i (?:was gone|was away|left|last asked)"
    r"|while i was (?:gone|away|out)"
    r"|today|this morning)$"
)


def _bare(q: str) -> str:
    return re.sub(r"[\s?.!]+$", "", q)


def is_catchup(q: str, now: datetime) -> bool:
    """True when the question asks only what is new, or since a time."""
    s = _bare(re.sub(r"\s+", " ", str(q or "").strip().lower()))
    while True:
        m = re.match(r"^(?:so|ok|hey)(?:[,\s]+|$)", s)
        if not m or not m.end():
            break
        s = _bare(s[m.end() :].strip())
    m = _BASE.match(s)
    if not m:
        return False
    rest = m.group(1).strip()
    if not rest or _TAIL.match(rest):
        return True
    return rest.startswith("since ") and when.parse(rest, now) is not None
