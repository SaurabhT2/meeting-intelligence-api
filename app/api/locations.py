from datetime import datetime
from functools import lru_cache
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.location_context_repository import LocationConflictError
from app.jobs.location_repository import LocationRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.locations import (
    LocationAssociation,
    LocationAssociationCreate,
    LocationDeleteResponse,
    LocationEvent,
    LocationEventCreate,
    LocationEventUpdate,
    LocationMapView,
    LocationPreferences,
    LocationPreferencesUpdate,
    LocationSnapshot,
    LocationSnapshotCreate,
    LocationVenue,
    LocationVenueCreate,
    LocationVenueSuggestion,
    MeetingLocationConsent,
    MeetingLocationConsentUpdate,
    SnapshotVenueUpdate,
)

router = APIRouter(tags=["locations"])


@lru_cache(maxsize=1)
def get_location_repository() -> LocationRepository | None:
    settings = get_settings()
    if (
        settings.job_store_backend == "supabase"
        and settings.supabase_url
        and settings.supabase_service_role_key
    ):
        return LocationRepository(settings.supabase_url, settings.supabase_service_role_key)
    return None


def require_repository(repository: LocationRepository | None) -> LocationRepository:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "LOCATION_STORE_REQUIRED"})
    return repository


def translate_location_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail={"code": "LOCATION_RESOURCE_NOT_FOUND"})
    if isinstance(exc, LocationConflictError):
        return HTTPException(
            status_code=409,
            detail={"code": "LOCATION_CONFLICT", "message": str(exc)},
        )
    if isinstance(exc, PermissionError):
        return HTTPException(
            status_code=409,
            detail={"code": "LOCATION_CONSENT_REQUIRED", "message": str(exc)},
        )
    if isinstance(exc, ValueError):
        return HTTPException(
            status_code=422,
            detail={"code": "INVALID_LOCATION_REQUEST", "message": str(exc)},
        )
    # Unexpected failures (for example an upstream HTTP error) must not leak URLs or internals.
    return HTTPException(
        status_code=400,
        detail={
            "code": "LOCATION_OPERATION_FAILED",
            "message": "The location operation could not be completed.",
        },
    )


