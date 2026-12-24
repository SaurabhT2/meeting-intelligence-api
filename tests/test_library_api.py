from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.api import library
from app.main import app

client = TestClient(app)
OWNER = "00000000-0000-0000-0000-000000000001"
MEETING = "00000000-0000-0000-0000-000000000002"
ACTION = "00000000-0000-0000-0000-000000000003"


class FakeLibraryRepository:
    def __init__(self):
        self.audio_clips = {}
        self.photo_attachments = {}
        self.marks = {}
        self.human_notes = {}

    def create_audio_clip(self, owner_id, meeting_id, payload):
        assert owner_id == OWNER
        assert meeting_id == MEETING
        self.audio_clips[payload["id"]] = {
            "id": payload["id"],
            "owner_id": owner_id,
            "meeting_id": meeting_id,
            **payload,
            "created_at": "2026-12-02T00:00:00Z",
            "updated_at": "2026-12-02T00:00:00Z",
        }
        return self.audio_clips[payload["id"]]

    def list_audio_clips(self, owner_id, meeting_id):
        return [
            row
            for row in self.audio_clips.values()
            if row["owner_id"] == owner_id and row["meeting_id"] == meeting_id
        ]

    def get_audio_clip(self, owner_id, meeting_id, clip_id):
        row = self.audio_clips.get(clip_id)
        if row and row["owner_id"] == owner_id and row["meeting_id"] == meeting_id:
            return row
        return None

    def complete_audio_clip(self, owner_id, meeting_id, clip_id):
        row = self.get_audio_clip(owner_id, meeting_id, clip_id)
        if row:
            row["status"] = "ready"
        return row

    def delete_audio_clip(self, owner_id, meeting_id, clip_id):
        row = self.get_audio_clip(owner_id, meeting_id, clip_id)
        if row:
            self.audio_clips.pop(clip_id)
        return row

    def create_photo_attachment(self, owner_id, meeting_id, payload):
        assert owner_id == OWNER
        assert meeting_id == MEETING
        self.photo_attachments[payload["id"]] = {
            "id": payload["id"],
            "owner_id": owner_id,
            "meeting_id": meeting_id,
            **payload,
            "created_at": "2026-12-24T00:00:00Z",
            "updated_at": "2026-12-24T00:00:00Z",
        }
        return self.photo_attachments[payload["id"]]

    def list_photo_attachments(self, owner_id, meeting_id):
        return [
            row
            for row in self.photo_attachments.values()
            if row["owner_id"] == owner_id and row["meeting_id"] == meeting_id
        ]

    def get_photo_attachment(self, owner_id, meeting_id, photo_id):
        row = self.photo_attachments.get(photo_id)
        if row and row["owner_id"] == owner_id and row["meeting_id"] == meeting_id:
            return row
        return None

    def complete_photo_attachment(self, owner_id, meeting_id, photo_id):
        row = self.get_photo_attachment(owner_id, meeting_id, photo_id)
        if row:
            row["status"] = "ready"
        return row

    def delete_photo_attachment(self, owner_id, meeting_id, photo_id):
        row = self.get_photo_attachment(owner_id, meeting_id, photo_id)
        if row:
            self.photo_attachments.pop(photo_id)
        return row

    def get_meeting_photo_paths(self, owner_id, meeting_id):
        return [row["object_path"] for row in self.list_photo_attachments(owner_id, meeting_id)]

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
        return [
            row
            for row in self.marks.values()
            if row["owner_id"] == owner_id and row["meeting_id"] == meeting_id
        ]

    def create_mark(self, owner_id, meeting_id, payload):
        row = {
            "id": ACTION,
            "owner_id": owner_id,
            "meeting_id": meeting_id,
            "start_seconds": payload["start_seconds"],
            "kind": payload["kind"],
            "label": payload.get("label"),
            "note": payload.get("note"),
            "created_at": "2026-11-29T00:00:00Z",
        }
        self.marks[row["id"]] = row
        return row

    def delete_mark(self, owner_id, meeting_id, mark_id):
        row = self.marks.get(mark_id)
        if row and row["owner_id"] == owner_id and row["meeting_id"] == meeting_id:
            self.marks.pop(mark_id)
            return True
        return False

    def list_human_notes(self, owner_id, meeting_id):
        return [
            row
            for row in self.human_notes.values()
            if row["owner_id"] == owner_id and row["meeting_id"] == meeting_id
        ]

    def create_human_note(self, owner_id, meeting_id, payload):
        row = {
            "id": ACTION,
            "owner_id": owner_id,
            "meeting_id": meeting_id,
            "start_seconds": payload.get("start_seconds"),
            "body": payload["body"],
            "created_at": "2026-11-29T00:00:00Z",
            "updated_at": "2026-11-29T00:00:00Z",
        }
        self.human_notes[row["id"]] = row
        return row

    def delete_human_note(self, owner_id, meeting_id, note_id):
        row = self.human_notes.get(note_id)
        if row and row["owner_id"] == owner_id and row["meeting_id"] == meeting_id:
            self.human_notes.pop(note_id)
            return True
        return False

    def get_meeting_audio_paths(self, owner_id, meeting_id):
        assert owner_id == OWNER
        assert meeting_id == MEETING
        return [f"{OWNER}/audio.mp4", f"{OWNER}/clips/highlight.m4a"]

    def delete_meeting(self, owner_id, meeting_id):
        assert owner_id == OWNER
        assert meeting_id == MEETING
        self.meeting_deleted = True
        return True

    def update_meeting_title(self, owner_id, meeting_id, title):
        assert owner_id == OWNER
        assert meeting_id == MEETING
        return {"id": meeting_id, "title": title.strip()}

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
    repository = FakeLibraryRepository()
    app.dependency_overrides[library.get_library_repository] = lambda: repository
    return repository


