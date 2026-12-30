from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from orberad_concierge.catchup import is_catchup

NOW = datetime(2030, 3, 12, 15, 0, tzinfo=ZoneInfo("UTC"))


@pytest.mark.parametrize(
    "question",
    [
        "what happened",
        "What happened?",
        "what did I miss",
        "what is new",
        "what's new",
        "any updates",
        "any news",
        "catch me up",
        "brief me",
        "anything need me",
        "does anything need me",
        "what needs me",
        "status",
        "status update",
        "ok so what's new today?",
        "hey, any news while I was away",
        "hey ok what is new since I was gone",
        "what happened since I left",
        "what happened since I last asked",
        "what happened while I was out",
        "what happened this morning",
        "what happened since 1pm today",
        "what happened since yesterday",
        "any updates since 9am",
    ],
)
def test_a_plain_catch_up_question(question):
    assert is_catchup(question, NOW) is True


@pytest.mark.parametrize(
    "question",
    [
        "what happened in demo-project",
        "what happened to the blue adapter?",
        "where does the adapter go",
        "who needs me",
        "any updates from box1",
        "status of the docs",
        "brief me on the adapter",
        "what needs a new round of tests",
        "any news since the offsite",
        "what is new in the cache",
    ],
)
def test_a_question_about_something_is_not(question):
    assert is_catchup(question, NOW) is False
