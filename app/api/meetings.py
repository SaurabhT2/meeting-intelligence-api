import logging
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.dependencies import get_current_account, require_feature_enabled
from app.api.transcriptions import get_job_repository, require_repository
from app.core.config import get_settings
from app.jobs.meeting_intelligence_workflow_executor import run_meeting_intelligence_workflow_once
from app.jobs.meeting_intelligence_workflow_repository import MeetingIntelligenceWorkflowRepository
from app.jobs.meeting_notes_repository import MeetingNotesJobRepository
from app.jobs.repository import JobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.meeting import (
    LiveSessionFinalTranscriptRequest,
    MeetingDetail,
    MeetingSyncResponse,
    OfflineMeetingSyncRequest,
    SpeakerLabelUpdate,
)
from app.schemas.meeting_notes import (
    MeetingNotes,
    MeetingNotesJobResponse,
    MeetingNotesRequest,
    MeetingNotesResponse,
)

router = APIRouter(tags=["meetings"])
logger = logging.getLogger(__name__)
DEFAULT_NOTES_TEMPLATE_ID = "00000000-0000-0000-0000-000000000001"
DEFAULT_NOTES_TEMPLATE_UUID = UUID(DEFAULT_NOTES_TEMPLATE_ID)
account_dependency = Depends(get_current_account)
repository_dependency = Depends(get_job_repository)


