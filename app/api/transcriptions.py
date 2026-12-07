import hashlib
import logging
from pathlib import PurePosixPath
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.api.dependencies import get_current_account, require_feature_enabled
from app.core.config import get_settings
from app.jobs.repository import InMemoryJobRepository, JobRepository
from app.jobs.supabase_repository import IdempotencyKeyConflict, SupabaseJobRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.transcription import (
    TranscriptionCreate,
    TranscriptionJob,
    TranscriptionSource,
    TranscriptionStatus,
    UploadSession,
)
from app.storage.supabase import SupabaseStorage

router = APIRouter(tags=["transcriptions"])
logger = logging.getLogger(__name__)
_memory_repository = InMemoryJobRepository()
_supabase_repository: SupabaseJobRepository | None = None
_storage: SupabaseStorage | None = None
account_dependency = Depends(get_current_account)


def get_job_repository() -> JobRepository | None:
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


def get_storage() -> SupabaseStorage | None:
    global _storage
    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        if _storage is None:
            _storage = SupabaseStorage(
                settings.supabase_url,
                settings.supabase_service_role_key,
                settings.audio_storage_bucket,
            )
        return _storage
    return None


repository_dependency = Depends(get_job_repository)
storage_dependency = Depends(get_storage)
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


def require_storage(storage: SupabaseStorage | None) -> SupabaseStorage:
    if storage is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "AUDIO_STORAGE_NOT_CONFIGURED",
                "message": "Private audio storage is not configured.",
            },
        )
    return storage


@router.post(
    "/upload",
    response_model=UploadSession,
    status_code=status.HTTP_201_CREATED,
)
def create_upload_session(
    payload: TranscriptionCreate,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
    storage: SupabaseStorage | None = storage_dependency,
    idempotency_key: Annotated[str | None, idempotency_key_header] = None,
) -> UploadSession:
    if payload.source == TranscriptionSource.ANDROID_OFFLINE:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "OFFLINE_TRANSCRIPTION_NOT_A_SERVER_JOB",
                "message": "Android offline transcripts sync as transcript data, not audio jobs.",
            },
        )
    require_feature_enabled("shared_gpu_transcription")
    durable_repository = require_repository(repository)
    private_storage = require_storage(storage)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "DURABLE_UPLOAD_STORE_REQUIRED",
                "message": "Audio uploads require the durable Supabase job store.",
            },
        )
    suffix = PurePosixPath(payload.filename).suffix.lower()[:12]
    if idempotency_key:
        digest = hashlib.sha256(f"{account.user_id}:{idempotency_key}".encode()).hexdigest()
        object_name = f"{digest}{suffix}"
    else:
        object_name = f"{uuid4()}{suffix}"
    object_path = f"{account.user_id}/{object_name}"
    stage = "create_upload_job"
    job: TranscriptionJob | None = None
    try:
        job = durable_repository.create_upload(
            account.user_id,
            payload,
            object_path,
            idempotency_key=idempotency_key,
        )
        stage = "read_audio_object_path"
        stored_path = durable_repository.get_audio_path(account.user_id, job.job_id)
        if not stored_path:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"code": "AUDIO_OBJECT_PATH_MISSING"},
            )

        stage = "check_existing_audio_object"
        audio_object_exists = private_storage.object_exists(stored_path)

        stage = "create_signed_upload_url"
        signed = private_storage.create_upload_url(stored_path)

        stage = "build_upload_session_response"
        return UploadSession(
            job=job,
            upload_url=signed["signed_url"],
            upload_token=signed["token"],
            object_path=stored_path,
            audio_object_exists=audio_object_exists,
        )
    except IdempotencyKeyConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "IDEMPOTENCY_KEY_REUSED", "message": str(exc)},
        ) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(
            "Shared audio upload session failed at stage=%s job_id=%s",
            stage,
            job.job_id if job is not None else "not-created",
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "code": "UPLOAD_SESSION_CREATION_FAILED",
                "message": (
                    "The shared upload service could not prepare this recording. "
                    "No audio upload has started; retry safely."
                ),
            },
        ) from exc


@router.post("/{job_id}/complete-upload", response_model=TranscriptionJob)
def complete_upload(
    job_id: str,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
    storage: SupabaseStorage | None = storage_dependency,
) -> TranscriptionJob:
    durable_repository = require_repository(repository)
    private_storage = require_storage(storage)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_UPLOAD_STORE_REQUIRED"})
    job = durable_repository.get(account.user_id, job_id)
    if job is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "TRANSCRIPTION_JOB_NOT_FOUND", "message": "The job was not found."},
        )
    object_path = durable_repository.get_audio_path(account.user_id, job_id)
    if not object_path or not private_storage.object_exists(object_path):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "AUDIO_UPLOAD_NOT_FOUND",
                "message": "The audio object is not present.",
            },
        )
    updated = durable_repository.mark_uploaded(account.user_id, job_id)
    if updated is None or updated.status in {
        TranscriptionStatus.UPLOAD_PENDING,
        TranscriptionStatus.CANCELLED,
    }:
        raise HTTPException(status_code=409, detail={"code": "UPLOAD_STATE_CONFLICT"})
    return updated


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
    require_feature_enabled("shared_gpu_transcription")
    try:
        return require_repository(repository).create(
            account.user_id,
            payload,
            idempotency_key=idempotency_key,
        )
    except IdempotencyKeyConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "IDEMPOTENCY_KEY_REUSED", "message": str(exc)},
        ) from exc


@router.get("/{job_id}", response_model=TranscriptionJob)
def get_transcription(
    job_id: str,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> TranscriptionJob:
    job = require_repository(repository).get(account.user_id, job_id)
    if job is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "TRANSCRIPTION_JOB_NOT_FOUND", "message": "The job was not found."},
        )
    return job


@router.post("/{job_id}/cancel", response_model=TranscriptionJob)
def cancel_transcription(
    job_id: str,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
    storage: SupabaseStorage | None = storage_dependency,
) -> TranscriptionJob:
    job = require_repository(repository).cancel(account.user_id, job_id)
    if job is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "TRANSCRIPTION_JOB_NOT_FOUND", "message": "The job was not found."},
        )
    if job.status not in {
        TranscriptionStatus.CANCELLED,
        TranscriptionStatus.QUEUED,
        TranscriptionStatus.UPLOAD_PENDING,
    }:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "TRANSCRIPTION_JOB_NOT_CANCELLABLE",
                "message": "Only jobs awaiting upload or queued jobs can be cancelled.",
            },
        )
    if (
        job.status == TranscriptionStatus.CANCELLED
        and isinstance(repository, SupabaseJobRepository)
        and storage is not None
    ):
        try:
            object_path = repository.get_audio_path(account.user_id, job_id)
            if object_path:
                # The signed token can remain valid until its two-hour expiry.
                # The background sweeper performs a second cleanup after expiry.
                storage.delete(object_path)
        except Exception:
            logger.exception("Unable to remove cancelled upload audio for job %s", job_id)
    return job
