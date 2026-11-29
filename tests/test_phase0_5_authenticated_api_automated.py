"""Authenticated API behavior tests using isolated in-memory repository doubles."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.api import dependencies
from app.api.commitments import get_commitment_repository
from app.api.executive_memory import get_executive_memory_repository
from app.api.workflows import get_workflow_repository
from app.main import app

OWNER = "00000000-0000-0000-0000-000000000001"
ENTITY = "00000000-0000-0000-0000-000000000010"
COMMITMENT = "00000000-0000-0000-0000-000000000020"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated", "email": "owner@example.test"},
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


class MemoryRepositoryDouble:
    def __init__(self):
        self.calls = []

    def create_entity(self, owner_id, entity_type, canonical_name, attributes):
        self.calls.append((owner_id, entity_type, canonical_name, attributes))
        return {
            "id": ENTITY,
            "owner_id": owner_id,
            "entity_type": entity_type,
            "canonical_name": canonical_name,
            "lifecycle_state": "active",
            "attributes": attributes,
            "created_at": datetime.now(UTC).isoformat(),
            "updated_at": datetime.now(UTC).isoformat(),
        }

    def list_entities(self, owner_id, entity_type, limit):
        self.calls.append((owner_id, entity_type, limit))
        return []

    def search_memory(self, owner_id, query, limit):
        self.calls.append((owner_id, query, limit))
        return {"entities": [], "aliases": [], "observations": [], "decisions": [], "timeline": []}


class CommitmentRepositoryDouble:
    def __init__(self):
        self.calls = []

    def list_commitments(self, owner_id, **kwargs):
        self.calls.append((owner_id, kwargs))
        return []

    def get_commitment(self, owner_id, commitment_id):
        self.calls.append((owner_id, commitment_id))
        return None


class WorkflowRepositoryDouble:
    def __init__(self):
        self.calls = []

    def list_actions(self, owner_id, status=None, limit=50):
        self.calls.append(("actions", owner_id, status, limit))
        return []

    def list_approvals(self, owner_id, status="pending", limit=50):
        self.calls.append(("approvals", owner_id, status, limit))
        return []


def test_memory_entity_create_derives_owner_from_verified_claims(client):
    repository = MemoryRepositoryDouble()
    app.dependency_overrides[get_executive_memory_repository] = lambda: repository
    response = client.post(
        "/api/v1/memory/entities",
        headers={"Authorization": "Bearer synthetic-test-token"},
        json={
            "entity_type": "project",
            "canonical_name": "Project North",
            "attributes": {"source": "test"},
        },
    )
    assert response.status_code == 201
    assert response.json()["owner_id"] == OWNER
    assert repository.calls == [(OWNER, "project", "Project North", {"source": "test"})]


def test_memory_entity_list_passes_verified_owner_and_filters(client):
    repository = MemoryRepositoryDouble()
    app.dependency_overrides[get_executive_memory_repository] = lambda: repository
    response = client.get(
        "/api/v1/memory/entities?entity_type=person&limit=25",
        headers={"Authorization": "Bearer synthetic-test-token"},
    )
    assert response.status_code == 200
    assert response.json() == []
    assert repository.calls == [(OWNER, "person", 25)]


@pytest.mark.parametrize("query", ["", "x", "a" * 201])
def test_memory_search_rejects_out_of_contract_query_lengths(client, query):
    repository = MemoryRepositoryDouble()
    app.dependency_overrides[get_executive_memory_repository] = lambda: repository
    response = client.get(
        "/api/v1/memory/search",
        params={"q": query},
        headers={"Authorization": "Bearer synthetic-test-token"},
    )
    assert response.status_code == 422
    assert repository.calls == []


def test_memory_search_passes_owner_and_query_to_repository(client):
    repository = MemoryRepositoryDouble()
    app.dependency_overrides[get_executive_memory_repository] = lambda: repository
    response = client.get(
        "/api/v1/memory/search?q=launch%20plan&limit=7",
        headers={"Authorization": "Bearer synthetic-test-token"},
    )
    assert response.status_code == 200
    assert response.json()["commitments"] == []
    assert repository.calls == [(OWNER, "launch plan", 7)]


def test_memory_store_missing_fails_closed(client):
    app.dependency_overrides[get_executive_memory_repository] = lambda: None
    response = client.get(
        "/api/v1/memory/entities",
        headers={"Authorization": "Bearer synthetic-test-token"},
    )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "EXECUTIVE_MEMORY_STORE_REQUIRED"


def test_commitment_list_passes_owner_and_requested_filters(client):
    repository = CommitmentRepositoryDouble()
    app.dependency_overrides[get_commitment_repository] = lambda: repository
    response = client.get(
        "/api/v1/commitments?status=open&review_state=confirmed&include_history=true&limit=17",
        headers={"Authorization": "Bearer synthetic-test-token"},
    )
    assert response.status_code == 200
    assert response.json() == []
    assert repository.calls == [
        (
            OWNER,
            {
                "status": "open",
                "review_state": "confirmed",
                "include_history": True,
                "limit": 17,
            },
        )
    ]


def test_commitment_detail_returns_not_found_without_leaking_other_owner_data(client):
    repository = CommitmentRepositoryDouble()
    app.dependency_overrides[get_commitment_repository] = lambda: repository
    response = client.get(
        f"/api/v1/commitments/{COMMITMENT}",
        headers={"Authorization": "Bearer synthetic-test-token"},
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "COMMITMENT_NOT_FOUND"
    assert repository.calls == [(OWNER, COMMITMENT)]


def test_workflow_actions_api_uses_verified_owner_and_query_filters(client):
    repository = WorkflowRepositoryDouble()
    app.dependency_overrides[get_workflow_repository] = lambda: repository
    response = client.get(
        "/api/v1/workflows/actions?status=approved&limit=12",
        headers={"Authorization": "Bearer synthetic-test-token"},
    )
    assert response.status_code == 200
    assert response.json() == []
    assert repository.calls == [("actions", OWNER, "approved", 12)]


def test_workflow_api_rejects_invalid_status_before_repository_call(client):
    repository = WorkflowRepositoryDouble()
    app.dependency_overrides[get_workflow_repository] = lambda: repository
    response = client.get(
        "/api/v1/workflows/actions?status=unknown",
        headers={"Authorization": "Bearer synthetic-test-token"},
    )
    assert response.status_code == 422
    assert repository.calls == []


def test_workflow_approval_list_defaults_to_pending(client):
    repository = WorkflowRepositoryDouble()
    app.dependency_overrides[get_workflow_repository] = lambda: repository
    response = client.get(
        "/api/v1/workflows/approvals",
        headers={"Authorization": "Bearer synthetic-test-token"},
    )
    assert response.status_code == 200
    assert repository.calls == [("approvals", OWNER, "pending", 50)]



def test_memory_entity_create_rejects_client_supplied_owner_id(client):
    repository = MemoryRepositoryDouble()
    app.dependency_overrides[get_executive_memory_repository] = lambda: repository
    response = client.post(
        "/api/v1/memory/entities",
        headers={"Authorization": "Bearer synthetic-test-token"},
        json={
            "entity_type": "project",
            "canonical_name": "Project North",
            "attributes": {"source": "test"},
            "owner_id": "00000000-0000-0000-0000-000000000099",
        },
    )
    assert response.status_code == 422
    assert repository.calls == []
