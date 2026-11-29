from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.schemas.common import APIModel


class MemoryEntityCreate(APIModel):
    entity_type: Literal["person", "account", "project", "topic"]
    canonical_name: str = Field(min_length=1, max_length=240)
    attributes: dict[str, Any] = Field(default_factory=dict)


class MemoryEntityUpdate(APIModel):
    canonical_name: str | None = Field(default=None, min_length=1, max_length=240)
    lifecycle_state: Literal["active", "archived"] | None = None
    attributes: dict[str, Any] | None = None


class MemoryEntity(APIModel):
    id: UUID
    owner_id: UUID
    entity_type: Literal["person", "account", "project", "topic"]
    canonical_name: str
    lifecycle_state: Literal["active", "archived"]
    attributes: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class MemoryAliasCreate(APIModel):
    alias: str = Field(min_length=1, max_length=240)


class MemoryAlias(APIModel):
    id: UUID
    owner_id: UUID
    entity_id: UUID
    alias: str
    created_at: datetime


class MemoryObservation(APIModel):
    id: UUID
    owner_id: UUID
    source_key: str | None = None
    entity_id: UUID | None = None
    source_meeting_id: UUID
    source_transcript_id: UUID | None = None
    observation_type: str
    content: str
    evidence_start_seconds: float | None = None
    evidence_end_seconds: float | None = None
    confidence: float | None = None
    extraction_model: str | None = None
    prompt_version: str | None = None
    review_state: Literal["suggested", "confirmed", "corrected", "rejected"]
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class MemoryObservationReview(APIModel):
    review_state: Literal["confirmed", "corrected", "rejected"]
    content: str | None = Field(default=None, min_length=1, max_length=8000)

    @model_validator(mode="after")
    def require_corrected_content(self) -> "MemoryObservationReview":
        if self.review_state == "corrected" and not self.content:
            raise ValueError("Corrected observations require replacement content.")
        return self



class MemoryRelationshipCreate(APIModel):
    source_entity_id: UUID
    target_entity_id: UUID
    relationship_type: str = Field(min_length=1, max_length=100)
    provenance: Literal["user", "meeting_evidence", "import"] = "user"
    source_meeting_id: UUID | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class MemoryRelationship(APIModel):
    id: UUID
    owner_id: UUID
    source_entity_id: UUID
    target_entity_id: UUID
    relationship_type: str
    provenance: Literal["user", "meeting_evidence", "import"]
    source_meeting_id: UUID | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    attributes: dict[str, Any]
    created_at: datetime


class InteractionTimelineEntry(APIModel):
    id: UUID
    owner_id: UUID
    meeting_id: UUID
    occurred_at: datetime | None = None
    summary: str
    metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime
