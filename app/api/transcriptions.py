from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.repository import InMemoryJobRepository, JobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.transcription import (
    TranscriptionCreate,
    TranscriptionJob,
    TranscriptionSource,
    TranscriptionStatus,
)

router = APIRouter(tags=["transcriptions"])
_memory_repository = InMemoryJobRepository()
_supabase_repository: SupabaseJobRepository | None = None
account_dependency = Depends(get_current_account)


def get_job_repository() -> JobRepository | None:
    """Return the explicitly enabled development adapter, or fail closed."""
    global _supabase_repository
    settings = get_settings()
    if settings.job_store_backend == "memory":
        return _memory_repository
    if (
        settings.job_store_backend == "supabase"
        and settings.supabase_url
        and settings.supabase_service_role_key
    ):
        if _supabase_repository is None:
            _supabase_repository = SupabaseJobRepository(
                settings.supabase_url,
                settings.supabase_service_role_key,
            )
        return _supabase_repository
    return None


repository_dependency = Depends(get_job_repository)
idempotency_key_header = Header(alias="Idempotency-Key", max_length=200)


def require_repository(repository: JobRepository | None) -> JobRepository:
    if repository is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "JOB_STORE_NOT_CONFIGURED",
                "message": "A durable job store is not configured for this environment.",
            },
        )
    return repository


@router.post(
    "",
    response_model=TranscriptionJob,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_transcription(
    payload: TranscriptionCreate,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
    idempotency_key: Annotated[str | None, idempotency_key_header] = None,
) -> TranscriptionJob:
    if payload.source == TranscriptionSource.ANDROID_OFFLINE:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "OFFLINE_TRANSCRIPTION_NOT_A_SERVER_JOB",
                "message": (
                    "Android offline transcripts should sync as transcript data, "
                    "not inference jobs."
                ),
            },
        )
    return require_repository(repository).create(
        account.user_id,
        payload,
        idempotency_key=idempotency_key,
    )


@router.get("/{job_id}", response_model=TranscriptionJob)
def get_transcription(
    job_id: str,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> TranscriptionJob:
    job = require_repository(repository).get(account.user_id, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "TRANSCRIPTION_JOB_NOT_FOUND", "message": "The job was not found."},
        )
    return job


@router.post("/{job_id}/cancel", response_model=TranscriptionJob)
def cancel_transcription(
    job_id: str,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> TranscriptionJob:
    job = require_repository(repository).cancel(account.user_id, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "TRANSCRIPTION_JOB_NOT_FOUND", "message": "The job was not found."},
        )
    if job.status not in {TranscriptionStatus.CANCELLED, TranscriptionStatus.QUEUED}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "TRANSCRIPTION_JOB_NOT_CANCELLABLE",
                "message": "Only queued jobs can be cancelled.",
            },
        )
    return job
