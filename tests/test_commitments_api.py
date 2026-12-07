from fastapi.testclient import TestClient

from app.main import app
from app.schemas.commitments import CommitmentCarryForwardRequest, CommitmentCloseRequest

client = TestClient(app)


def test_commitment_ledger_requires_authentication() -> None:
    response = client.get("/api/v1/commitments")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "AUTHENTICATION_REQUIRED"


def test_commitment_carry_forward_requires_target_meeting() -> None:
    response = client.post(
        "/api/v1/commitments/00000000-0000-0000-0000-000000000001/carry-forward",
        json={"meeting_id": "00000000-0000-0000-0000-000000000002"},
    )
    assert response.status_code == 401


def test_commitment_close_requires_evidence() -> None:
    try:
        CommitmentCloseRequest(closure_evidence=" ")
    except ValueError:
        return
    raise AssertionError("Closure evidence must not be blank.")


def test_commitment_carry_forward_does_not_change_due_date_by_default() -> None:
    payload = CommitmentCarryForwardRequest(meeting_id="00000000-0000-0000-0000-000000000002")
    assert payload.update_due_date is False
    assert payload.due_date is None


def test_carry_forward_suggestions_require_authentication() -> None:
    response = client.get(
        "/api/v1/commitments/carry-forward-suggestions",
        params={"meeting_id": "00000000-0000-0000-0000-000000000002"},
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "AUTHENTICATION_REQUIRED"
