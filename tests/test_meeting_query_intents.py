from datetime import datetime, time, timedelta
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



def test_meeting_count_answer_is_deterministic_and_includes_auditable_metadata_citation():
    from app.services.meeting_query_intents import build_meeting_count_result

    start = datetime(2026, 12, 14, 0, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    end = start + timedelta(days=1)
    result = build_meeting_count_result(
        "List meeting titles today",
        2,
        [
            {"title": "Product review"},
            {"title": "Engineering sync"},
        ],
        start,
        end,
        "Asia/Kolkata",
        "today",
    )

    assert result["answer"].startswith("There were 2 meetings recorded today")
    assert "Product review; Engineering sync" in result["answer"]
    assert result["model"] == "database"
    assert result["citations"][0]["source_type"] == "meeting_metadata"
    assert result["citations"][0]["source_record_id"].startswith("created_at:")



def test_open_todo_intent_recognizes_common_phrasing():
    from app.services.meeting_query_intents import requests_open_todos

    assert requests_open_todos("How many meetings today and what are the Todo?")
    assert requests_open_todos("How many meetings today and what are my action items?")
    assert requests_open_todos("Count meetings today and list pending tasks")
    assert not requests_open_todos("How many meetings did I have today?")



def test_append_open_todos_preserves_count_and_reports_partial_retrieval():
    from app.services.meeting_query_intents import append_open_todos

    base = {
        "answer": "There were 2 meetings today.",
        "citations": [{"source_type": "meeting_metadata"}],
    }
    unavailable = append_open_todos(base, [], retrieval_error=True)
    assert "There were 2 meetings today." in unavailable["answer"]
    assert "couldn't retrieve your open to-dos" in unavailable["answer"]
    assert unavailable["todo_retrieval_status"] == "unavailable"
    assert unavailable["todo_count"] is None

    empty = append_open_todos(base, [])
    assert "No confirmed, outstanding items were found." in empty["answer"]
    assert empty["todo_count"] == 0


def test_append_overdue_todos_preserves_partial_answer_and_reports_unavailable_count():
    from app.services.meeting_query_intents import append_overdue_todos

    base = {"answer": "There were 2 meetings today.", "citations": []}
    unavailable = append_overdue_todos(base, [], retrieval_error=True)
    assert "There were 2 meetings today." in unavailable["answer"]
    assert "couldn't retrieve overdue to-dos" in unavailable["answer"]
    assert unavailable["overdue_todo_count"] is None
    assert unavailable["overdue_todo_retrieval_status"] == "unavailable"

    complete = append_overdue_todos(
        base,
        [
            {
                "id": "late-1",
                "meeting_id": "meeting-1",
                "text": "Send the revised plan",
                "due_date": "2026-12-10",
            }
        ],
    )
    assert "Send the revised plan" in complete["answer"]
    assert complete["overdue_todo_count"] == 1
    assert complete["overdue_todo_retrieval_status"] == "complete"
