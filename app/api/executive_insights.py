from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.commitments import get_commitment_repository
from app.api.dependencies import get_current_account
from app.api.executive_memory import require_repository
from app.core.config import get_settings
from app.jobs.commitment_repository import CommitmentRepository
from app.jobs.executive_insights_repository import (
    EscalationStateConflict,
    ExecutiveInsightsRepository,
    InvalidPriorityTransition,
    PriorityStatusConflict,
)
from app.jobs.executive_memory_repository import ExecutiveMemoryRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.executive_insights import (
    DecisionConflict,
    DecisionConflictReview,
    Escalation,
    EscalationStateUpdate,
    Priority,
    PriorityCreate,
    PriorityEvent,
    PriorityTransition,
    RiskReview,
    RiskReviewCreate,
)
from app.services.executive_insights import (
    build_decision_dashboard,
    build_escalation_suggestions,
    build_promise_delivery,
    detect_cross_meeting_risks,
    is_valid_priority_transition,
)

router = APIRouter(tags=["executive-insights"])

AccountDep = Annotated[AuthenticatedAccount, Depends(get_current_account)]
MemoryRepoDep = Annotated[ExecutiveMemoryRepository, Depends(require_repository)]


def get_executive_insights_repository() -> ExecutiveInsightsRepository | None:
    settings = get_settings()
    if (
        settings.job_store_backend == "supabase"
        and settings.supabase_url
        and settings.supabase_service_role_key
    ):
        return ExecutiveInsightsRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
    return None


def require_insights_repository(
    repository: Annotated[
        ExecutiveInsightsRepository | None, Depends(get_executive_insights_repository)
    ],
) -> ExecutiveInsightsRepository:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "EXECUTIVE_MEMORY_STORE_REQUIRED"})
    return repository


def require_commitment_repository(
    repository: Annotated[CommitmentRepository | None, Depends(get_commitment_repository)],
) -> CommitmentRepository:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "COMMITMENT_STORE_UNAVAILABLE"})
    return repository


InsightsRepoDep = Annotated[ExecutiveInsightsRepository, Depends(require_insights_repository)]
CommitmentRepoDep = Annotated[CommitmentRepository, Depends(require_commitment_repository)]


def _now() -> datetime:
    return datetime.now(UTC)


# ------------------------------------------------------------------ P4-16 dashboard


@router.get("/decision-dashboard")
def pending_decision_dashboard(
    account: AccountDep,
    memory: MemoryRepoDep,
    insights: InsightsRepoDep,
    stale_after_days: int = Query(default=14, ge=1, le=365),
) -> dict:
    decisions = memory.list_decisions(account.user_id, None, 200)
    conflicts = insights.list_decision_conflicts(account.user_id, "open", 200)
    return build_decision_dashboard(decisions, conflicts, _now(), stale_after_days)


# ------------------------------------------------------------------ P4-11 conflicts


@router.get("/decision-conflicts", response_model=list[DecisionConflict])
def list_decision_conflicts(
    account: AccountDep,
    insights: InsightsRepoDep,
    review_state: Literal["open", "confirmed", "dismissed"] | None = None,
    limit: int = Query(default=100, ge=1, le=200),
) -> list[DecisionConflict]:
    rows = insights.list_decision_conflicts(account.user_id, review_state, limit)
    return [DecisionConflict(**row) for row in rows]


@router.post("/decision-conflicts/scan")
def scan_decision_conflicts(account: AccountDep, insights: InsightsRepoDep) -> dict[str, int]:
    return {"new_candidates": insights.scan_decision_conflicts(account.user_id)}


@router.patch("/decision-conflicts/{conflict_id}", response_model=DecisionConflict)
def review_decision_conflict(
    conflict_id: UUID,
    payload: DecisionConflictReview,
    account: AccountDep,
    insights: InsightsRepoDep,
) -> DecisionConflict:
    row = insights.review_decision_conflict(account.user_id, str(conflict_id), payload.review_state)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_DECISION_CONFLICT_NOT_FOUND"})
    return DecisionConflict(**row)


