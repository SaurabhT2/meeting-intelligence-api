import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.meeting_capture.repository import MeetingCaptureRepository
from app.providers.google_meet_capture import (
    GOOGLE_MEET_READONLY_SCOPE,
    build_google_meet_authorization_url,
)
from app.providers.google_workspace import (
    create_pkce_pair,
    exchange_authorization_code,
    fetch_google_profile,
)
from app.schemas.account import AuthenticatedAccount

router = APIRouter(tags=["meeting-capture"])


def get_meeting_capture_repository() -> MeetingCaptureRepository | None:
    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        return MeetingCaptureRepository(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
    return None


def require_meeting_capture_repository(
    repository: Annotated[
        MeetingCaptureRepository | None,
        Depends(get_meeting_capture_repository),
    ],
) -> MeetingCaptureRepository:
    if repository is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "MEETING_CAPTURE_STORE_UNAVAILABLE"},
        )
    return repository


@router.get("/connections")
def list_meeting_capture_connections(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
) -> dict:
    """List only the authenticated owner's provider connection metadata."""
    return {"connections": repository.list_connections(account.user_id)}


@router.post("/google-meet/oauth/start")
def start_google_meet_oauth(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
) -> dict:
    """Start a separate, read-only Google Meet OAuth grant."""
    settings = get_settings()
    if not all(
        (
            settings.google_meet_oauth_client_id,
            settings.google_meet_oauth_client_secret,
            settings.google_meet_oauth_redirect_uri,
        )
    ):
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_MEET_OAUTH_NOT_CONFIGURED"},
        )

    state = secrets.token_urlsafe(32)
    verifier, challenge = create_pkce_pair()
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    expires_at = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
    repository.create_oauth_state(
        account.user_id,
        "google_meet",
        state_hash,
        verifier,
        expires_at,
    )
    return {
        "provider": "google_meet",
        "authorization_url": build_google_meet_authorization_url(
            settings.google_meet_oauth_client_id,
            settings.google_meet_oauth_redirect_uri,
            state,
            challenge,
        ),
        "requested_scopes": ["openid", "email", "profile", GOOGLE_MEET_READONLY_SCOPE],
        "expires_in_seconds": 600,
    }


@router.get("/google-meet/oauth/callback")
def complete_google_meet_oauth(
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
    code: str | None = Query(default=None, min_length=1),
    state: str = Query(min_length=20, max_length=256),
    error: str | None = None,
) -> dict:
    """Complete the one-time PKCE callback and persist credentials in Vault."""
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    state_row = repository.consume_oauth_state(state_hash)
    if not state_row or state_row.get("provider") != "google_meet":
        raise HTTPException(
            status_code=400,
            detail={"code": "GOOGLE_MEET_OAUTH_STATE_INVALID_OR_EXPIRED"},
        )
    if error:
        raise HTTPException(
            status_code=400,
            detail={"code": "GOOGLE_MEET_OAUTH_DENIED"},
        )
    if not code:
        raise HTTPException(
            status_code=400,
            detail={"code": "GOOGLE_MEET_OAUTH_CODE_MISSING"},
        )

    settings = get_settings()
    if not all(
        (
            settings.google_meet_oauth_client_id,
            settings.google_meet_oauth_client_secret,
            settings.google_meet_oauth_redirect_uri,
        )
    ):
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_MEET_OAUTH_NOT_CONFIGURED"},
        )

    try:
        with httpx.Client(timeout=20.0, follow_redirects=False, trust_env=False) as client:
            token = exchange_authorization_code(
                client,
                code=code,
                verifier=state_row["code_verifier"],
                client_id=settings.google_meet_oauth_client_id,
                client_secret=settings.google_meet_oauth_client_secret,
                redirect_uri=settings.google_meet_oauth_redirect_uri,
            )
            profile = fetch_google_profile(client, token["access_token"])
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_MEET_OAUTH_EXCHANGE_FAILED"},
        ) from exc

    scopes = str(token.get("scope") or "").split()
    if GOOGLE_MEET_READONLY_SCOPE not in scopes:
        raise HTTPException(
            status_code=403,
            detail={"code": "GOOGLE_MEET_READONLY_SCOPE_NOT_GRANTED"},
        )

    external_account_id = profile.get("sub")
    if not isinstance(external_account_id, str) or not external_account_id:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_MEET_ACCOUNT_ID_MISSING"},
        )

    expires_at = int(datetime.now(UTC).timestamp()) + int(token.get("expires_in", 3600))
    connection = repository.store_credentials(
        owner_id=state_row["owner_id"],
        provider="google_meet",
        external_account_id=external_account_id,
        scopes=scopes,
        metadata={"email": profile.get("email"), "name": profile.get("name")},
        access_token=token["access_token"],
        refresh_token=token["refresh_token"],
        expires_at=expires_at,
    )
    return {"connection": connection}
