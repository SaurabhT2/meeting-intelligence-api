from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from app.api.dependencies import get_current_account
from app.api.transcriptions import get_job_repository, require_repository
from app.core.config import get_settings
from app.jobs.commitment_repository import CommitmentRepository
from app.jobs.repository import JobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.account import AuthenticatedAccount

router = APIRouter(tags=["calendar"])


def _ics_escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r", "")
        .replace("\n", "\\n")
    )


def _ics_datetime(value: str | None) -> str | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


@router.get("/ics")
def export_calendar(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    job_repository: Annotated[JobRepository | None, Depends(get_job_repository)],
) -> Response:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(status_code=503, detail={"code": "CALENDAR_STORE_REQUIRED"})
    durable = require_repository(job_repository)
    if not isinstance(durable, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    commitments = CommitmentRepository(
        settings.supabase_url, settings.supabase_service_role_key
    ).list_commitments(account.user_id, status="open", review_state="confirmed", limit=200)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Navkarbytes//Meeting Intelligence//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    for item in commitments:
        due_date = item.get("due_date")
        if not due_date:
            continue
        due = str(due_date).replace("-", "")
        meeting_label = "Meeting: " + str(item.get("meeting_id") or "unknown")
        description = _ics_escape(meeting_label)
        lines.extend(
            [
                "BEGIN:VTODO",
                f"UID:commitment-{item['id']}@meeting-intelligence",
                f"DTSTAMP:{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}",
                f"DUE;VALUE=DATE:{due}",
                f"SUMMARY:{_ics_escape(str(item.get('text') or 'Commitment'))}",
                f"DESCRIPTION:{description}",
                "STATUS:NEEDS-ACTION",
                "END:VTODO",
            ]
        )
    for meeting_id in durable.list_meeting_ids(account.user_id, limit=200):
        meeting = durable.get_meeting(account.user_id, str(meeting_id))
        if not meeting:
            continue
        start = _ics_datetime(meeting.get("started_at"))
        if not start:
            continue
        end = _ics_datetime(meeting.get("ended_at"))
        if not end:
            end = (
                datetime.strptime(start, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC) + timedelta(hours=1)
            ).strftime("%Y%m%dT%H%M%SZ")
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:meeting-{meeting_id}@meeting-intelligence",
                f"DTSTAMP:{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}",
                f"DTSTART:{start}",
                f"DTEND:{end}",
                f"SUMMARY:{_ics_escape(str(meeting.get('title') or 'Meeting'))}",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    body = "\r\n".join(lines) + "\r\n"
    return Response(
        content=body,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="meeting-intelligence.ics"'},
    )