def get_notes_job_repository() -> MeetingNotesJobRepository | None:
    settings = get_settings()
    if (
        settings.job_store_backend == "supabase"
        and settings.supabase_url
        and settings.supabase_service_role_key
    ):
        return MeetingNotesJobRepository(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
    return None


notes_queue_dependency = Depends(get_notes_job_repository)


def _advance_meeting_intelligence_workflow() -> None:
    """Best-effort queue advancement; durable state remains authoritative."""
    try:
        run_meeting_intelligence_workflow_once()
    except Exception:
        logger.exception("Unable to advance API-owned meeting-intelligence workflow")


@router.post("/sync", response_model=MeetingSyncResponse)
def sync_offline_meeting(
    payload: OfflineMeetingSyncRequest,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> MeetingSyncResponse:
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    result = durable_repository.sync_offline_meeting(account.user_id, payload)
    return MeetingSyncResponse(**result)


@router.post("/{meeting_id}/live-sessions/{session_id}/final-transcript")
def mark_live_session_final_transcript(
    meeting_id: UUID,
    session_id: UUID,
    payload: LiveSessionFinalTranscriptRequest,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> dict[str, str]:
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})

    result = durable_repository.mark_live_session_final_transcript(
        owner_id=account.user_id,
        meeting_id=str(meeting_id),
        session_id=str(session_id),
        transcript_id=str(payload.transcript_id),
    )
    if result == "not_found":
        raise HTTPException(
            status_code=404,
            detail={"code": "LIVE_SESSION_OR_FINAL_TRANSCRIPT_NOT_FOUND"},
        )
    if result == "not_closed":
        raise HTTPException(status_code=409, detail={"code": "LIVE_SESSION_NOT_CLOSED"})
    if result == "conflict":
        raise HTTPException(
            status_code=409,
            detail={"code": "FINAL_TRANSCRIPT_ALREADY_MARKED"},
        )
    return {
        "meeting_id": str(meeting_id),
        "session_id": str(session_id),
        "transcript_id": str(payload.transcript_id),
        "status": "marked",
    }


@router.post(
    "/{meeting_id}/notes",
    response_model=MeetingNotesJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def generate_meeting_notes(
    meeting_id: UUID,
    payload: MeetingNotesRequest,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
    notes_queue: MeetingNotesJobRepository | None = notes_queue_dependency,
) -> MeetingNotesJobResponse:
    require_feature_enabled("meeting_notes")
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository) or notes_queue is None:
        raise HTTPException(status_code=503, detail={"code": "DURABLE_NOTES_QUEUE_REQUIRED"})

    meeting_id_value = str(meeting_id)
    meeting = durable_repository.get_meeting(account.user_id, meeting_id_value)
    if meeting is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})
    transcript = meeting.get("transcript") or ""
    settings = get_settings()
    if len(transcript) > settings.meeting_notes_max_transcript_chars:
        raise HTTPException(status_code=413, detail={"code": "TRANSCRIPT_TOO_LARGE_FOR_NOTES"})
    if not transcript.strip():
        raise HTTPException(status_code=422, detail={"code": "MEETING_TRANSCRIPT_EMPTY"})

    template_id = str(payload.template_id or DEFAULT_NOTES_TEMPLATE_ID)
    template = notes_queue.get_template(account.user_id, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOTES_TEMPLATE_NOT_FOUND"})

    if not payload.regenerate:
        saved = durable_repository.get_meeting_notes(
            account.user_id,
            meeting_id_value,
            template_id,
        )
        saved_notes = (saved or {}).get("notes") or {}
        saved_matches_preferences = (
            saved_notes.get("generation_tone", "professional") == payload.tone
            and saved_notes.get("generation_language", "auto") == payload.output_language
        )
        if saved is not None and saved_matches_preferences:
            return MeetingNotesJobResponse(
                meeting_id=meeting_id_value,
                status="succeeded",
                artifact_id=saved["artifact_id"],
                generated_by=saved["generated_by"],
                template_id=template_id,
                tone=payload.tone,
                output_language=payload.output_language,
            )

    job = notes_queue.enqueue(
        owner_id=account.user_id,
        meeting_id=meeting_id_value,
        requested_model=payload.model,
        template_id=template_id,
        tone=payload.tone,
        output_language=payload.output_language,
    )
    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        MeetingIntelligenceWorkflowRepository(
            settings.supabase_url, settings.supabase_service_role_key
        ).enqueue(job["id"])
        _advance_meeting_intelligence_workflow()
    return MeetingNotesJobResponse(
        meeting_id=meeting_id_value,
        job_id=job["id"],
        status=job["status"],
        artifact_id=job.get("artifact_id"),
        generated_by=job.get("generated_by"),
        error_code=job.get("error_code"),
        template_id=template_id,
        tone=payload.tone,
        output_language=payload.output_language,
    )


@router.get(
    "/{meeting_id}/notes/jobs/{job_id}",
    response_model=MeetingNotesJobResponse,
)
def get_meeting_notes_job(
    meeting_id: UUID,
    job_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    notes_queue: MeetingNotesJobRepository | None = notes_queue_dependency,
) -> MeetingNotesJobResponse:
    if notes_queue is None:
        raise HTTPException(status_code=503, detail={"code": "DURABLE_NOTES_QUEUE_REQUIRED"})
    _advance_meeting_intelligence_workflow()
    result = notes_queue.get(account.user_id, str(meeting_id), str(job_id))
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOTES_JOB_NOT_FOUND"})
    return MeetingNotesJobResponse(
        meeting_id=str(meeting_id),
        job_id=result["id"],
        status=result["status"],
        artifact_id=result.get("artifact_id"),
        generated_by=result.get("generated_by"),
        error_code=result.get("error_code"),
        template_id=result.get("template_id"),
        tone=result.get("tone", "professional"),
        output_language=result.get("output_language", "auto"),
    )


@router.get("/{meeting_id}/notes", response_model=MeetingNotesResponse)
def get_meeting_notes(
    meeting_id: UUID,
    template_id: UUID = DEFAULT_NOTES_TEMPLATE_UUID,
    tone: Literal["professional", "concise", "warm", "executive"] = "professional",
    output_language: Literal["auto", "en", "hi", "zh", "ja", "ko"] = "auto",
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> MeetingNotesResponse:
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_NOTES_STORE_REQUIRED"})
    result = durable_repository.get_meeting_notes(
        account.user_id,
        str(meeting_id),
        str(template_id),
    )
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOTES_NOT_FOUND"})
    notes_payload = result.get("notes") or {}
    if (
        notes_payload.get("generation_tone", "professional") != tone
        or notes_payload.get("generation_language", "auto") != output_language
    ):
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOTES_NOT_FOUND"})
    return MeetingNotesResponse(
        meeting_id=str(meeting_id),
        artifact_id=result["artifact_id"],
        generated_by=result["generated_by"],
        notes=MeetingNotes.model_validate(result["notes"]),
        template_id=result.get("template_id"),
        template_name=result.get("template_name"),
    )


@router.get("/{meeting_id}/notes/all", response_model=list[MeetingNotesResponse])
def get_all_meeting_notes(
    meeting_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> list[MeetingNotesResponse]:
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_NOTES_STORE_REQUIRED"})
    results = durable_repository.get_meeting_notes_list(account.user_id, str(meeting_id))
    return [
        MeetingNotesResponse(
            meeting_id=str(meeting_id),
            artifact_id=result["artifact_id"],
            generated_by=result["generated_by"],
            notes=MeetingNotes.model_validate(result["notes"]),
            template_id=result.get("template_id"),
            template_name=result.get("template_name"),
        )
        for result in results
    ]


@router.get(
    "/{meeting_id}/notes/status",
    response_model=MeetingNotesJobResponse,
)
def get_latest_meeting_notes_status(
    meeting_id: UUID,
    template_id: UUID = DEFAULT_NOTES_TEMPLATE_UUID,
    tone: Literal["professional", "concise", "warm", "executive"] = "professional",
    output_language: Literal["auto", "en", "hi", "zh", "ja", "ko"] = "auto",
    account: AuthenticatedAccount = account_dependency,
    notes_queue: MeetingNotesJobRepository | None = notes_queue_dependency,
) -> MeetingNotesJobResponse:
    if notes_queue is None:
        raise HTTPException(status_code=503, detail={"code": "DURABLE_NOTES_QUEUE_REQUIRED"})
    _advance_meeting_intelligence_workflow()
    result = notes_queue.get_latest(
        account.user_id, str(meeting_id), str(template_id), tone, output_language
    )
    if result is None:
        return MeetingNotesJobResponse(
            meeting_id=str(meeting_id),
            status="not_started",
            template_id=str(template_id),
            tone=tone,
            output_language=output_language,
        )
    return MeetingNotesJobResponse(
        meeting_id=str(meeting_id),
        job_id=result["id"],
        status=result["status"],
        artifact_id=result.get("artifact_id"),
        generated_by=result.get("generated_by"),
        error_code=result.get("error_code"),
        template_id=result.get("template_id"),
        tone=result.get("tone", tone),
        output_language=result.get("output_language", output_language),
    )


@router.get("/{meeting_id}", response_model=MeetingDetail)
def get_meeting(
    meeting_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> MeetingDetail:
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    result = durable_repository.get_meeting(account.user_id, str(meeting_id))
    if result is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "MEETING_NOT_FOUND", "message": "The meeting was not found."},
        )
    return MeetingDetail(**result)


@router.get("/{meeting_id}/speakers/labels")
def get_speaker_labels(
    meeting_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> dict[str, dict[str, str]]:
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    meeting = durable_repository.get_meeting(account.user_id, str(meeting_id))
    if meeting is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})
    labels = durable_repository.get_speaker_label_overrides(
        account.user_id,
        str(meeting_id),
    )
    return {"labels": labels}


@router.put("/{meeting_id}/speakers/labels/{speaker_id}")
def update_speaker_label(
    meeting_id: UUID,
    speaker_id: str,
    payload: SpeakerLabelUpdate,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> dict[str, str]:
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    meeting = durable_repository.get_meeting(account.user_id, str(meeting_id))
    if meeting is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})
    valid_ids = set()
    for speaker in meeting.get("speakers", []):
        speaker_id_value = speaker.get("speaker_id")
        if speaker_id_value:
            valid_ids.add(str(speaker_id_value))
    if speaker_id not in valid_ids:
        raise HTTPException(status_code=404, detail={"code": "SPEAKER_NOT_FOUND"})
    name = payload.display_name.strip()
    if not name:
        raise HTTPException(status_code=422, detail={"code": "SPEAKER_LABEL_EMPTY"})
    row = durable_repository.set_speaker_label(account.user_id, str(meeting_id), speaker_id, name)
    return {"speaker_id": speaker_id, "display_name": row["display_name"]}


@router.delete("/{meeting_id}/speakers/labels/{speaker_id}", status_code=status.HTTP_204_NO_CONTENT)
def reset_speaker_label(
    meeting_id: UUID,
    speaker_id: str,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> None:
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    meeting = durable_repository.get_meeting(account.user_id, str(meeting_id))
    if meeting is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})
    valid_ids = set()
    for speaker in meeting.get("speakers", []):
        speaker_id_value = speaker.get("speaker_id")
        if speaker_id_value:
            valid_ids.add(str(speaker_id_value))
    if speaker_id not in valid_ids:
        raise HTTPException(status_code=404, detail={"code": "SPEAKER_NOT_FOUND"})
    durable_repository.delete_speaker_label(account.user_id, str(meeting_id), speaker_id)
