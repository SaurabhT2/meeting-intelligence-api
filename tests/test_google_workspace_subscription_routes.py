from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.dependencies import get_current_account
from app.api.meeting_capture import require_meeting_capture_repository
from app.main import app

client = TestClient(app)


class FakeSubscriptionRepository:
    def __init__(self, *, existing=None, endpoint=True):
        self.existing = existing
        self.endpoint = (
            {
                "id": "endpoint-1",
                "pubsub_topic_name": "projects/mi-dev/topics/owner-1",
                "pubsub_subscription_name": "projects/mi-dev/subscriptions/owner-1",
            }
            if endpoint
            else None
        )
        self.saved = None

    def get_pubsub_quota_gate(self):
        return {"state": "NORMAL"}

    def get_google_workspace_event_subscription_by_resource(self, owner_id, resource_name):
        assert owner_id == "owner-1"
        return self.existing

    def get_active_pubsub_endpoint(self, owner_id):
        assert owner_id == "owner-1"
        return self.endpoint

    def upsert_google_workspace_event_subscription(self, owner_id, payload):
        self.saved = {"id": "subscription-1", "owner_id": owner_id, **payload}
        return self.saved


def _auth_overrides(repository):
    app.dependency_overrides[get_current_account] = lambda: SimpleNamespace(
        user_id="owner-1",
        role="authenticated",
        email="owner@example.test",
    )
    app.dependency_overrides[require_meeting_capture_repository] = lambda: repository


def test_create_google_meet_subscription_persists_completed_operation(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeSubscriptionRepository()
    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(
            google_workspace_events_enabled=True,
            google_workspace_events_project_id="mi-dev",
            google_workspace_events_push_audience="https://api.example.test/push",
            google_workspace_events_push_service_account_email="push@mi-dev.iam.gserviceaccount.com",
        ),
    )
    expiry = (datetime.now(UTC) + timedelta(days=7)).isoformat().replace("+00:00", "Z")

    class FakeAdapter:
        def __init__(self, *, access_token, client):
            assert access_token == "access-token"

        async def create_meet_space_subscription(self, *, target_resource, pubsub_topic_name):
            assert target_resource == "//meet.googleapis.com/spaces/space-1"
            assert pubsub_topic_name == "projects/mi-dev/topics/owner-1"
            return {
                "name": "operations/op-1",
                "done": True,
                "response": {
                    "name": "subscriptions/sub-1",
                    "targetResource": target_resource,
                    "expireTime": expiry,
                    "notificationEndpoint": {"pubsubTopic": "projects/mi-dev/topics/owner-1"},
                    "eventTypes": [
                        "google.workspace.meet.conference.v2.started",
                        "google.workspace.meet.transcript.v2.fileGenerated",
                    ],
                },
            }

    monkeypatch.setattr(
        capture_api,
        "_google_meet_credentials_for_owner",
        lambda *args: (
            {"external_account_id": "google-account-1"},
            {"access_token": "access-token"},
            None,
        ),
    )
    monkeypatch.setattr(capture_api, "GoogleWorkspaceEventsAdapter", FakeAdapter)
    _auth_overrides(repository)
    try:
        response = client.post(
            "/api/v1/meeting-capture/google-meet/subscriptions",
            json={
                "connection_id": "connection-1",
                "space_resource_name": "//meet.googleapis.com/spaces/space-1",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["operation_pending"] is False
    assert response.json()["subscription"]["workspace_subscription_name"] == "subscriptions/sub-1"
    assert repository.saved["status"] == "active"
    assert repository.saved["workspace_operation_name"] is None


def test_create_google_meet_subscription_returns_existing_pending_operation(monkeypatch):
    import app.api.meeting_capture as capture_api

    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(
            google_workspace_events_enabled=True,
            google_workspace_events_project_id="mi-dev",
            google_workspace_events_push_audience="https://api.example.test/push",
            google_workspace_events_push_service_account_email="push@mi-dev.iam.gserviceaccount.com",
        ),
    )
    repository = FakeSubscriptionRepository(
        existing={
            "id": "subscription-existing",
            "status": "pending",
            "workspace_operation_name": "operations/op-existing",
        }
    )
    _auth_overrides(repository)
    try:
        response = client.post(
            "/api/v1/meeting-capture/google-meet/subscriptions",
            json={
                "connection_id": "connection-1",
                "space_resource_name": "//meet.googleapis.com/spaces/space-1",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["operation_pending"] is True
    assert response.json()["subscription"]["id"] == "subscription-existing"


def test_create_google_meet_subscription_requires_preprovisioned_owner_pubsub_endpoint(monkeypatch):
    import app.api.meeting_capture as capture_api

    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(
            google_workspace_events_enabled=True,
            google_workspace_events_project_id="mi-dev",
            google_workspace_events_push_audience="https://api.example.test/push",
            google_workspace_events_push_service_account_email="push@mi-dev.iam.gserviceaccount.com",
        ),
    )
    repository = FakeSubscriptionRepository(endpoint=False)
    _auth_overrides(repository)
    try:
        response = client.post(
            "/api/v1/meeting-capture/google-meet/subscriptions",
            json={
                "connection_id": "connection-1",
                "space_resource_name": "//meet.googleapis.com/spaces/space-1",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "GOOGLE_MEET_PUBSUB_ENDPOINT_NOT_CONFIGURED"



def test_create_google_meet_subscription_fails_closed_when_meter_is_unknown(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeSubscriptionRepository()
    repository.get_pubsub_quota_gate = lambda: {
        "state": "UNKNOWN",
        "trip_reason": "billing_account_meter_not_configured",
    }
    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(
            google_workspace_events_enabled=True,
            google_workspace_events_project_id="mi-dev",
            google_workspace_events_push_audience="https://api.example.test/push",
            google_workspace_events_push_service_account_email="push@mi-dev.iam.gserviceaccount.com",
        ),
    )
    _auth_overrides(repository)
    try:
        response = client.post(
            "/api/v1/meeting-capture/google-meet/subscriptions",
            json={
                "connection_id": "connection-1",
                "space_resource_name": "//meet.googleapis.com/spaces/space-1",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "PUBSUB_QUOTA_CIRCUIT_CLOSED"
    assert repository.saved is None
