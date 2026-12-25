from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.privacy_repository import PrivacyRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.privacy import (
    PrivacyRetentionPreferences,
    PrivacyRetentionPreferencesUpdate,
)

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
    row = require_privacy_repository(repository).get_retention_preferences(account.user_id)
    return PrivacyRetentionPreferences(**row)


@router.put("/retention", response_model=PrivacyRetentionPreferences)
def update_retention_preferences(
    payload: PrivacyRetentionPreferencesUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[PrivacyRepository | None, Depends(get_privacy_repository)],
) -> PrivacyRetentionPreferences:
    row = require_privacy_repository(repository).update_retention_preferences(
        account.user_id,
        payload.audio_retention_days,
        payload.transcript_retention_days,
        payload.embedding_retention_days,
    )
    return PrivacyRetentionPreferences(**row)
