"""Feature-level acceptance tests for specialist agents and the MCP surface."""

import pytest
from fastapi.testclient import TestClient

from app.api import agents, dependencies, mcp
from app.api.meeting_assistant import get_qa_service
from app.api.transcriptions import get_job_repository
from app.api.workflows import get_workflow_repository
from app.main import app
from app.schemas.account import AuthenticatedAccount

OWNER = "00000000-0000-0000-0000-000000000001"
OTHER = "00000000-0000-0000-0000-000000000002"
HEADERS = {"Authorization": "Bearer synthetic-test-token"}


class MemoryDouble:
    def __init__(self):
        self.owners = []

    def search_memory(self, owner_id, question, limit):
        self.owners.append(owner_id)
        return {"entities": [], "aliases": [], "observations": [], "decisions": [], "timeline": []}

    def list_decisions(self, owner_id, limit=50):
        self.owners.append(owner_id)
        return []

    def get_entity_context(self, owner_id, entity_id, limit=50):
        self.owners.append(owner_id)
        return None


class CommitmentsDouble:
    def __init__(self):
        self.owners = []

    def list_commitments(self, owner_id, **kwargs):
        self.owners.append(owner_id)
        return []


class WorkflowDouble:
    def __init__(self):
        self.owners = []
        self.payloads = []

    def create_action(self, owner_id, payload):
        self.owners.append(owner_id)
        self.payloads.append(payload)
        return {
            "action": {"id": "action-1"},
            "approval": {"id": "approval-1"},
            "replayed": False,
        }


class QAServiceDouble:
    def __init__(self):
        self.calls = []

    def answer(self, instruction, evidence):
        self.calls.append((instruction, evidence))
        return {
            "answer": "The reviewed record confirms the delivery milestone.",
            "citations": [{"evidence_id": evidence[0]["evidence_id"], "quote": "milestone"}],
            "abstained": False,
        }


@pytest.fixture
def client(monkeypatch):
    memory = MemoryDouble()
    commitments = CommitmentsDouble()
    workflow = WorkflowDouble()
    account = AuthenticatedAccount(user_id=OWNER, role="authenticated", email="owner@example.test")

    monkeypatch.setattr(agents, "_repositories", lambda: (memory, commitments))
    monkeypatch.setattr(
        agents,
        "_executive_memory_evidence",
        lambda memory_results, rows: [
            {
                "evidence_id": "fixture-1",
                "meeting_id": "meeting-1",
                "source_type": "meeting",
                "source_record_id": "record-1",
                "title": "Delivery milestone",
                "start_seconds": 12,
                "text": "The delivery milestone is confirmed.",
            }
        ],
    )
    monkeypatch.setattr(agents, "rank_evidence", lambda question, evidence: evidence)
    app.dependency_overrides[dependencies.get_current_account] = lambda: account
    app.dependency_overrides[get_job_repository] = lambda: None
    app.dependency_overrides[get_workflow_repository] = lambda: workflow
    qa = QAServiceDouble()
    app.dependency_overrides[get_qa_service] = lambda: qa
    with TestClient(app) as test_client:
        yield test_client, memory, commitments, workflow, qa
    app.dependency_overrides.clear()


def test_specialist_registry_exposes_all_roles_and_approval_boundary(client):
    response = client[0].get("/api/v1/agents", headers=HEADERS)
    assert response.status_code == 200
    rows = response.json()
    assert {row["name"] for row in rows} == set(agents.AGENTS)
    assert all(row["autonomy"] == "evidence-backed proposals; approval required" for row in rows)


