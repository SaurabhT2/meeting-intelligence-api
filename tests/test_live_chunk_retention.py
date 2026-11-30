from datetime import UTC, datetime, timedelta

from app.worker.live_chunk_retention import LiveChunkRetentionWorker


class FakeRepository:
    def __init__(self, sessions=None, paths=None, existing=None):
        self.sessions = sessions or []
        self.paths = paths or {}
        self.existing = set(existing or [])

    def closed_sessions_before(self, _cutoff, limit=100, offset=0):
        return self.sessions[offset : offset + limit]

    def terminal_chunk_paths(self, session_id):
        return self.paths.get(session_id)

    def has_chunk_record(self, object_path):
        return object_path in self.existing


class FakeStorage:
    def __init__(self, objects=None):
        self.objects = objects or {}
        self.deleted = []

    def object_exists(self, object_path):
        return object_path in self.objects

    def delete(self, object_path):
        self.deleted.append(object_path)
        self.objects.pop(object_path, None)

    def list_objects(self, prefix, limit=1000, offset=0):
        return self.objects.get(f"listing:{prefix}", [])[offset : offset + limit]


def test_retention_is_disabled_by_default_and_does_not_touch_storage():
    repository = FakeRepository(
        sessions=[{"id": "session-1"}],
        paths={"session-1": ["live/a/b/0.aac"]},
    )
    storage = FakeStorage(objects={"live/a/b/0.aac": {}})
    worker = LiveChunkRetentionWorker(repository, storage)

    assert worker.run_once() == {"session_objects_deleted": 0, "orphan_objects_deleted": 0}
    assert storage.deleted == []


def test_retention_deletes_audio_for_closed_sessions_with_terminal_chunks():
    old = datetime.now(UTC) - timedelta(hours=48)
    repository = FakeRepository(
        sessions=[{"id": "session-1", "closed_at": old.isoformat()}],
        paths={"session-1": ["live/owner/session-1/0.aac", "live/owner/session-1/1.aac"]},
    )
    storage = FakeStorage(
        objects={
            "live/owner/session-1/0.aac": {},
            "live/owner/session-1/1.aac": {},
        }
    )
    worker = LiveChunkRetentionWorker(repository, storage, enabled=True)

    result = worker.run_once()

    assert result["session_objects_deleted"] == 2
    assert set(storage.deleted) == {
        "live/owner/session-1/0.aac",
        "live/owner/session-1/1.aac",
    }


def test_retention_keeps_non_terminal_sessions():
    repository = FakeRepository(
        sessions=[{"id": "session-1"}],
        paths={"session-1": None},
    )
    storage = FakeStorage()
    worker = LiveChunkRetentionWorker(repository, storage, enabled=True)

    result = worker.run_once()

    assert result["session_objects_deleted"] == 0
    assert storage.deleted == []


def test_retention_removes_old_orphans_but_keeps_recent_and_referenced_objects():
    old = (datetime.now(UTC) - timedelta(hours=48)).isoformat()
    recent = datetime.now(UTC).isoformat()
    repository = FakeRepository(existing={"live/owner/session-1/1.aac"})
    storage = FakeStorage(
        objects={
            "listing:live": [
                {"name": "owner", "id": None},
            ],
            "listing:live/owner": [
                {"name": "session-1", "id": None},
                {"name": "orphan-session", "id": None},
            ],
            "listing:live/owner/session-1": [
                {"name": "1.aac", "id": "object-1", "created_at": old},
                {"name": "2.aac", "id": "object-2", "created_at": recent},
            ],
            "listing:live/owner/orphan-session": [
                {"name": "0.aac", "id": "object-3", "created_at": old},
            ],
        }
    )
    worker = LiveChunkRetentionWorker(repository, storage, enabled=True)

    result = worker.run_once()

    assert result["orphan_objects_deleted"] == 1
    assert storage.deleted == ["live/owner/orphan-session/0.aac"]
