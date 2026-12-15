import base64
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.meeting_capture import require_meeting_capture_repository
from app.main import app

client = TestClient(app)


class FakeEventRepository:
    def __init__(self) -> None:
        self.event = None

    def accept_google_workspace_event(self, **kwargs):
        self.event = kwargs
        return {"owner_id": "owner-1", "delivery_id": "delivery-1", "duplicate": False}

    def claim_google_workspace_event_delivery(self, delivery_id):
        assert delivery_id == "delivery-1"
        return {
            "claimed": True,
            "delivery_status": "processing",
            "owner_id": "owner-1",
            "event_type": self.event["event_type"],
        }

    def complete_google_workspace_event_delivery(self, delivery_id, *, success, error_code=None):
        assert delivery_id == "delivery-1"
        assert success is True
        return True


def _settings(enabled: bool = True):
    return SimpleNamespace(
        google_workspace_events_enabled=enabled,
        google_workspace_events_project_id="mi-dev",
        google_workspace_events_push_audience=(
            "https://api.example.test/api/v1/meeting-capture/google-workspace/events/pubsub"
        ),
        google_workspace_events_push_service_account_email=(
            "pubsub-push@mi-dev.iam.gserviceaccount.com"
        ),
    )


def _payload():
    event = {
        "id": "event-1",
        "type": "google.workspace.meet.conference.v2.started",
        "subject": "//meet.googleapis.com/spaces/space-1",
        "data": {"conferenceRecord": {"name": "conferenceRecords/conf-1"}},
    }
    return {
        "subscription": "projects/mi-dev/subscriptions/meet-events",
        "message": {
            "messageId": "pubsub-1",
            "data": base64.b64encode(json.dumps(event).encode()).decode(),
        },
    }


def test_google_workspace_event_ingress_is_disabled_by_default(monkeypatch) -> None:
    import app.api.meeting_capture as capture_api

    monkeypatch.setattr(capture_api, "get_settings", lambda: _settings(False))
    app.dependency_overrides[require_meeting_capture_repository] = lambda: FakeEventRepository()
    try:
        response = client.post(
        "/api/v1/meeting-capture/google-workspace/events/pubsub",
            json=_payload(),
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "GOOGLE_WORKSPACE_EVENTS_INGRESS_DISABLED"


def test_google_workspace_event_ingress_authenticates_and_persists_owner_bound_event(
    monkeypatch,
) -> None:
    import app.api.meeting_capture as capture_api

    repository = FakeEventRepository()
    monkeypatch.setattr(capture_api, "get_settings", _settings)
    monkeypatch.setattr(
        capture_api,
        "verify_google_pubsub_push_token",
        lambda *args, **kwargs: {"email": "pubsub-push@mi-dev.iam.gserviceaccount.com"},
    )
    app.dependency_overrides[require_meeting_capture_repository] = lambda: repository
    try:
        response = client.post(
            "/api/v1/meeting-capture/google-workspace/events/pubsub",
            headers={"Authorization": "Bearer verified-token"},
            json=_payload(),
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 202
    assert response.json() == {
        "accepted": True,
        "duplicate": False,
        "processed": True,
    }
    assert repository.event["subscription_name"] == "projects/mi-dev/subscriptions/meet-events"
    assert repository.event["event_id"] == "event-1"
    assert repository.event["event_type"] == "google.workspace.meet.conference.v2.started"
    assert repository.event["event_data"]["conferenceRecord"]["name"] == "conferenceRecords/conf-1"