@router.get("/preferences", response_model=LocationPreferences)
def get_location_preferences(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> LocationPreferences:
    return LocationPreferences(**require_repository(repository).get_preferences(account.user_id))


@router.patch("/preferences", response_model=LocationPreferences)
def update_location_preferences(
    payload: LocationPreferencesUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> LocationPreferences:
    try:
        row = require_repository(repository).update_preferences(
            account.user_id, payload.enabled, payload.allow_exact
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc
    return LocationPreferences(**row)


@router.get("/meetings")
def list_location_meetings(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
    limit: int = Query(default=100, ge=1, le=200),
) -> list[dict]:
    return require_repository(repository).list_meetings(account.user_id, limit)


@router.get("/meetings/{meeting_id}/consent", response_model=MeetingLocationConsent | None)
def get_meeting_location_consent(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> MeetingLocationConsent | None:
    row = require_repository(repository).get_meeting_consent(account.user_id, str(meeting_id))
    return MeetingLocationConsent(**row) if row else None


@router.put("/meetings/{meeting_id}/consent", response_model=MeetingLocationConsent)
def update_meeting_location_consent(
    meeting_id: UUID,
    payload: MeetingLocationConsentUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> MeetingLocationConsent:
    try:
        row = require_repository(repository).set_meeting_consent(
            account.user_id, str(meeting_id), payload.enabled, payload.allow_exact
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc
    return MeetingLocationConsent(**row)


@router.get("/meetings/{meeting_id}/snapshots", response_model=list[LocationSnapshot])
def list_meeting_location_snapshots(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> list[LocationSnapshot]:
    try:
        rows = require_repository(repository).list_meeting_snapshots(
            account.user_id, str(meeting_id)
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc
    return [LocationSnapshot(**row) for row in rows]


@router.post(
    "/meetings/{meeting_id}/snapshots",
    response_model=LocationSnapshot,
    status_code=status.HTTP_201_CREATED,
)
def create_meeting_location_snapshot(
    meeting_id: UUID,
    payload: LocationSnapshotCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> LocationSnapshot:
    try:
        row = require_repository(repository).create_snapshot(
            account.user_id,
            str(meeting_id),
            payload.model_dump(mode="json"),
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc
    return LocationSnapshot(**row)


@router.delete("/meetings/{meeting_id}", response_model=LocationDeleteResponse)
def delete_meeting_location_data(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> LocationDeleteResponse:
    try:
        counts = require_repository(repository).delete_meeting_location_data(
            account.user_id, str(meeting_id)
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc
    return LocationDeleteResponse(
        deleted=any(counts.values()),
        snapshots_deleted=counts["snapshots"],
        consents_deleted=counts["consents"],
        audit_events_deleted=counts["events"],
        venues_deleted=counts["venues"],
        events_deleted=counts["location_events"],
    )


@router.get("/search")
def search_meeting_locations(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
    q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    from_at: Annotated[datetime | None, Query(alias="from")] = None,
    to_at: Annotated[datetime | None, Query(alias="to")] = None,
    latitude: Annotated[float | None, Query(ge=-90, le=90)] = None,
    longitude: Annotated[float | None, Query(ge=-180, le=180)] = None,
    radius_meters: Annotated[float | None, Query(gt=0, le=100000)] = None,
    entity_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[dict]:
    try:
        return require_repository(repository).search(
            account.user_id,
            query=q,
            from_at=from_at.isoformat() if from_at else None,
            to_at=to_at.isoformat() if to_at else None,
            latitude=latitude,
            longitude=longitude,
            radius_meters=radius_meters,
            entity_id=str(entity_id) if entity_id else None,
            limit=limit,
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc


@router.post("/snapshots/{snapshot_id}/associations", response_model=LocationAssociation)
def associate_location_with_entity(
    snapshot_id: UUID,
    payload: LocationAssociationCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> LocationAssociation:
    try:
        row = require_repository(repository).create_association(
            account.user_id, str(snapshot_id), str(payload.entity_id), payload.association_type
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc
    return LocationAssociation(**row)


@router.delete(
    "/snapshots/{snapshot_id}/associations/{entity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_location_entity_association(
    snapshot_id: UUID,
    entity_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> None:
    deleted = require_repository(repository).delete_association(
        account.user_id, str(snapshot_id), str(entity_id)
    )
    if not deleted:
        raise HTTPException(status_code=404, detail={"code": "LOCATION_ASSOCIATION_NOT_FOUND"})


@router.get("/briefings/{entity_id}")
def get_location_aware_briefing(
    entity_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> dict:
    try:
        return require_repository(repository).location_briefing(account.user_id, str(entity_id))
    except Exception as exc:
        raise translate_location_error(exc) from exc


@router.get("/travel-timeline")
def get_travel_timeline(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
    from_at: Annotated[datetime | None, Query(alias="from")] = None,
    to_at: Annotated[datetime | None, Query(alias="to")] = None,
    event_id: UUID | None = None,
) -> list[dict]:
    try:
        return require_repository(repository).travel_timeline(
            account.user_id,
            from_at.isoformat() if from_at else None,
            to_at.isoformat() if to_at else None,
            str(event_id) if event_id else None,
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc


@router.get("/export")
def export_location_data(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> dict:
    return require_repository(repository).export(account.user_id)


@router.delete("/snapshots/{snapshot_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_location_snapshot(
    snapshot_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> None:
    if not require_repository(repository).delete_snapshot(account.user_id, str(snapshot_id)):
        raise HTTPException(status_code=404, detail={"code": "LOCATION_SNAPSHOT_NOT_FOUND"})


@router.delete("", response_model=LocationDeleteResponse)
def delete_all_location_data(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> LocationDeleteResponse:
    counts = require_repository(repository).delete_all_location_data(account.user_id)
    return LocationDeleteResponse(
        deleted=any(counts.values()),
        snapshots_deleted=counts["snapshots"],
        consents_deleted=counts["consents"],
        associations_deleted=counts["associations"],
        audit_events_deleted=counts["events"],
        venues_deleted=counts["venues"],
        events_deleted=counts["location_events"],
    )


# --- P6-03 venue identification --------------------------------------------------------------


@router.get("/venues", response_model=list[LocationVenue])
def list_location_venues(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> list[dict]:
    try:
        return require_repository(repository).list_venues(account.user_id)
    except Exception as exc:
        raise translate_location_error(exc) from exc


@router.post("/venues", response_model=LocationVenue, status_code=status.HTTP_201_CREATED)
def create_location_venue(
    payload: LocationVenueCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> dict:
    try:
        return require_repository(repository).create_venue(
            account.user_id, str(payload.snapshot_id), payload.name, payload.radius_meters
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc


@router.delete("/venues/{venue_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_location_venue(
    venue_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> None:
    if not require_repository(repository).delete_venue(account.user_id, str(venue_id)):
        raise HTTPException(status_code=404, detail={"code": "LOCATION_RESOURCE_NOT_FOUND"})


@router.get(
    "/snapshots/{snapshot_id}/venue-suggestions", response_model=list[LocationVenueSuggestion]
)
def suggest_location_venues(
    snapshot_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> list[dict]:
    try:
        return require_repository(repository).suggest_snapshot_venues(
            account.user_id, str(snapshot_id)
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc


@router.put("/snapshots/{snapshot_id}/venue", response_model=LocationSnapshot)
def set_location_snapshot_venue(
    snapshot_id: UUID,
    payload: SnapshotVenueUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> dict:
    try:
        return require_repository(repository).set_snapshot_venue(
            account.user_id,
            str(snapshot_id),
            str(payload.venue_id) if payload.venue_id else None,
            payload.venue_label,
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc


# --- P6-04 in-record map ---------------------------------------------------------------------


@router.get("/meetings/{meeting_id}/map", response_model=LocationMapView)
def get_meeting_location_map(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> dict:
    try:
        return require_repository(repository).meeting_map(account.user_id, str(meeting_id))
    except Exception as exc:
        raise translate_location_error(exc) from exc


# --- P6-08 conference / offsite mode ---------------------------------------------------------


@router.get("/events", response_model=list[LocationEvent])
def list_location_events(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> list[dict]:
    try:
        return require_repository(repository).list_events(account.user_id)
    except Exception as exc:
        raise translate_location_error(exc) from exc


@router.post("/events", response_model=LocationEvent, status_code=status.HTTP_201_CREATED)
def create_location_event(
    payload: LocationEventCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> dict:
    try:
        return require_repository(repository).create_event(
            account.user_id, payload.model_dump(mode="json")
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc


@router.get("/events/{event_id}", response_model=LocationEvent)
def get_location_event(
    event_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> dict:
    try:
        return require_repository(repository).get_event(account.user_id, str(event_id))
    except Exception as exc:
        raise translate_location_error(exc) from exc


@router.patch("/events/{event_id}", response_model=LocationEvent)
def update_location_event(
    event_id: UUID,
    payload: LocationEventUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> dict:
    try:
        return require_repository(repository).update_event(
            account.user_id, str(event_id), payload.model_dump(mode="json", exclude_unset=True)
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc


@router.delete("/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_location_event(
    event_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> None:
    if not require_repository(repository).delete_event(account.user_id, str(event_id)):
        raise HTTPException(status_code=404, detail={"code": "LOCATION_RESOURCE_NOT_FOUND"})


@router.put("/events/{event_id}/meetings/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
def attach_meeting_to_location_event(
    event_id: UUID,
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> None:
    try:
        require_repository(repository).attach_meeting_to_event(
            account.user_id, str(event_id), str(meeting_id)
        )
    except Exception as exc:
        raise translate_location_error(exc) from exc


@router.delete("/events/{event_id}/meetings/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
def detach_meeting_from_location_event(
    event_id: UUID,
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> None:
    if not require_repository(repository).detach_meeting_from_event(
        account.user_id, str(event_id), str(meeting_id)
    ):
        raise HTTPException(status_code=404, detail={"code": "LOCATION_RESOURCE_NOT_FOUND"})


@router.get("/events/{event_id}/briefing")
def get_location_event_briefing(
    event_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LocationRepository | None, Depends(get_location_repository)],
) -> dict:
    try:
        return require_repository(repository).event_briefing(account.user_id, str(event_id))
    except Exception as exc:
        raise translate_location_error(exc) from exc
