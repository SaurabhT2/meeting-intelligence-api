import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from typing import Annotated, Any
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
    get_gmail_profile_history_id,
    list_google_calendar_events,
)
from app.schemas.account import AuthenticatedAccount
from app.schemas.phase5 import WebhookSubscriptionCreate

router = APIRouter(tags=["integrations"])


def _google_workspace_oauth_client_id(settings: Any) -> str | None:
    """Reuse the production Google OAuth client shared with Google Meet."""
    return settings.google_oauth_client_id or settings.google_meet_oauth_client_id


def _google_workspace_oauth_client_secret(settings: Any) -> str | None:
    """Reuse the production Google OAuth client secret shared with Google Meet."""
    return settings.google_oauth_client_secret or settings.google_meet_oauth_client_secret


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
            _google_workspace_oauth_client_id(settings),
            _google_workspace_oauth_client_secret(settings),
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
            _google_workspace_oauth_client_id(settings),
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
            _google_workspace_oauth_client_id(settings),
            _google_workspace_oauth_client_secret(settings),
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
                client_id=_google_workspace_oauth_client_id(settings),
                client_secret=_google_workspace_oauth_client_secret(settings),
                redirect_uri=settings.google_oauth_redirect_uri,
            )
            profile = fetch_google_profile(client, token["access_token"])
            initial_gmail_history_id = get_gmail_profile_history_id(client, token["access_token"])
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_OAUTH_EXCHANGE_FAILED"},
        ) from exc
    scopes = str(token.get("scope") or "").split()
    required = {
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/gmail.metadata",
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
    require_repository(repository).initialize_gmail_delivery_sync(
        state_row["owner_id"], initial_gmail_history_id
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


@router.get("/gmail/delivery-status")
def list_gmail_delivery_status(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> dict:
    """Return metadata-only delivery reconciliation for the authenticated owner."""
    rows = require_repository(repository).list_gmail_delivery_tracking(account.user_id)
    return {
        "items": rows,
        "message_body_accessed": False,
        "delivery_semantics": (
            "A detected bounce notice is evidence of a delivery failure notification, "
            "not a positive delivery receipt. Other messages remain sent_unconfirmed."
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
    if (
        not _google_workspace_oauth_client_id(settings)
        or not _google_workspace_oauth_client_secret(settings)
    ):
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
                _google_workspace_oauth_client_id(settings),
                _google_workspace_oauth_client_secret(settings),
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


def _google_calendar_event_record(event: dict[str, Any], now: str) -> dict[str, Any] | None:
    event_id = event.get("id")
    if not isinstance(event_id, str) or not event_id:
        return None
    start = event.get("start") if isinstance(event.get("start"), dict) else {}
    end = event.get("end") if isinstance(event.get("end"), dict) else {}
    return {
        "provider_event_id": event_id,
        "status": str(event.get("status") or "confirmed"),
        "summary": event.get("summary"),
        "description": event.get("description"),
        "location": event.get("location"),
        "start_value": start.get("dateTime") or start.get("date"),
        "start_timezone": start.get("timeZone"),
        "end_value": end.get("dateTime") or end.get("date"),
        "end_timezone": end.get("timeZone"),
        "html_link": event.get("htmlLink"),
        "provider_updated_at": event.get("updated"),
        "etag": event.get("etag"),
        "updated_at": now,
    }


def _validate_calendar_time_bound(value: str | None, field: str) -> None:
    if value is None:
        return
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "GOOGLE_CALENDAR_INVALID_TIME_BOUND", "field": field},
        ) from exc
    if parsed.tzinfo is None:
        raise HTTPException(
            status_code=422,
            detail={"code": "GOOGLE_CALENDAR_TIMEZONE_REQUIRED", "field": field},
        )


@router.post("/google/calendar/sync")
def sync_google_calendar_for_owner(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
    time_min: str | None = Query(default=None, max_length=64),
    time_max: str | None = Query(default=None, max_length=64),
    max_results: int = Query(default=2500, ge=1, le=2500),
    max_pages: int = Query(default=5, ge=1, le=5),
) -> dict:
    """Sync a bounded batch of primary-calendar events and persist its cursor."""
    from app.core.config import get_settings

    settings = get_settings()
    if (
        not _google_workspace_oauth_client_id(settings)
        or not _google_workspace_oauth_client_secret(settings)
    ):
        raise HTTPException(status_code=503, detail={"code": "GOOGLE_OAUTH_NOT_CONFIGURED"})

    workflow_repository = require_repository(repository)
    worker_id = f"api-calendar-{secrets.token_urlsafe(18)}"
    if not workflow_repository.acquire_google_calendar_sync_lease(account.user_id, worker_id):
        raise HTTPException(
            status_code=409,
            detail={"code": "GOOGLE_CALENDAR_SYNC_ALREADY_RUNNING"},
        )

    try:
        state = workflow_repository.get_google_calendar_sync_state(account.user_id) or {}
        pending_page_token = state.get("pending_page_token")

        if pending_page_token:
            if time_min is not None or time_max is not None:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "GOOGLE_CALENDAR_SYNC_IN_PROGRESS",
                        "message": "Resume the pending sync without changing its time window.",
                    },
                )
            effective_time_min = state.get("pending_time_min")
            effective_time_max = state.get("pending_time_max")
            sync_token = state.get("sync_token")
            page_token = pending_page_token
        else:
            sync_token = state.get("sync_token")
            page_token = None
            if sync_token and (time_min is not None or time_max is not None):
                raise HTTPException(
                    status_code=422,
                    detail={"code": "GOOGLE_CALENDAR_FULL_SYNC_REQUIRES_RESET"},
                )
            effective_time_min = time_min
            effective_time_max = time_max
            if not sync_token and effective_time_min is None:
                effective_time_min = (datetime.now(UTC) - timedelta(days=90)).isoformat()

        _validate_calendar_time_bound(effective_time_min, "time_min")
        _validate_calendar_time_bound(effective_time_max, "time_max")
        if effective_time_min and effective_time_max:
            try:
                minimum = datetime.fromisoformat(effective_time_min.replace("Z", "+00:00"))
                maximum = datetime.fromisoformat(effective_time_max.replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "GOOGLE_CALENDAR_INVALID_TIME_RANGE"},
                ) from exc
            if minimum >= maximum:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "GOOGLE_CALENDAR_INVALID_TIME_RANGE"},
                )

        record = workflow_repository.get_google_credentials(account.user_id, "google_calendar")
        credentials = record.get("credentials")
        if not isinstance(credentials, dict):
            raise ValueError("Google Calendar credentials are unavailable.")

        events_upserted = 0
        pages_processed = 0
        result: dict = {}
        with httpx.Client(timeout=25.0, follow_redirects=False, trust_env=False) as client:
            fresh = ensure_fresh_access_token(
                client,
                credentials,
                _google_workspace_oauth_client_id(settings),
                _google_workspace_oauth_client_secret(settings),
            )
            while pages_processed < max_pages:
                result = list_google_calendar_events(
                    client,
                    fresh["access_token"],
                    time_min=effective_time_min if not sync_token else None,
                    time_max=effective_time_max if not sync_token else None,
                    page_token=page_token,
                    sync_token=sync_token,
                    max_results=max_results,
                )
                now = datetime.now(UTC).isoformat()
                event_rows = [
                    row
                    for event in result.get("items", [])
                    if isinstance(event, dict)
                    if (row := _google_calendar_event_record(event, now)) is not None
                ]
                events_upserted += workflow_repository.upsert_google_calendar_events(
                    account.user_id, event_rows
                )
                pages_processed += 1
                page_token = result.get("next_page_token")
                if not page_token:
                    break

        now = datetime.now(UTC).isoformat()
        if page_token:
            workflow_repository.save_google_calendar_sync_state(
                account.user_id,
                {
                    "sync_token": sync_token,
                    "pending_page_token": page_token,
                    "pending_time_min": effective_time_min if not sync_token else None,
                    "pending_time_max": effective_time_max if not sync_token else None,
                    "last_sync_status": "syncing",
                    "last_error": None,
                    "next_sync_at": (datetime.now(UTC) + timedelta(minutes=1)).isoformat(),
                },
            )
            return {
                "provider": "google_calendar",
                "status": "syncing",
                "pages_processed": pages_processed,
                "events_upserted": events_upserted,
                "has_more": True,
                "message": (
                    "Call this endpoint again without time bounds to resume the pending sync."
                ),
            }

        next_sync_token = result.get("next_sync_token") or sync_token
        if not next_sync_token:
            workflow_repository.save_google_calendar_sync_state(
                account.user_id,
                {
                    "last_sync_status": "idle",
                    "last_error": "Google Calendar did not return a final sync cursor.",
                    "next_sync_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
                },
            )
            raise HTTPException(
                status_code=502,
                detail={"code": "GOOGLE_CALENDAR_SYNC_TOKEN_MISSING"},
            )
        workflow_repository.save_google_calendar_sync_state(
            account.user_id,
            {
                "sync_token": next_sync_token,
                "pending_page_token": None,
                "pending_time_min": None,
                "pending_time_max": None,
                "last_sync_status": "synced",
                "last_synced_at": now,
                "last_error": None,
                "next_sync_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat(),
            },
        )
        return {
            "provider": "google_calendar",
            "status": "synced",
            "pages_processed": pages_processed,
            "events_upserted": events_upserted,
            "has_more": False,
            "last_synced_at": now,
        }
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 410:
            workflow_repository.save_google_calendar_sync_state(
                account.user_id,
                {
                    "sync_token": None,
                    "pending_page_token": None,
                    "pending_time_min": None,
                    "pending_time_max": None,
                    "last_sync_status": "reset_required",
                    "last_error": "Google invalidated the incremental sync token.",
                    "next_sync_at": (datetime.now(UTC) + timedelta(minutes=1)).isoformat(),
                },
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "GOOGLE_CALENDAR_SYNC_TOKEN_EXPIRED",
                    "message": (
                        "The saved Google sync token expired. Retry to start a fresh bounded sync."
                    ),
                },
            ) from exc
        workflow_repository.save_google_calendar_sync_state(
            account.user_id,
            {
                "last_sync_status": "idle",
                "last_error": f"Google Calendar returned HTTP {exc.response.status_code}.",
                "next_sync_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            },
        )
        raise HTTPException(
            status_code=502, detail={"code": "GOOGLE_CALENDAR_SYNC_FAILED"}
        ) from exc
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        workflow_repository.save_google_calendar_sync_state(
            account.user_id,
            {
                "last_sync_status": "idle",
                "last_error": f"Calendar sync failed ({type(exc).__name__}).",
                "next_sync_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            },
        )
        raise HTTPException(
            status_code=503, detail={"code": "GOOGLE_CALENDAR_CONNECTION_UNAVAILABLE"}
        ) from exc
    finally:
        workflow_repository.release_google_calendar_sync_lease(account.user_id, worker_id)


@router.get("/google/calendar/sync-state")
def get_google_calendar_sync_state_for_owner(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> dict:
    state = require_repository(repository).get_google_calendar_sync_state(account.user_id)
    return {
        "provider": "google_calendar",
        "status": (state or {}).get("last_sync_status", "idle"),
        "has_sync_cursor": bool((state or {}).get("sync_token")),
        "has_pending_page": bool((state or {}).get("pending_page_token")),
        "last_synced_at": (state or {}).get("last_synced_at"),
        "last_attempt_at": (state or {}).get("last_attempt_at"),
        "next_sync_at": (state or {}).get("next_sync_at"),
        "last_error": (state or {}).get("last_error"),
    }


@router.get("/google/calendar/synced-events")
def list_synced_google_calendar_events_for_owner(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict]:
    return require_repository(repository).list_synced_google_calendar_events(account.user_id, limit)
