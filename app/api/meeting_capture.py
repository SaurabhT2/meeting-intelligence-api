import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.assistant_job_repository import MeetingAssistantJobRepository
from app.meeting_capture.contracts import (
    ExternalMeetingIdentity,
    MeetingCaptureProvider,
    canonical_meeting_key,
)
from app.meeting_capture.google_meet_adapter import MEET_API_BASE_URL, GoogleMeetAdapter
from app.meeting_capture.google_workspace_events import (
    GooglePushValidationError,
    parse_google_meet_pubsub_push,
    verify_google_pubsub_push_token,
)
from app.meeting_capture.google_workspace_events_adapter import (
    GOOGLE_WORKSPACE_EVENTS_BASE_URL,
    GoogleWorkspaceEventsAdapter,
)
from app.meeting_capture.repository import MeetingCaptureRepository
from app.providers.google_meet_capture import (
    GOOGLE_CALENDAR_READONLY_SCOPE,
    GOOGLE_MEET_READONLY_SCOPE,
    build_google_meet_authorization_url,
    build_google_meet_calendar_authorization_url,
)
from app.providers.google_workspace import (
    create_pkce_pair,
    ensure_fresh_access_token,
    exchange_authorization_code,
    fetch_google_profile,
    list_google_calendar_events,
)
from app.schemas.account import AuthenticatedAccount

logger = logging.getLogger(__name__)
router = APIRouter(tags=["meeting-capture"])
MAX_GOOGLE_MEET_TRANSCRIPT_WINDOW = timedelta(days=30)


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


def require_pubsub_quota_open(repository: MeetingCaptureRepository) -> dict:
    """Fail closed unless the central, fresh billing-scope meter explicitly permits work."""
    try:
        decision = repository.get_pubsub_quota_gate()
    except (httpx.HTTPError, RuntimeError, ValueError, AttributeError) as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "PUBSUB_QUOTA_STATE_UNAVAILABLE"},
        ) from exc
    if decision.get("state") not in {"NORMAL", "WARNING"}:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "PUBSUB_QUOTA_CIRCUIT_CLOSED",
                "state": decision.get("state") or "UNKNOWN",
                "reason": decision.get("trip_reason") or "meter_unverified_or_unavailable",
            },
        )
    return decision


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


@router.get("/google-meet/oauth/callback", response_model=None)
def complete_google_meet_oauth(
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
    code: str | None = Query(default=None, min_length=1),
    state: str = Query(min_length=20, max_length=256),
    error: str | None = None,
) -> dict | RedirectResponse:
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
    if settings.google_meet_oauth_success_redirect_uri:
        return RedirectResponse(
            url=f"{settings.google_meet_oauth_success_redirect_uri.rstrip('/?#')}?meeting_capture=connected",
            status_code=303,
        )
    return {"connection": connection}


