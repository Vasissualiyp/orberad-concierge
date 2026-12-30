"""The words a person reads for an agent's state: core's labels, in the middle of a sentence."""

from __future__ import annotations

_WORDS = {
    "needs_permission": "needs permission",
    "waiting_input": "waiting for you",
    "background": "background work",
    "dead": "ended",
}


def state(word: str) -> str:
    return _WORDS.get(word, word)
