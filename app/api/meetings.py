from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_current_account
from app.api.transcriptions import get_job_repository, require_repository
from app.core.config import get_settings
from app.jobs.repository import JobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.meeting import MeetingDetail, MeetingSyncResponse, OfflineMeetingSyncRequest
from app.schemas.meeting_notes import MeetingNotes, MeetingNotesRequest, MeetingNotesResponse
from app.services.meeting_notes import MeetingNotesService

router = APIRouter(tags=["meetings"])
account_dependency = Depends(get_current_account)
repository_dependency = Depends(get_job_repository)
_notes_service: MeetingNotesService | None = None


def get_notes_service() -> MeetingNotesService | None:
    global _notes_service
    settings = get_settings()
    if not settings.meeting_notes_base_url:
        return None
    if _notes_service is None:
        _notes_service = MeetingNotesService(
            base_url=settings.meeting_notes_base_url,
            model=settings.meeting_notes_model,
            api_key=settings.meeting_notes_api_key,
            timeout_seconds=settings.meeting_notes_timeout_seconds,
        )
    return _notes_service


notes_service_dependency = Depends(get_notes_service)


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


@router.post("/{meeting_id}/notes", response_model=MeetingNotesResponse)
def generate_meeting_notes(
    meeting_id: UUID,
    payload: MeetingNotesRequest,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
    notes_service: MeetingNotesService | None = notes_service_dependency,
) -> MeetingNotesResponse:
    if notes_service is None:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "MEETING_NOTES_PROVIDER_NOT_CONFIGURED",
                "message": "Configure the private OpenAI-compatible meeting notes endpoint.",
            },
        )
    settings = get_settings()
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_NOTES_STORE_REQUIRED"})
    meeting = durable_repository.get_meeting(account.user_id, str(meeting_id))
    if meeting is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})
    transcript = meeting.get("transcript") or ""
    if len(transcript) > settings.meeting_notes_max_transcript_chars:
        raise HTTPException(
            status_code=413,
            detail={"code": "TRANSCRIPT_TOO_LARGE_FOR_NOTES"},
        )
    try:
        notes, model_name = notes_service.generate_chunked(
            transcript=transcript,
            segments=meeting.get("segments") or [],
            speakers=meeting.get("speakers") or [],
            model_override=payload.model,
            chunk_chars=settings.meeting_notes_chunk_chars,
            max_chunks=settings.meeting_notes_max_chunks,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "MEETING_NOTES_GENERATION_FAILED"},
        ) from exc
    artifact_id = durable_repository.save_meeting_notes(
        owner_id=account.user_id,
        meeting_id=str(meeting_id),
        notes=notes.model_dump(mode="json"),
        model_name=model_name,
    )
    return MeetingNotesResponse(
        meeting_id=str(meeting_id),
        artifact_id=artifact_id,
        generated_by=model_name,
        notes=notes,
    )


@router.get("/{meeting_id}/notes", response_model=MeetingNotesResponse)
def get_meeting_notes(
    meeting_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> MeetingNotesResponse:
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_NOTES_STORE_REQUIRED"})
    result = durable_repository.get_meeting_notes(account.user_id, str(meeting_id))
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOTES_NOT_FOUND"})
    return MeetingNotesResponse(
        meeting_id=str(meeting_id),
        artifact_id=result["artifact_id"],
        generated_by=result["generated_by"],
        notes=MeetingNotes.model_validate(result["notes"]),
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
