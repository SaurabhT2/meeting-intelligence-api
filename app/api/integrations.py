import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.dependencies import get_current_account
from app.api.workflows import get_workflow_repository, require_repository
from app.jobs.workflow_repository import WorkflowRepository
from app.providers.google_workspace import (
    GOOGLE_SCOPES,
    build_authorization_url,
    create_pkce_pair,
    ensure_fresh_access_token,
    exchange_authorization_code,
    fetch_google_profile,
    list_google_calendar_events,
)
from app.schemas.account import AuthenticatedAccount
from app.schemas.phase5 import WebhookSubscriptionCreate

router = APIRouter(tags=["integrations"])

PROVIDERS = [
    {
        "provider": "google_calendar",
        "category": "calendar",
        "mode": "OAuth",
        "status": "available; Google OAuth connect flow implemented",
    },
    {
        "provider": "microsoft_calendar",
        "category": "calendar",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "gmail",
        "category": "email",
        "mode": "OAuth",
        "status": "available; Google OAuth connect flow implemented",
    },
    {
        "provider": "microsoft_outlook",
        "category": "email",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "notion",
        "category": "task_project",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "asana",
        "category": "task_project",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "trello",
        "category": "task_project",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "jira",
        "category": "task_project",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "hubspot",
        "category": "crm",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "salesforce",
        "category": "crm",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "webhook",
        "category": "automation",
        "mode": "HMAC-signed HTTPS",
        "status": "available",
    },
    {
        "provider": "mcp",
        "category": "ai_access",
        "mode": "Bearer-token JSON-RPC",
        "status": "available",
    },
]


def _reject_private_ip_literal(target: str) -> None:
    host = (urlsplit(target).hostname or "").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise HTTPException(status_code=422, detail={"code": "WEBHOOK_HOST_NOT_PUBLIC"})
    try:
        address = ip_address(host)
    except ValueError:
        return
    if not address.is_global:
        raise HTTPException(status_code=422, detail={"code": "WEBHOOK_HOST_NOT_PUBLIC"})


