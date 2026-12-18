from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from app.api.dependencies import get_current_account
from app.api.meeting_capture import require_meeting_capture_repository
from app.main import app
from app.providers.google_meet_capture import (
    GOOGLE_CALENDAR_READONLY_SCOPE,
    GOOGLE_MEET_READONLY_SCOPE,
)

client = TestClient(app)


class FakeCalendarRepository:
    def __init__(self, *, scopes=None):
        self.scopes = scopes or [
            GOOGLE_MEET_READONLY_SCOPE,
            GOOGLE_CALENDAR_READONLY_SCOPE,
        ]
        self.saved_credentials = None
        self.oauth_state = None

    def create_oauth_state(self, *args):
        self.oauth_state = args

    def consume_oauth_state(self, state_hash):
        assert state_hash
        return {
            "owner_id": "owner-1",
            "provider": "google_meet_calendar",
            "code_verifier": "v" * 43,
        }

    def store_credentials(self, **kwargs):
        self.saved_credentials = kwargs
        return {"id": "connection-1"}

    def list_connections(self, owner_id):
        assert owner_id == "owner-1"
        return [
            {
                "id": "connection-1",
                "provider": "google_meet",
                "status": "connected",
            }
        ]


def _auth_overrides(repository):
    app.dependency_overrides[get_current_account] = lambda: SimpleNamespace(
        user_id="owner-1",
        role="authenticated",
        email="owner@example.test",
    )
    app.dependency_overrides[require_meeting_capture_repository] = lambda: repository


def test_calendar_oauth_start_creates_distinct_state_and_disclosure(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeCalendarRepository()
    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(
            google_meet_oauth_client_id="client-id",
            google_meet_oauth_client_secret="client-secret",
            google_meet_calendar_oauth_redirect_uri=(
                "https://api.example.test/api/v1/meeting-capture/"
                "google-meet/calendar/oauth/callback"
            ),
        ),
    )
    _auth_overrides(repository)
    try:
        response = client.post("/api/v1/meeting-capture/google-meet/calendar/oauth/start")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert repository.oauth_state[1] == "google_meet_calendar"
    params = parse_qs(urlparse(response.json()["authorization_url"]).query)
    assert GOOGLE_CALENDAR_READONLY_SCOPE in params["scope"][0]
    assert GOOGLE_MEET_READONLY_SCOPE in params["scope"][0]
    assert response.json()["disclosure"].startswith("MI will read your primary Google Calendar")


