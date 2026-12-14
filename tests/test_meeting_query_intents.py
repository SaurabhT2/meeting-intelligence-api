from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.services.meeting_query_intents import parse_meeting_count_period


def test_today_meeting_count_uses_owner_timezone():
    period = parse_meeting_count_period("How many meetings are done today?", "Asia/Kolkata")
    assert period is not None
    start, end, label = period
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    assert start.date() == now.date()
    assert start.hour == 0 and start.minute == 0
    assert end - start == timedelta(days=1)
    assert label == "today"


def test_yesterday_meeting_count_uses_owner_timezone():
    period = parse_meeting_count_period("count recordings yesterday", "Asia/Kolkata")
    assert period is not None
    start, end, label = period
    expected = datetime.combine(
        datetime.now(ZoneInfo("Asia/Kolkata")).date() - timedelta(days=1),
        time.min,
        tzinfo=ZoneInfo("Asia/Kolkata"),
    )
    assert start == expected
    assert end - start == timedelta(days=1)
    assert label == "yesterday"


def test_unscoped_or_non_count_questions_are_not_classified():
    assert parse_meeting_count_period("Summarise my latest meeting", "Asia/Kolkata") is None
    assert parse_meeting_count_period("How many meetings?", "Asia/Kolkata") is None
    assert parse_meeting_count_period("How many meetings last month?", "Asia/Kolkata") is None
