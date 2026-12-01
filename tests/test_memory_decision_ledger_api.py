from fastapi.testclient import TestClient

from app.main import app
from app.schemas.executive_memory import (
    MemoryDecisionCreate,
    MemoryDecisionRevisionCreate,
)

client = TestClient(app)


def test_decision_ledger_requires_authentication() -> None:
    assert client.get("/api/v1/memory/decisions").status_code == 401
    assert (
        client.post(
            "/api/v1/memory/decisions",
            json={"title": "Decision", "decision_text": "Approved."},
        ).status_code
        == 401
    )


def test_decision_create_contract_rejects_invalid_evidence_range() -> None:
    try:
        MemoryDecisionCreate(
            title="Decision",
            decision_text="Approved.",
            evidence_start_seconds=12,
            evidence_end_seconds=4,
        )
    except ValueError:
        return
    raise AssertionError("Evidence end before start must be rejected.")


def test_decision_revision_requires_expected_revision_and_change() -> None:
    try:
        MemoryDecisionRevisionCreate(expected_revision=1)
    except ValueError:
        pass
    else:
        raise AssertionError("An empty decision revision must be rejected.")

    payload = MemoryDecisionRevisionCreate(
        expected_revision=2,
        status="reversed",
        change_note="New evidence changed the outcome.",
    )
    assert payload.expected_revision == 2
    assert payload.status == "reversed"