def test_meeting_bookmarks_create_list_and_delete_are_owner_scoped(monkeypatch):
    _auth(monkeypatch)
    try:
        headers = {"Authorization": "Bearer test-token"}
        created = client.post(
            f"/api/v1/library/meetings/{MEETING}/marks",
            json={"start_seconds": 42.5, "kind": "bookmark", "label": "Decision"},
            headers=headers,
        )
        assert created.status_code == 201
        assert created.json()["owner_id"] == OWNER
        assert created.json()["start_seconds"] == 42.5

        listed = client.get(f"/api/v1/library/meetings/{MEETING}/marks", headers=headers)
        assert listed.status_code == 200
        assert [row["id"] for row in listed.json()] == [ACTION]

        deleted = client.delete(
            f"/api/v1/library/meetings/{MEETING}/marks/{ACTION}", headers=headers
        )
        assert deleted.status_code == 204
        assert client.get(f"/api/v1/library/meetings/{MEETING}/marks", headers=headers).json() == []
    finally:
        app.dependency_overrides.clear()


def test_human_notes_create_list_and_delete_preserve_timestamps_and_owner(monkeypatch):
    _auth(monkeypatch)
    try:
        headers = {"Authorization": "Bearer test-token"}
        created = client.post(
            f"/api/v1/library/meetings/{MEETING}/human-notes",
            json={"body": "Confirm the revised launch date", "start_seconds": 61.25},
            headers=headers,
        )
        assert created.status_code == 201
        assert created.json()["owner_id"] == OWNER
        assert created.json()["start_seconds"] == 61.25
        assert created.json()["body"] == "Confirm the revised launch date"

        listed = client.get(f"/api/v1/library/meetings/{MEETING}/human-notes", headers=headers)
        assert listed.status_code == 200
        assert listed.json()[0]["start_seconds"] == 61.25

        deleted = client.delete(
            f"/api/v1/library/meetings/{MEETING}/human-notes/{ACTION}",
            headers=headers,
        )
        assert deleted.status_code == 204
        remaining = client.get(f"/api/v1/library/meetings/{MEETING}/human-notes", headers=headers)
        assert remaining.json() == []
    finally:
        app.dependency_overrides.clear()


