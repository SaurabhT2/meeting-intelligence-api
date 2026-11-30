from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_metadata_contract() -> None:
    response = client.get("/api/v1/meta")
    assert response.status_code == 200
    body = response.json()
    assert body["api_version"] == "v1"
    assert "shared_android_and_web_api" in body["capabilities"]
    assert "offline_android_transcription_supported" in body["capabilities"]


def test_provider_list_is_empty_until_provider_is_configured() -> None:
    response = client.get("/api/v1/providers")
    assert response.status_code == 200
    assert response.json() == {"providers": []}


def test_transcription_endpoint_requires_authentication() -> None:
    response = client.post(
        "/api/v1/transcriptions",
        json={
            "filename": "meeting.wav",
            "content_type": "audio/wav",
            "source": "web_upload",
        },
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "AUTHENTICATION_REQUIRED"


def test_invalid_transcription_source_is_rejected(monkeypatch) -> None:
    from app.api import dependencies

    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": "user-1", "role": "authenticated"},
    )
    response = client.post(
        "/api/v1/transcriptions",
        json={
            "filename": "meeting.wav",
            "content_type": "audio/wav",
            "source": "unknown",
        },
        headers={"Authorization": "Bearer test-token"},
    )
    assert response.status_code == 422


def test_account_endpoint_requires_bearer_token() -> None:
    response = client.get("/api/v1/me")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "AUTHENTICATION_REQUIRED"


def test_account_endpoint_returns_verified_identity(monkeypatch) -> None:
    from app.api import dependencies

    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {
            "sub": "00000000-0000-0000-0000-000000000001",
            "role": "authenticated",
            "email": "test@example.com",
        },
    )
    response = client.get("/api/v1/me", headers={"Authorization": "Bearer test-token"})
    assert response.status_code == 200
    assert response.json() == {
        "user_id": "00000000-0000-0000-0000-000000000001",
        "role": "authenticated",
        "email": "test@example.com",
    }


def test_account_endpoint_rejects_malformed_bearer_token(monkeypatch) -> None:
    from jwt import InvalidTokenError

    from app.api import dependencies

    def reject_token(_token: str):
        raise InvalidTokenError("malformed token")

    monkeypatch.setattr(dependencies, "verify_access_token", reject_token)
    response = client.get("/api/v1/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "INVALID_ACCESS_TOKEN"


def test_account_endpoint_rejects_empty_bearer_token() -> None:
    response = client.get("/api/v1/me", headers={"Authorization": "Bearer "})
    assert response.status_code == 401
    assert response.json()["detail"]["code"] in {
        "AUTHENTICATION_REQUIRED",
        "INVALID_ACCESS_TOKEN",
    }
