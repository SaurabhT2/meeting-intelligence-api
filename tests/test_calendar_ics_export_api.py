from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api import calendar
from app.api.dependencies import get_current_account
from app.api.transcriptions import get_job_repository
from app.core import config
from app.main import app
from app.schemas.account import AuthenticatedAccount


class FakeDurableJobRepository:
    def list_meeting_ids(self, owner_id: str, limit: int = 200):
        assert owner_id == "owner-a"
        assert limit == 200
        return ["meeting-1"]

    def get_meeting(self, owner_id: str, meeting_id: str):
        assert owner_id == "owner-a"
        assert meeting_id == "meeting-1"
        return {
            "title": "Quarterly, planning; review",
            "started_at": "2026-12-13T10:00:00+05:30",
            "ended_at": "2026-12-13T10:45:00+05:30",
        }


class FakeCommitmentRepository:
    def __init__(self, supabase_url: str, service_role_key: str):
        assert supabase_url == "https://supabase.example"
        assert service_role_key == "test-service-role"

    def list_commitments(self, owner_id: str, **kwargs):
        assert owner_id == "owner-a"
        assert kwargs == {"status": "open", "review_state": "confirmed", "limit": 200}
        return [
            {
                "id": "commitment-1",
                "meeting_id": "meeting-1",
                "due_date": "2026-12-20",
                "text": "Send roadmap, risks; and owners",
            }
        ]


def test_calendar_ics_exports_owner_scoped_meetings_and_confirmed_commitments(monkeypatch):
    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: SimpleNamespace(
            supabase_url="https://supabase.example",
            supabase_service_role_key="test-service-role",
        ),
    )
    monkeypatch.setattr(calendar, "SupabaseJobRepository", FakeDurableJobRepository)
    monkeypatch.setattr(calendar, "CommitmentRepository", FakeCommitmentRepository)

    account = AuthenticatedAccount(user_id="owner-a", role="authenticated", email=None)
    app.dependency_overrides[get_current_account] = lambda: account
    app.dependency_overrides[get_job_repository] = lambda: FakeDurableJobRepository()
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/calendar/ics")
    finally:
        app.dependency_overrides.pop(get_current_account, None)
        app.dependency_overrides.pop(get_job_repository, None)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/calendar")
    assert 'attachment; filename="meeting-intelligence.ics"' == response.headers["content-disposition"]
    body = response.text
    assert body.startswith("BEGIN:VCALENDAR\\r\\n")
    assert body.endswith("END:VCALENDAR\\r\\n")
    assert "BEGIN:VEVENT\\r\\n" in body
    assert "SUMMARY:Quarterly\\, planning\\; review\\r\\n" in body
    assert "DTSTART:20261213T043000Z\\r\\n" in body
    assert "DTEND:20261213T051500Z\\r\\n" in body
    assert "BEGIN:VTODO\\r\\n" in body
    assert "DUE;VALUE=DATE:20261220\\r\\n" in body
    assert "SUMMARY:Send roadmap\\, risks\\; and owners\\r\\n" in body
    assert "DESCRIPTION:Meeting: meeting-1\\r\\n" in body


def test_calendar_ics_requires_durable_supabase_store(monkeypatch):
    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: SimpleNamespace(
            supabase_url="",
            supabase_service_role_key="",
        ),
    )
    account = AuthenticatedAccount(user_id="owner-a", role="authenticated", email=None)
    app.dependency_overrides[get_current_account] = lambda: account
    app.dependency_overrides[get_job_repository] = lambda: FakeDurableJobRepository()
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/calendar/ics")
    finally:
        app.dependency_overrides.pop(get_current_account, None)
        app.dependency_overrides.pop(get_job_repository, None)

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "CALENDAR_STORE_REQUIRED"
