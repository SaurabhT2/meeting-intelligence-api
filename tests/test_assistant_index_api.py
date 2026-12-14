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
    app.dependency_overrides[assistant_jobs.get_assistant_job_repository] = lambda: (
        FakeAssistantRepository()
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


def test_semantic_index_status_poll_does_not_run_qa_completion(monkeypatch):
    job_id = "00000000-0000-0000-0000-000000000004"

    class FakeRepository:
        def get(self, owner_id: str, requested_job_id: str) -> dict:
            assert owner_id == OWNER
            assert requested_job_id == job_id
            return {
                "id": job_id,
                "operation": "index",
                "status": "waiting_inference",
                "result": {"workflow_state": {"meeting_id": MEETING}},
            }

    class UnexpectedInferenceRepository:
        def get(self, inference_job_id: str):
            raise AssertionError("Index status polling must not parse embeddings as Q&A.")

    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated"},
    )
    app.dependency_overrides[assistant_jobs.get_assistant_job_repository] = (
        lambda: FakeRepository()
    )
    app.dependency_overrides[assistant_jobs.get_local_inference_repository] = (
        lambda: UnexpectedInferenceRepository()
    )
    client = TestClient(app)
    try:
        response = client.get(
            f"/api/v1/assistant/jobs/{job_id}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "waiting_inference"
        assert response.json()["result"] is None
    finally:
        app.dependency_overrides.clear()
