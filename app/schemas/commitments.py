from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator

from app.schemas.common import APIModel


class CommitmentResponse(APIModel):
    id: UUID
    owner_id: UUID
    description: str
    assignee_label: str | None = None
    due_date: date | None = None
    status: Literal[
        "open", "in_progress", "blocked", "completed", "cancelled", "deferred"
    ]
    review_state: Literal["suggested", "confirmed", "rejected"]
    created_from_meeting_id: UUID
    last_seen_meeting_id: UUID
    source_transcript_id: UUID | None = None
    source_artifact_id: UUID | None = None
    evidence_start_seconds: float | None = None
    closure_evidence: str | None = None
    closed_at: datetime | None = None
    closed_by: UUID | None = None
    created_at: datetime
    updated_at: datetime
    last_seen_at: datetime


class CommitmentReviewRequest(APIModel):
    review_state: Literal["confirmed", "rejected"]


class CommitmentCarryForwardRequest(APIModel):
    meeting_id: UUID
    due_date: date | None = None
    update_due_date: bool = False


class CommitmentCloseRequest(APIModel):
    closure_evidence: str = Field(min_length=1, max_length=4000)

    @field_validator("closure_evidence")
    @classmethod
    def require_nonblank_evidence(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Closure evidence must not be blank.")
        return cleaned


class CommitmentEventResponse(APIModel):
    id: UUID
    owner_id: UUID
    commitment_id: UUID
    event_type: str
    from_meeting_id: UUID | None = None
    to_meeting_id: UUID | None = None
    actor_id: UUID | None = None
    evidence: str | None = None
    metadata: dict = Field(default_factory=dict)
    created_at: datetime
