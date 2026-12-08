from fastapi.testclient import TestClient

from app.main import app
from app.schemas.workflows import WorkflowActionCreate, WorkflowApprovalDecision

client = TestClient(app)


def test_workflow_routes_require_authentication() -> None:
    assert client.get("/api/v1/workflows/actions").status_code == 401
    assert client.get("/api/v1/workflows/approvals").status_code == 401
    assert client.get("/api/v1/workflows/audit").status_code == 401
    assert (
        client.post(
            "/api/v1/workflows/actions",
            json={
                "workflow_type": "follow_up",
                "action_type": "draft_email",
                "destination": "email",
                "idempotency_key": "test-auth-key-0001",
            },
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/workflows/approvals/00000000-0000-0000-0000-000000000001/decision",
            json={"decision": "approved"},
        ).status_code
        == 401
    )


def test_workflow_action_requires_idempotency_key() -> None:
    try:
        WorkflowActionCreate(
            workflow_type="follow_up",
            action_type="draft_email",
            idempotency_key=" ",
        )
    except ValueError:
        return
    raise AssertionError("Blank idempotency keys must be rejected.")


def test_workflow_action_validates_evidence_and_destination() -> None:
    payload = WorkflowActionCreate(
        workflow_type="follow_up",
        action_type="draft_email",
        destination="email",
        idempotency_key="test-idempotency-01",
        evidence=[{"meeting_id": "meeting-1", "start_seconds": 10}],
    )
    assert payload.evidence[0]["start_seconds"] == 10
    assert payload.destination == "email"


def test_workflow_approval_decision_is_explicit() -> None:
    payload = WorkflowApprovalDecision(decision="approved", reason="Reviewed")
    assert payload.decision == "approved"


def test_google_calendar_routes_require_authentication() -> None:
    assert client.get("/api/v1/integrations/google/calendar/events").status_code == 401
    assert client.post("/api/v1/integrations/google/calendar/sync").status_code == 401
    assert client.get("/api/v1/integrations/google/calendar/sync-state").status_code == 401
    assert client.get("/api/v1/integrations/google/calendar/synced-events").status_code == 401