@router.post("/google-meet/connections/{connection_id}/sync")
async def sync_google_meet_connection(
    connection_id: str,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
    time_min: Annotated[datetime, Query()],
    time_max: Annotated[datetime, Query()],
    max_meetings: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict:
    """Discover and ingest a bounded window of Google Meet transcripts into MI."""
    if time_min.tzinfo is None or time_max.tzinfo is None or time_min >= time_max:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_SYNC_TIME_RANGE"},
        )
    if time_max - time_min > MAX_GOOGLE_MEET_TRANSCRIPT_WINDOW:
        raise HTTPException(
            status_code=422,
            detail={"code": "SYNC_WINDOW_EXCEEDS_30_DAYS"},
        )

    try:
        stored = repository.get_credentials(account.user_id, connection_id)
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "GOOGLE_MEET_CONNECTION_NOT_FOUND"},
        ) from exc
    if stored.get("provider") != "google_meet":
        raise HTTPException(
            status_code=404,
            detail={"code": "GOOGLE_MEET_CONNECTION_NOT_FOUND"},
        )

    scopes = stored.get("granted_scopes") or []
    if GOOGLE_MEET_READONLY_SCOPE not in scopes:
        raise HTTPException(
            status_code=403,
            detail={"code": "GOOGLE_MEET_READONLY_SCOPE_NOT_GRANTED"},
        )
    settings = get_settings()
    if not settings.google_meet_oauth_client_id or not settings.google_meet_oauth_client_secret:
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_MEET_OAUTH_NOT_CONFIGURED"},
        )

    credentials = stored.get("credentials") or {}
    try:
        with httpx.Client(timeout=20.0, trust_env=False) as token_client:
            fresh = ensure_fresh_access_token(
                token_client,
                credentials,
                settings.google_meet_oauth_client_id,
                settings.google_meet_oauth_client_secret,
            )
        if fresh != credentials:
            metadata = stored.get("metadata") or {}
            repository.store_credentials(
                owner_id=account.user_id,
                provider="google_meet",
                external_account_id=stored["external_account_id"],
                scopes=scopes,
                metadata=metadata,
                access_token=fresh["access_token"],
                refresh_token=fresh["refresh_token"],
                expires_at=int(fresh["expires_at"]),
            )
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_MEET_TOKEN_REFRESH_FAILED"},
        ) from exc

    discovered = 0
    ingested = 0
    skipped = 0
    processed_meetings = 0
    semantic_index_meeting_ids: set[str] = set()
    page_token = None

    try:
        async with httpx.AsyncClient(base_url=MEET_API_BASE_URL, timeout=30.0) as meet_client:
            adapter = GoogleMeetAdapter(
                owner_id=account.user_id,
                provider_account_id=stored["external_account_id"],
                access_token=fresh["access_token"],
                client=meet_client,
            )
            while processed_meetings < max_meetings:
                identities, page_token = await adapter.list_meetings(
                    provider_account_id=stored["external_account_id"],
                    time_min=time_min,
                    time_max=time_max,
                    page_token=page_token,
                )
                if not identities:
                    break
                for identity in identities:
                    if processed_meetings >= max_meetings:
                        break
                    processed_meetings += 1
                    link = repository.upsert_external_meeting_link(
                        account.user_id,
                        {
                            "connection_id": connection_id,
                            "provider": "google_meet",
                            "external_account_id": stored["external_account_id"],
                            "provider_meeting_id": identity.provider_meeting_id,
                            "provider_occurrence_id": identity.provider_occurrence_id or "",
                            "canonical_key": canonical_meeting_key(identity),
                            "provider_title": identity.provider_title or "Google Meet meeting",
                            "provider_started_at": (
                                identity.started_at.isoformat() if identity.started_at else None
                            ),
                            "provider_ended_at": (
                                identity.ended_at.isoformat() if identity.ended_at else None
                            ),
                            "provider_timezone": identity.provider_timezone,
                            "provider_metadata": {},
                        },
                    )
                    artifacts = await adapter.list_artifacts(identity=identity)
                    for artifact in artifacts:
                        discovered += 1
                        saved = repository.upsert_artifact(
                            account.user_id,
                            {
                                "external_meeting_link_id": link["id"],
                                "provider": "google_meet",
                                "artifact_type": "transcript",
                                "provider_artifact_id": artifact.provider_artifact_id,
                                "source_uri": artifact.source_uri,
                                "captured_at": (
                                    artifact.captured_at.isoformat()
                                    if artifact.captured_at
                                    else None
                                ),
                                "provider_metadata": artifact.provenance,
                            },
                        )
                        if saved.get("status") == "ingested" and saved.get("transcript_id"):
                            if link.get("meeting_id"):
                                semantic_index_meeting_ids.add(str(link["meeting_id"]))
                            skipped += 1
                            continue
                        entries = await adapter.fetch_transcript_entries(
                            identity=identity,
                            transcript_resource_name=artifact.provider_artifact_id,
                        )
                        transcript_lines = []
                        for entry in entries:
                            text_value = str(entry.get("text") or "").strip()
                            if not text_value:
                                continue
                            start = entry.get("start_time")
                            timestamp = start.isoformat() if start else ""
                            participant = entry.get("participant") or {}
                            speaker = (
                                participant.get("displayName")
                                or participant.get("name")
                                or participant.get("resourceName")
                                if isinstance(participant, dict)
                                else ""
                            )
                            prefix = f"[{timestamp}] " if timestamp else ""
                            speaker_prefix = f"{speaker}: " if speaker else ""
                            transcript_lines.append(f"{prefix}{speaker_prefix}{text_value}")
                        transcript_text = "\n".join(transcript_lines).strip()
                        if not transcript_text:
                            skipped += 1
                            continue
                        ingestion = repository.ingest_transcript(
                            account.user_id,
                            saved["id"],
                            transcript_text,
                        )
                        if ingestion.get("meeting_id"):
                            semantic_index_meeting_ids.add(str(ingestion["meeting_id"]))
                        ingested += 1
                if not page_token:
                    break
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        provider_status = ""
        provider_reason = ""
        provider_message = ""
        try:
            provider_error = exc.response.json().get("error", {})
            if isinstance(provider_error, dict):
                provider_status = str(provider_error.get("status") or "")[:80]
                provider_message = str(provider_error.get("message") or "")[:240]
                errors = provider_error.get("errors") or []
                if errors and isinstance(errors[0], dict):
                    provider_reason = str(errors[0].get("reason") or "")[:100]
        except (ValueError, AttributeError):
            pass

        logger.warning(
            "Google Meet sync provider request failed: http_status=%s "
            "provider_status=%s provider_reason=%s provider_message=%s",
            status,
            provider_status or "unknown",
            provider_reason or "unknown",
            provider_message or "unavailable",
        )
        if status in (401, 403):
            code = (
                "GOOGLE_MEET_API_NOT_ENABLED"
                if provider_reason == "SERVICE_DISABLED"
                else "GOOGLE_MEET_SCOPE_INSUFFICIENT"
                if provider_status == "PERMISSION_DENIED" and "scope" in provider_message.lower()
                else "GOOGLE_MEET_ACCESS_DENIED"
            )
        elif status == 429:
            code = "GOOGLE_MEET_RATE_LIMITED"
        else:
            code = "GOOGLE_MEET_SYNC_FAILED"
        raise HTTPException(
            status_code=403 if status in (401, 403) else 429 if status == 429 else 502,
            detail={
                "code": code,
                "provider_http_status": status,
                "provider_status": provider_status or None,
                "provider_reason": provider_reason or None,
                "provider_message": provider_message or None,
            },
        ) from exc
    except (httpx.HTTPError, ValueError, RuntimeError) as exc:
        logger.warning(
            "Google Meet sync failed: exception=%s",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_MEET_SYNC_FAILED"},
        ) from exc

    semantic_index_jobs_queued = 0
    if semantic_index_meeting_ids:
        try:
            index_repository = MeetingAssistantJobRepository(
                settings.supabase_url or "",
                settings.supabase_service_role_key or "",
            )
            index_repository.enqueue_index(
                account.user_id,
                sorted(semantic_index_meeting_ids),
            )
            semantic_index_jobs_queued = 1
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            raise HTTPException(
                status_code=502,
                detail={"code": "MEETING_CAPTURE_SEMANTIC_INDEX_QUEUE_FAILED"},
            ) from exc

    return {
        "provider": "google_meet",
        "meetings_processed": processed_meetings,
        "semantic_index_meetings_queued": len(semantic_index_meeting_ids),
        "semantic_index_jobs_queued": semantic_index_jobs_queued,
        "artifacts_discovered": discovered,
        "transcripts_ingested": ingested,
        "artifacts_skipped": skipped,
        "time_min": time_min.isoformat(),
        "time_max": time_max.isoformat(),
        "bounded_by_max_meetings": processed_meetings >= max_meetings,
    }


def _google_meet_credentials_for_owner(
    repository: MeetingCaptureRepository,
    owner_id: str,
    connection_id: str,
) -> tuple[dict, dict, dict]:
    stored = repository.get_credentials(owner_id, connection_id)
    if stored.get("provider") != "google_meet":
        raise HTTPException(
            status_code=409,
            detail={"code": "GOOGLE_MEET_CONNECTION_INVALID"},
        )
    scopes = stored.get("granted_scopes") or []
    if GOOGLE_MEET_READONLY_SCOPE not in scopes:
        raise HTTPException(
            status_code=403,
            detail={"code": "GOOGLE_MEET_READONLY_SCOPE_REQUIRED"},
        )
    settings = get_settings()
    if not settings.google_meet_oauth_client_id or not settings.google_meet_oauth_client_secret:
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_MEET_OAUTH_NOT_CONFIGURED"},
        )
    credentials = stored.get("credentials") or {}
    try:
        with httpx.Client(timeout=20.0, trust_env=False) as token_client:
            fresh = ensure_fresh_access_token(
                token_client,
                credentials,
                settings.google_meet_oauth_client_id,
                settings.google_meet_oauth_client_secret,
            )
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_MEET_TOKEN_REFRESH_FAILED"},
        ) from exc
    if fresh != credentials:
        repository.store_credentials(
            owner_id=owner_id,
            provider="google_meet",
            external_account_id=str(stored["external_account_id"]),
            scopes=scopes,
            metadata=stored.get("metadata") or {},
            access_token=fresh["access_token"],
            refresh_token=fresh["refresh_token"],
            expires_at=int(fresh["expires_at"]),
        )
    return stored, fresh, settings


