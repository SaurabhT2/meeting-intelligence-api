from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from hashlib import sha256
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field


class MeetingCaptureProvider(StrEnum):
    GOOGLE_MEET = "google_meet"
    MICROSOFT_TEAMS = "microsoft_teams"
    ZOOM = "zoom"


class CaptureMode(StrEnum):
    POST_MEETING_ARTIFACTS = "post_meeting_artifacts"
    LIVE_MEDIA = "live_media"
    LOCAL_CAPTURE_FALLBACK = "local_capture_fallback"


class ArtifactType(StrEnum):
    TRANSCRIPT = "transcript"
    RECORDING = "recording"
    ATTENDANCE = "attendance"
    CHAT = "chat"


class ProviderReadiness(StrEnum):
    NOT_CONFIGURED = "not_configured"
    METADATA_ONLY = "metadata_only"
    ARTIFACTS_AVAILABLE = "artifacts_available"
    LIVE_MEDIA_AVAILABLE = "live_media_available"
    BLOCKED_BY_POLICY = "blocked_by_policy"


class MeetingCaptureCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: MeetingCaptureProvider
    display_name: str = Field(min_length=1, max_length=80)
    readiness: ProviderReadiness
    supported_modes: tuple[CaptureMode, ...] = ()
    available_artifacts: tuple[ArtifactType, ...] = ()
    oauth_required: bool = True
    admin_consent_may_be_required: bool = False
    user_action_required: bool = True
    zero_cost_path_verified: bool = False
    notes: str = Field(default="", max_length=1000)


class ExternalMeetingIdentity(BaseModel):
    """Provider identity before mapping to the canonical MI meeting."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    owner_id: str = Field(min_length=1, max_length=200)
    provider: MeetingCaptureProvider
    provider_account_id: str = Field(min_length=1, max_length=300)
    provider_meeting_id: str = Field(min_length=1, max_length=500)
    provider_occurrence_id: str | None = Field(default=None, max_length=500)
    provider_title: str | None = Field(default=None, max_length=500)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    provider_timezone: str | None = Field(default=None, max_length=100)


class NormalizedMeetingArtifact(BaseModel):
    """Provider-neutral artifact envelope; content is persisted by the API pipeline."""

    model_config = ConfigDict(extra="forbid")

    identity: ExternalMeetingIdentity
    artifact_type: ArtifactType
    provider_artifact_id: str = Field(min_length=1, max_length=500)
    content_sha256: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{64}$")
    source_uri: str | None = Field(default=None, max_length=2000)
    captured_at: datetime | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    provider_timezone: str | None = Field(default=None, max_length=100)
    provenance: dict[str, str] = Field(default_factory=dict)


def canonical_meeting_key(identity: ExternalMeetingIdentity) -> str:
    """Return a stable, owner-scoped key for idempotent provider meeting reconciliation."""
    parts = (
        identity.owner_id,
        identity.provider.value,
        identity.provider_account_id,
        identity.provider_meeting_id,
        identity.provider_occurrence_id or "",
    )
    canonical = "\x1f".join(parts)
    return sha256(canonical.encode("utf-8")).hexdigest()


class MeetingCaptureAdapter(Protocol):
    """Provider adapter boundary. Implementations must not own MI persistence."""

    @property
    def capabilities(self) -> MeetingCaptureCapabilities: ...

    async def list_meetings(
        self,
        *,
        provider_account_id: str,
        time_min: datetime,
        time_max: datetime,
        page_token: str | None = None,
    ) -> tuple[list[ExternalMeetingIdentity], str | None]: ...

    async def list_artifacts(
        self,
        *,
        identity: ExternalMeetingIdentity,
    ) -> list[NormalizedMeetingArtifact]: ...
