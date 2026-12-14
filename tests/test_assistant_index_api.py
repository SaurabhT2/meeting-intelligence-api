from fastapi.testclient import TestClient

from app.api import assistant_jobs, dependencies
from app.main import app

OWNER = "00000000-0000-0000-0000-000000000001"
MEETING = "00000000-0000-0000-0000-000000000002"


class FakeAssistantRepository:
    def enqueue_index(self, owner_id: str, meeting_ids: list[str]) -> dict:
        assert owner_id == OWNER
        assert meeting_ids == [MEETING]
        return {"id": "00000000-0000-0000-0000-000000000003", "status": "queued"}


def test_semantic_indexing_queues_owner_scoped_meetings(monkeypatch):
    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated"},
    )
    monkeypatch.setattr(assistant_jobs, "require_feature_enabled", lambda feature: None)
    app.dependency_overrides[assistant_jobs.get_assistant_job_repository] = (
        lambda: FakeAssistantRepository()
    )
    app.dependency_overrides[assistant_jobs.get_job_repository] = lambda: object()
    monkeypatch.setattr(
        assistant_jobs,
        "_require_meeting",
        lambda repository, owner_id, meeting_id: {
            "id": meeting_id,
            "owner_id": owner_id,
        },
    )
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/assistant/index",
            headers={"Authorization": "Bearer test-token"},
            json={"meeting_ids": [MEETING]},
        )
        assert response.status_code == 202
        assert response.json() == {
            "job_id": "00000000-0000-0000-0000-000000000003",
            "status": "queued",
            "meeting_count": 1,
            "operation": "index",
        }
    finally:
        app.dependency_overrides.clear()
