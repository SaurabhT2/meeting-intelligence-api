from datetime import date

from fastapi.testclient import TestClient

from app.api import library
from app.main import app

client = TestClient(app)
OWNER = "00000000-0000-0000-0000-000000000001"
MEETING = "00000000-0000-0000-0000-000000000002"
ACTION = "00000000-0000-0000-0000-000000000003"


class FakeLibraryRepository:
    def list_search_facets(self, owner_id, meeting_ids):
        assert owner_id == OWNER
        assert meeting_ids == [MEETING]
        return []

    def list_folders(self, owner_id):
        return []

    def create_folder(self, owner_id, name):
        return {
            "id": ACTION,
            "owner_id": owner_id,
            "name": name,
            "created_at": "2026-11-29T00:00:00Z",
        }

    def delete_folder(self, owner_id, folder_id):
        return False

    def set_meeting_folder(self, owner_id, meeting_id, folder_id):
        return True

    def list_tags(self, owner_id):
        return []

    def create_tag(self, owner_id, name, color):
        return {
            "id": ACTION,
            "owner_id": owner_id,
            "name": name,
            "color": color,
            "created_at": "2026-11-29T00:00:00Z",
        }

    def delete_tag(self, owner_id, tag_id):
        return False

    def list_meeting_tags(self, owner_id, meeting_id):
        return []

    def assign_tag(self, owner_id, meeting_id, tag_id):
        return True

    def unassign_tag(self, owner_id, meeting_id, tag_id):
        return True

    def update_transcript(self, owner_id, meeting_id, content):
        return {
            "id": ACTION,
            "updated_at": "2026-11-29T00:00:00Z",
        }

    def get_audio_object_path(self, owner_id, meeting_id):
        assert owner_id == OWNER
        assert meeting_id == MEETING
        return "owner/audio.mp4"

    search_arguments = None

    def search(
        self,
        owner_id,
        query,
        limit=50,
        from_date=None,
        to_date=None,
        meeting_id=None,
        speaker_id=None,
        participant=None,
        customer=None,
        project=None,
        topic=None,
    ):
        assert owner_id == OWNER
        FakeLibraryRepository.search_arguments = {
            "from_date": from_date,
            "to_date": to_date,
            "meeting_id": meeting_id,
            "speaker_id": speaker_id,
            "participant": participant,
            "customer": customer,
            "project": project,
            "topic": topic,
        }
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


def test_create_folder_uses_authenticated_owner(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.post(
            "/api/v1/library/folders",
            json={"name": "Customer meetings"},
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 201
        assert response.json()["owner_id"] == OWNER
        assert response.json()["name"] == "Customer meetings"
    finally:
        app.dependency_overrides.clear()


def test_update_meeting_transcript_is_owner_scoped(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.patch(
            f"/api/v1/library/meetings/{MEETING}/transcript",
            json={"content": "Corrected transcript text"},
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json()["transcript_id"] == ACTION
    finally:
        app.dependency_overrides.clear()


def test_assign_meeting_tag_requires_authentication():
    response = client.post(f"/api/v1/library/meetings/{MEETING}/tags/{ACTION}")
    assert response.status_code == 401


def test_library_search_accepts_all_search_and_entity_filters(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.get(
            "/api/v1/library/search",
            params={
                "query": "pilot",
                "from_date": "2026-11-01",
                "to_date": "2026-11-30",
                "meeting_id": MEETING,
                "speaker_id": "speaker_1",
                "participant": "Alex Chen",
                "customer": "Acme Corp",
                "project": "Atlas",
                "topic": "Launch",
            },
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert FakeLibraryRepository.search_arguments == {
            "from_date": "2026-11-01",
            "to_date": "2026-11-30",
            "meeting_id": MEETING,
            "speaker_id": "speaker_1",
            "participant": "Alex Chen",
            "customer": "Acme Corp",
            "project": "Atlas",
            "topic": "Launch",
        }
    finally:
        app.dependency_overrides.clear()


def test_meeting_search_facets_are_owner_scoped(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.get(
            "/api/v1/library/facets",
            params=[("meeting_ids", MEETING)],
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json() == []
    finally:
        app.dependency_overrides.clear()


def test_meeting_audio_download_uses_short_lived_signed_url(monkeypatch):
    _auth(monkeypatch)

    class FakeStorage:
        def __init__(self, supabase_url, service_role_key, bucket):
            assert bucket == "meeting-audio"

        def close(self):
            return None

        def create_signed_download_url(self, object_path, expires_in_seconds):
            assert object_path == "owner/audio.mp4"
            assert expires_in_seconds == 900
            return {
                "signed_url": "https://storage.example/signed/audio.mp4",
                "expires_in_seconds": 900,
            }

    monkeypatch.setattr(library, "SupabaseStorage", FakeStorage)
    monkeypatch.setattr(
        library,
        "get_settings",
        lambda: type(
            "Settings",
            (),
            {
                "supabase_url": "https://supabase.example",
                "supabase_service_role_key": "service-role",
                "audio_storage_bucket": "meeting-audio",
            },
        )(),
    )
    try:
        response = client.get(
            f"/api/v1/library/meetings/{MEETING}/audio",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json()["expires_in_seconds"] == 900
        assert response.json()["url"] == "https://storage.example/signed/audio.mp4"
    finally:
        app.dependency_overrides.clear()
