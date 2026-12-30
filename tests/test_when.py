"""The time-phrase grammar. Pure; fixed ``now`` in America/New_York."""

import datetime
from zoneinfo import ZoneInfo

import pytest

from orberad_concierge import when

TZ = ZoneInfo("America/New_York")


def now(h=16, m=25):
    return datetime.datetime(2031, 2, 15, h, m, 30, tzinfo=TZ)


def test_since_2pm_today_before_and_after_14h():
    before = when.parse("since 2pm today", now(8, 20))
    assert before["since"] == "2031-02-14T14:00:00-05:00"  # 14:00 is in the future: yesterday
    assert before["until"] == "2031-02-15T08:20:30-05:00"
    assert before["assumed"] == "yesterday 14:00 (it is 08:20 now)"
    after = when.parse("since 2pm today", now(16, 25))
    assert after["since"] == "2031-02-15T14:00:00-05:00"
    assert after["assumed"] is None
    assert after["tz"] == "America/New_York"


def test_yesterday_alone_and_since_yesterday_6pm():
    alone = when.parse("yesterday", now(16, 25))
    assert alone["since"] == "2031-02-14T00:00:00-05:00"
    assert alone["until"] == "2031-02-15T00:00:00-05:00"
    since = when.parse("since yesterday 6pm", now(16, 25))
    assert since["since"] == "2031-02-14T18:00:00-05:00"
    assert since["until"] == "2031-02-15T16:25:30-05:00"


def test_this_morning_afternoon_evening_capped_at_now():
    n = now(20, 45)
    assert when.parse("this morning", n)["until"] == "2031-02-15T12:00:00-05:00"
    assert when.parse("this afternoon", n)["until"] == "2031-02-15T18:00:00-05:00"
    evening = when.parse("this evening", n)
    assert evening["since"] == "2031-02-15T18:00:00-05:00"
    assert evening["until"] == "2031-02-15T20:45:30-05:00"
    assert when.parse("tonight", n)["since"] == "2031-02-15T18:00:00-05:00"


def test_last_n_units_and_past_week():
    n = now(16, 25)
    assert when.parse("last hour", n)["since"] == "2031-02-15T15:25:30-05:00"
    assert when.parse("in the last 4 days", n)["since"] == "2031-02-11T16:25:30-05:00"
    assert when.parse("last 3 h", n)["since"] == "2031-02-15T13:25:30-05:00"
    assert when.parse("past week", n)["since"] == "2031-02-08T16:25:30-05:00"


def test_weekday_most_recent_past():
    n = now(16, 25)  # Saturday 2031-02-15
    assert when.parse("since monday", n)["since"] == "2031-02-10T00:00:00-05:00"
    assert when.parse("since saturday", n)["since"] == "2031-02-15T00:00:00-05:00"
    on = when.parse("on tuesday", n)
    assert on["since"] == "2031-02-11T00:00:00-05:00"
    assert on["until"] == "2031-02-12T00:00:00-05:00"


def test_since_i_last_asked_uses_previous_turn_and_none_without_one():
    last = datetime.datetime(2031, 2, 15, 13, 35, 0, tzinfo=TZ)
    w = when.parse("since I last asked", now(16, 25), last_asked=last)
    assert w["since"] == "2031-02-15T13:35:00-05:00"
    assert when.parse("since I last asked", now(16, 25)) is None
    assert when.parse("since last time", now(), last)["since"] == "2031-02-15T13:35:00-05:00"


def test_iso_without_offset_is_local():
    w = when.parse("since 2031-02-13 11:15", now(16, 25))
    assert w["since"] == "2031-02-13T11:15:00-05:00"


def test_dst_boundary_day():
    # 2030-11-03 is the fall-back: the day began in EDT, `now` is the next day in EST.
    n = datetime.datetime(2030, 11, 4, 11, 0, 0, tzinfo=TZ)
    w = when.parse("since yesterday", n)
    assert w["since"] == "2030-11-03T00:00:00-04:00"
    assert w["until"] == "2030-11-04T11:00:00-05:00"


def test_unknown_phrase_is_none():
    assert when.parse("good day to you", now()) is None
    assert when.parse("", now()) is None
    assert when.parse("twelve clocks on the wall", now()) is None


def test_find_picks_first_phrase_in_sentence():
    w = when.find("who moved since 2pm today, or was it yesterday?", now())
    assert w["phrase"] == "since 2pm today"
    assert when.find("the adapter is blue", now()) is None


def test_a_number_that_is_no_time_is_passed_over():
    assert when.parse("since 30", now()) is None
    assert when.parse("in the last 999999999 days", now()) is None
    assert when.find("copy from 40 files", now()) is None
    assert when.find("copy from 40 files since yesterday", now())["phrase"] == "since yesterday"


def test_zone_names():
    assert when.zone("Europe/Paris") == ZoneInfo("Europe/Paris")
    assert when.zone("") is not None
    for bad in ("Nowhere/Land", "../etc/passwd", "/etc/localtime"):
        with pytest.raises(ValueError, match="unknown time zone"):
            when.zone(bad)


def test_system_zone_follows_summer_time(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    n = datetime.datetime(2030, 11, 4, 11, 0, tzinfo=when.zone(""))
    assert when.parse("since yesterday", n)["since"] == "2030-11-03T00:00:00-04:00"


@pytest.mark.parametrize(
    ("since", "until", "text"),
    [
        (
            "2031-02-15T13:00:00",
            "2031-02-15T15:00:00-05:00",
            "give the offset, e.g. 2030-03-12T13:00:00-05:00",
        ),
        ("2031-02-15T13:00:00-05:00", "2031-02-15T13:00:00-05:00", "since must be before until"),
        (
            "2031-02-15T13:00:00-05:00",
            "2031-02-15T17:00:00-05:00",
            "until must not be in the future",
        ),
        (
            "2030-12-01T00:00:00-05:00",
            "2031-02-15T15:00:00-05:00",
            "the window is longer than 30 days",
        ),
        (
            "2031-01-01T00:00:00-05:00",
            "2031-01-05T00:00:00-05:00",
            "since must be within the last 30 days",
        ),
    ],
)
def test_check_window_errors(since, until, text):
    with pytest.raises(ValueError) as error:
        when.check_window(since, until, now())
    assert str(error.value) == text


def test_check_window_accepts_z():
    since, until = when.check_window("2031-02-15T18:00:00Z", "2031-02-15T19:00:00+0000", now())
    assert until - since == 3600
