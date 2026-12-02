from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from app.schemas.common import APIModel

PriorityStatus = Literal["proposed", "active", "at_risk", "paused", "achieved", "dropped"]


class DecisionConflict(APIModel):
    id: UUID
    owner_id: UUID
    decision_a_id: UUID
    decision_b_id: UUID
    conflict_type: Literal["opposite_action", "antonym", "value_mismatch"]
    similarity: float
    reasons: list[str]
    review_state: Literal["open", "confirmed", "dismissed"]
    detected_by: str
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DecisionConflictReview(APIModel):
    review_state: Literal["confirmed", "dismissed"]


class PriorityCreate(APIModel):
    title: str = Field(min_length=1, max_length=240)
    description: str | None = Field(default=None, max_length=4000)
    target_date: date | None = None
    entity_id: UUID | None = None

    @field_validator("title")
    @classmethod
    def require_nonblank_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("A priority title must not be blank.")
        return cleaned


class PriorityTransition(APIModel):
    expected_status: PriorityStatus
    to_status: PriorityStatus
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def require_change(self) -> "PriorityTransition":
        if self.expected_status == self.to_status:
            raise ValueError("The target status must differ from the current status.")
        return self


class Priority(APIModel):
    id: UUID
    owner_id: UUID
    title: str
    description: str | None = None
    status: PriorityStatus
    target_date: date | None = None
    entity_id: UUID | None = None
    status_changed_at: datetime
    closed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class PriorityEvent(APIModel):
    id: UUID
    owner_id: UUID
    priority_id: UUID
    from_status: PriorityStatus | None = None
    to_status: PriorityStatus
    note: str | None = None
    created_at: datetime


class Escalation(APIModel):
    id: UUID
    owner_id: UUID
    source_key: str
    trigger_type: Literal[
        "overdue_commitment",
        "repeated_carry_forward",
        "stale_decision",
        "decision_conflict",
        "priority_at_risk",
    ]
    severity: Literal["medium", "high"]
    subject_type: Literal["commitment", "decision", "priority"]
    subject_id: UUID
    title: str
    rationale: str
    evidence: dict[str, Any]
    suggested_recipient: str | None = None
    suggested_message: str | None = None
    state: Literal["suggested", "accepted", "dismissed", "resolved"]
    state_note: str | None = None
    state_changed_at: datetime
    created_at: datetime


class RiskReview(APIModel):
    id: UUID
    owner_id: UUID
    source_key: str
    risk_type: Literal[
        "overdue_commitment",
        "repeated_carry_forward",
        "stale_decision",
        "decision_conflict",
        "priority_at_risk",
        "recurring_risk",
    ]
    state: Literal["dismissed", "resolved"]
    note: str | None = None
    created_at: datetime
    updated_at: datetime


class RiskReviewCreate(APIModel):
    source_key: str = Field(min_length=1, max_length=500)
    risk_type: Literal[
        "overdue_commitment",
        "repeated_carry_forward",
        "stale_decision",
        "decision_conflict",
        "priority_at_risk",
        "recurring_risk",
    ]
    state: Literal["dismissed", "resolved"]
    note: str | None = Field(default=None, max_length=2000)


class EscalationStateUpdate(APIModel):
    state: Literal["accepted", "dismissed", "resolved"]
    note: str | None = Field(default=None, max_length=2000)
