from __future__ import annotations

import time
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from app.api import integrations
from app.api.dependencies import get_current_account
from app.api.workflows import get_workflow_repository
from app.core import config
from app.main import app
from app.schemas.account import AuthenticatedAccount


class FakeCalendarRepository:
    def __init__(self):
        self.state = None
        self.events = []
        self.lease_owner = None
        self.lease_releases = 0

    def acquire_google_calendar_sync_lease(self, owner_id, worker_id):
        if self.lease_owner is not None:
            return False
        self.lease_owner = worker_id
        return True

    def release_google_calendar_sync_lease(self, owner_id, worker_id):
        if self.lease_owner != worker_id:
            return False
        self.lease_owner = None
        self.lease_releases += 1
        return True

    def get_google_calendar_sync_state(self, owner_id):
        return dict(self.state) if self.state else None

    def save_google_calendar_sync_state(self, owner_id, payload):
        self.state = {"owner_id": owner_id, **payload}
        return dict(self.state)

    def get_google_credentials(self, owner_id, provider):
        assert owner_id == "owner-a"
        assert provider == "google_calendar"
        return {
            "credentials": {
                "access_token": "test-access-token",
                "refresh_token": "test-refresh-token",
                "expires_at": int(time.time()) + 3600,
            }
        }

    def upsert_google_calendar_events(self, owner_id, events):
        self.events.extend({"owner_id": owner_id, **event} for event in events)
        return len(events)

    def list_synced_google_calendar_events(self, owner_id, limit=100):
        return [event for event in self.events if event["owner_id"] == owner_id][:limit]


def test_calendar_sync_persists_events_and_resumes_pagination(monkeypatch):
    original_client = httpx.Client
    test_client = TestClient(app)
    requests = []

    def google_handler(request):
        requests.append(request)
        assert request.headers["Authorization"] == "Bearer test-access-token"
        if request.url.params.get("pageToken") == "page-2":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "event-2",
                            "status": "confirmed",
                            "summary": "Second page",
                            "start": {"dateTime": "2026-12-09T10:00:00+05:30"},
                            "end": {"dateTime": "2026-12-09T10:30:00+05:30"},
                        }
                    ],
                    "nextSyncToken": "sync-cursor-final",
                },
            )
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "event-1",
                        "status": "confirmed",
                        "summary": "First page",
                        "start": {"date": "2026-12-08"},
                        "end": {"date": "2026-12-09"},
                    }
                ],
                "nextPageToken": "page-2",
            },
        )

    monkeypatch.setattr(
        integrations.httpx,
        "Client",
        lambda **kwargs: original_client(transport=httpx.MockTransport(google_handler), **kwargs),
    )
    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: SimpleNamespace(
            google_oauth_client_id="client-id",
            google_oauth_client_secret="client-secret",
        ),
    )

    repository = FakeCalendarRepository()
    account = AuthenticatedAccount(user_id="owner-a", role="authenticated", email=None)
    app.dependency_overrides[get_current_account] = lambda: account
    app.dependency_overrides[get_workflow_repository] = lambda: repository
    try:
        with test_client as client:
            first = client.post(
                "/api/v1/integrations/google/calendar/sync",
                params={"max_pages": 1},
            )
            assert first.status_code == 200
            assert first.json()["status"] == "syncing"
            assert first.json()["has_more"] is True
            assert first.json()["events_upserted"] == 1
            assert repository.state["pending_page_token"] == "page-2"
            assert repository.state["sync_token"] is None

            second = client.post(
                "/api/v1/integrations/google/calendar/sync",
                params={"max_pages": 1},
            )
            assert second.status_code == 200
            assert second.json()["status"] == "synced"
            assert second.json()["has_more"] is False
            assert second.json()["events_upserted"] == 1
    finally:
        app.dependency_overrides.pop(get_current_account, None)
        app.dependency_overrides.pop(get_workflow_repository, None)

    assert requests[0].url.params.get("timeMin")
    assert requests[1].url.params.get("pageToken") == "page-2"
    assert requests[1].url.params.get("timeMin")
    assert repository.state["sync_token"] == "sync-cursor-final"
    assert repository.state["pending_page_token"] is None
    assert repository.state["last_sync_status"] == "synced"
    assert repository.state["next_sync_at"]
    assert repository.lease_owner is None
    assert repository.lease_releases == 2
    assert [event["provider_event_id"] for event in repository.events] == [
        "event-1",
        "event-2",
    ]


