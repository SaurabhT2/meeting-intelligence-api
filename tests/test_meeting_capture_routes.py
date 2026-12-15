from fastapi.testclient import TestClient

from app.api.dependencies import get_current_account
from app.api.meeting_capture import require_meeting_capture_repository
from app.main import app
from app.schemas.account import AuthenticatedAccount

client = TestClient(app)


class FakeMeetingCaptureRepository:
    def __init__(self) -> None:
        self.requested_owner: str | None = None

    def list_connections(self, owner_id: str) -> list[dict]:
        self.requested_owner = owner_id
        return [{"id": "connection-1", "provider": "google_meet", "status": "connected"}]


def test_capture_connections_requires_authentication() -> None:
    response = client.get("/api/v1/meeting-capture/connections")
    assert response.status_code == 401


def test_capture_connections_are_scoped_to_authenticated_owner() -> None:
    repository = FakeMeetingCaptureRepository()
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="owner-123", role="authenticated"
    )
    app.dependency_overrides[require_meeting_capture_repository] = lambda: repository
    try:
        response = client.get("/api/v1/meeting-capture/connections")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert repository.requested_owner == "owner-123"
    assert response.json()["connections"][0]["id"] == "connection-1"


def test_google_meet_sync_rejects_naive_time_range_before_loading_credentials() -> None:
    repository = FakeMeetingCaptureRepository()
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="owner-123", role="authenticated"
    )
    app.dependency_overrides[require_meeting_capture_repository] = lambda: repository
    try:
        response = client.post(
            "/api/v1/meeting-capture/google-meet/connections/connection-1/sync",
            params={
                "time_min": "2026-12-01T00:00:00",
                "time_max": "2026-12-02T00:00:00",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_SYNC_TIME_RANGE"


def test_google_meet_sync_rejects_windows_over_90_days_before_loading_credentials() -> None:
    repository = FakeMeetingCaptureRepository()
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="owner-123", role="authenticated"
    )
    app.dependency_overrides[require_meeting_capture_repository] = lambda: repository
    try:
        response = client.post(
            "/api/v1/meeting-capture/google-meet/connections/connection-1/sync",
            params={
                "time_min": "2026-01-01T00:00:00Z",
                "time_max": "2026-04-02T00:00:00Z",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "SYNC_WINDOW_EXCEEDS_90_DAYS"
