from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.workflow_repository import WorkflowRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.phase5 import WorkflowCompensationCreate
from app.schemas.workflows import WorkflowActionCreate, WorkflowApprovalDecision

router = APIRouter(tags=["workflows"])


def get_workflow_repository() -> WorkflowRepository | None:
    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        return WorkflowRepository(settings.supabase_url, settings.supabase_service_role_key)
    return None


def require_repository(
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> WorkflowRepository:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "WORKFLOW_STORE_UNAVAILABLE"})
    return repository


@router.post("/actions", status_code=201)
def create_workflow_action(
    payload: WorkflowActionCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository, Depends(require_repository)],
) -> dict:
    try:
        return repository.create_action(account.user_id, payload.model_dump(mode="json"))
    except Exception as exc:
        response_status = getattr(getattr(exc, "response", None), "status_code", None)
        if response_status == 409:
            raise HTTPException(
                status_code=409, detail={"code": "WORKFLOW_IDEMPOTENCY_CONFLICT"}
            ) from exc
        raise


@router.get("/actions")
def list_workflow_actions(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository, Depends(require_repository)],
    action_status: Literal[
        "proposed",
        "pending_approval",
        "approved",
        "executing",
        "succeeded",
        "failed",
        "cancelled",
        "rolled_back",
        "rejected",
    ]
    | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict]:
    return repository.list_actions(account.user_id, action_status, limit)


@router.get("/approvals")
def list_workflow_approvals(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository, Depends(require_repository)],
    approval_status: Literal["pending", "approved", "rejected", "expired", "revoked"] = Query(
        default="pending", alias="status"
    ),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict]:
    return repository.list_approvals(account.user_id, approval_status, limit)


@router.post("/approvals/{approval_id}/decision")
def decide_workflow_approval(
    approval_id: UUID,
    payload: WorkflowApprovalDecision,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository, Depends(require_repository)],
) -> dict:
    try:
        return repository.decide_approval(
            account.user_id, str(approval_id), payload.decision, payload.reason
        )
    except Exception as exc:
        response_status = getattr(getattr(exc, "response", None), "status_code", None)
        if response_status == 404:
            raise HTTPException(
                status_code=404, detail={"code": "WORKFLOW_APPROVAL_NOT_FOUND"}
            ) from exc
        if response_status == 409:
            raise HTTPException(
                status_code=409, detail={"code": "WORKFLOW_APPROVAL_ALREADY_DECIDED"}
            ) from exc
        raise


@router.get("/audit")
def list_workflow_audit(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository, Depends(require_repository)],
    action_id: UUID | None = None,
    limit: int = Query(default=100, ge=1, le=200),
) -> list[dict]:
    return repository.list_audit_events(
        account.user_id, str(action_id) if action_id else None, limit
    )


@router.get("/my-actions")
def get_my_actions(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository, Depends(require_repository)],
    limit: int = Query(default=100, ge=1, le=200),
) -> dict:
    from datetime import date, datetime
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    preferences = repository.get_notification_preferences(account.user_id)
    try:
        user_timezone = ZoneInfo(preferences.get("timezone") or "UTC")
    except ZoneInfoNotFoundError:
        user_timezone = ZoneInfo("UTC")
    today = datetime.now(user_timezone).date()
    items = repository.list_my_actions(account.user_id, limit)
    counts = {
        "overdue": 0,
        "due_today": 0,
        "due_soon": 0,
        "due_later": 0,
        "unscheduled": 0,
    }
    for item in items:
        due_date = item.get("due_date")
        if not due_date:
            item["due_state"] = "unscheduled"
        else:
            due = date.fromisoformat(str(due_date)[:10])
            if due < today:
                item["due_state"] = "overdue"
            elif due == today:
                item["due_state"] = "due_today"
            elif (due - today).days <= 7:
                item["due_state"] = "due_soon"
            else:
                item["due_state"] = "due_later"
        counts[item["due_state"]] += 1
    workflow_actions = repository.list_actions(account.user_id, limit=limit)
    approvals = repository.list_approvals(account.user_id, status="pending", limit=limit)
    return {
        "items": items,
        "workflow_actions": workflow_actions,
        "pending_approvals": approvals,
        "summary": {
            **counts,
            "open_commitments": len(items),
            "pending_approvals": len(approvals),
        },
    }


@router.get("/actions/{action_id}/attempts")
def list_workflow_action_attempts(
    action_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository, Depends(require_repository)],
) -> list[dict]:
    if repository.get_action(account.user_id, str(action_id)) is None:
        raise HTTPException(status_code=404, detail={"code": "WORKFLOW_ACTION_NOT_FOUND"})
    return repository.list_action_attempts(account.user_id, str(action_id))


@router.post("/actions/{action_id}/rollback", status_code=201)
def propose_workflow_rollback(
    action_id: UUID,
    payload: WorkflowCompensationCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository, Depends(require_repository)],
) -> dict:
    try:
        return repository.propose_compensation(
            account.user_id, str(action_id), payload.model_dump()
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=404, detail={"code": "WORKFLOW_ACTION_NOT_FOUND"}
        ) from exc
    except Exception as exc:
        response_status = getattr(getattr(exc, "response", None), "status_code", None)
        if response_status in {400, 409}:
            raise HTTPException(
                status_code=409, detail={"code": "WORKFLOW_COMPENSATION_CONFLICT"}
            ) from exc
        raise
