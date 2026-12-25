import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.privacy_repository import PrivacyRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.privacy import (
    PrivacyRetentionPreferences,
    PrivacyRetentionPreferencesUpdate,
)
from app.storage.supabase import SupabaseStorage
from app.worker.privacy_retention import PrivacyRetentionWorker

router = APIRouter(tags=["privacy"])


def get_privacy_repository() -> PrivacyRepository | None:
    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        return PrivacyRepository(settings.supabase_url, settings.supabase_service_role_key)
    return None


def require_privacy_repository(repository: PrivacyRepository | None) -> PrivacyRepository:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "PRIVACY_STORE_NOT_CONFIGURED"})
    return repository


@router.get("/retention", response_model=PrivacyRetentionPreferences)
def get_retention_preferences(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[PrivacyRepository | None, Depends(get_privacy_repository)],
) -> PrivacyRetentionPreferences:
    settings = get_settings()
    row = require_privacy_repository(repository).get_retention_preferences(account.user_id)
    return PrivacyRetentionPreferences(
        **row,
        enforcement_enabled=settings.privacy_retention_enabled,
    )


@router.put("/retention", response_model=PrivacyRetentionPreferences)
def update_retention_preferences(
    payload: PrivacyRetentionPreferencesUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[PrivacyRepository | None, Depends(get_privacy_repository)],
) -> PrivacyRetentionPreferences:
    settings = get_settings()
    row = require_privacy_repository(repository).update_retention_preferences(
        account.user_id,
        payload.audio_retention_days,
        payload.transcript_retention_days,
        payload.embedding_retention_days,
    )
    return PrivacyRetentionPreferences(
        **row,
        enforcement_enabled=settings.privacy_retention_enabled,
    )


@router.get("/internal/cron/retention")
def run_privacy_retention(
    authorization: str | None = Header(default=None),
) -> dict[str, object]:
    settings = get_settings()
    expected = f"Bearer {settings.cron_secret}" if settings.cron_secret else None
    if not expected or not authorization or not secrets.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail={"code": "CRON_UNAUTHORIZED"})
    if not settings.privacy_retention_enabled:
        return {
            "status": "disabled",
            "deleted": {
                "audio_objects_deleted": 0,
                "transcripts_deleted": 0,
                "embeddings_deleted": 0,
                "inference_payloads_deleted": 0,
            },
        }
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(status_code=503, detail={"code": "PRIVACY_STORE_NOT_CONFIGURED"})
    repository = PrivacyRepository(settings.supabase_url, settings.supabase_service_role_key)
    storage = SupabaseStorage(
        settings.supabase_url,
        settings.supabase_service_role_key,
        settings.audio_storage_bucket,
    )
    try:
        worker = PrivacyRetentionWorker(repository, storage, enabled=True)
        counts = worker.run_once()
        return {"status": "completed", "deleted": counts}
    finally:
        repository.close()
        storage.close()