@router.get("/providers")
def list_integration_providers(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> dict:
    return {
        "providers": PROVIDERS,
        "connections": require_repository(repository).list_integrations(account.user_id),
        "webhooks": require_repository(repository).list_webhooks(account.user_id),
    }


@router.get("/webhooks")
def list_webhooks(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> list[dict]:
    return require_repository(repository).list_webhooks(account.user_id)


@router.post("/webhooks", status_code=201)
def create_webhook(
    payload: WebhookSubscriptionCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> dict:
    _reject_private_ip_literal(str(payload.target_url))
    return require_repository(repository).create_webhook(
        account.user_id, payload.model_dump(mode="json")
    )


@router.delete("/webhooks/{webhook_id}", status_code=204)
def delete_webhook(
    webhook_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> None:
    if not require_repository(repository).delete_webhook(account.user_id, str(webhook_id)):
        raise HTTPException(status_code=404, detail={"code": "WEBHOOK_NOT_FOUND"})


@router.post("/oauth/google/start")
def start_google_workspace_oauth(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> dict:
    from app.core.config import get_settings

    settings = get_settings()
    if not all(
        (
            settings.google_oauth_client_id,
            settings.google_oauth_client_secret,
            settings.google_oauth_redirect_uri,
        )
    ):
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_OAUTH_NOT_CONFIGURED"},
        )

    state = secrets.token_urlsafe(32)
    verifier, challenge = create_pkce_pair()
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    expires_at = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
    require_repository(repository).create_oauth_state(
        account.user_id, "gmail", state_hash, verifier, expires_at
    )
    return {
        "provider": "google_workspace",
        "authorization_url": build_authorization_url(
            settings.google_oauth_client_id,
            settings.google_oauth_redirect_uri,
            state,
            challenge,
        ),
        "expires_in_seconds": 600,
        "requested_scopes": list(GOOGLE_SCOPES),
    }


@router.get("/oauth/google/callback")
def complete_google_workspace_oauth(
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
    code: str | None = Query(default=None, min_length=1),
    state: str = Query(min_length=20, max_length=256),
    error: str | None = None,
) -> dict:
    from app.core.config import get_settings

    if error:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "GOOGLE_OAUTH_DENIED",
                "message": "Google authorization was not granted.",
            },
        )
    if not code:
        raise HTTPException(status_code=400, detail={"code": "GOOGLE_OAUTH_CODE_MISSING"})

    settings = get_settings()
    if not all(
        (
            settings.google_oauth_client_id,
            settings.google_oauth_client_secret,
            settings.google_oauth_redirect_uri,
        )
    ):
        raise HTTPException(status_code=503, detail={"code": "GOOGLE_OAUTH_NOT_CONFIGURED"})

    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    state_row = require_repository(repository).consume_oauth_state(state_hash)
    if not state_row:
        raise HTTPException(
            status_code=400,
            detail={"code": "GOOGLE_OAUTH_STATE_INVALID_OR_EXPIRED"},
        )

    try:
        with httpx.Client(timeout=20.0, follow_redirects=False, trust_env=False) as client:
            token = exchange_authorization_code(
                client,
                code=code,
                verifier=state_row["code_verifier"],
                client_id=settings.google_oauth_client_id,
                client_secret=settings.google_oauth_client_secret,
                redirect_uri=settings.google_oauth_redirect_uri,
            )
            profile = fetch_google_profile(client, token["access_token"])
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_OAUTH_EXCHANGE_FAILED"},
        ) from exc
    scopes = str(token.get("scope") or "").split()
    required = {
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/calendar.events",
    }
    if not required.issubset(set(scopes)):
        raise HTTPException(
            status_code=403,
            detail={"code": "GOOGLE_REQUIRED_SCOPES_MISSING"},
        )

    expires_at = int(datetime.now(UTC).timestamp()) + int(token.get("expires_in", 3600))
    result = require_repository(repository).store_google_workspace_credentials(
        state_row["owner_id"],
        str(profile["email"]).lower(),
        {"email": str(profile["email"]).lower(), "name": profile.get("name")},
        token["access_token"],
        token["refresh_token"],
        expires_at,
        scopes,
    )
    return {
        "provider": "google_workspace",
        "status": result.get("status", "connected"),
        "account": str(profile["email"]).lower(),
        "connected_services": ["gmail", "google_calendar"],
        "message": (
            "Gmail and Google Calendar are connected. "
            "External actions still require explicit in-app approval."
        ),
    }


@router.get("/google/calendar/events")
def list_google_calendar_events_for_owner(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
    time_min: str | None = Query(default=None, max_length=64),
    time_max: str | None = Query(default=None, max_length=64),
    page_token: str | None = Query(default=None, max_length=2048),
    sync_token: str | None = Query(default=None, max_length=2048),
    max_results: int = Query(default=100, ge=1, le=2500),
) -> dict:
    from app.core.config import get_settings

    settings = get_settings()
    if sync_token and (time_min or time_max):
        raise HTTPException(
            status_code=422,
            detail={"code": "GOOGLE_CALENDAR_SYNC_WINDOW_CONFLICT"},
        )
    if not settings.google_oauth_client_id or not settings.google_oauth_client_secret:
        raise HTTPException(status_code=503, detail={"code": "GOOGLE_OAUTH_NOT_CONFIGURED"})
    workflow_repository = require_repository(repository)
    try:
        record = workflow_repository.get_google_credentials(account.user_id, "google_calendar")
        credentials = record.get("credentials")
        if not isinstance(credentials, dict):
            raise ValueError("Google Calendar credentials are unavailable.")
        with httpx.Client(timeout=25.0, follow_redirects=False, trust_env=False) as client:
            fresh = ensure_fresh_access_token(
                client,
                credentials,
                settings.google_oauth_client_id,
                settings.google_oauth_client_secret,
            )
            return list_google_calendar_events(
                client,
                fresh["access_token"],
                time_min=time_min,
                time_max=time_max,
                page_token=page_token,
                sync_token=sync_token,
                max_results=max_results,
            )
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502, detail={"code": "GOOGLE_CALENDAR_LIST_FAILED"}
        ) from exc
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=503, detail={"code": "GOOGLE_CALENDAR_CONNECTION_UNAVAILABLE"}
        ) from exc