def test_annotation_timestamps_must_be_non_negative(monkeypatch):
    _auth(monkeypatch)
    try:
        headers = {"Authorization": "Bearer test-token"}
        mark = client.post(
            f"/api/v1/library/meetings/{MEETING}/marks",
            json={"start_seconds": -0.1, "kind": "bookmark"},
            headers=headers,
        )
        note = client.post(
            f"/api/v1/library/meetings/{MEETING}/human-notes",
            json={"body": "Invalid timestamp", "start_seconds": -0.1},
            headers=headers,
        )
        assert mark.status_code == 422
        assert note.status_code == 422
    finally:
        app.dependency_overrides.clear()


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


def test_audio_clip_create_complete_list_and_delete_are_owner_scoped(monkeypatch):
    _auth(monkeypatch)
    repository = FakeLibraryRepository()
    repository.audio_clips.clear()
    storage_objects = set()

    class FakeStorage:
        def __init__(self):
            pass

        def close(self):
            return None

        def create_upload_url(self, object_path):
            return {"signed_url": "https://storage.example/upload?token=clip", "token": "clip"}

        def object_exists(self, object_path):
            return object_path in storage_objects

        def create_signed_download_url(self, object_path, expires_in_seconds):
            assert expires_in_seconds == 900
            return {
                "signed_url": "https://storage.example/download/clip",
                "expires_in_seconds": 900,
            }

        def delete(self, object_path):
            storage_objects.discard(object_path)

    monkeypatch.setattr(library, "get_audio_storage", FakeStorage)
    monkeypatch.setattr(library, "uuid4", lambda: __import__("uuid").UUID(ACTION))
    monkeypatch.setattr(library, "get_library_repository", lambda: repository)
    app.dependency_overrides[library.library_dependency] = lambda: repository
    try:
        created = client.post(
            f"/api/v1/library/meetings/{MEETING}/clips",
            json={
                "id": ACTION,
                "label": "Decision",
                "start_ms": 1000,
                "end_ms": 5000,
                "content_type": "audio/mp4",
            },
            headers={"Authorization": "Bearer test-token"},
        )
        assert created.status_code == 201
        assert created.json()["clip"]["status"] == "upload_pending"
        assert created.json()["object_path"] == f"{OWNER}/{MEETING}/clips/{ACTION}.m4a"

        missing = client.post(
            f"/api/v1/library/meetings/{MEETING}/clips/{ACTION}/complete",
            headers={"Authorization": "Bearer test-token"},
        )
        assert missing.status_code == 409

        storage_objects.add(created.json()["object_path"])
        completed = client.post(
            f"/api/v1/library/meetings/{MEETING}/clips/{ACTION}/complete",
            headers={"Authorization": "Bearer test-token"},
        )
        assert completed.status_code == 200
        assert completed.json()["status"] == "ready"
        listed = client.get(
            f"/api/v1/library/meetings/{MEETING}/clips",
            headers={"Authorization": "Bearer test-token"},
        )
        assert listed.status_code == 200
        assert listed.json()[0]["download_url"] == "https://storage.example/download/clip"

        deleted = client.delete(
            f"/api/v1/library/meetings/{MEETING}/clips/{ACTION}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert deleted.status_code == 204
        assert not storage_objects
    finally:
        app.dependency_overrides.clear()


def test_audio_clip_rejects_invalid_range_and_other_owner_cannot_read_clip(monkeypatch):
    _auth(monkeypatch)
    repository = FakeLibraryRepository()

    class FakeStorage:
        def close(self):
            return None

        def create_signed_download_url(self, object_path, expires_in_seconds):
            return {
                "signed_url": "https://storage.example/download/clip",
                "expires_in_seconds": expires_in_seconds,
            }

    monkeypatch.setattr(library, "get_audio_storage", FakeStorage)
    app.dependency_overrides[library.library_dependency] = lambda: repository
    try:
        invalid = client.post(
            f"/api/v1/library/meetings/{MEETING}/clips",
            json={"label": "Invalid", "start_ms": 5000, "end_ms": 5000},
            headers={"Authorization": "Bearer test-token"},
        )
        assert invalid.status_code == 422
        assert (
            client.get(
                f"/api/v1/library/meetings/{MEETING}/clips",
                headers={"Authorization": "Bearer test-token"},
            ).status_code
            == 200
        )
        assert repository.get_audio_clip("different-owner", MEETING, ACTION) is None
    finally:
        app.dependency_overrides.clear()


def test_photo_attachment_create_complete_list_and_delete_are_owner_scoped(monkeypatch):
    _auth(monkeypatch)
    repository = FakeLibraryRepository()
    storage_objects = set()

    class FakeStorage:
        def close(self):
            return None

        def create_upload_url(self, object_path):
            return {"signed_url": "https://storage.example/upload?token=photo", "token": "photo"}

        def object_exists(self, object_path):
            return object_path in storage_objects

        def create_signed_download_url(self, object_path, expires_in_seconds):
            assert expires_in_seconds == 900
            return {
                "signed_url": "https://storage.example/download/photo",
                "expires_in_seconds": 900,
            }

        def delete(self, object_path):
            storage_objects.discard(object_path)

    monkeypatch.setattr(library, "get_photo_storage", FakeStorage)
    monkeypatch.setattr(library, "uuid4", lambda: __import__("uuid").UUID(ACTION))
    app.dependency_overrides[library.library_dependency] = lambda: repository
    try:
        created = client.post(
            f"/api/v1/library/meetings/{MEETING}/photos",
            json={
                "id": ACTION,
                "filename": "whiteboard.webp",
                "content_type": "image/webp",
                "size_bytes": 2048,
            },
            headers={"Authorization": "Bearer test-token"},
        )
        assert created.status_code == 201
        assert created.json()["photo"]["status"] == "upload_pending"
        assert created.json()["object_path"] == f"{OWNER}/{MEETING}/photos/{ACTION}.webp"

        missing = client.post(
            f"/api/v1/library/meetings/{MEETING}/photos/{ACTION}/complete",
            headers={"Authorization": "Bearer test-token"},
        )
        assert missing.status_code == 409

        storage_objects.add(created.json()["object_path"])
        completed = client.post(
            f"/api/v1/library/meetings/{MEETING}/photos/{ACTION}/complete",
            headers={"Authorization": "Bearer test-token"},
        )
        assert completed.status_code == 200
        assert completed.json()["status"] == "ready"
        completed_again = client.post(
            f"/api/v1/library/meetings/{MEETING}/photos/{ACTION}/complete",
            headers={"Authorization": "Bearer test-token"},
        )
        assert completed_again.status_code == 200
        assert completed_again.json()["status"] == "ready"

        listed = client.get(
            f"/api/v1/library/meetings/{MEETING}/photos",
            headers={"Authorization": "Bearer test-token"},
        )
        assert listed.status_code == 200
        assert listed.json()[0]["download_url"] == "https://storage.example/download/photo"

        deleted = client.delete(
            f"/api/v1/library/meetings/{MEETING}/photos/{ACTION}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert deleted.status_code == 204
        assert not storage_objects
    finally:
        app.dependency_overrides.clear()


def test_photo_attachment_list_rejects_cross_owner_path_before_signing(monkeypatch):
    _auth(monkeypatch)
    repository = FakeLibraryRepository()
    repository.photo_attachments[ACTION] = {
        "id": ACTION,
        "owner_id": OWNER,
        "meeting_id": MEETING,
        "filename": "private.jpg",
        "content_type": "image/jpeg",
        "size_bytes": 1024,
        "object_path": f"another-owner/{MEETING}/photos/{ACTION}.jpg",
        "status": "ready",
        "created_at": "2026-12-24T00:00:00Z",
        "updated_at": "2026-12-24T00:00:00Z",
    }

    class ForbiddenStorage:
        def __init__(self):
            raise AssertionError("Download signing must not run for a foreign-owner path.")

    monkeypatch.setattr(library, "get_photo_storage", ForbiddenStorage)
    app.dependency_overrides[library.library_dependency] = lambda: repository
    try:
        response = client.get(
            f"/api/v1/library/meetings/{MEETING}/photos",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "PHOTO_ATTACHMENT_PATH_INVALID"
    finally:
        app.dependency_overrides.clear()


def test_photo_attachment_delete_removes_metadata_only_after_storage_delete(monkeypatch):
    _auth(monkeypatch)
    repository = FakeLibraryRepository()
    repository.photo_attachments[ACTION] = {
        "id": ACTION,
        "owner_id": OWNER,
        "meeting_id": MEETING,
        "filename": "whiteboard.png",
        "content_type": "image/png",
        "size_bytes": 2048,
        "object_path": f"{OWNER}/{MEETING}/photos/{ACTION}.png",
        "status": "ready",
        "created_at": "2026-12-24T00:00:00Z",
        "updated_at": "2026-12-24T00:00:00Z",
    }

    class FailingStorage:
        def close(self):
            return None

        def delete(self, object_path):
            assert object_path == f"{OWNER}/{MEETING}/photos/{ACTION}.png"
            raise RuntimeError("storage delete unavailable")

    monkeypatch.setattr(library, "get_photo_storage", FailingStorage)
    app.dependency_overrides[library.library_dependency] = lambda: repository
    try:
        with pytest.raises(RuntimeError, match="storage delete unavailable"):
            client.delete(
                f"/api/v1/library/meetings/{MEETING}/photos/{ACTION}",
                headers={"Authorization": "Bearer test-token"},
            )
        assert ACTION in repository.photo_attachments
    finally:
        app.dependency_overrides.clear()


def test_photo_attachment_rejects_oversize_from_server_configuration(monkeypatch):
    from types import SimpleNamespace

    _auth(monkeypatch)
    monkeypatch.setattr(
        library,
        "get_settings",
        lambda: SimpleNamespace(photo_max_size_bytes=2048),
    )
    app.dependency_overrides[library.library_dependency] = lambda: FakeLibraryRepository()
    try:
        response = client.post(
            f"/api/v1/library/meetings/{MEETING}/photos",
            json={
                "id": ACTION,
                "filename": "large.jpg",
                "content_type": "image/jpeg",
                "size_bytes": 2049,
            },
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 413
        assert response.json()["detail"]["code"] == "PHOTO_TOO_LARGE"
    finally:
        app.dependency_overrides.clear()


def test_another_owner_cannot_list_or_delete_a_guessed_photo_id(monkeypatch):
    from app.api import dependencies

    repository = FakeLibraryRepository()
    repository.photo_attachments[ACTION] = {
        "id": ACTION,
        "owner_id": OWNER,
        "meeting_id": MEETING,
        "filename": "private.jpg",
        "content_type": "image/jpeg",
        "size_bytes": 1024,
        "object_path": f"{OWNER}/{MEETING}/photos/{ACTION}.jpg",
        "status": "ready",
        "created_at": "2026-12-24T00:00:00Z",
        "updated_at": "2026-12-24T00:00:00Z",
    }
    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", "role": "authenticated"},
    )
    app.dependency_overrides[library.library_dependency] = lambda: repository
    try:
        headers = {"Authorization": "Bearer user-b-token"}
        listed = client.get(
            f"/api/v1/library/meetings/{MEETING}/photos",
            headers=headers,
        )
        deleted = client.delete(
            f"/api/v1/library/meetings/{MEETING}/photos/{ACTION}",
            headers=headers,
        )
        assert listed.status_code == 200
        assert listed.json() == []
        assert deleted.status_code == 404
        assert ACTION in repository.photo_attachments
    finally:
        app.dependency_overrides.clear()


def test_photo_attachment_rejects_corrupt_cross_owner_storage_path(monkeypatch):
    _auth(monkeypatch)
    repository = FakeLibraryRepository()
    repository.photo_attachments[ACTION] = {
        "id": ACTION,
        "owner_id": OWNER,
        "meeting_id": MEETING,
        "filename": "private.jpg",
        "content_type": "image/jpeg",
        "size_bytes": 1024,
        "object_path": f"another-owner/{MEETING}/photos/{ACTION}.jpg",
        "status": "upload_pending",
        "created_at": "2026-12-24T00:00:00Z",
        "updated_at": "2026-12-24T00:00:00Z",
    }

    class ForbiddenStorage:
        def __init__(self):
            raise AssertionError("Storage must not be called for an invalid owner path.")

    monkeypatch.setattr(library, "get_photo_storage", ForbiddenStorage)
    app.dependency_overrides[library.library_dependency] = lambda: repository
    try:
        listed = client.get(
            f"/api/v1/library/meetings/{MEETING}/photos",
            headers={"Authorization": "Bearer test-token"},
        )
        completed = client.post(
            f"/api/v1/library/meetings/{MEETING}/photos/{ACTION}/complete",
            headers={"Authorization": "Bearer test-token"},
        )
        deleted = client.delete(
            f"/api/v1/library/meetings/{MEETING}/photos/{ACTION}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert listed.status_code == 409
        assert completed.status_code == 409
        assert deleted.status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_photo_attachment_signing_failure_removes_pending_metadata(monkeypatch):
    _auth(monkeypatch)
    repository = FakeLibraryRepository()

    class FailedStorage:
        def create_upload_url(self, object_path):
            raise RuntimeError("Storage signing unavailable")

        def close(self):
            return None

    monkeypatch.setattr(library, "get_photo_storage", FailedStorage)
    app.dependency_overrides[library.library_dependency] = lambda: repository
    try:
        with pytest.raises(RuntimeError, match="Storage signing unavailable"):
            client.post(
                f"/api/v1/library/meetings/{MEETING}/photos",
                json={
                    "id": ACTION,
                    "filename": "whiteboard.jpg",
                    "content_type": "image/jpeg",
                    "size_bytes": 1024,
                },
                headers={"Authorization": "Bearer test-token"},
            )
        assert repository.photo_attachments == {}
    finally:
        app.dependency_overrides.clear()


def test_photo_attachment_rejects_unsupported_type_oversize_and_path_filename(monkeypatch):
    _auth(monkeypatch)
    app.dependency_overrides[library.library_dependency] = lambda: FakeLibraryRepository()
    headers = {"Authorization": "Bearer test-token"}
    try:
        unsupported = client.post(
            f"/api/v1/library/meetings/{MEETING}/photos",
            json={
                "filename": "payload.svg",
                "content_type": "image/svg+xml",
                "size_bytes": 512,
            },
            headers=headers,
        )
        oversized = client.post(
            f"/api/v1/library/meetings/{MEETING}/photos",
            json={
                "filename": "large.jpg",
                "content_type": "image/jpeg",
                "size_bytes": 10_485_761,
            },
            headers=headers,
        )
        unsafe_name = client.post(
            f"/api/v1/library/meetings/{MEETING}/photos",
            json={
                "filename": "../secret.jpg",
                "content_type": "image/jpeg",
                "size_bytes": 512,
            },
            headers=headers,
        )
        assert unsupported.status_code == 422
        assert oversized.status_code == 422
        assert unsafe_name.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_meeting_audio_download_uses_short_lived_signed_url(monkeypatch):
    _auth(monkeypatch)

    class FakeStorage:
        objects = set()

        def __init__(self, supabase_url, service_role_key, bucket):
            assert bucket == "meeting-audio"

        def close(self):
            return None

        def create_upload_url(self, object_path):
            self.objects.add(object_path)
            return {"signed_url": "https://storage.example/upload?token=clip", "token": "clip"}

        def object_exists(self, object_path):
            return object_path in self.objects

        def delete(self, object_path):
            self.objects.discard(object_path)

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


def test_meeting_rename_is_owner_scoped(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.patch(
            f"/api/v1/library/meetings/{MEETING}",
            json={"title": "  Customer strategy review  "},
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        assert response.json() == {
            "meeting_id": MEETING,
            "title": "Customer strategy review",
        }
    finally:
        app.dependency_overrides.clear()


def test_meeting_rename_rejects_whitespace_only_title(monkeypatch):
    _auth(monkeypatch)
    try:
        response = client.patch(
            f"/api/v1/library/meetings/{MEETING}",
            json={"title": "   "},
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_meeting_delete_removes_audio_before_owner_scoped_rows(monkeypatch):
    _auth(monkeypatch)

    class FakeStorage:
        def __init__(self):
            self.deleted = []
            self.closed = False

        def delete(self, path):
            self.deleted.append(path)

        def close(self):
            self.closed = True

    storage = FakeStorage()
    monkeypatch.setattr(library, "get_audio_storage", lambda: storage)
    try:
        response = client.delete(
            f"/api/v1/library/meetings/{MEETING}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 204
        assert storage.deleted == [f"{OWNER}/audio.mp4", f"{OWNER}/clips/highlight.m4a"]
        assert storage.closed is True
    finally:
        app.dependency_overrides.clear()


def test_meeting_delete_also_removes_photo_objects(monkeypatch):
    repository = _auth(monkeypatch)
    photo_path = f"{OWNER}/{MEETING}/photos/{ACTION}.jpg"
    repository.photo_attachments[ACTION] = {
        "id": ACTION,
        "owner_id": OWNER,
        "meeting_id": MEETING,
        "filename": "whiteboard.jpg",
        "content_type": "image/jpeg",
        "size_bytes": 1024,
        "object_path": photo_path,
        "status": "ready",
        "created_at": "2026-12-24T00:00:00Z",
        "updated_at": "2026-12-24T00:00:00Z",
    }

    class FakeStorage:
        def __init__(self):
            self.deleted = []
            self.closed = False

        def delete(self, path):
            self.deleted.append(path)

        def close(self):
            self.closed = True

    audio_storage = FakeStorage()
    photo_storage = FakeStorage()
    monkeypatch.setattr(library, "get_audio_storage", lambda: audio_storage)
    monkeypatch.setattr(library, "get_photo_storage", lambda: photo_storage)
    try:
        response = client.delete(
            f"/api/v1/library/meetings/{MEETING}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 204
        assert audio_storage.deleted == [f"{OWNER}/audio.mp4", f"{OWNER}/clips/highlight.m4a"]
        assert photo_storage.deleted == [photo_path]
        assert audio_storage.closed is True
        assert photo_storage.closed is True
    finally:
        app.dependency_overrides.clear()


def test_meeting_delete_retains_rows_when_audio_cleanup_fails(monkeypatch):
    repository = _auth(monkeypatch)

    class FailingStorage:
        def delete(self, path):
            raise RuntimeError("storage unavailable")

        def close(self):
            pass

    monkeypatch.setattr(library, "get_audio_storage", lambda: FailingStorage())
    try:
        response = client.delete(
            f"/api/v1/library/meetings/{MEETING}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 503
        assert not getattr(repository, "meeting_deleted", False)
    finally:
        app.dependency_overrides.clear()


def test_meeting_delete_rejects_audio_paths_outside_owner_namespace(monkeypatch):
    repository = _auth(monkeypatch)
    paths = [
        "another-owner/private.wav",
        f"{OWNER}/../another-owner/private.wav",
        f"{OWNER}//private.wav",
        f"{OWNER}/./private.wav",
        f"{OWNER}\\private.wav",
        f"/{OWNER}/private.wav",
    ]

    class UnexpectedStorage:
        def __init__(self):
            raise AssertionError("Storage must not be touched for an unsafe object path")

    monkeypatch.setattr(library, "get_audio_storage", UnexpectedStorage)
    try:
        for path in paths:
            repository.get_meeting_audio_paths = lambda owner_id, meeting_id, path=path: [path]
            response = client.delete(
                f"/api/v1/library/meetings/{MEETING}",
                headers={"Authorization": "Bearer test-token"},
            )
            assert response.status_code == 409
            assert response.json()["detail"]["code"] == "MEETING_AUDIO_PATH_INVALID"
            assert not getattr(repository, "meeting_deleted", False)
    finally:
        app.dependency_overrides.clear()
