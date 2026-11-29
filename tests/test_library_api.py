from datetime import date

from fastapi.testclient import TestClient

from app.api import library
from app.main import app

client = TestClient(app)
OWNER = "00000000-0000-0000-0000-000000000001"
MEETING = "00000000-0000-0000-0000-000000000002"
ACTION = "00000000-0000-0000-0000-000000000003"


class FakeLibraryRepository:
    def search(self, owner_id, query, limit=50):
        assert owner_id == OWNER
        return [
            {
                "meeting_id": MEETING,
                "title": "Planning",
                "snippet": "We agreed to <mark>ship</mark> the pilot.",
                "rank": 0.5,
                "created_at": "2026-11-29T00:00:00Z",
            }
        ]

    def list_marks(self, owner_id, meeting_id):
        return []

    def create_mark(self, owner_id, meeting_id, payload):
        return {
            "id": ACTION,
            "owner_id": owner_id,
            "meeting_id": meeting_id,
            "start_seconds": payload["start_seconds"],
            "kind": payload["kind"],
            "label": payload.get("label"),
            "note": payload.get("note"),
            "created_at": "2026-11-29T00:00:00Z",
        }

    def delete_mark(self, owner_id, meeting_id, mark_id):
        return False

    def list_human_notes(self, owner_id, meeting_id):
        return []

    def create_human_note(self, owner_id, meeting_id, payload):
        return {
            "id": ACTION,
            "owner_id": owner_id,
            "meeting_id": meeting_id,
            "start_seconds": payload.get("start_seconds"),
            "body": payload["body"],
            "created_at": "2026-11-29T00:00:00Z",
            "updated_at": "2026-11-29T00:00:00Z",
        }

    def delete_human_note(self, owner_id, meeting_id, note_id):
        return False

    def list_actions(self, owner_id, status=None):
        return []

    def create_action(self, owner_id, payload):
        return {
            "id": ACTION,
            "owner_id": owner_id,
            **payload,
            "status": "open",
            "carried_from": None,
            "created_at": "2026-11-29T00:00:00Z",
            "updated_at": "2026-11-29T00:00:00Z",
            "completed_at": None,
        }

    def update_action(self, owner_id, action_id, payload):
        return None

    def delete_action(self, owner_id, action_id):
        return False


def _auth(monkeypatch):
    from app.api import dependencies

    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated"},
    )
    app.dependency_overrides[library.get_library_repository] = lambda: FakeLibraryRepository()


def test_library_search_requires_authentication():
    response = client.get("/api/v1/library/search", params={"query": "pilot"})
    assert response.status_code == 401


def test_library_search_is_owner_scoped_and_returns_evidence_snippets(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.get(
            "/api/v1/library/search",
            params={"query": "pilot", "limit": 10},
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json()[0]["meeting_id"] == MEETING
        assert "<mark>ship</mark>" in response.json()[0]["snippet"]
    finally:
        app.dependency_overrides.clear()


def test_create_action_item_uses_authenticated_owner(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.post(
            "/api/v1/library/actions",
            json={
                "meeting_id": MEETING,
                "text": "Send the proposal",
                "assignee": "Speaker 1",
                "due_date": date(2026, 12, 2).isoformat(),
                "evidence_start_seconds": 42.5,
            },
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["owner_id"] == OWNER
        assert body["text"] == "Send the proposal"
        assert body["status"] == "open"
    finally:
        app.dependency_overrides.clear()


def test_action_item_update_returns_not_found_for_other_or_missing_owner_item(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.patch(
            f"/api/v1/library/actions/{ACTION}",
            json={"status": "done"},
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "ACTION_ITEM_NOT_FOUND"
    finally:
        app.dependency_overrides.clear()


def test_invalid_action_status_filter_is_rejected(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.get(
            "/api/v1/library/actions",
            params={"status": "anything"},
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()