def _workspace_subscription_from_operation(
    operation: dict,
    expected_resource: str,
    expected_topic: str,
) -> dict | None:
    if operation.get("error"):
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_CREATE_FAILED"},
        )
    if operation.get("done") is not True:
        return None
    subscription = operation.get("response")
    if not isinstance(subscription, dict):
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_RESPONSE_INVALID"},
        )
    name = subscription.get("name")
    resource = subscription.get("targetResource")
    expires = subscription.get("expireTime")
    notification_endpoint = subscription.get("notificationEndpoint")
    event_types = subscription.get("eventTypes")
    if (
        not isinstance(name, str)
        or not name.startswith("subscriptions/")
        or resource != expected_resource
        or not isinstance(expires, str)
        or not isinstance(notification_endpoint, dict)
        or notification_endpoint.get("pubsubTopic") != expected_topic
        or not isinstance(event_types, list)
        or set(event_types)
        != {
            "google.workspace.meet.conference.v2.started",
            "google.workspace.meet.transcript.v2.fileGenerated",
        }
    ):
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_RESPONSE_INVALID"},
        )
    try:
        expiry = datetime.fromisoformat(expires.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_EXPIRY_INVALID"},
        ) from exc
    if expiry.tzinfo is None or expiry.utcoffset() is None:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_EXPIRY_INVALID"},
        )
    return {
        "workspace_subscription_name": name,
        "workspace_operation_name": None,
        "status": "active",
        "expires_at": expiry.astimezone(UTC).isoformat(),
    }


@router.post("/google-meet/calendar/oauth/start")
def start_google_meet_calendar_oauth(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
) -> dict:
    """Request a separate, explicit read-only Calendar grant for attendee discovery."""
    settings = get_settings()
    if not all(
        (
            settings.google_meet_oauth_client_id,
            settings.google_meet_oauth_client_secret,
            settings.google_meet_calendar_oauth_redirect_uri,
        )
    ):
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_MEET_CALENDAR_OAUTH_NOT_CONFIGURED"},
        )
    state = secrets.token_urlsafe(32)
    verifier, challenge = create_pkce_pair()
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    expires_at = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
    repository.create_oauth_state(
        account.user_id,
        "google_meet_calendar",
        state_hash,
        verifier,
        expires_at,
    )
    return {
        "provider": "google_meet_calendar",
        "authorization_url": build_google_meet_calendar_authorization_url(
            settings.google_meet_oauth_client_id,
            settings.google_meet_calendar_oauth_redirect_uri,
            state,
            challenge,
        ),
        "requested_scopes": [
            "openid",
            "email",
            "profile",
            GOOGLE_MEET_READONLY_SCOPE,
            GOOGLE_CALENDAR_READONLY_SCOPE,
        ],
        "expires_in_seconds": 600,
        "disclosure": (
            "MI will read your primary Google Calendar events to identify meetings "
            "with Google Meet links. It will not create, edit or delete calendar events."
        ),
    }


@router.get("/google-meet/calendar/oauth/callback", response_model=None)
def complete_google_meet_calendar_oauth(
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
    code: str | None = Query(default=None, min_length=1),
    state: str = Query(min_length=20, max_length=256),
    error: str | None = None,
) -> dict | RedirectResponse:
    """Complete the separately consented read-only Calendar grant."""
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    state_row = repository.consume_oauth_state(state_hash)
    if not state_row or state_row.get("provider") != "google_meet_calendar":
        raise HTTPException(
            status_code=400,
            detail={"code": "GOOGLE_MEET_CALENDAR_OAUTH_STATE_INVALID_OR_EXPIRED"},
        )
    if error:
        raise HTTPException(
            status_code=400,
            detail={"code": "GOOGLE_MEET_CALENDAR_OAUTH_DENIED"},
        )
    if not code:
        raise HTTPException(
            status_code=400,
            detail={"code": "GOOGLE_MEET_CALENDAR_OAUTH_CODE_MISSING"},
        )
    settings = get_settings()
    if not all(
        (
            settings.google_meet_oauth_client_id,
            settings.google_meet_oauth_client_secret,
            settings.google_meet_calendar_oauth_redirect_uri,
        )
    ):
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_MEET_CALENDAR_OAUTH_NOT_CONFIGURED"},
        )
    stage = "token_exchange"
    try:
        with httpx.Client(timeout=20.0, follow_redirects=False, trust_env=False) as client:
            token = exchange_authorization_code(
                client,
                code=code,
                verifier=state_row["code_verifier"],
                client_id=settings.google_meet_oauth_client_id,
                client_secret=settings.google_meet_oauth_client_secret,
                redirect_uri=settings.google_meet_calendar_oauth_redirect_uri,
            )
            stage = "profile_lookup"
            profile = fetch_google_profile(client, token["access_token"])
        stage = "scope_validation"
        granted_scopes = set(str(token.get("scope") or "").split())
        required_scopes = {
            GOOGLE_MEET_READONLY_SCOPE,
            GOOGLE_CALENDAR_READONLY_SCOPE,
        }
        if not required_scopes.issubset(granted_scopes):
            raise ValueError("Google did not grant both required read-only scopes.")
        stage = "credential_persistence"
        if not isinstance(profile.get("sub"), str) or not profile["sub"].strip():
            raise ValueError("Google account subject is missing.")
        repository.store_credentials(
            owner_id=str(state_row["owner_id"]),
            provider="google_meet",
            external_account_id=str(profile.get("sub") or "").strip(),
            scopes=sorted(granted_scopes),
            metadata={"email": profile["email"], "calendar_readonly_consent": True},
            access_token=token["access_token"],
            refresh_token=token["refresh_token"],
            expires_at=int(datetime.now(UTC).timestamp()) + int(token.get("expires_in", 3600)),
        )
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        upstream_status = (
            exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        )
        logger.warning(
            "Google Meet Calendar OAuth failed at stage=%s exception=%s upstream_status=%s",
            stage,
            type(exc).__name__,
            upstream_status,
        )
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_MEET_CALENDAR_OAUTH_EXCHANGE_FAILED"},
        ) from exc

    if settings.google_meet_oauth_success_redirect_uri:
        redirect_url = (
            f"{settings.google_meet_oauth_success_redirect_uri.rstrip('/?#')}"
            "?meeting_capture=calendar_connected"
        )
        return RedirectResponse(redirect_url, status_code=303)
    return {
        "provider": "google_meet_calendar",
        "connected": True,
        "granted_scopes": sorted(granted_scopes),
    }


