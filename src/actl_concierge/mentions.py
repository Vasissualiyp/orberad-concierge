"""``@<prefix>:<id>`` in a text. The server replaces such a token in a message that a person sends
with data of the plugin that registered the prefix, up to 4000 characters. A plan's text is
written by a model and the card shows it as it stands, so the plugin never sends one. Mentions of
agents and groups stay: the server does not replace those.
"""

from __future__ import annotations

import re

_TOKEN = re.compile(
    r"(?<![\w@])@(?!(?:agent|group):)([a-z][a-z0-9-]{0,39}):([A-Za-z0-9_.:/-]{1,128})"
)


def found(text: str) -> str | None:
    """The first token of ``text`` that the server would replace, or None."""
    match = _TOKEN.search(str(text or ""))
    return match.group(0) if match else None


def refusal(name: str, token: str) -> str:
    return (
        f"{name} holds {token}: the server would put data in its place when it is sent, which "
        "the card would not show. Write out what you mean instead."
    )


def defuse(text: str) -> str:
    """``text`` with every such token broken up, for what only informs an agent."""
    return _TOKEN.sub(r"@ \1:\2", str(text or ""))
