from fastapi.testclient import TestClient

from app.api import assistant_jobs, dependencies
from app.main import app

OWNER = "00000000-0000-0000-0000-000000000001"


def test_semantic_indexing_is_not_advertised_as_available_until_api_workflow_exists(monkeypatch):
    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated"},
    )
    monkeypatch.setattr(assistant_jobs, "require_feature_enabled", lambda feature: None)
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/assistant/index",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "ASSISTANT_SEMANTIC_INDEXING_NOT_AVAILABLE"
    finally:
        app.dependency_overrides.clear()
