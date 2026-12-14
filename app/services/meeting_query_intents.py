from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def parse_meeting_count_period(
    question: str, timezone_name: str
) -> tuple[datetime, datetime, str] | None:
    """Recognize narrowly-scoped meeting-count questions with an unambiguous date period."""
    normalized = " ".join(question.casefold().split())
    if not any(term in normalized for term in ("how many", "count", "number of")):
        return None
    if not any(term in normalized for term in ("meeting", "meetings", "recording", "recordings")):
        return None

    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        zone = ZoneInfo("Asia/Kolkata")

    now = datetime.now(zone)
    if "yesterday" in normalized:
        target = now.date() - timedelta(days=1)
        label = "yesterday"
    elif "today" in normalized:
        target = now.date()
        label = "today"
    else:
        return None

    start = datetime.combine(target, time.min, tzinfo=zone)
    end = start + timedelta(days=1)
    return start, end, label


def build_meeting_count_result(
    question: str,
    meeting_count: int,
    meetings: list[dict],
    period_start: datetime,
    period_end: datetime,
    timezone_name: str,
    period_label: str,
) -> dict:
    """Build a deterministic, auditable meeting-count answer from library metadata."""
    local_date = period_start.date().isoformat()
    answer = (
        f"There were {meeting_count} meetings recorded {period_label} "
        f"({local_date}, {timezone_name})."
    )
    if meeting_count == 0:
        answer = f"No meetings were recorded {period_label} ({local_date}, {timezone_name})."
    normalized = " ".join(question.casefold().split())
    if any(term in normalized for term in ("title", "titles", "list meetings")):
        titles = [str(row.get("title") or "Untitled meeting") for row in meetings]
        title_list = "; ".join(titles) or "None"
        if meeting_count > len(titles):
            title_list = f"First {len(titles)} of {meeting_count}: {title_list}"
        answer = f"{answer} Meeting titles: {title_list}."

    source_record_id = f"created_at:{period_start.isoformat()}..{period_end.isoformat()}"
    return {
        "answer": answer,
        "citations": [
            {
                "evidence_id": "META-COUNT-1",
                "meeting_id": None,
                "title": "Meeting library metadata",
                "start_seconds": None,
                "quote": answer,
                "source_type": "meeting_metadata",
                "source_record_id": source_record_id,
            }
        ],
        "confidence": "high",
        "abstained": False,
        "unanswered_questions": [],
        "contradictions": [],
        "unanswered_question_evidence": [],
        "contradiction_evidence": [],
        "model": "database",
        "prompt_version": "metadata-query-v1",
    }