def _meet_code_from_calendar_event(event: dict) -> str | None:
    conference = event.get("conferenceData")
    entry_points = conference.get("entryPoints", []) if isinstance(conference, dict) else []
    candidates = [
        entry.get("uri")
        for entry in entry_points
        if isinstance(entry, dict) and entry.get("entryPointType") == "video"
    ]
    if event.get("hangoutLink"):
        candidates.append(event["hangoutLink"])
    for candidate in candidates:
        if not isinstance(candidate, str):
            continue
        parsed = urlsplit(candidate)
        if parsed.scheme not in ("https", "http") or parsed.hostname != "meet.google.com":
            continue
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) == 1:
            return parts[0]
    return None


@router.get("/google-meet/calendar-events")
async def list_google_meet_calendar_events(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
    time_min: datetime,
    time_max: datetime,
    page_token: str | None = Query(default=None, max_length=2048),
    connection_id: str | None = Query(default=None, max_length=128),
    max_results: int = Query(default=100, ge=1, le=100),
) -> dict:
    """Discover only primary-calendar events that contain resolvable Google Meet links."""
    if (
        time_min.tzinfo is None
        or time_min.utcoffset() is None
        or time_max.tzinfo is None
        or time_max.utcoffset() is None
        or time_min >= time_max
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_CALENDAR_DISCOVERY_TIME_RANGE"},
        )
    if time_max - time_min > MAX_GOOGLE_MEET_TRANSCRIPT_WINDOW:
        raise HTTPException(
            status_code=422,
            detail={"code": "CALENDAR_DISCOVERY_WINDOW_EXCEEDS_30_DAYS"},
        )
    connections = repository.list_connections(account.user_id)
    connection = next(
        (
            item
            for item in connections
            if item.get("provider") == "google_meet"
            and item.get("status") == "connected"
            and (connection_id is None or item.get("id") == connection_id)
        ),
        None,
    )
    if not connection:
        raise HTTPException(
            status_code=409,
            detail={"code": "GOOGLE_MEET_CONNECTION_REQUIRED"},
        )
    stored, credentials, _settings = _google_meet_credentials_for_owner(
        repository, account.user_id, str(connection["id"])
    )
    scopes = set(stored.get("granted_scopes") or [])
    if GOOGLE_CALENDAR_READONLY_SCOPE not in scopes:
        raise HTTPException(
            status_code=403,
            detail={"code": "GOOGLE_CALENDAR_READONLY_CONSENT_REQUIRED"},
        )
    try:
        with httpx.Client(timeout=25.0, trust_env=False) as calendar_client:
            calendar_result = list_google_calendar_events(
                calendar_client,
                credentials["access_token"],
                time_min=time_min.isoformat(),
                time_max=time_max.isoformat(),
                page_token=page_token,
                max_results=max_results,
                conference_data_version=1,
            )
        discovered = []
        async with httpx.AsyncClient(
            base_url=MEET_API_BASE_URL,
            timeout=20.0,
        ) as meet_client:
            adapter = GoogleMeetAdapter(
                owner_id=account.user_id,
                provider_account_id=str(stored["external_account_id"]),
                access_token=credentials["access_token"],
                client=meet_client,
            )
            for event in calendar_result["items"]:
                if not isinstance(event, dict):
                    continue
                meeting_code = _meet_code_from_calendar_event(event)
                if not meeting_code:
                    continue
                try:
                    space = await adapter.get_space_by_meeting_code(meeting_code)
                except (httpx.HTTPError, ValueError):
                    continue
                discovered.append(
                    {
                        "calendar_event_id": event.get("id"),
                        "title": event.get("summary") or "Google Meet meeting",
                        "start": event.get("start"),
                        "end": event.get("end"),
                        "space_resource_name": f"//meet.googleapis.com/{space['name']}",
                        "join_url": f"https://meet.google.com/{meeting_code}",
                    }
                )
    except httpx.HTTPStatusError as exc:
        upstream_status = exc.response.status_code
        google_reason = None
        google_status = None
        try:
            error_payload = exc.response.json().get("error", {})
            google_status = error_payload.get("status")
            errors = error_payload.get("errors") or []
            if errors and isinstance(errors[0], dict):
                google_reason = errors[0].get("reason")
            if not google_reason and isinstance(error_payload, dict):
                google_reason = error_payload.get("status")
        except (ValueError, AttributeError):
            pass
        # Log only Google's structured error classification, never response bodies,
        # access tokens, event details, or calendar contents.
        logger.warning(
            "Google Calendar discovery rejected request upstream_status=%s "
            "google_status=%s google_reason=%s",
            upstream_status,
            google_status,
            google_reason,
        )
        detail_code = (
            "GOOGLE_CALENDAR_API_NOT_ENABLED"
            if google_reason == "accessNotConfigured"
            else "GOOGLE_CALENDAR_PERMISSION_DENIED"
            if google_reason in {"insufficientPermissions", "forbidden"}
            else "GOOGLE_MEET_CALENDAR_DISCOVERY_FAILED"
        )
        raise HTTPException(
            status_code=403 if upstream_status == 403 else 502,
            detail={"code": detail_code},
        ) from exc
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_MEET_CALENDAR_DISCOVERY_FAILED"},
        ) from exc
    return {
        "meetings": discovered,
        "next_page_token": calendar_result.get("next_page_token"),
        "time_min": time_min.isoformat(),
        "time_max": time_max.isoformat(),
        "calendar_scope": "read_only",
    }


@router.get("/google-meet/subscriptions")
def list_google_meet_event_subscriptions(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
) -> dict:
    return {"subscriptions": repository.list_google_workspace_event_subscriptions(account.user_id)}