# ------------------------------------------------------------------ P4-21 priorities


@router.get("/priorities", response_model=list[Priority])
def list_priorities(
    account: AccountDep,
    insights: InsightsRepoDep,
    priority_status: (
        Literal["proposed", "active", "at_risk", "paused", "achieved", "dropped"] | None
    ) = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
) -> list[Priority]:
    rows = insights.list_priorities(account.user_id, priority_status, limit)
    return [Priority(**row) for row in rows]


@router.post("/priorities", response_model=Priority, status_code=status.HTTP_201_CREATED)
def create_priority(
    payload: PriorityCreate, account: AccountDep, insights: InsightsRepoDep
) -> Priority:
    try:
        row = insights.create_priority(account.user_id, payload.model_dump(mode="json"))
    except Exception as exc:
        # An entity_id that is not the caller's fails the composite owner foreign key.
        if getattr(getattr(exc, "response", None), "status_code", None) in (400, 409):
            raise HTTPException(
                status_code=404, detail={"code": "MEMORY_PRIORITY_REFERENCE_NOT_FOUND"}
            ) from exc
        raise
    return Priority(**row)


@router.get("/priorities/{priority_id}", response_model=Priority)
def get_priority(priority_id: UUID, account: AccountDep, insights: InsightsRepoDep) -> Priority:
    row = insights.get_priority(account.user_id, str(priority_id))
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_PRIORITY_NOT_FOUND"})
    return Priority(**row)


@router.post("/priorities/{priority_id}/transition", response_model=Priority)
def transition_priority(
    priority_id: UUID,
    payload: PriorityTransition,
    account: AccountDep,
    insights: InsightsRepoDep,
) -> Priority:
    if not is_valid_priority_transition(payload.expected_status, payload.to_status):
        raise HTTPException(status_code=422, detail={"code": "MEMORY_PRIORITY_INVALID_TRANSITION"})
    try:
        row = insights.transition_priority(
            account.user_id,
            str(priority_id),
            payload.expected_status,
            payload.to_status,
            payload.note,
        )
    except PriorityStatusConflict as exc:
        raise HTTPException(
            status_code=409, detail={"code": "MEMORY_PRIORITY_STATUS_CONFLICT"}
        ) from exc
    except InvalidPriorityTransition as exc:
        raise HTTPException(
            status_code=422, detail={"code": "MEMORY_PRIORITY_INVALID_TRANSITION"}
        ) from exc
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_PRIORITY_NOT_FOUND"})
    return Priority(**row)


@router.get("/priorities/{priority_id}/events", response_model=list[PriorityEvent])
def list_priority_events(
    priority_id: UUID, account: AccountDep, insights: InsightsRepoDep
) -> list[PriorityEvent]:
    if insights.get_priority(account.user_id, str(priority_id)) is None:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_PRIORITY_NOT_FOUND"})
    rows = insights.list_priority_events(account.user_id, str(priority_id))
    return [PriorityEvent(**row) for row in rows]


