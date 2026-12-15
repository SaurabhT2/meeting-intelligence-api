import re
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


def requests_open_todos(question: str) -> bool:
    """Recognize explicit requests for outstanding tasks or action items."""
    normalized = " ".join(question.casefold().replace("–", "-").replace("—", "-").split())
    return any(
        phrase in normalized
        for phrase in (
            "todo",
            "to-do",
            "to do",
            "action item",
            "action items",
            "open task",
            "open tasks",
            "pending task",
            "pending tasks",
            "commitment",
            "commitments",
        )
    )


def extract_assignee_filter(question: str) -> str | None:
    """Extract an explicitly named assignee without guessing from general phrasing."""
    match = re.search(
        r"\b(?:assigned\s+to|owned\s+by)\s+([A-Za-z][A-Za-z0-9'’-]*)\b|"
        r"\b(?:actions?|action\s+items?|tasks?|to-?dos?)\s+for\s+([A-Za-z][A-Za-z0-9'’-]*)\b",
        str(question or ""),
        re.IGNORECASE,
    )
    if not match:
        return None
    assignee = (match.group(1) or match.group(2)).strip()
    if assignee.casefold() in {"me", "my", "us", "the", "them"}:
        return None
    return assignee


def _format_evidence_timestamp(value: object) -> str | None:
    try:
        seconds = max(0, round(float(value)))
    except (TypeError, ValueError):
        return None
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _append_commitment_section(
    result: dict,
    commitments: list[dict],
    heading: str,
    empty_message: str,
    unavailable_message: str,
    evidence_prefix: str,
    retrieval_error: bool,
    count_key: str,
    status_key: str,
) -> dict:
    answer = str(result.get("answer") or "").strip()
    citations = list(result.get("citations") or [])
    valid_items = [item for item in commitments if str(item.get("text") or "").strip()]
    separator = "\n\n" if answer else ""
    if retrieval_error:
        answer += separator + unavailable_message
    elif not valid_items:
        answer += separator + empty_message
    else:
        answer += separator + heading + ":"
        for index, item in enumerate(valid_items, start=1):
            item_text = str(item.get("text") or "").strip()
            assignee = str(item.get("assignee") or item.get("owner") or "").strip()
            due_date = str(item.get("due_date") or "").strip()
            detail = item_text
            if assignee:
                detail += f" (Owner: {assignee})"
            if due_date:
                detail += f" (Due: {due_date})"
            review_state = str(item.get("review_state") or "").casefold()
            if review_state == "suggested":
                detail += " (Status: Suggested · pending review)"
            elif review_state == "confirmed":
                detail += " (Status: Confirmed)"
            timestamp = _format_evidence_timestamp(item.get("evidence_start_seconds"))
            if timestamp:
                detail += f" (Timestamp: {timestamp})"
            answer += f"\n{index}. {detail}"
            meeting_id = item.get("meeting_id")
            citations.append(
                {
                    "evidence_id": f"{evidence_prefix}-{item.get('id') or index}",
                    "meeting_id": str(meeting_id) if meeting_id else None,
                    "title": heading.rstrip("s"),
                    "start_seconds": item.get("evidence_start_seconds"),
                    "quote": item_text,
                    "source_type": "commitment",
                    "source_record_id": str(item.get("id") or ""),
                }
            )
    return {
        **result,
        "answer": answer,
        "citations": citations,
        count_key: None if retrieval_error else len(valid_items),
        status_key: "unavailable" if retrieval_error else "complete",
        "abstained": False,
    }


def append_open_todos(
    result: dict,
    commitments: list[dict],
    retrieval_error: bool = False,
) -> dict:
    """Append independently retrieved open to-dos with source provenance."""
    return _append_commitment_section(
        result,
        commitments,
        "Open to-dos",
        "Open to-dos: No matching outstanding actions were found.",
        "I couldn't retrieve your open to-dos just now.",
        "TODO",
        retrieval_error,
        "todo_count",
        "todo_retrieval_status",
    )


def append_overdue_todos(
    result: dict,
    commitments: list[dict],
    retrieval_error: bool = False,
) -> dict:
    """Append overdue confirmed commitments, preserving partial-answer semantics."""
    return _append_commitment_section(
        result,
        commitments,
        "Overdue to-dos",
        "Overdue to-dos: No confirmed overdue items were found.",
        "I couldn't retrieve overdue to-dos just now.",
        "OVERDUE",
        retrieval_error,
        "overdue_todo_count",
        "overdue_todo_retrieval_status",
    )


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