@router.post("/google-meet/subscriptions")
async def create_google_meet_event_subscription(
    payload: dict,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
) -> dict:
    settings = get_settings()
    if not settings.google_workspace_events_enabled or not all(
        (
            settings.google_workspace_events_project_id,
            settings.google_workspace_events_push_audience,
            settings.google_workspace_events_push_service_account_email,
        )
    ):
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_WORKSPACE_EVENTS_NOT_ENABLED"},
        )
    require_pubsub_quota_open(repository)
    connection_id = payload.get("connection_id")
    space_resource_name = payload.get("space_resource_name")
    # A user target is never accepted from the caller. It is resolved from
    # the authenticated Google connection and verified against Meet identity.
    if (
        not isinstance(connection_id, str)
        or "user_resource_name" in payload
        or bool(space_resource_name) != ("space_resource_name" in payload)
        or (space_resource_name is not None and not isinstance(space_resource_name, str))
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "GOOGLE_MEET_SUBSCRIPTION_INPUT_INVALID"},
        )
    subscription_kind = "space" if space_resource_name else "user"
    credentials = None
    if subscription_kind == "user":
        stored, credentials, _settings = _google_meet_credentials_for_owner(
            repository, account.user_id, connection_id
        )
        account_subject = stored.get("external_account_id")
        if not isinstance(account_subject, str) or not re.fullmatch(r"[0-9]+", account_subject):
            raise HTTPException(
                status_code=409,
                detail={"code": "GOOGLE_MEET_ACCOUNT_ID_NOT_VERIFIABLE"},
            )
        now = datetime.now(UTC)
        try:
            async with httpx.AsyncClient(
                base_url=MEET_API_BASE_URL,
                timeout=20.0,
                trust_env=False,
            ) as meet_client:
                meet_adapter = GoogleMeetAdapter(
                    owner_id=account.user_id,
                    provider_account_id=str(stored["external_account_id"]),
                    access_token=credentials["access_token"],
                    client=meet_client,
                )
                page_token = None
                verified_user_id = None
                for _ in range(5):
                    meetings, page_token = await meet_adapter.list_meetings(
                        provider_account_id=str(stored["external_account_id"]),
                        time_min=now - timedelta(days=30),
                        time_max=now,
                        page_token=page_token,
                    )
                    for meeting in meetings:
                        try:
                            participant_user_id = await meet_adapter.get_signed_in_user_id(
                                conference_record_name=meeting.provider_meeting_id
                            )
                        except LookupError:
                            continue
                        if participant_user_id == account_subject:
                            verified_user_id = participant_user_id
                            break
                    if verified_user_id or not page_token:
                        break
        except (httpx.HTTPError, ValueError, RuntimeError) as exc:
            raise HTTPException(
                status_code=502,
                detail={"code": "GOOGLE_MEET_IDENTITY_VERIFICATION_FAILED"},
            ) from exc
        if not verified_user_id:
            raise HTTPException(
                status_code=409,
                detail={"code": "GOOGLE_MEET_SIGNED_IN_USER_NOT_VERIFIED"},
            )
        resource_name = f"//cloudidentity.googleapis.com/users/{verified_user_id}"
    else:
        resource_name = space_resource_name
        if not isinstance(resource_name, str) or not re.fullmatch(
            r"//meet\.googleapis\.com/spaces/[A-Za-z0-9_-]+", resource_name
        ):
            raise HTTPException(
                status_code=422,
                detail={"code": "GOOGLE_MEET_SUBSCRIPTION_INPUT_INVALID"},
            )

    try:
        existing = repository.get_google_workspace_event_subscription_by_resource(
            account.user_id, resource_name
        )
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_LOOKUP_FAILED"},
        ) from exc
    if existing and existing.get("status") == "pending":
        return {"subscription": existing, "operation_pending": True}
    if existing and existing.get("status") == "active":
        expiry_value = existing.get("expires_at")
        try:
            expiry = datetime.fromisoformat(str(expiry_value).replace("Z", "+00:00"))
        except ValueError:
            expiry = datetime.min.replace(tzinfo=UTC)
        if expiry.tzinfo is not None and expiry > datetime.now(UTC):
            return {"subscription": existing, "operation_pending": False}
        repository.update_google_workspace_event_subscription(
            account.user_id, str(existing["id"]), {"status": "expired"}
        )

    endpoint = repository.get_active_pubsub_endpoint(account.user_id)
    if not endpoint:
        raise HTTPException(
            status_code=409,
            detail={"code": "GOOGLE_MEET_PUBSUB_ENDPOINT_NOT_CONFIGURED"},
        )
    if credentials is None:
        _stored, credentials, _settings = _google_meet_credentials_for_owner(
            repository, account.user_id, connection_id
        )
    try:
        async with httpx.AsyncClient(
            base_url=GOOGLE_WORKSPACE_EVENTS_BASE_URL,
            timeout=20.0,
            trust_env=False,
        ) as client:
            adapter = GoogleWorkspaceEventsAdapter(
                access_token=credentials["access_token"],
                client=client,
            )
            create_subscription = (
                adapter.create_meet_user_subscription
                if subscription_kind == "user"
                else adapter.create_meet_space_subscription
            )
            require_pubsub_quota_open(repository)
            operation = await create_subscription(
                target_resource=resource_name,
                pubsub_topic_name=endpoint["pubsub_topic_name"],
            )
    except (httpx.HTTPError, KeyError, ValueError, RuntimeError) as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_CREATE_FAILED"},
        ) from exc

    operation_name = operation.get("name")
    if not isinstance(operation_name, str):
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_OPERATION_INVALID"},
        )
    completed = _workspace_subscription_from_operation(
        operation, resource_name, str(endpoint["pubsub_topic_name"])
    )
    subscription = repository.upsert_google_workspace_event_subscription(
        account.user_id,
        {
            "connection_id": connection_id,
            "pubsub_endpoint_id": endpoint["id"],
            "workspace_subscription_name": (
                completed["workspace_subscription_name"] if completed else None
            ),
            "workspace_operation_name": None if completed else operation_name,
            "provider_resource_name": resource_name,
            "event_types": [
                "google.workspace.meet.conference.v2.started",
                "google.workspace.meet.transcript.v2.fileGenerated",
            ],
            "status": "active" if completed else "pending",
            "expires_at": completed["expires_at"] if completed else None,
        },
    )
    return {
        "subscription": subscription,
        "operation_pending": completed is None,
    }


