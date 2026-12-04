import pytest
from fastapi.testclient import TestClient

import app.api.dependencies as api_dependencies
from app.api.dependencies import get_current_account
from app.api.transcriptions import get_job_repository
from app.core.config import Settings
from app.jobs.repository import InMemoryJobRepository
from app.main import app
from app.schemas.account import AuthenticatedAccount

client = TestClient(app)
repository = InMemoryJobRepository()


@pytest.fixture(autouse=True)
def configure_dependencies(monkeypatch: pytest.MonkeyPatch):
    settings = Settings(_env_file=None, feature_shared_gpu_transcription_enabled=True)
    monkeypatch.setattr(api_dependencies, "get_settings", lambda: settings)
    repository._jobs.clear()
    repository._idempotency.clear()
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="user-1",
        role="authenticated",
        email="user@example.com",
    )
    app.dependency_overrides[get_job_repository] = lambda: repository
    yield
    app.dependency_overrides.clear()


def request_payload(source: str = "web_upload") -> dict[str, str]:
    return {
        "filename": "meeting.wav",
        "content_type": "audio/wav",
        "source": source,
        "language": "en",
        "model": "large-v3",
    }


def test_create_transcription_job_returns_accepted_queued_job() -> None:
    response = client.post("/api/v1/transcriptions", json=request_payload())

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert body["source"] == "web_upload"
    assert body["job_id"]


def test_idempotency_key_returns_original_job_for_same_owner() -> None:
    first = client.post(
        "/api/v1/transcriptions",
        json=request_payload(),
        headers={"Idempotency-Key": "request-123"},
    )
    second = client.post(
        "/api/v1/transcriptions",
        json=request_payload(),
        headers={"Idempotency-Key": "request-123"},
    )

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]


def test_job_can_be_retrieved_by_its_owner() -> None:
    created = client.post("/api/v1/transcriptions", json=request_payload())
    job_id = created.json()["job_id"]

    response = client.get(f"/api/v1/transcriptions/{job_id}")

    assert response.status_code == 200
    assert response.json()["job_id"] == job_id


def test_job_is_not_visible_to_another_owner() -> None:
    created = client.post("/api/v1/transcriptions", json=request_payload())
    job_id = created.json()["job_id"]
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="user-2",
        role="authenticated",
    )

    response = client.get(f"/api/v1/transcriptions/{job_id}")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "TRANSCRIPTION_JOB_NOT_FOUND"


def test_queued_job_can_be_cancelled() -> None:
    created = client.post("/api/v1/transcriptions", json=request_payload())
    job_id = created.json()["job_id"]

    response = client.post(f"/api/v1/transcriptions/{job_id}/cancel")

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"


def test_cancel_is_idempotent_for_already_cancelled_job() -> None:
    created = client.post("/api/v1/transcriptions", json=request_payload())
    job_id = created.json()["job_id"]
    client.post(f"/api/v1/transcriptions/{job_id}/cancel")

    response = client.post(f"/api/v1/transcriptions/{job_id}/cancel")

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"


def test_ios_upload_source_is_accepted_for_server_transcription() -> None:
    response = client.post(
        "/api/v1/transcriptions",
        json=request_payload(source="ios_upload"),
    )

    assert response.status_code == 202
    assert response.json()["source"] == "ios_upload"


def test_android_offline_source_is_not_queued_for_server_inference() -> None:
    response = client.post(
        "/api/v1/transcriptions",
        json=request_payload(source="android_offline"),
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "OFFLINE_TRANSCRIPTION_NOT_A_SERVER_JOB"


def test_missing_job_store_fails_closed() -> None:
    app.dependency_overrides[get_job_repository] = lambda: None

    response = client.post("/api/v1/transcriptions", json=request_payload())

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "JOB_STORE_NOT_CONFIGURED"


def test_job_creation_requires_authentication() -> None:
    app.dependency_overrides.pop(get_current_account)

    response = client.post("/api/v1/transcriptions", json=request_payload())

    assert response.status_code == 401


def test_invalid_request_is_rejected() -> None:
    response = client.post(
        "/api/v1/transcriptions",
        json={**request_payload(), "source": "unsupported"},
    )

    assert response.status_code == 422


def test_job_response_exposes_stable_progress_contract() -> None:
    response = client.post("/api/v1/transcriptions", json=request_payload())

    assert response.status_code == 202
    body = response.json()
    assert body["progress"]["stage"] == "queued"
    assert body["progress"]["percent"] == 0
    assert body["progress"]["heartbeat_at"] == body["updated_at"]
    assert body["progress"]["terminal"] is False


def test_terminal_job_progress_contract_marks_cancellation() -> None:
    created = client.post("/api/v1/transcriptions", json=request_payload())
    job_id = created.json()["job_id"]
    client.post(f"/api/v1/transcriptions/{job_id}/cancel")

    response = client.get(f"/api/v1/transcriptions/{job_id}")

    assert response.status_code == 200
    assert response.json()["progress"]["stage"] == "cancelled"
    assert response.json()["progress"]["percent"] is None
    assert response.json()["progress"]["terminal"] is True
