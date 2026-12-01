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
    entity_id: UUID | None = None
    clear_entity: bool = False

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


class MemoryDecisionCreate(APIModel):
    title: str = Field(min_length=1, max_length=240)
    decision_text: str = Field(min_length=1, max_length=8000)
    status: Literal["proposed", "accepted", "rejected"] = "proposed"
    entity_id: UUID | None = None
    source_meeting_id: UUID | None = None
    source_transcript_id: UUID | None = None
    evidence_start_seconds: float | None = Field(default=None, ge=0)
    evidence_end_seconds: float | None = Field(default=None, ge=0)
    change_note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_evidence_range(self) -> "MemoryDecisionCreate":
        if (
            self.evidence_start_seconds is not None
            and self.evidence_end_seconds is not None
            and self.evidence_end_seconds < self.evidence_start_seconds
        ):
            raise ValueError("Evidence end must not precede evidence start.")
        return self


class MemoryDecisionRevisionCreate(APIModel):
    expected_revision: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=240)
    decision_text: str | None = Field(default=None, min_length=1, max_length=8000)
    status: (
        Literal["proposed", "accepted", "rejected", "superseded", "reversed", "implemented"] | None
    ) = None
    change_note: str | None = Field(default=None, max_length=2000)
    entity_id: UUID | None = None
    source_meeting_id: UUID | None = None
    source_transcript_id: UUID | None = None
    evidence_start_seconds: float | None = Field(default=None, ge=0)
    evidence_end_seconds: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def require_change_and_valid_evidence(self) -> "MemoryDecisionRevisionCreate":
        if not any(
            value is not None
            for value in (
                self.title,
                self.decision_text,
                self.status,
                self.change_note,
                self.entity_id,
                self.source_meeting_id,
                self.source_transcript_id,
                self.evidence_start_seconds,
                self.evidence_end_seconds,
            )
        ):
            raise ValueError("At least one revision field or change note is required.")
        if (
            self.evidence_start_seconds is not None
            and self.evidence_end_seconds is not None
            and self.evidence_end_seconds < self.evidence_start_seconds
        ):
            raise ValueError("Evidence end must not precede evidence start.")
        return self


class MemoryDecisionSupersedeRequest(APIModel):
    previous_decision_id: UUID
    expected_revision: int = Field(gt=0)
    change_note: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def require_nonblank_change_note(self) -> "MemoryDecisionSupersedeRequest":
        if not self.change_note.strip():
            raise ValueError("A supersession reason is required.")
        return self


class MemoryDecision(APIModel):
    id: UUID
    owner_id: UUID
    title: str
    decision_text: str
    status: Literal["proposed", "accepted", "rejected", "superseded", "reversed", "implemented"]
    current_revision: int
    entity_id: UUID | None = None
    source_meeting_id: UUID | None = None
    source_transcript_id: UUID | None = None
    evidence_start_seconds: float | None = None
    evidence_end_seconds: float | None = None
    created_at: datetime
    updated_at: datetime


class MemoryDecisionRevision(APIModel):
    id: UUID
    owner_id: UUID
    decision_id: UUID
    revision_number: int
    title: str
    decision_text: str
    status: Literal["proposed", "accepted", "rejected", "superseded", "reversed", "implemented"]
    entity_id: UUID | None = None
    change_note: str | None = None
    source_meeting_id: UUID | None = None
    source_transcript_id: UUID | None = None
    evidence_start_seconds: float | None = None
    evidence_end_seconds: float | None = None
    created_at: datetime
