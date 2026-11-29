from ipaddress import ip_address
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_current_account
from app.api.workflows import get_workflow_repository, require_repository
from app.jobs.workflow_repository import WorkflowRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.phase5 import WebhookSubscriptionCreate

router = APIRouter(tags=["integrations"])

PROVIDERS = [
    {
        "provider": "google_calendar",
        "category": "calendar",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "microsoft_calendar",
        "category": "calendar",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "gmail",
        "category": "email",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "microsoft_outlook",
        "category": "email",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "notion",
        "category": "task_project",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "asana",
        "category": "task_project",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "trello",
        "category": "task_project",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "jira",
        "category": "task_project",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "hubspot",
        "category": "crm",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "salesforce",
        "category": "crm",
        "mode": "OAuth",
        "status": "planned; provider OAuth adapter and credentials required",
    },
    {
        "provider": "webhook",
        "category": "automation",
        "mode": "HMAC-signed HTTPS",
        "status": "available",
    },
    {
        "provider": "mcp",
        "category": "ai_access",
        "mode": "Bearer-token JSON-RPC",
        "status": "available",
    },
]


def _reject_private_ip_literal(target: str) -> None:
    host = (urlsplit(target).hostname or "").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise HTTPException(status_code=422, detail={"code": "WEBHOOK_HOST_NOT_PUBLIC"})
    try:
        address = ip_address(host)
    except ValueError:
        return
    if not address.is_global:
        raise HTTPException(status_code=422, detail={"code": "WEBHOOK_HOST_NOT_PUBLIC"})


@router.get("/providers")
def list_integration_providers(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> dict:
    return {
        "providers": PROVIDERS,
        "connections": require_repository(repository).list_integrations(account.user_id),
        "webhooks": require_repository(repository).list_webhooks(account.user_id),
    }


@router.get("/webhooks")
def list_webhooks(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> list[dict]:
    return require_repository(repository).list_webhooks(account.user_id)


@router.post("/webhooks", status_code=201)
def create_webhook(
    payload: WebhookSubscriptionCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> dict:
    _reject_private_ip_literal(str(payload.target_url))
    return require_repository(repository).create_webhook(
        account.user_id, payload.model_dump(mode="json")
    )


@router.delete("/webhooks/{webhook_id}", status_code=204)
def delete_webhook(
    webhook_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
) -> None:
    if not require_repository(repository).delete_webhook(account.user_id, str(webhook_id)):
        raise HTTPException(status_code=404, detail={"code": "WEBHOOK_NOT_FOUND"})
