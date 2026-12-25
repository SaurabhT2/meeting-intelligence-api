import logging
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.privacy_repository import PrivacyRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.privacy import AccountDeletionRequest
from app.storage.supabase import SupabaseStorage

router = APIRouter()
current_account_dependency = Depends(get_current_account)


@router.get("/me", response_model=AuthenticatedAccount, tags=["account"])
def get_my_account(
    account: AuthenticatedAccount = current_account_dependency,
) -> AuthenticatedAccount:
    return account


logger = logging.getLogger(__name__)


def _privacy_repository() -> PrivacyRepository:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(status_code=503, detail={"code": "PRIVACY_STORE_NOT_CONFIGURED"})
    return PrivacyRepository(settings.supabase_url, settings.supabase_service_role_key)


def _storage_paths(storage: SupabaseStorage, owner_id: str) -> list[str]:
    paths: list[str] = []
    cursor: str | None = None
    prefix = owner_id.strip("/")
    while True:
        try:
            page = storage.list_objects(prefix, limit=1000, cursor=cursor, with_delimiter=False)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return paths
            raise
        for item in page.get("objects", []):
            name = item.get("name")
            if not isinstance(name, str) or not name:
                continue
            object_path = name.lstrip("/")
            if not object_path.startswith(f"{prefix}/"):
                object_path = f"{prefix}/{object_path}"
            paths.append(object_path)
        if not page.get("hasNext"):
            break
        cursor = page.get("nextCursor")
        if not isinstance(cursor, str) or not cursor:
            raise RuntimeError("Storage returned another page without a cursor.")
    return list(dict.fromkeys(paths))


@router.get("/account/export")
def export_account_data(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
) -> JSONResponse:
    settings = get_settings()
    repository = _privacy_repository()
    audio_storage = SupabaseStorage(
        settings.supabase_url, settings.supabase_service_role_key, settings.audio_storage_bucket
    )
    photo_storage = SupabaseStorage(
        settings.supabase_url, settings.supabase_service_role_key, settings.photo_storage_bucket
    )
    try:
        data = repository.export_owner_data(account.user_id)
        data["account"] = {
            "user_id": account.user_id,
            "email": account.email,
        }
        files: list[dict[str, object]] = []
        bucket_paths = {
            settings.audio_storage_bucket: set(_storage_paths(audio_storage, account.user_id)),
            settings.photo_storage_bucket: set(_storage_paths(photo_storage, account.user_id)),
        }
        bucket_paths[settings.audio_storage_bucket].update(
            repository.list_live_chunk_paths(account.user_id)
        )
        for bucket, paths in bucket_paths.items():
            storage = audio_storage if bucket == settings.audio_storage_bucket else photo_storage
            for object_path in sorted(paths):
                if not storage.object_exists(object_path):
                    continue
                signed = storage.create_signed_download_url(object_path, expires_in_seconds=3600)
                files.append(
                    {
                        "bucket": bucket,
                        "path": object_path,
                        "download_url": signed["signed_url"],
                        "expires_in_seconds": signed["expires_in_seconds"],
                    }
                )
        data["files"] = files
        return JSONResponse(
            content=data,
            headers={
                "Content-Disposition": 'attachment; filename="meeting-intelligence-export.json"'
            },
        )
    finally:
        repository.close()
        audio_storage.close()
        photo_storage.close()


@router.delete("/account/me")
def delete_account(
    payload: AccountDeletionRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
) -> dict[str, str]:
    if payload.confirmation != "DELETE MY ACCOUNT":
        raise HTTPException(
            status_code=422,
            detail={"code": "ACCOUNT_DELETION_CONFIRMATION_REQUIRED"},
        )
    settings = get_settings()
    repository = _privacy_repository()
    audio_storage = SupabaseStorage(
        settings.supabase_url, settings.supabase_service_role_key, settings.audio_storage_bucket
    )
    photo_storage = SupabaseStorage(
        settings.supabase_url, settings.supabase_service_role_key, settings.photo_storage_bucket
    )
    try:
        # Enumerate all objects before mutation; if listing fails, leave the account intact.
        audio_paths = set(_storage_paths(audio_storage, account.user_id))
        audio_paths.update(repository.list_live_chunk_paths(account.user_id))
        photo_paths = set(_storage_paths(photo_storage, account.user_id))
        for object_path in sorted(audio_paths):
            if audio_storage.object_exists(object_path):
                audio_storage.delete(object_path)
        for object_path in sorted(photo_paths):
            if photo_storage.object_exists(object_path):
                photo_storage.delete(object_path)
        repository.prepare_owner_account_deletion(account.user_id)
        repository.delete_owner_vault_secrets(account.user_id)
        repository.delete_auth_user(account.user_id)
        return {"status": "deleted"}
    except Exception as exc:
        logger.exception("Account-wide deletion failed for owner %s", account.user_id)
        raise HTTPException(
            status_code=502,
            detail={
                "code": "ACCOUNT_DELETION_INCOMPLETE",
                "message": (
                    "Account deletion did not complete. Retry or contact support "
                    "before assuming data has been removed."
                ),
            },
        ) from exc
    finally:
        repository.close()
        audio_storage.close()
        photo_storage.close()
