"""Time phrases -> explicit windows in the owner's time zone.

A window is ``{'since': iso, 'until': iso, 'label': str, 'phrase': str, 'assumed': str | None,
'tz': str}``; every bound is ISO-8601 WITH offset. Pure; ``now`` and ``last_asked`` are aware
datetimes, ``now`` in the owner's zone. The grammar is English, case-insensitive; anything else is
None.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, tzinfo
from datetime import time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
OFFSET = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})$")
WINDOW_MAX = 30 * 86400
_LOCALTIME = Path("/etc/localtime")


def zone(name: str) -> tzinfo:
    """The zone of the setting; "" is the system's own, with its summer time rules when it
    can be named."""
    if name:
        try:
            return ZoneInfo(name)
        except (KeyError, ValueError, OSError):
            raise ValueError("unknown time zone") from None
    path = str(_LOCALTIME.resolve())
    for key in (os.environ.get("TZ", "").lstrip(":"), path.partition("zoneinfo/")[2]):
        try:
            if key:
                return ZoneInfo(key)
        except (KeyError, ValueError, OSError):
            continue
    return datetime.now().astimezone().tzinfo


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _zone_name(dt):
    return getattr(dt.tzinfo, "key", None) or _iso(dt)[-6:]


def _at(now, h, m=0):
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


def _midnight(day, tz):
    """The first instant of a calendar day in `tz` (correct across a DST transition)."""
    return datetime.combine(day, dtime(0, 0), tzinfo=tz)


def _day_word(dt, now):
    if dt.date() == now.date():
        return "today"
    if dt.date() == (now - timedelta(days=1)).date():
        return "yesterday"
    return dt.strftime("%a %-d %b")


def label(since, until, now):
    if since.date() == until.date():
        return f"{since:%H:%M}–{until:%H:%M} {_day_word(since, now)}"
    return f"{since:%H:%M} {_day_word(since, now)} – {until:%H:%M} {_day_word(until, now)}"


def _window(since, until, now, phrase, assumed=None):
    since, until = since.astimezone(now.tzinfo), until.astimezone(now.tzinfo)
    until = max(until, since)
    return {
        "since": _iso(since),
        "until": _iso(until),
        "label": label(since, until, now),
        "phrase": phrase,
        "assumed": assumed,
        "tz": _zone_name(now),
    }


def _hour_minute(h, mm, ap):
    """Hour/minute from the matched parts, am/pm applied (12am=0, 12pm=12)."""
    hh = int(h)
    ap = (ap or "").lower()
    if ap == "am":
        hh = 0 if hh == 12 else hh
    elif ap == "pm":
        hh = 12 if hh == 12 else hh + 12
    return hh, int(mm) if mm else 0


def _recent_weekday(now, name):
    """The most recent past such weekday's 00:00 (today when it is that day)."""
    target = WEEKDAYS.index(name)
    behind = (now.weekday() - target) % 7
    return _midnight(now.date() - timedelta(days=behind), now.tzinfo)


# ---- patterns: (compiled regex, resolver); each resolver takes the match, now and last_asked ----

_PATTERNS = []


def _pattern(regex):
    def deco(fn):
        _PATTERNS.append((re.compile(regex, re.I), fn))
        return fn

    return deco


@_pattern(r"\bsince\s+(?P<h>\d{1,2})(?::(?P<mm>\d{2}))?\s*(?P<ap>am|pm)?\b(?P<today>\s+today)?")
def _since_clock(m, now, last_asked):
    hh, mm = _hour_minute(m["h"], m["mm"], m["ap"])
    since = _at(now, hh, mm)
    phrase = m.group(0).strip()
    if since > now:  # the time is in the future: yesterday
        since -= timedelta(days=1)
        assumed = f"yesterday {hh:02d}:{mm:02d} (it is {now:%H:%M} now)"
        return _window(since, now, now, phrase, assumed)
    return _window(since, now, now, phrase)


@_pattern(r"\b(?:since\s+)?(noon|midnight)\b(?P<today>\s+today)?")
def _since_named(m, now, last_asked):
    hh = 12 if m[1].lower() == "noon" else 0
    since = _at(now, hh)
    phrase = m.group(0).strip()
    if since > now and "today" not in (m["today"] or ""):
        since -= timedelta(days=1)
        return _window(since, now, now, phrase, f"yesterday {hh:02d}:00 (it is {now:%H:%M} now)")
    return _window(since, now, now, phrase)


@_pattern(
    r"\b(?:after|from)\s+(?P<h>\d{1,2})(?::(?P<mm>\d{2}))?\s*(?P<ap>am|pm)?\b(?P<today>\s+today)?"
)
def _after_clock(m, now, last_asked):
    hh, mm = _hour_minute(m["h"], m["mm"], m["ap"])
    since = _at(now, hh, mm)
    phrase = m.group(0).strip()
    if since > now:
        since -= timedelta(days=1)
        assumed = f"yesterday {hh:02d}:{mm:02d} (it is {now:%H:%M} now)"
        return _window(since, now, now, phrase, assumed)
    return _window(since, now, now, phrase)


@_pattern(
    r"\b(since\s+)?yesterday"
    r"(?P<clock>\s+(?P<h>\d{1,2})(?::(?P<mm>\d{2}))?\s*(?P<ap>am|pm)?)?\b"
)
def _yesterday(m, now, last_asked):
    day = _midnight(now.date() - timedelta(days=1), now.tzinfo)
    phrase = m.group(0).strip()
    if m["clock"]:
        hh, mm = _hour_minute(m["h"], m["mm"], m["ap"])
        since = day.replace(hour=hh, minute=mm)
        # "since yesterday 5pm" -> now; "yesterday 5pm" -> end of yesterday
        until = now if m[1] else day + timedelta(days=1)
    else:
        since = day
        # "since yesterday" -> now; "yesterday" alone -> end of yesterday
        until = now if m[1] else day + timedelta(days=1)
    return _window(since, until, now, phrase)


