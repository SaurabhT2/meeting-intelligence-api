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


def test_transcription_endpoint_validates_contract_but_is_not_implemented() -> None:
    response = client.post(
        "/api/v1/transcriptions",
        json={
            "filename": "meeting.wav",
            "content_type": "audio/wav",
            "source": "web_upload",
        },
    )
    assert response.status_code == 501
    assert response.json()["detail"]["code"] == "TRANSCRIPTION_PIPELINE_NOT_IMPLEMENTED"


def test_invalid_transcription_source_is_rejected() -> None:
    response = client.post(
        "/api/v1/transcriptions",
        json={
            "filename": "meeting.wav",
            "content_type": "audio/wav",
            "source": "unknown",
        },
    )
    assert response.status_code == 422
