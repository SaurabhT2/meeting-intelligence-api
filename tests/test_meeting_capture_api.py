from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_meeting_capture_provider_discovery_is_separate_from_inference() -> None:
    response = client.get("/api/v1/meeting-capture/providers")
    assert response.status_code == 200
    body = response.json()
    assert {item["provider"] for item in body["providers"]} == {
        "google_meet",
        "microsoft_teams",
        "zoom",
    }
    assert all(item["readiness"] == "not_configured" for item in body["providers"])
    assert all(item["zero_cost_path_verified"] is False for item in body["providers"])


def test_inference_provider_endpoint_remains_unchanged() -> None:
    response = client.get("/api/v1/providers")
    assert response.status_code == 200
    assert response.json() == {"providers": []}