@_pattern(r"\b(?:(?:this\s+)?(?P<what>morning|afternoon|evening|night)|tonight)\b")
def _this_part(m, now, last_asked):
    what = m["what"].lower() if m["what"] else "evening"
    spans = {"morning": (6, 12), "afternoon": (12, 18), "evening": (18, 24), "night": (18, 24)}
    lo, hi = spans[what]
    # evening/night end at midnight
    end = _at(now, hi) if hi < 24 else _midnight(now.date() + timedelta(days=1), now.tzinfo)
    return _window(_at(now, lo), min(end, now), now, m.group(0).strip())


@_pattern(r"\b(in\s+the\s+last\s+(?P<n>\d+)\s+(?P<unit>minutes?|hours?|days?))\b")
def _in_last(m, now, last_asked):
    n = int(m["n"])
    unit = m["unit"].lower().rstrip("s")
    delta = {"minute": timedelta(minutes=n), "hour": timedelta(hours=n), "day": timedelta(days=n)}[
        unit
    ]
    return _window(now - delta, now, now, m.group(0).strip())


@_pattern(r"\b(last|past)\s+(?:(?P<n>\d+)\s*(?P<unit>h|m|d)|(?P<named>hour|week))\b")
def _last_n(m, now, last_asked):
    phrase = m.group(0).strip()
    if m["named"]:
        delta = timedelta(hours=1) if m["named"].lower() == "hour" else timedelta(days=7)
        return _window(now - delta, now, now, phrase)
    n = int(m["n"])
    delta = {"h": timedelta(hours=n), "m": timedelta(minutes=n), "d": timedelta(days=n)}[
        m["unit"].lower()
    ]
    return _window(now - delta, now, now, phrase)


@_pattern(r"\bthis\s+week\b")
def _this_week(m, now, last_asked):
    since = _midnight(now.date() - timedelta(days=now.weekday()), now.tzinfo)  # Monday 00:00
    return _window(since, now, now, m.group(0).strip())


@_pattern(r"\bsince\s+(?P<day>monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b")
def _since_weekday(m, now, last_asked):
    since = _recent_weekday(now, m["day"].lower())
    return _window(since, now, now, m.group(0).strip())


@_pattern(r"\bon\s+(?P<day>monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b")
def _on_weekday(m, now, last_asked):
    since = _recent_weekday(now, m["day"].lower())
    return _window(since, since + timedelta(days=1), now, m.group(0).strip())


@_pattern(
    r"\bsince\s+(?:I\s+(?:last\s+)?asked|last\s+time|we\s+(?:last\s+)?talked|my\s+last\s+question)\b"
)
def _since_asked(m, now, last_asked):
    if last_asked is None:
        return None
    return _window(last_asked, now, now, m.group(0).strip())


@_pattern(
    r"\bsince\s+(?P<iso>\d{4}-\d{2}-\d{2}(?:[T\s]\d{1,2}:\d{2}(?::\d{2})?\s*(?P<ap>am|pm)?)?)\b"
)
def _since_iso(m, now, last_asked):
    raw = m["iso"]
    dt = _parse_iso_local(raw, now)
    return _window(dt, now, now, m.group(0).strip())


@_pattern(r"\b(today)\b")
def _today(m, now, last_asked):
    return _window(_midnight(now.date(), now.tzinfo), now, now, m.group(0).strip())


def _parse_iso_local(raw, now):
    """An ISO date/time as a naive local time -> an aware datetime in `now`'s zone."""
    text = raw.strip().replace(" ", "T")
    text = re.sub(
        r"(am|pm)$", "", text.strip(), flags=re.I
    )  # am/pm on an ISO time is ignored (rare)
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=now.tzinfo)
    return dt


def _resolved(fn, m, now, last_asked):
    """The pattern's window, or None for a number that is no time ("from 30 files")."""
    try:
        return fn(m, now, last_asked)
    except (ValueError, OverflowError):
        return None


def parse(text, now, last_asked=None):
    """The window a time phrase names, or None when `text` is not a time phrase (English only)."""
    text = str(text or "").strip()
    if not text:
        return None
    for regex, fn in _PATTERNS:
        m = regex.search(text)
        if m and m.start() == 0:
            return _resolved(fn, m, now, last_asked)
    return None


def find(sentence, now, last_asked=None):
    """The first time phrase found in a sentence, or None. Ties on the phrase start break by
    pattern order."""
    sentence = str(sentence or "")
    found = [
        (m.start(), n, m, fn) for n, (rx, fn) in enumerate(_PATTERNS) for m in rx.finditer(sentence)
    ]
    for _, _, m, fn in sorted(found, key=lambda f: f[:2]):
        window = _resolved(fn, m, now, last_asked)
        if window is not None:
            return window
    return None


def _epoch(value):
    s = str(value).strip()
    if not OFFSET.search(s):
        raise ValueError("give the offset, e.g. 2030-03-12T13:00:00-05:00")
    return datetime.fromisoformat(s).timestamp()


def check_window(since, until, now):
    """(since, until) in epoch seconds, or ValueError saying what is wrong with them."""
    s, u = _epoch(since), _epoch(until)
    at = now.timestamp()
    if s >= u:
        raise ValueError("since must be before until")
    if u > at + 60:
        raise ValueError("until must not be in the future")
    if u - s > WINDOW_MAX:
        raise ValueError("the window is longer than 30 days")
    if s < at - WINDOW_MAX:
        raise ValueError("since must be within the last 30 days")
    return s, u
