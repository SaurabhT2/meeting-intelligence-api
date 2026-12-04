from fastapi.testclient import TestClient

from app.api import assistant_jobs, dependencies
from app.jobs.supabase_repository import SupabaseJobRepository
from app.main import app

client = TestClient(app)
OWNER = "00000000-0000-0000-0000-000000000001"


class FakeDurableRepository(SupabaseJobRepository):
    def __init__(self, meeting_ids):
        self.meeting_ids = meeting_ids

    def list_all_meeting_ids(self, owner_id):
        assert owner_id == OWNER
        return self.meeting_ids


class FakeAssistantRepository:
    def __init__(self):
        self.calls = []

    def enqueue_index(self, owner_id, meeting_ids):
        self.calls.append((owner_id, meeting_ids))
        return {"id": "index-job-1", "status": "queued", "created_at": "2026-12-04T00:00:00Z"}


def setup_dependencies(monkeypatch, meeting_ids):
    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated"},
    )
    monkeypatch.setattr(assistant_jobs, "require_feature_enabled", lambda feature: None)
    durable = FakeDurableRepository(meeting_ids)
    queue = FakeAssistantRepository()
    app.dependency_overrides[assistant_jobs.get_job_repository] = lambda: durable
    app.dependency_overrides[assistant_jobs.get_assistant_job_repository] = lambda: queue
    return queue


def test_full_library_index_enqueues_one_owner_scoped_durable_job(monkeypatch):
    meeting_ids = [f"meeting-{index}" for index in range(1, 251)]
    queue = setup_dependencies(monkeypatch, meeting_ids)
    try:
        response = client.post(
            "/api/v1/assistant/index",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 202
        assert response.json() == {
            "job_id": "index-job-1",
            "status": "queued",
            "created_at": "2026-12-04T00:00:00Z",
            "meeting_count": 250,
            "operation": "index",
        }
        assert queue.calls == [(OWNER, meeting_ids)]
    finally:
        app.dependency_overrides.clear()


def test_full_library_index_rejects_empty_library(monkeypatch):
    queue = setup_dependencies(monkeypatch, [])
    try:
        response = client.post(
            "/api/v1/assistant/index",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "NO_RELEVANT_MEETINGS"
        assert queue.calls == []
    finally:
        app.dependency_overrides.clear()


def test_full_library_index_rejects_more_than_supported_limit(monkeypatch):
    queue = setup_dependencies(monkeypatch, [f"meeting-{index}" for index in range(1001)])
    try:
        response = client.post(
            "/api/v1/assistant/index",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "FULL_LIBRARY_INDEX_LIMIT_EXCEEDED"
        assert queue.calls == []
    finally:
        app.dependency_overrides.clear()


def test_full_library_ask_rejects_more_than_supported_limit(monkeypatch):
    queue = setup_dependencies(monkeypatch, [f"meeting-{index}" for index in range(1001)])
    try:
        response = client.post(
            "/api/v1/assistant/jobs",
            json={"question": "What decisions are pending?"},
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "FULL_LIBRARY_LIMIT_EXCEEDED"
        assert queue.calls == []
    finally:
        app.dependency_overrides.clear()