def test_calendar_oauth_callback_stores_only_required_readonly_scopes(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeCalendarRepository()
    scopes = f"openid email profile {GOOGLE_MEET_READONLY_SCOPE} {GOOGLE_CALENDAR_READONLY_SCOPE}"
    monkeypatch.setattr(
        capture_api,
        "get_settings",
        lambda: SimpleNamespace(
            google_meet_oauth_client_id="client-id",
            google_meet_oauth_client_secret="client-secret",
            google_meet_calendar_oauth_redirect_uri=(
                "https://api.example.test/api/v1/meeting-capture/"
                "google-meet/calendar/oauth/callback"
            ),
            google_meet_oauth_success_redirect_uri=None,
        ),
    )
    monkeypatch.setattr(
        capture_api,
        "exchange_authorization_code",
        lambda *args, **kwargs: {
            "access_token": "access-token",
            "refresh_token": "refresh-token",
            "expires_in": 3600,
            "scope": scopes,
        },
    )
    monkeypatch.setattr(
        capture_api,
        "fetch_google_profile",
        lambda *args, **kwargs: {
            "sub": "google-subject-123",
            "email": "owner@example.test",
            "email_verified": True,
        },
    )
    _auth_overrides(repository)
    try:
        response = client.get(
            "/api/v1/meeting-capture/google-meet/calendar/oauth/callback",
            params={"code": "auth-code", "state": "s" * 32},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["connected"] is True
    assert repository.saved_credentials["provider"] == "google_meet"
    assert repository.saved_credentials["external_account_id"] == "google-subject-123"
    assert GOOGLE_CALENDAR_READONLY_SCOPE in repository.saved_credentials["scopes"]
    assert GOOGLE_MEET_READONLY_SCOPE in repository.saved_credentials["scopes"]


def test_calendar_event_discovery_resolves_meet_space_and_returns_minimal_fields(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeCalendarRepository()
    captured = {}

    monkeypatch.setattr(
        capture_api,
        "_google_meet_credentials_for_owner",
        lambda *args: (
            {
                "external_account_id": "owner@example.test",
                "granted_scopes": repository.scopes,
            },
            {"access_token": "access-token"},
            SimpleNamespace(),
        ),
    )

    def list_events(*args, **kwargs):
        captured.update(kwargs)
        return {
            "items": [
                {
                    "id": "event-1",
                    "summary": "Project review",
                    "start": {"dateTime": "2026-12-15T10:00:00+05:30"},
                    "end": {"dateTime": "2026-12-15T11:00:00+05:30"},
                    "conferenceData": {
                        "entryPoints": [
                            {
                                "entryPointType": "video",
                                "uri": "https://meet.google.com/abc-defg-hij?hs=123",
                            }
                        ]
                    },
                    "attendees": [{"email": "private@example.test"}],
                },
                {
                    "id": "event-2",
                    "summary": "No video meeting",
                    "conferenceData": {"entryPoints": []},
                },
            ],
            "next_page_token": "next-page",
        }

    class FakeMeetAdapter:
        def __init__(self, **kwargs):
            pass

        async def get_space_by_meeting_code(self, meeting_code):
            assert meeting_code == "abc-defg-hij"
            return {"name": "spaces/canonical-space-id"}

    monkeypatch.setattr(capture_api, "list_google_calendar_events", list_events)
    monkeypatch.setattr(capture_api, "GoogleMeetAdapter", FakeMeetAdapter)
    _auth_overrides(repository)
    try:
        response = client.get(
            "/api/v1/meeting-capture/google-meet/calendar-events",
            params={
                "time_min": "2026-12-15T00:00:00Z",
                "time_max": "2026-12-16T00:00:00Z",
                "max_results": 50,
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert captured["conference_data_version"] == 1
    assert response.json()["meetings"] == [
        {
            "calendar_event_id": "event-1",
            "title": "Project review",
            "start": {"dateTime": "2026-12-15T10:00:00+05:30"},
            "end": {"dateTime": "2026-12-15T11:00:00+05:30"},
            "space_resource_name": "//meet.googleapis.com/spaces/canonical-space-id",
            "join_url": "https://meet.google.com/abc-defg-hij",
        }
    ]
    assert response.json()["calendar_scope"] == "read_only"
    assert response.json()["next_page_token"] == "next-page"


def test_calendar_event_discovery_requires_explicit_calendar_readonly_consent(monkeypatch):
    import app.api.meeting_capture as capture_api

    repository = FakeCalendarRepository(scopes=[GOOGLE_MEET_READONLY_SCOPE])
    monkeypatch.setattr(
        capture_api,
        "_google_meet_credentials_for_owner",
        lambda *args: (
            {
                "external_account_id": "owner@example.test",
                "granted_scopes": repository.scopes,
            },
            {"access_token": "access-token"},
            SimpleNamespace(),
        ),
    )
    _auth_overrides(repository)
    try:
        response = client.get(
            "/api/v1/meeting-capture/google-meet/calendar-events",
            params={
                "time_min": "2026-12-15T00:00:00Z",
                "time_max": "2026-12-16T00:00:00Z",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "GOOGLE_CALENDAR_READONLY_CONSENT_REQUIRED"


def test_calendar_event_meet_code_parser_rejects_non_google_meet_links():
    from app.api.meeting_capture import _meet_code_from_calendar_event

    assert (
        _meet_code_from_calendar_event(
            {
                "conferenceData": {
                    "entryPoints": [
                        {
                            "entryPointType": "video",
                            "uri": "https://meet.google.com/abc-defg-hij",
                        }
                    ]
                }
            }
        )
        == "abc-defg-hij"
    )
    assert (
        _meet_code_from_calendar_event(
            {
                "conferenceData": {
                    "entryPoints": [
                        {
                            "entryPointType": "video",
                            "uri": "https://attacker.example.test/abc-defg-hij",
                        }
                    ]
                }
            }
        )
        is None
    )
