from datetime import date, datetime
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator

from app.schemas.common import APIModel

LocationBoundary = Literal["start", "end"]
LocationPrecision = Literal["approximate", "exact"]
LocationSource = Literal["device_location", "manual"]
LocationAssociationType = Literal["account", "project"]


class LocationPreferences(APIModel):
    owner_id: UUID
    enabled: bool = False
    allow_exact: bool = False
    consent_version: str = "phase6-v1"
    updated_at: datetime


class LocationPreferencesUpdate(APIModel):
    enabled: bool
    allow_exact: bool = False

    @model_validator(mode="after")
    def exact_requires_global_enablement(self):
        if self.allow_exact and not self.enabled:
            raise ValueError("Exact location requires global location tagging to be enabled.")
        return self


class MeetingLocationConsentUpdate(APIModel):
    enabled: bool
    allow_exact: bool = False

    @model_validator(mode="after")
    def exact_requires_meeting_enablement(self):
        if self.allow_exact and not self.enabled:
            raise ValueError("Exact location requires meeting location consent.")
        return self


class MeetingLocationConsent(APIModel):
    owner_id: UUID
    meeting_id: UUID
    enabled: bool
    allow_exact: bool = False
    consent_version: str
    consented_at: datetime | None = None
    revoked_at: datetime | None = None


class LocationSnapshotCreate(APIModel):
    boundary: LocationBoundary
    precision: LocationPrecision = "approximate"
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    venue_label: str | None = Field(default=None, max_length=500)
    captured_at: datetime | None = None
    source: LocationSource = "device_location"
    idempotency_key: UUID = Field(default_factory=uuid4)

    @model_validator(mode="after")
    def validate_location_payload(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Latitude and longitude must be supplied together.")
        if self.source == "device_location" and self.latitude is None:
            raise ValueError("Device location snapshots require coordinates.")
        if self.source == "device_location" and self.captured_at is None:
            raise ValueError("Device location snapshots require the source capture timestamp.")
        if (
            self.source == "manual"
            and self.latitude is None
            and not (self.venue_label or "").strip()
        ):
            raise ValueError("A manual snapshot requires a venue label.")
        return self


class LocationSnapshot(APIModel):
    id: UUID
    owner_id: UUID
    meeting_id: UUID
    boundary: LocationBoundary
    precision: LocationPrecision
    latitude: float | None = None
    longitude: float | None = None
    venue_label: str | None = None
    captured_at: datetime
    source: LocationSource
    consent_version: str


class LocationAssociationCreate(APIModel):
    entity_id: UUID
    association_type: LocationAssociationType


class LocationAssociation(APIModel):
    id: UUID
    owner_id: UUID
    snapshot_id: UUID
    entity_id: UUID
    association_type: LocationAssociationType
    created_at: datetime


class LocationDeleteResponse(APIModel):
    deleted: bool
    snapshots_deleted: int = 0
    consents_deleted: int = 0
    associations_deleted: int = 0
    audit_events_deleted: int = 0
    venues_deleted: int = 0
    events_deleted: int = 0


def _clean_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Name must not be blank.")
    return cleaned


# --- P6-03 venue identification (user-curated venue library) ---------------------------------


class LocationVenueCreate(APIModel):
    snapshot_id: UUID
    name: str = Field(min_length=1, max_length=200)
    radius_meters: int = Field(default=250, ge=50, le=1000)

    _strip_name = field_validator("name")(_clean_name)


class LocationVenue(APIModel):
    id: UUID
    owner_id: UUID
    name: str
    latitude: float
    longitude: float
    radius_meters: int
    created_at: datetime


class LocationVenueSuggestion(APIModel):
    venue_id: UUID
    name: str
    distance_meters: float
    within_radius: bool


class SnapshotVenueUpdate(APIModel):
    """Set a snapshot venue from the user library, free text, or clear it. Never automatic."""

    venue_id: UUID | None = None
    venue_label: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def one_source_only(self):
        if self.venue_id is not None and self.venue_label is not None:
            raise ValueError("Provide either venue_id or venue_label, not both.")
        return self


# --- P6-04 in-record map view (tile-free; no third-party provider) ---------------------------


class LocationMapPoint(APIModel):
    boundary: LocationBoundary
    latitude: float
    longitude: float
    precision: LocationPrecision
    venue_label: str | None = None
    captured_at: datetime | None = None
    x: float
    y: float
    uncertainty_meters: float | None = None
    uncertainty_fraction: float | None = None


class LocationMapLabel(APIModel):
    boundary: LocationBoundary | None = None
    venue_label: str | None = None


class LocationMapView(APIModel):
    meeting_id: UUID
    status: Literal["ok", "no_location", "consent_required"]
    basemap: Literal["none"] = "none"
    handoff_disclosure: str
    points: list[LocationMapPoint] = []
    labels: list[LocationMapLabel] = []
    extent_meters: float | None = None
    scale_bar_meters: float | None = None
    scale_bar_fraction: float | None = None
    straight_line_distance_meters: float | None = None


# --- P6-08 conference / offsite mode ---------------------------------------------------------

LocationEventKind = Literal["conference", "offsite"]


def _valid_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("Unknown IANA timezone.") from exc
    return value


class LocationEventCreate(APIModel):
    name: str = Field(min_length=1, max_length=200)
    kind: LocationEventKind
    starts_on: date
    ends_on: date
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    venue_label: str | None = Field(default=None, max_length=500)

    _strip_name = field_validator("name")(_clean_name)
    _check_timezone = field_validator("timezone")(_valid_timezone)

    @model_validator(mode="after")
    def valid_window(self):
        if self.ends_on < self.starts_on:
            raise ValueError("An event cannot end before it starts.")
        if (self.ends_on - self.starts_on).days > 30:
            raise ValueError("An event can span at most 31 days.")
        return self


class LocationEventUpdate(APIModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    kind: LocationEventKind | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    venue_label: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        return None if value is None else _clean_name(value)

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, value: str | None) -> str | None:
        return None if value is None else _valid_timezone(value)


class LocationEvent(APIModel):
    id: UUID
    owner_id: UUID
    name: str
    kind: LocationEventKind
    starts_on: date
    ends_on: date
    timezone: str
    venue_label: str | None = None
    created_at: datetime
    meeting_count: int = 0
