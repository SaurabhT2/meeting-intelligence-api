from typing import Any, Literal
from uuid import UUID

from pydantic import Field, field_validator

from app.schemas.common import APIModel


class WorkflowActionCreate(APIModel):
    workflow_type: str = Field(min_length=1, max_length=120)
    trigger_type: Literal[
        "user", "meeting", "commitment", "decision", "schedule", "webhook", "agent"
    ] = "user"
    action_type: str = Field(min_length=1, max_length=120)
    destination: Literal[
        "internal", "email", "calendar", "task_manager", "crm", "webhook", "mcp"
    ] = "internal"
    payload: dict[str, Any] = Field(default_factory=dict)
    evidence: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    source_meeting_id: UUID | None = None
    source_commitment_id: UUID | None = None
    source_decision_id: UUID | None = None
    idempotency_key: str = Field(min_length=8, max_length=200)

    @field_validator("workflow_type", "action_type", "idempotency_key")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Value must not be blank.")
        return cleaned


class WorkflowApprovalDecision(APIModel):
    decision: Literal["approved", "rejected"]
    reason: str | None = Field(default=None, max_length=2000)