@router.post("/google-meet/subscriptions/{subscription_id}/sync")
async def sync_google_meet_event_subscription(
    subscription_id: str,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
) -> dict:
    row = repository.get_google_workspace_event_subscription(account.user_id, subscription_id)
    if not row:
        raise HTTPException(status_code=404, detail={"code": "GOOGLE_MEET_SUBSCRIPTION_NOT_FOUND"})
    if row.get("status") != "pending" or not row.get("workspace_operation_name"):
        return {"subscription": row, "operation_pending": False}
    _stored, credentials, _settings = _google_meet_credentials_for_owner(
        repository, account.user_id, str(row["connection_id"])
    )
    try:
        async with httpx.AsyncClient(
            base_url=GOOGLE_WORKSPACE_EVENTS_BASE_URL,
            timeout=20.0,
            trust_env=False,
        ) as client:
            adapter = GoogleWorkspaceEventsAdapter(
                access_token=credentials["access_token"],
                client=client,
            )
            operation = await adapter.get_operation(str(row["workspace_operation_name"]))
    except (httpx.HTTPError, KeyError, ValueError, RuntimeError) as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_OPERATION_LOOKUP_FAILED"},
        ) from exc
    endpoint = repository.get_active_pubsub_endpoint(account.user_id)
    if not endpoint:
        raise HTTPException(
            status_code=409,
            detail={"code": "GOOGLE_MEET_PUBSUB_ENDPOINT_NOT_CONFIGURED"},
        )
    completed = _workspace_subscription_from_operation(
        operation,
        str(row["provider_resource_name"]),
        str(endpoint["pubsub_topic_name"]),
    )
    if completed is None:
        return {"subscription": row, "operation_pending": True}
    require_pubsub_quota_open(repository)
    updated = repository.update_google_workspace_event_subscription(
        account.user_id, subscription_id, completed
    )
    return {"subscription": updated, "operation_pending": False}


@router.post("/google-meet/subscriptions/{subscription_id}/renew")
async def renew_google_meet_event_subscription(
    subscription_id: str,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
) -> dict:
    settings = get_settings()
    if not settings.google_workspace_events_enabled:
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_WORKSPACE_EVENTS_NOT_ENABLED"},
        )
    row = repository.get_google_workspace_event_subscription(account.user_id, subscription_id)
    if not row or row.get("status") != "active" or not row.get("workspace_subscription_name"):
        raise HTTPException(status_code=404, detail={"code": "GOOGLE_MEET_SUBSCRIPTION_NOT_FOUND"})
    _stored, credentials, _settings = _google_meet_credentials_for_owner(
        repository, account.user_id, str(row["connection_id"])
    )
    try:
        async with httpx.AsyncClient(
            base_url=GOOGLE_WORKSPACE_EVENTS_BASE_URL,
            timeout=20.0,
            trust_env=False,
        ) as client:
            adapter = GoogleWorkspaceEventsAdapter(
                access_token=credentials["access_token"],
                client=client,
            )
            require_pubsub_quota_open(repository)
            renewed = await adapter.renew_subscription(str(row["workspace_subscription_name"]))
    except (httpx.HTTPError, KeyError, ValueError, RuntimeError) as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_RENEW_FAILED"},
        ) from exc
    expires = renewed.get("expireTime")
    if not isinstance(expires, str):
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_EXPIRY_INVALID"},
        )
    try:
        expiry = datetime.fromisoformat(expires.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_EXPIRY_INVALID"},
        ) from exc
    updated = repository.update_google_workspace_event_subscription(
        account.user_id,
        subscription_id,
        {"expires_at": expiry.astimezone(UTC).isoformat()},
    )
    return {"subscription": updated}


@router.get("/internal/cron/google-meet-subscriptions/renew")
async def renew_due_google_meet_subscriptions(
    request: Request,
    repository: Annotated[
        MeetingCaptureRepository | None,
        Depends(get_meeting_capture_repository),
    ],
) -> dict:
    """Renew near-expiry subscriptions from an authenticated Vercel Cron invocation."""
    settings = get_settings()
    if not settings.cron_secret:
        raise HTTPException(
            status_code=503,
            detail={"code": "CRON_SECRET_NOT_CONFIGURED"},
        )
    authorization = request.headers.get("authorization", "")
    if not hmac.compare_digest(authorization, f"Bearer {settings.cron_secret}"):
        raise HTTPException(
            status_code=401,
            detail={"code": "CRON_AUTHENTICATION_FAILED"},
        )
    if not settings.google_workspace_events_enabled:
        return {"enabled": False, "due": 0, "renewed": 0, "expired": 0, "failed": 0}

    if repository is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "MEETING_CAPTURE_STORE_UNAVAILABLE"},
        )

    require_pubsub_quota_open(repository)
    now = datetime.now(UTC)
    try:
        due_rows = await asyncio.to_thread(
            repository.list_due_google_workspace_event_subscriptions,
            now + timedelta(days=2),
            20,
        )
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_MEET_RENEWAL_QUEUE_UNAVAILABLE"},
        ) from exc

    semaphore = asyncio.Semaphore(10)

    async def renew_one(row: dict) -> dict:
        subscription_id = str(row.get("id") or "")
        owner_id = str(row.get("owner_id") or "")
        connection_id = str(row.get("connection_id") or "")
        subscription_name = row.get("workspace_subscription_name")
        if not all((subscription_id, owner_id, connection_id, subscription_name)):
            return {
                "subscription_id": subscription_id,
                "status": "failed",
                "code": "SUBSCRIPTION_ROW_INVALID",
            }
        try:
            expiry_value = row.get("expires_at")
            expiry = datetime.fromisoformat(str(expiry_value).replace("Z", "+00:00"))
            if expiry.tzinfo is None or expiry.utcoffset() is None:
                raise ValueError("Subscription expiry must include a timezone.")
            if expiry <= now:
                await asyncio.to_thread(
                    repository.update_google_workspace_event_subscription,
                    owner_id,
                    subscription_id,
                    {"status": "expired"},
                )
                return {"subscription_id": subscription_id, "status": "expired"}

            async with semaphore:
                _stored, credentials, _settings = await asyncio.to_thread(
                    _google_meet_credentials_for_owner,
                    repository,
                    owner_id,
                    connection_id,
                )
                async with httpx.AsyncClient(
                    base_url=GOOGLE_WORKSPACE_EVENTS_BASE_URL,
                    timeout=15.0,
                    trust_env=False,
                ) as client:
                    adapter = GoogleWorkspaceEventsAdapter(
                        access_token=credentials["access_token"],
                        client=client,
                    )
                    await asyncio.to_thread(require_pubsub_quota_open, repository)
                    renewed = await adapter.renew_subscription(str(subscription_name))
                expires = renewed.get("expireTime")
                if not isinstance(expires, str):
                    raise ValueError("Google did not return a subscription expiry.")
                renewed_expiry = datetime.fromisoformat(expires.replace("Z", "+00:00"))
                if renewed_expiry.tzinfo is None or renewed_expiry.utcoffset() is None:
                    raise ValueError("Google returned a timezone-naive subscription expiry.")
                await asyncio.to_thread(
                    repository.update_google_workspace_event_subscription,
                    owner_id,
                    subscription_id,
                    {"expires_at": renewed_expiry.astimezone(UTC).isoformat()},
                )
                return {"subscription_id": subscription_id, "status": "renewed"}
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            return {
                "subscription_id": subscription_id,
                "status": "failed",
                "code": str(detail.get("code") or "GOOGLE_MEET_RENEWAL_FAILED"),
            }
        except (httpx.HTTPError, KeyError, TypeError, ValueError, RuntimeError):
            return {
                "subscription_id": subscription_id,
                "status": "failed",
                "code": "GOOGLE_MEET_RENEWAL_FAILED",
            }

    results = await asyncio.gather(*(renew_one(row) for row in due_rows))
    return {
        "enabled": True,
        "due": len(due_rows),
        "renewed": sum(result["status"] == "renewed" for result in results),
        "expired": sum(result["status"] == "expired" for result in results),
        "failed": sum(result["status"] == "failed" for result in results),
        "results": results,
    }