@router.delete("/priorities/{priority_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_priority(priority_id: UUID, account: AccountDep, insights: InsightsRepoDep) -> None:
    if not insights.delete_priority(account.user_id, str(priority_id)):
        raise HTTPException(status_code=404, detail={"code": "MEMORY_PRIORITY_NOT_FOUND"})


# ------------------------------------------------------------------ P4-22 promise delivery


@router.get("/promise-delivery")
def promise_to_delivery_analytics(
    account: AccountDep,
    commitments: CommitmentRepoDep,
    window_days: int = Query(default=90, ge=7, le=730),
) -> dict:
    rows = commitments.list_commitments(account.user_id, include_history=True, limit=200)
    return build_promise_delivery(rows, _now(), window_days)


# ------------------------------------------------------------------ P4-23 risks


def _collect_risks(
    owner_id: str,
    memory: ExecutiveMemoryRepository,
    insights: ExecutiveInsightsRepository,
    commitments: CommitmentRepository,
) -> dict:
    return detect_cross_meeting_risks(
        commitments.list_commitments(owner_id, include_history=True, limit=200),
        memory.list_decisions(owner_id, None, 200),
        insights.list_decision_conflicts(owner_id, "open", 200),
        insights.list_priorities(owner_id, None, 200),
        insights.list_risk_observations(owner_id, 200),
        _now(),
    )


@router.get("/risks")
def cross_meeting_risks(
    account: AccountDep,
    memory: MemoryRepoDep,
    insights: InsightsRepoDep,
    commitments: CommitmentRepoDep,
    min_severity: Literal["low", "medium", "high"] = "low",
) -> dict:
    result = _collect_risks(account.user_id, memory, insights, commitments)
    allowed = {"low": {"low", "medium", "high"}, "medium": {"medium", "high"}, "high": {"high"}}
    result["risks"] = [
        item for item in result["risks"] if item["severity"] in allowed[min_severity]
    ]
    return result


# ------------------------------------------------------------------ P4-24 escalations


@router.get("/risk-reviews", response_model=list[RiskReview])
def list_risk_reviews(
    account: AccountDep,
    insights: InsightsRepoDep,
    limit: int = Query(default=500, ge=1, le=500),
) -> list[RiskReview]:
    rows = insights.list_risk_reviews(account.user_id, limit)
    return [RiskReview(**row) for row in rows]


@router.post("/risk-reviews", response_model=RiskReview, status_code=status.HTTP_200_OK)
def upsert_risk_review(
    payload: RiskReviewCreate,
    account: AccountDep,
    insights: InsightsRepoDep,
) -> RiskReview:
    row = insights.upsert_risk_review(
        account.user_id,
        payload.source_key,
        payload.risk_type,
        payload.state,
        payload.note,
    )
    if row is None:
        raise HTTPException(status_code=503, detail={"code": "MEMORY_RISK_REVIEW_NOT_SAVED"})
    return RiskReview(**row)


@router.get("/escalations", response_model=list[Escalation])
def list_escalations(
    account: AccountDep,
    insights: InsightsRepoDep,
    escalation_state: Literal["suggested", "accepted", "dismissed", "resolved"] | None = Query(
        default=None, alias="state"
    ),
    limit: int = Query(default=100, ge=1, le=200),
) -> list[Escalation]:
    rows = insights.list_escalations(account.user_id, escalation_state, limit)
    return [Escalation(**row) for row in rows]


@router.post("/escalations/generate")
def generate_escalation_suggestions(
    account: AccountDep,
    memory: MemoryRepoDep,
    insights: InsightsRepoDep,
    commitments: CommitmentRepoDep,
) -> dict:
    risks = _collect_risks(account.user_id, memory, insights, commitments)["risks"]
    suggestions = build_escalation_suggestions(risks)
    created = insights.store_escalations(account.user_id, suggestions)
    return {
        "considered": len(suggestions),
        "created": len(created),
        "already_tracked": len(suggestions) - len(created),
    }


@router.patch("/escalations/{escalation_id}", response_model=Escalation)
def update_escalation_state(
    escalation_id: UUID,
    payload: EscalationStateUpdate,
    account: AccountDep,
    insights: InsightsRepoDep,
) -> Escalation:
    try:
        row = insights.update_escalation_state(
            account.user_id, str(escalation_id), payload.state, payload.note
        )
    except EscalationStateConflict as exc:
        raise HTTPException(
            status_code=409, detail={"code": "MEMORY_ESCALATION_STATE_CONFLICT"}
        ) from exc
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_ESCALATION_NOT_FOUND"})
    return Escalation(**row)
