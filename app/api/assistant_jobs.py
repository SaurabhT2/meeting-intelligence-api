from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.dependencies import get_current_account, require_feature_enabled
from app.api.library import get_library_repository, require_library
from app.api.transcriptions import get_job_repository, require_repository
from app.core.config import get_settings
from app.jobs.assistant_job_repository import MeetingAssistantJobRepository
from app.jobs.library_repository import LibraryRepository
from app.jobs.repository import JobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.meeting_assistant_job import MeetingAssistantJobRequest

router = APIRouter(tags=["meeting-assistant-jobs"])


def get_assistant_job_repository() -> MeetingAssistantJobRepository | None:
    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        return MeetingAssistantJobRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
    return None


def _require_meeting(repository: JobRepository | None, owner_id: str, meeting_id: str) -> None:
    durable = require_repository(repository)
    if not isinstance(durable, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    if durable.get_meeting(owner_id, meeting_id) is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})


@router.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
def enqueue_meeting_assistant_job(
    payload: MeetingAssistantJobRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    job_repository: Annotated[JobRepository | None, Depends(get_job_repository)],
    assistant_repository: Annotated[
        MeetingAssistantJobRepository | None, Depends(get_assistant_job_repository)
    ],
    library_repository: Annotated[LibraryRepository | None, Depends(get_library_repository)],
) -> dict:
    require_feature_enabled("meeting_assistant")
    if assistant_repository is None:
        raise HTTPException(status_code=503, detail={"code": "ASSISTANT_JOB_STORE_REQUIRED"})

    if payload.meeting_id:
        meeting_ids = [str(payload.meeting_id)]
    elif payload.meeting_ids:
        meeting_ids = list(dict.fromkeys(str(value) for value in payload.meeting_ids))
    else:
        library = require_library(library_repository)
        matches = library.search(account.user_id, payload.question, limit=20)
        durable = require_repository(job_repository)
        if not isinstance(durable, SupabaseJobRepository):
            raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
        lexical_ids = list(dict.fromkeys(str(row["meeting_id"]) for row in matches))
        recent_ids = durable.list_meeting_ids(account.user_id, limit=20)
        candidates = lexical_ids[:10] + recent_ids[:10] + lexical_ids[10:] + recent_ids[10:]
        meeting_ids = list(dict.fromkeys(candidates))[:20]

    if not meeting_ids:
        raise HTTPException(status_code=422, detail={"code": "NO_RELEVANT_MEETINGS"})
    for meeting_id in meeting_ids:
        _require_meeting(job_repository, account.user_id, meeting_id)

    try:
        job = assistant_repository.enqueue(
            account.user_id, meeting_ids, payload.question, payload.model
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail={"code": "ASSISTANT_JOB_ENQUEUE_FAILED"}
        ) from exc
    return {
        "job_id": job["id"],
        "status": job["status"],
        "created_at": job["created_at"],
        "meeting_count": len(meeting_ids),
    }


@router.post("/index", status_code=status.HTTP_202_ACCEPTED)
def enqueue_full_library_index(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    job_repository: Annotated[JobRepository | None, Depends(get_job_repository)],
    assistant_repository: Annotated[
        MeetingAssistantJobRepository | None, Depends(get_assistant_job_repository)
    ],
) -> dict:
    """Queue owner-scoped semantic indexing for every meeting in bounded batches."""
    require_feature_enabled("meeting_assistant")
    if assistant_repository is None:
        raise HTTPException(status_code=503, detail={"code": "ASSISTANT_JOB_STORE_REQUIRED"})
    durable = require_repository(job_repository)
    if not isinstance(durable, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    meeting_ids = durable.list_all_meeting_ids(account.user_id)
    if not meeting_ids:
        return {"status": "completed", "meeting_count": 0, "jobs": []}
    jobs = []
    try:
        for offset in range(0, len(meeting_ids), 20):
            batch = meeting_ids[offset : offset + 20]
            job = assistant_repository.enqueue_index(account.user_id, batch)
            jobs.append({"job_id": job["id"], "meeting_count": len(batch)})
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "code": "ASSISTANT_INDEX_ENQUEUE_FAILED",
                "queued_batch_count": len(jobs),
            },
        ) from exc
    return {
        "status": "queued",
        "meeting_count": len(meeting_ids),
        "batch_size": 20,
        "jobs": jobs,
    }


@router.get("/jobs/{job_id}")
def get_meeting_assistant_job(
    job_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingAssistantJobRepository | None, Depends(get_assistant_job_repository)
    ],
) -> dict:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "ASSISTANT_JOB_STORE_REQUIRED"})
    job = repository.get(account.user_id, str(job_id))
    if job is None:
        raise HTTPException(status_code=404, detail={"code": "ASSISTANT_JOB_NOT_FOUND"})
    return job