@router.delete("/google-meet/subscriptions/{subscription_id}")
async def delete_google_meet_event_subscription(
    subscription_id: str,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
) -> dict:
    row = repository.get_google_workspace_event_subscription(account.user_id, subscription_id)
    if not row:
        raise HTTPException(status_code=404, detail={"code": "GOOGLE_MEET_SUBSCRIPTION_NOT_FOUND"})
    if row.get("status") == "pending":
        raise HTTPException(
            status_code=409,
            detail={"code": "GOOGLE_MEET_SUBSCRIPTION_OPERATION_PENDING"},
        )
    if row.get("status") == "active" and row.get("workspace_subscription_name"):
        _stored, credentials, _settings = _google_meet_credentials_for_owner(
            repository, account.user_id, str(row["connection_id"])
        )
        try:
            async with httpx.AsyncClient(
                base_url=GOOGLE_WORKSPACE_EVENTS_BASE_URL,
                timeout=20.0,
                trust_env=False,
            ) as client:
                adapter = GoogleWorkspaceEventsAdapter(
                    access_token=credentials["access_token"],
                    client=client,
                )
                await adapter.delete_subscription(str(row["workspace_subscription_name"]))
        except (httpx.HTTPError, KeyError, ValueError, RuntimeError) as exc:
            raise HTTPException(
                status_code=502,
                detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_DELETE_FAILED"},
            ) from exc
    updated = repository.update_google_workspace_event_subscription(
        account.user_id, subscription_id, {"status": "revoked"}
    )
    return {"subscription": updated}


