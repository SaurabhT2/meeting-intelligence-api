from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, model_validator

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