def test_calendar_sync_token_expiry_clears_cursor_and_requires_full_resync(monkeypatch):
    original_client = httpx.Client
    test_client = TestClient(app)

    def google_handler(request):
        return httpx.Response(410, json={"error": {"message": "Sync token expired"}})

    monkeypatch.setattr(
        integrations.httpx,
        "Client",
        lambda **kwargs: original_client(transport=httpx.MockTransport(google_handler), **kwargs),
    )
    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: SimpleNamespace(
            google_oauth_client_id="client-id",
            google_oauth_client_secret="client-secret",
        ),
    )

    repository = FakeCalendarRepository()
    repository.state = {"sync_token": "expired-cursor", "pending_page_token": None}
    account = AuthenticatedAccount(user_id="owner-a", role="authenticated", email=None)
    app.dependency_overrides[get_current_account] = lambda: account
    app.dependency_overrides[get_workflow_repository] = lambda: repository
    try:
        with test_client as client:
            response = client.post("/api/v1/integrations/google/calendar/sync")
            assert response.status_code == 409
            assert response.json()["detail"]["code"] == "GOOGLE_CALENDAR_SYNC_TOKEN_EXPIRED"
    finally:
        app.dependency_overrides.pop(get_current_account, None)
        app.dependency_overrides.pop(get_workflow_repository, None)

    assert repository.state["sync_token"] is None
    assert repository.state["last_sync_status"] == "reset_required"
    assert repository.state["next_sync_at"]
    assert repository.lease_owner is None


def test_calendar_sync_state_exposes_background_schedule_without_cursor(monkeypatch):
    test_client = TestClient(app)
    repository = FakeCalendarRepository()
    repository.state = {
        "sync_token": "secret-sync-token",
        "pending_page_token": None,
        "last_sync_status": "synced",
        "last_synced_at": "2026-12-08T10:00:00+00:00",
        "last_attempt_at": "2026-12-08T10:00:00+00:00",
        "next_sync_at": "2026-12-08T10:15:00+00:00",
        "last_error": None,
    }
    account = AuthenticatedAccount(user_id="owner-a", role="authenticated", email=None)
    app.dependency_overrides[get_current_account] = lambda: account
    app.dependency_overrides[get_workflow_repository] = lambda: repository
    try:
        with test_client as client:
            response = client.get("/api/v1/integrations/google/calendar/sync-state")
            assert response.status_code == 200
            body = response.json()
            assert body["next_sync_at"] == "2026-12-08T10:15:00+00:00"
            assert body["last_attempt_at"] == "2026-12-08T10:00:00+00:00"
            assert body["last_error"] is None
            assert "sync_token" not in body
            assert body["has_sync_cursor"] is True
    finally:
        app.dependency_overrides.pop(get_current_account, None)
        app.dependency_overrides.pop(get_workflow_repository, None)


def test_calendar_manual_sync_returns_conflict_when_background_worker_holds_lease(monkeypatch):
    test_client = TestClient(app)
    repository = FakeCalendarRepository()
    repository.lease_owner = "edge-calendar-worker"
    account = AuthenticatedAccount(user_id="owner-a", role="authenticated", email=None)
    app.dependency_overrides[get_current_account] = lambda: account
    app.dependency_overrides[get_workflow_repository] = lambda: repository
    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: SimpleNamespace(
            google_oauth_client_id="client-id",
            google_oauth_client_secret="client-secret",
        ),
    )
    try:
        with test_client as client:
            response = client.post("/api/v1/integrations/google/calendar/sync")
            assert response.status_code == 409
            assert response.json()["detail"]["code"] == "GOOGLE_CALENDAR_SYNC_ALREADY_RUNNING"
    finally:
        app.dependency_overrides.pop(get_current_account, None)
        app.dependency_overrides.pop(get_workflow_repository, None)
    assert repository.lease_owner == "edge-calendar-worker"
    assert repository.lease_releases == 0