@router.post("/google-workspace/events/pubsub", status_code=202)
async def receive_google_workspace_event(
    request: Request,
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
) -> dict:
    """Receive and process authenticated Google Meet events on the Vercel-hosted API.

    The database binds each Pub/Sub subscription to one MI owner and Meet space.
    Transcript events are fetched with that owner's token and passed to the
    existing MI ingestion and semantic-index pipeline.
    """
    settings = get_settings()
    if not settings.google_workspace_events_enabled:
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_WORKSPACE_EVENTS_INGRESS_DISABLED"},
        )
    if not all(
        (
            settings.google_workspace_events_project_id,
            settings.google_workspace_events_push_audience,
            settings.google_workspace_events_push_service_account_email,
        )
    ):
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_WORKSPACE_EVENTS_INGRESS_NOT_CONFIGURED"},
        )

    try:
        verify_google_pubsub_push_token(
            request.headers.get("authorization"),
            audience=settings.google_workspace_events_push_audience or "",
            service_account_email=settings.google_workspace_events_push_service_account_email or "",
        )
    except GooglePushValidationError as exc:
        raise HTTPException(
            status_code=401,
            detail={"code": "GOOGLE_WORKSPACE_PUSH_AUTH_INVALID"},
        ) from exc

    body = await request.body()
    if not body or len(body) > 1_000_000:
        raise HTTPException(
            status_code=413 if len(body) > 1_000_000 else 400,
            detail={"code": "GOOGLE_WORKSPACE_PUSH_BODY_INVALID"},
        )
    try:
        payload = json.loads(body)
        event = parse_google_meet_pubsub_push(
            payload,
            expected_project_id=settings.google_workspace_events_project_id or "",
        )
    except (json.JSONDecodeError, UnicodeDecodeError, GooglePushValidationError) as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "GOOGLE_WORKSPACE_PUSH_ENVELOPE_INVALID"},
        ) from exc

    # Acknowledge-and-drop while closed: returning 503 would trigger Pub/Sub
    # redelivery and additional delivery throughput charges. New event capture pauses.
    try:
        require_pubsub_quota_open(repository)
    except HTTPException as exc:
        if exc.status_code == 503:
            return {"accepted": False, "paused": True, "reason": "pubsub_quota_circuit_closed"}
        raise

    try:
        result = repository.accept_google_workspace_event(
            subscription_name=event.subscription_name,
            event_id=event.event_id,
            event_type=event.event_type,
            subject=event.subject,
            event_data=event.event_data,
            pubsub_message_id=event.pubsub_message_id,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail={"code": "GOOGLE_WORKSPACE_SUBSCRIPTION_NOT_ACTIVE"},
            ) from exc
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_WORKSPACE_EVENT_PERSISTENCE_UNAVAILABLE"},
        ) from exc
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_WORKSPACE_EVENT_PERSISTENCE_UNAVAILABLE"},
        ) from exc

    delivery_id = result.get("delivery_id")
    if not delivery_id:
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_WORKSPACE_EVENT_DELIVERY_ID_MISSING"},
        )
    try:
        claimed = repository.claim_google_workspace_event_delivery(str(delivery_id))
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_WORKSPACE_EVENT_CLAIM_FAILED"},
        ) from exc

    if not claimed.get("claimed"):
        if claimed.get("delivery_status") == "processed":
            return {"accepted": True, "duplicate": True, "processed": True}
        # Ask Pub/Sub to retry after the current Vercel invocation's lease expires.
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_WORKSPACE_EVENT_ALREADY_PROCESSING"},
        )

    try:
        if event.event_type == "google.workspace.meet.conference.v2.started":
            # Invitees can receive this event, but transcript ingestion is driven
            # by the later transcript-file-generated event.
            completed = repository.complete_google_workspace_event_delivery(
                str(delivery_id), success=True
            )
            if not completed:
                raise RuntimeError("Workspace event delivery lease was lost.")
            return {
                "accepted": True,
                "duplicate": bool(result.get("duplicate")),
                "processed": True,
            }

        transcript = claimed.get("event_data", {}).get("transcript")
        transcript_resource_name = transcript.get("name") if isinstance(transcript, dict) else None
        if not isinstance(transcript_resource_name, str):
            raise ValueError("Transcript resource is missing from the Workspace event.")
        resource_parts = transcript_resource_name.split("/")
        if (
            len(resource_parts) != 4
            or resource_parts[0] != "conferenceRecords"
            or resource_parts[2] != "transcripts"
        ):
            raise ValueError("Transcript resource name is not canonical.")
        conference_resource_name = "/".join(resource_parts[:2])

        owner_id = str(claimed["owner_id"])
        connection_id = str(claimed["connection_id"])
        external_account_id = str(claimed["external_account_id"])
        stored = repository.get_credentials(owner_id, connection_id)
        if stored.get("provider") != "google_meet":
            raise ValueError("Event connection is not a Google Meet connection.")
        scopes = stored.get("granted_scopes") or []
        if GOOGLE_MEET_READONLY_SCOPE not in scopes:
            raise PermissionError("Google Meet read-only scope is not granted.")

        settings = get_settings()
        if not settings.google_meet_oauth_client_id or not settings.google_meet_oauth_client_secret:
            raise RuntimeError("Google Meet OAuth client is not configured.")
        credentials = stored.get("credentials") or {}
        with httpx.Client(timeout=20.0, trust_env=False) as token_client:
            fresh = ensure_fresh_access_token(
                token_client,
                credentials,
                settings.google_meet_oauth_client_id,
                settings.google_meet_oauth_client_secret,
            )
        if fresh != credentials:
            repository.store_credentials(
                owner_id=owner_id,
                provider="google_meet",
                external_account_id=external_account_id,
                scopes=scopes,
                metadata=stored.get("metadata") or {},
                access_token=fresh["access_token"],
                refresh_token=fresh["refresh_token"],
                expires_at=int(fresh["expires_at"]),
            )

        identity = ExternalMeetingIdentity(
            owner_id=owner_id,
            provider=MeetingCaptureProvider.GOOGLE_MEET,
            provider_account_id=external_account_id,
            provider_meeting_id=conference_resource_name,
            provider_title="Google Meet meeting",
        )
        link = repository.upsert_external_meeting_link(
            owner_id,
            {
                "connection_id": connection_id,
                "provider": "google_meet",
                "external_account_id": external_account_id,
                "provider_meeting_id": conference_resource_name,
                "provider_occurrence_id": "",
                "canonical_key": canonical_meeting_key(identity),
                "provider_title": "Google Meet meeting",
                "provider_started_at": None,
                "provider_ended_at": None,
                "provider_timezone": "UTC",
                "provider_metadata": {
                    "space_resource": (
                        claimed.get("event_subject")
                        if isinstance(claimed.get("event_subject"), str)
                        and claimed.get("event_subject", "").startswith(
                            "//meet.googleapis.com/spaces/"
                        )
                        else None
                    ),
                    "subscription_resource": claimed.get("provider_resource_name"),
                    "capture_path": "workspace_event",
                },
            },
        )
        artifact = repository.upsert_artifact(
            owner_id,
            {
                "external_meeting_link_id": link["id"],
                "provider": "google_meet",
                "artifact_type": "transcript",
                "provider_artifact_id": transcript_resource_name,
                "source_uri": f"{MEET_API_BASE_URL}/{transcript_resource_name}/entries",
                "provider_metadata": {
                    "event_subject": claimed.get("event_subject"),
                    "capture_path": "workspace_event",
                },
            },
        )

        meeting_id = str(link["meeting_id"]) if link.get("meeting_id") else None
        if artifact.get("status") != "ingested":
            async with httpx.AsyncClient(
                base_url=MEET_API_BASE_URL,
                timeout=30.0,
            ) as meet_client:
                adapter = GoogleMeetAdapter(
                    owner_id=owner_id,
                    provider_account_id=external_account_id,
                    access_token=fresh["access_token"],
                    client=meet_client,
                )
                entries = await adapter.fetch_transcript_entries(
                    identity=identity,
                    transcript_resource_name=transcript_resource_name,
                )

            transcript_lines: list[str] = []
            for entry in entries:
                text_value = str(entry.get("text") or "").strip()
                if not text_value:
                    continue
                start = entry.get("start_time")
                timestamp = start.isoformat() if start else ""
                participant = entry.get("participant") or {}
                speaker = (
                    participant.get("displayName")
                    or participant.get("name")
                    or participant.get("resourceName")
                    if isinstance(participant, dict)
                    else ""
                )
                prefix = f"[{timestamp}] " if timestamp else ""
                speaker_prefix = f"{speaker}: " if speaker else ""
                transcript_lines.append(f"{prefix}{speaker_prefix}{text_value}")
            transcript_text = "\n".join(transcript_lines).strip()
            if not transcript_text:
                raise RuntimeError("Google Meet transcript contains no readable entries.")
            ingestion = repository.ingest_transcript(
                owner_id,
                str(artifact["id"]),
                transcript_text,
            )
            if ingestion.get("meeting_id"):
                meeting_id = str(ingestion["meeting_id"])

        if not meeting_id:
            raise RuntimeError("Google Meet transcript is not linked to a canonical MI meeting.")
        index_repository = MeetingAssistantJobRepository(
            settings.supabase_url or "",
            settings.supabase_service_role_key or "",
        )
        index_repository.enqueue_index(owner_id, [meeting_id])
        completed = repository.complete_google_workspace_event_delivery(
            str(delivery_id), success=True
        )
        if not completed:
            raise RuntimeError("Workspace event delivery lease was lost.")
    except (httpx.HTTPError, KeyError, PermissionError, RuntimeError, ValueError) as exc:
        try:
            repository.complete_google_workspace_event_delivery(
                str(delivery_id),
                success=False,
                error_code="GOOGLE_MEET_EVENT_PROCESSING_FAILED",
            )
        except (httpx.HTTPError, RuntimeError, ValueError):
            pass
        raise HTTPException(
            status_code=503,
            detail={"code": "GOOGLE_MEET_EVENT_PROCESSING_FAILED"},
        ) from exc

    return {
        "accepted": True,
        "duplicate": bool(result.get("duplicate")),
        "processed": True,
        "delivery_id": delivery_id,
    }
