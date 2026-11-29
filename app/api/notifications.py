from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.dependencies import get_current_account
from app.api.workflows import get_workflow_repository, require_repository
from app.jobs.workflow_repository import WorkflowRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.phase5 import (
    NotificationPreferencesUpdate,
    NotificationStatusUpdate,
    PushSubscriptionCreate,
)

router = APIRouter(tags=["notifications"])


@router.get("")
def list_notifications(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
    status: str | None = Query(default="unread", pattern="^(unread|read|dismissed)$"),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict]:
    return require_repository(repository).list_notifications(account.user_id, status, limit)


@router.patch("/{notification_id}")
def update_notification(
    notification_id: UUID,
    payload: NotificationStatusUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> dict:
    row = require_repository(repository).update_notification(
        account.user_id, str(notification_id), payload.status
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "NOTIFICATION_NOT_FOUND"})
    return row


@router.get("/preferences")
def get_notification_preferences(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> dict:
    return require_repository(repository).get_notification_preferences(account.user_id)


@router.put("/preferences")
def update_notification_preferences(
    payload: NotificationPreferencesUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> dict:
    return require_repository(repository).save_notification_preferences(
        account.user_id, payload.model_dump()
    )


@router.post("/push-subscriptions", status_code=201)
def register_push_subscription(
    payload: PushSubscriptionCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> dict:
    row = require_repository(repository).upsert_push_subscription(
        account.user_id, payload.model_dump(mode="json")
    )
    return {"id": row["id"], "platform": row["platform"], "enabled": row["enabled"]}


@router.delete("/push-subscriptions/{subscription_id}", status_code=204)
def delete_push_subscription(
    subscription_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> None:
    if not require_repository(repository).delete_push_subscription(
        account.user_id, str(subscription_id)
    ):
        raise HTTPException(status_code=404, detail={"code": "PUSH_SUBSCRIPTION_NOT_FOUND"})
