from fastapi.testclient import TestClient

from app.main import app
from app.schemas.executive_memory import MemoryEntityCreate, MemoryObservationReview

client = TestClient(app)


def test_executive_memory_entities_require_authentication() -> None:
    response = client.get("/api/v1/memory/entities")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "AUTHENTICATION_REQUIRED"


def test_executive_memory_entity_creation_requires_authentication() -> None:
    response = client.post(
        "/api/v1/memory/entities",
        json={"entity_type": "person", "canonical_name": "Alex"},
    )
    assert response.status_code == 401


def test_memory_entity_contract_rejects_unknown_types() -> None:
    try:
        MemoryEntityCreate(entity_type="vendor", canonical_name="Acme")
    except ValueError:
        return
    raise AssertionError("Unsupported memory entity type should be rejected.")


def test_corrected_observation_requires_replacement_content() -> None:
    try:
        MemoryObservationReview(review_state="corrected")
    except ValueError:
        return
    raise AssertionError("Corrected observation must include replacement content.")


def test_executive_memory_search_and_briefing_require_authentication() -> None:
    assert client.get("/api/v1/memory/search?q=launch").status_code == 401
    assert client.get("/api/v1/memory/briefing").status_code == 401


def test_decision_links_require_authentication() -> None:
    assert client.get("/api/v1/memory/decision-links").status_code == 401


def test_decision_supersession_requires_authentication() -> None:
    response = client.post(
        "/api/v1/memory/decisions/00000000-0000-0000-0000-000000000001/supersede",
        json={
            "previous_decision_id": "00000000-0000-0000-0000-000000000002",
            "expected_revision": 1,
            "change_note": "The revised decision replaces the earlier one.",
        },
    )
    assert response.status_code == 401


def test_memory_ingestion_recovery_requires_authentication() -> None:
    assert client.get("/api/v1/memory/ingestion-runs").status_code == 401
    response = client.post(
        "/api/v1/memory/ingestion-runs/00000000-0000-0000-0000-000000000001/retry"
    )
    assert response.status_code == 401


def test_memory_alias_listing_requires_authentication() -> None:
    assert client.get("/api/v1/memory/aliases").status_code == 401


def test_memory_export_requires_authentication() -> None:
    assert client.get("/api/v1/memory/export").status_code == 401


def test_meeting_preparation_requires_authentication() -> None:
    response = client.get(
        "/api/v1/memory/meeting-prep?entity_id=00000000-0000-0000-0000-000000000001"
    )
    assert response.status_code == 401


def test_memory_record_deletion_requires_authentication() -> None:
    observation_id = "00000000-0000-0000-0000-000000000011"
    decision_id = "00000000-0000-0000-0000-000000000012"
    assert client.delete(f"/api/v1/memory/observations/{observation_id}").status_code == 401
    assert client.delete(f"/api/v1/memory/decisions/{decision_id}").status_code == 401


def test_full_memory_deletion_requires_authentication() -> None:
    assert client.delete("/api/v1/memory").status_code == 401


def test_executive_memory_retention_policy_requires_authentication() -> None:
    response = client.get("/api/v1/memory/retention")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "AUTHENTICATION_REQUIRED"


def test_executive_memory_retention_policy_is_365_days() -> None:
    from app.api.executive_memory import executive_memory_retention_policy

    policy = executive_memory_retention_policy()
    assert policy["retention_days"] == 365
    assert "source meetings" in policy["excluded_data"]
    assert "Commitment Ledger records" in policy["excluded_data"]
