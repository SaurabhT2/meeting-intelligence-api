from collections.abc import Generator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_current_account
from app.api.mcp import TOOLS
from app.api.workflows import get_workflow_repository
from app.main import app
from app.schemas.account import AuthenticatedAccount


class FakeMemory:
    def __init__(self) -> None:
        self.search_calls: list[tuple[str, str, int]] = []

    def search_memory(self, owner_id: str, query: str, limit: int = 20) -> list[dict[str, Any]]:
        self.search_calls.append((owner_id, query, limit))
        return [{"id": "memory-1", "owner_id": owner_id, "text": "A grounded memory"}]


class FakeCommitments:
    def list_commitments(self, owner_id: str, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"owner_id": owner_id, **kwargs}]


class FakeWorkflowRepository:
    def __init__(self) -> None:
        self.created: list[tuple[str, dict[str, Any]]] = []
        self.executed: list[str] = []

    def list_my_actions(self, owner_id: str, limit: int) -> list[dict[str, Any]]:
        return [{"owner_id": owner_id, "limit": limit}]

    def create_action(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.created.append((owner_id, payload))
        return {
            "action": {"id": "action-proposal-1"},
            "approval": {"id": "approval-1"},
        }


@pytest.fixture
def mcp_harness(monkeypatch: pytest.MonkeyPatch) -> Generator[dict[str, Any], None, None]:
    original_overrides = app.dependency_overrides.copy()
    memory = FakeMemory()
    commitments = FakeCommitments()
    workflow = FakeWorkflowRepository()

    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="owner-1", role="authenticated", email="owner@example.com"
    )
    app.dependency_overrides[get_workflow_repository] = lambda: workflow

    import app.api.mcp as mcp_module

    monkeypatch.setattr(mcp_module, "_stores", lambda: (memory, commitments))
    try:
        yield {
            "client": TestClient(app),
            "memory": memory,
            "workflow": workflow,
        }
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)


def test_mcp_endpoint_requires_authentication() -> None:
    response = TestClient(app).post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": "unauth", "method": "initialize"},
    )
    assert response.status_code == 401


def test_mcp_initialize_negotiates_protocol_and_capabilities(
    mcp_harness: dict[str, Any],
) -> None:
    response = mcp_harness["client"].post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": "init-1", "method": "initialize"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == "init-1"
    assert body["result"]["protocolVersion"] == "2025-03-26"
    assert body["result"]["capabilities"] == {"tools": {"listChanged": False}}
    assert body["result"]["serverInfo"]["name"] == "meeting-intelligence"


def test_mcp_tools_list_returns_declared_tool_schemas(
    mcp_harness: dict[str, Any],
) -> None:
    response = mcp_harness["client"].post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    assert response.status_code == 200
    tools = response.json()["result"]["tools"]
    assert [tool["name"] for tool in tools] == [
        "list_my_actions",
        "list_commitments",
        "list_decisions",
        "search_memory",
        "propose_workflow_action",
    ]
    proposal = next(tool for tool in tools if tool["name"] == "propose_workflow_action")
    assert set(proposal["inputSchema"]["required"]) == {
        "action_type",
        "idempotency_key",
        "evidence",
    }


def test_mcp_search_memory_uses_authenticated_owner_not_caller_supplied_owner(
    mcp_harness: dict[str, Any],
) -> None:
    response = mcp_harness["client"].post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": "search-1",
            "method": "tools/call",
            "params": {
                "name": "search_memory",
                "arguments": {
                    "query": "project decision",
                    "limit": 7,
                    "owner_id": "attacker-selected-owner",
                },
            },
        },
    )
    assert response.status_code == 200
    assert response.json()["result"]["isError"] is False
    assert mcp_harness["memory"].search_calls == [
        ("owner-1", "project decision", 7)
    ]


def test_mcp_search_memory_rejects_too_short_query(
    mcp_harness: dict[str, Any],
) -> None:
    response = mcp_harness["client"].post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": "search-short",
            "method": "tools/call",
            "params": {"name": "search_memory", "arguments": {"query": " "}},
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "SEARCH_QUERY_TOO_SHORT"


def test_mcp_proposal_requires_grounded_evidence_and_idempotency_key(
    mcp_harness: dict[str, Any],
) -> None:
    response = mcp_harness["client"].post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": "proposal-invalid",
            "method": "tools/call",
            "params": {
                "name": "propose_workflow_action",
                "arguments": {
                    "action_type": "send_email",
                    "evidence": [],
                    "idempotency_key": "short",
                },
            },
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == (
        "GROUNDED_EVIDENCE_AND_IDEMPOTENCY_KEY_REQUIRED"
    )
    assert mcp_harness["workflow"].created == []


def test_mcp_proposal_creates_pending_approval_without_executing_action(
    mcp_harness: dict[str, Any],
) -> None:
    response = mcp_harness["client"].post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": "proposal-valid",
            "method": "tools/call",
            "params": {
                "name": "propose_workflow_action",
                "arguments": {
                    "action_type": "send_email",
                    "destination": "email",
                    "payload": {"to": "recipient@example.com"},
                    "evidence": [{"meeting_id": "meeting-1", "quote": "Please follow up"}],
                    "idempotency_key": "mcp-proposal-0001",
                },
            },
        },
    )
    assert response.status_code == 200
    result = response.json()["result"]["structuredContent"]
    assert result["status"] == "pending_approval"
    assert result["requires_approval"] is True
    assert result["action_id"] == "action-proposal-1"
    assert result["approval_id"] == "approval-1"
    owner_id, payload = mcp_harness["workflow"].created[0]
    assert owner_id == "owner-1"
    assert payload["workflow_type"] == "mcp_proposal"
    assert payload["idempotency_key"] == "mcp-proposal-0001"
    assert mcp_harness["workflow"].executed == []


def test_mcp_unknown_method_and_tool_return_json_rpc_errors(
    mcp_harness: dict[str, Any],
) -> None:
    unknown_method = mcp_harness["client"].post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": 3, "method": "resources/list"},
    )
    assert unknown_method.status_code == 200
    assert unknown_method.json()["error"]["code"] == -32601

    unknown_tool = mcp_harness["client"].post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "execute_arbitrary_code", "arguments": {}},
        },
    )
    assert unknown_tool.status_code == 200
    assert unknown_tool.json()["error"]["code"] == -32602


def test_mcp_initialized_notification_returns_json_rpc_ack(
    mcp_harness: dict[str, Any],
) -> None:
    response = mcp_harness["client"].post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": "initialized-1",
            "method": "notifications/initialized",
        },
    )
    assert response.status_code == 200
    assert response.json() == {
        "jsonrpc": "2.0",
        "id": "initialized-1",
        "result": {},
    }