@pytest.mark.parametrize("agent_name", sorted(agents.AGENTS))
def test_each_specialist_agent_returns_cited_owner_scoped_evidence(client, agent_name):
    test_client, memory, commitments, _, qa = client
    response = test_client.post(
        f"/api/v1/agents/{agent_name}/run",
        headers=HEADERS,
        json={"question": "What is the delivery milestone status?"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["agent"] == agent_name
    assert body["status"] == "completed"
    assert body["citations"]
    assert body["evidence_count"] == 1
    assert qa.calls and "Answer only from the supplied source evidence" in qa.calls[0][0]
    assert qa.calls[0][1][0]["evidence_id"] == "fixture-1"
    assert memory.owners and set(memory.owners) == {OWNER}
    if agent_name in {"commitment", "escalation", "executive", "briefing"}:
        assert commitments.owners == [OWNER]


def test_specialist_agent_abstains_when_retrieval_has_no_evidence(client, monkeypatch):
    monkeypatch.setattr(agents, "_executive_memory_evidence", lambda memory_results, rows: [])
    monkeypatch.setattr(agents, "rank_evidence", lambda question, evidence: [])
    response = client[0].post(
        "/api/v1/agents/research/run",
        headers=HEADERS,
        json={"question": "Find the approved project milestone."},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "insufficient_evidence"
    assert response.json()["citations"] == []
    assert response.json()["proposed_action"] is None


@pytest.mark.parametrize(
    ("agent_name", "question", "required_instruction"),
    [
        ("briefing", "Prepare my daily briefing for today.", "Briefing Agent"),
        ("briefing", "Prepare my weekly briefing.", "Briefing Agent"),
        ("account", "Prepare an account briefing for the Acme account.", "Account Agent"),
        (
            "meeting",
            "Prepare me for the next meeting using the available records.",
            "Meeting Agent",
        ),
    ],
)
def test_phase4_briefing_flows_select_role_specific_evidence_instructions(
    client, agent_name, question, required_instruction
):
    test_client, _, _, _, qa = client
    response = test_client.post(
        f"/api/v1/agents/{agent_name}/run",
        headers=HEADERS,
        json={"question": question},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    assert qa.calls
    assert required_instruction.lower() in qa.calls[0][0].lower()
    assert question.lower() in qa.calls[0][0].lower()
    assert qa.calls[0][1][0]["evidence_id"] == "fixture-1"


def test_specialist_agent_rejects_unknown_role(client):
    response = client[0].post(
        "/api/v1/agents/not-a-role/run",
        headers=HEADERS,
        json={"question": "Summarise the delivery milestone."},
    )
    assert response.status_code == 404


def test_proposal_agent_creates_internal_pending_approval_not_execution(client):
    test_client, _, _, workflow, _ = client
    response = test_client.post(
        "/api/v1/agents/follow-up/run",
        headers=HEADERS,
        json={
            "question": "Prepare a follow-up about the delivery milestone.",
            "create_proposal": True,
            "idempotency_key": "agent-proposal-001",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["proposed_action"]["status"] == "pending_approval"
    assert body["proposed_action"]["requires_approval"] is True
    assert workflow.owners == [OWNER]
    assert workflow.payloads[0]["destination"] == "internal"


@pytest.mark.parametrize("agent_name", ["follow-up", "workflow", "escalation", "commitment"])
def test_approved_proposal_agents_only_create_internal_approval_gated_actions(client, agent_name):
    test_client, _, _, workflow, _ = client
    response = test_client.post(
        f"/api/v1/agents/{agent_name}/run",
        headers=HEADERS,
        json={
            "question": "Prepare an evidence-backed next step for the delivery milestone.",
            "create_proposal": True,
            "idempotency_key": f"agent-proposal-{agent_name}",
        },
    )
    assert response.status_code == 200
    proposed = response.json()["proposed_action"]
    assert proposed["status"] == "pending_approval"
    assert proposed["requires_approval"] is True
    assert workflow.owners == [OWNER]
    assert workflow.payloads[0]["destination"] == "internal"
    assert workflow.payloads[0]["workflow_type"] == f"agent_{agent_name.replace('-', '_')}"


def test_non_proposal_agent_cannot_create_proposal(client):
    response = client[0].post(
        "/api/v1/agents/research/run",
        headers=HEADERS,
        json={
            "question": "Research the delivery milestone.",
            "create_proposal": True,
            "idempotency_key": "agent-proposal-002",
        },
    )
    assert response.status_code == 422


def test_agent_routes_require_authentication():
    app.dependency_overrides.clear()
    response = TestClient(app).post(
        "/api/v1/agents/research/run",
        json={"question": "Find the approved project milestone."},
    )
    assert response.status_code == 401


def test_mcp_initialize_and_tool_discovery(client):
    test_client = client[0]
    initialized = test_client.post(
        "/api/v1/mcp",
        headers=HEADERS,
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert initialized.status_code == 200
    assert initialized.json()["result"]["protocolVersion"] == "2025-03-26"
    listed = test_client.post(
        "/api/v1/mcp",
        headers=HEADERS,
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    assert listed.status_code == 200
    assert {tool["name"] for tool in listed.json()["result"]["tools"]} == {
        "list_my_actions",
        "list_commitments",
        "list_decisions",
        "search_memory",
        "propose_workflow_action",
    }


def test_mcp_unknown_method_and_tool_return_json_rpc_errors(client, monkeypatch):
    test_client = client[0]
    monkeypatch.setattr(mcp, "_stores", lambda: (MemoryDouble(), CommitmentsDouble()))
    method = test_client.post(
        "/api/v1/mcp",
        headers=HEADERS,
        json={"jsonrpc": "2.0", "id": 3, "method": "not/a/method", "params": {}},
    )
    assert method.json()["error"]["code"] == -32601
    monkeypatch_response = test_client.post(
        "/api/v1/mcp",
        headers=HEADERS,
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "unknown-tool", "arguments": {}},
        },
    )
    assert monkeypatch_response.json()["error"]["code"] == -32602


def test_mcp_search_memory_is_owner_scoped(client, monkeypatch):
    test_client, memory, _, _, _ = client
    monkeypatch.setattr(mcp, "_stores", lambda: (memory, CommitmentsDouble()))
    response = test_client.post(
        "/api/v1/mcp",
        headers=HEADERS,
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "search_memory", "arguments": {"query": "delivery milestone"}},
        },
    )
    assert response.status_code == 200
    assert memory.owners[-1] == OWNER


def test_mcp_proposal_is_pending_approval_and_owner_scoped(client, monkeypatch):
    test_client, memory, commitments, workflow, _ = client
    monkeypatch.setattr(mcp, "_stores", lambda: (memory, commitments))
    response = test_client.post(
        "/api/v1/mcp",
        headers=HEADERS,
        json={
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "propose_workflow_action",
                "arguments": {
                    "action_type": "prepare_follow_up_draft",
                    "idempotency_key": "mcp-proposal-001",
                    "evidence": [{"evidence_id": "fixture-1"}],
                },
            },
        },
    )
    assert response.status_code == 200
    assert response.json()["result"]["structuredContent"]["requires_approval"] is True
    assert workflow.owners == [OWNER]
    assert workflow.payloads[0]["destination"] == "internal"


def test_mcp_proposal_requires_evidence_and_idempotency_key(client, monkeypatch):
    test_client, memory, commitments, _, _ = client
    monkeypatch.setattr(mcp, "_stores", lambda: (memory, commitments))
    response = test_client.post(
        "/api/v1/mcp",
        headers=HEADERS,
        json={
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {
                "name": "propose_workflow_action",
                "arguments": {"action_type": "draft", "idempotency_key": "short", "evidence": []},
            },
        },
    )
    assert response.status_code == 422
