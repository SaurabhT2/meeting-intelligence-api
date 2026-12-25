from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.meeting_capture import get_meeting_capture_repository
from app.main import app

client = TestClient(app)
CRON_PATH = "/api/v1/meeting-capture/internal/cron/google-meet-subscriptions/renew"


class FakeRenewalRepository:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.updates = []
        self.list_calls = 0

    def get_pubsub_quota_gate(self):
        return {"state": "NORMAL"}

    def list_due_google_workspace_event_subscriptions(self, expires_before, limit):
        self.list_calls += 1
        assert expires_before.tzinfo is not None
        assert limit == 20
        return self.rows

    def update_google_workspace_event_subscription(self, owner_id, subscription_id, payload):
        self.updates.append((owner_id, subscription_id, payload))
        return {"id": subscription_id, "owner_id": owner_id, **payload}


def _install_repository(repository):
    app.dependency_overrides[get_meeting_capture_repository] = lambda: repository


def test_subscription_renewal_cron_requires_configured_secret(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeRenewalRepository()
    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(cron_secret=None, google_workspace_events_enabled=True),
    )
    _install_repository(repository)
    try:
        response = client.get(CRON_PATH)
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "CRON_SECRET_NOT_CONFIGURED"
    assert repository.list_calls == 0


def test_subscription_renewal_cron_rejects_invalid_bearer(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeRenewalRepository()
    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(cron_secret="cron-secret", google_workspace_events_enabled=True),
    )
    _install_repository(repository)
    try:
        response = client.get(CRON_PATH, headers={"Authorization": "Bearer wrong-secret"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "CRON_AUTHENTICATION_FAILED"
    assert repository.list_calls == 0


def test_subscription_renewal_cron_is_noop_while_workspace_events_disabled(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeRenewalRepository()
    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(cron_secret="cron-secret", google_workspace_events_enabled=False),
    )
    _install_repository(repository)
    try:
        response = client.get(CRON_PATH, headers={"Authorization": "Bearer cron-secret"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["enabled"] is False
    assert repository.list_calls == 0


def test_subscription_renewal_cron_renews_due_owner_scoped_subscriptions(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeRenewalRepository(
        rows=[
            {
                "id": "subscription-1",
                "owner_id": "owner-1",
                "connection_id": "connection-1",
                "workspace_subscription_name": "subscriptions/sub-1",
                "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
                "status": "active",
            }
        ]
    )
    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(cron_secret="cron-secret", google_workspace_events_enabled=True),
    )
    monkeypatch.setattr(
        capture_api,
        "_google_meet_credentials_for_owner",
        lambda *_args: ({}, {"access_token": "access-token"}, {}),
    )
    new_expiry = (datetime.now(UTC) + timedelta(days=7)).isoformat()

    class FakeAdapter:
        def __init__(self, *, access_token, client):
            assert access_token == "access-token"

        async def renew_subscription(self, subscription_name):
            assert subscription_name == "subscriptions/sub-1"
            return {"expireTime": new_expiry}

    monkeypatch.setattr(capture_api, "GoogleWorkspaceEventsAdapter", FakeAdapter)
    _install_repository(repository)
    try:
        response = client.get(CRON_PATH, headers={"Authorization": "Bearer cron-secret"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["due"] == 1
    assert response.json()["renewed"] == 1
    assert response.json()["failed"] == 0
    assert repository.updates == [
        (
            "owner-1",
            "subscription-1",
            {"expires_at": datetime.fromisoformat(new_expiry).astimezone(UTC).isoformat()},
        )
    ]


def test_subscription_renewal_cron_marks_already_expired_rows(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeRenewalRepository(
        rows=[
            {
                "id": "subscription-expired",
                "owner_id": "owner-1",
                "connection_id": "connection-1",
                "workspace_subscription_name": "subscriptions/sub-expired",
                "expires_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
                "status": "active",
            }
        ]
    )
    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(cron_secret="cron-secret", google_workspace_events_enabled=True),
    )
    _install_repository(repository)
    try:
        response = client.get(CRON_PATH, headers={"Authorization": "Bearer cron-secret"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["expired"] == 1
    assert response.json()["renewed"] == 0
    assert repository.updates == [("owner-1", "subscription-expired", {"status": "expired"})]


def test_subscription_renewal_cron_is_noop_without_database_when_disabled(monkeypatch):
    import app.api.meeting_capture as capture_api

    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(cron_secret="cron-secret", google_workspace_events_enabled=False),
    )
    app.dependency_overrides[get_meeting_capture_repository] = lambda: None
    try:
        response = client.get(CRON_PATH, headers={"Authorization": "Bearer cron-secret"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {
        "enabled": False,
        "due": 0,
        "renewed": 0,
        "expired": 0,
        "failed": 0,
    }
