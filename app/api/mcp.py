import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_current_account
from app.api.workflows import get_workflow_repository
from app.api.workflows import require_repository as require_workflow_repository
from app.core.config import get_settings
from app.jobs.commitment_repository import CommitmentRepository
from app.jobs.executive_memory_repository import ExecutiveMemoryRepository
from app.jobs.workflow_repository import WorkflowRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.phase5 import McpRequest

router = APIRouter(tags=["mcp"])

TOOLS = [
    {
        "name": "list_my_actions",
        "description": (
            "List the authenticated user's open, confirmed cross-meeting actions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 100}
            },
        },
    },
    {
        "name": "list_commitments",
        "description": (
            "List the authenticated user's commitments and their review state."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["open", "done", "dropped"],
                },
                "review_state": {
                    "type": "string",
                    "enum": ["suggested", "confirmed", "rejected"],
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
        },
    },
    {
        "name": "list_decisions",
        "description": "List the authenticated user's decisions and lifecycle state.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "search_memory",
        "description": (
            "Search only the authenticated user's permitted executive memory."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "propose_workflow_action",
        "description": (
            "Create an evidence-backed action proposal. It is not executed; "
            "user approval is required."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action_type", "idempotency_key", "evidence"],
            "properties": {
                "action_type": {"type": "string"},
                "destination": {
                    "type": "string",
                    "enum": [
                        "internal",
                        "email",
                        "calendar",
                        "task_manager",
                        "crm",
                        "webhook",
                        "mcp",
                    ],
                },
                "payload": {"type": "object"},
                "evidence": {
                    "type": "array",
                    "items": {"type": "object"},
                },
                "idempotency_key": {"type": "string"},
            },
        },
    },
]


def _stores() -> tuple[ExecutiveMemoryRepository, CommitmentRepository]:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(
            status_code=503, detail={"code": "MCP_DATA_STORE_REQUIRED"}
        )
    return (
        ExecutiveMemoryRepository(
            settings.supabase_url, settings.supabase_service_role_key
        ),
        CommitmentRepository(
            settings.supabase_url, settings.supabase_service_role_key
        ),
    )


@router.post("")
def mcp_json_rpc(
    request: McpRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    workflow_repository: Annotated[
        WorkflowRepository | None, Depends(get_workflow_repository)
    ],
) -> dict:
    if request.method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request.id,
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "meeting-intelligence",
                    "version": "1.0.0",
                },
            },
        }
    if request.method == "notifications/initialized":
        return {"jsonrpc": "2.0", "id": request.id, "result": {}}
    if request.method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": request.id,
            "result": {"tools": TOOLS},
        }
    if request.method != "tools/call":
        return {
            "jsonrpc": "2.0",
            "id": request.id,
            "error": {"code": -32601, "message": "Method not found"},
        }

    params = request.params
    name = params.get("name")
    arguments = params.get("arguments") or {}
    memory, commitments = _stores()
    repository = require_workflow_repository(workflow_repository)

    if name == "list_my_actions":
        result = repository.list_my_actions(
            account.user_id, int(arguments.get("limit", 50))
        )
    elif name == "list_commitments":
        result = commitments.list_commitments(
            account.user_id,
            status=arguments.get("status"),
            review_state=arguments.get("review_state"),
            limit=int(arguments.get("limit", 50)),
        )
    elif name == "list_decisions":
        result = memory.list_decisions(
            account.user_id,
            status=arguments.get("status"),
            limit=int(arguments.get("limit", 50)),
        )
    elif name == "search_memory":
        query = str(arguments.get("query") or "").strip()
        if len(query) < 2:
            raise HTTPException(
                status_code=422, detail={"code": "SEARCH_QUERY_TOO_SHORT"}
            )
        result = memory.search_memory(
            account.user_id, query, limit=int(arguments.get("limit", 20))
        )
    elif name == "propose_workflow_action":
        evidence = arguments.get("evidence")
        key = str(arguments.get("idempotency_key") or "")
        if not isinstance(evidence, list) or not evidence or len(key) < 8:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "GROUNDED_EVIDENCE_AND_IDEMPOTENCY_KEY_REQUIRED"
                },
            )
        created = repository.create_action(
            account.user_id,
            {
                "workflow_type": "mcp_proposal",
                "trigger_type": "agent",
                "action_type": str(arguments["action_type"]),
                "destination": str(arguments.get("destination") or "internal"),
                "payload": arguments.get("payload") or {},
                "evidence": evidence,
                "idempotency_key": key,
            },
        )
        result = {
            "status": "pending_approval",
            "requires_approval": True,
            "action_id": created["action"]["id"],
            "approval_id": created["approval"]["id"],
        }
    else:
        return {
            "jsonrpc": "2.0",
            "id": request.id,
            "error": {"code": -32602, "message": "Unknown tool"},
        }

    return {
        "jsonrpc": "2.0",
        "id": request.id,
        "result": {
            "content": [
                {"type": "text", "text": json.dumps(result, default=str)}
            ],
            "structuredContent": result,
            "isError": False,
        },
    }
