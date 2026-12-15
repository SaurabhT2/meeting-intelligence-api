import hashlib
import secrets
from datetime import UTC, datetime, timedelta
import json
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.assistant_job_repository import MeetingAssistantJobRepository
from app.meeting_capture.contracts import canonical_meeting_key
from app.meeting_capture.google_meet_adapter import MEET_API_BASE_URL, GoogleMeetAdapter
from app.meeting_capture.google_workspace_events import (
    GooglePushValidationError,
    parse_google_meet_pubsub_push,
    verify_google_pubsub_push_token,
)
from app.meeting_capture.repository import MeetingCaptureRepository
from app.providers.google_meet_capture import (
    GOOGLE_MEET_READONLY_SCOPE,
    build_google_meet_authorization_url,
)
from app.providers.google_workspace import (
    create_pkce_pair,
    ensure_fresh_access_token,
    exchange_authorization_code,
    fetch_google_profile,
)
from app.schemas.account import AuthenticatedAccount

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
        code = (
            "GOOGLE_MEET_ACCESS_DENIED"
            if status in (401, 403)
            else "GOOGLE_MEET_RATE_LIMITED"
            if status == 429
            else "GOOGLE_MEET_SYNC_FAILED"
        )
        raise HTTPException(
            status_code=403 if status in (401, 403) else 429 if status == 429 else 502,
            detail={"code": code},
        ) from exc
    except (httpx.HTTPError, ValueError, RuntimeError) as exc:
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

@router.post("/google-workspace/events/pubsub", status_code=202)
async def receive_google_workspace_event(
    request: Request,
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
) -> dict:
    """Receive authenticated Google Workspace Events pushes on the Vercel-hosted API.

    This endpoint stores a deduplicated, owner-bound delivery only. A separate
    Vercel-side processor will retrieve transcript resources after subscription
    lifecycle and processing gates are completed.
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

    return {
        "accepted": True,
        "duplicate": bool(result.get("duplicate")),
        "delivery_id": result.get("delivery_id"),
    }
