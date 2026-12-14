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
