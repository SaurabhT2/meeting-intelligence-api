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

    def list_objects(self, prefix, limit=1000, cursor=None, with_delimiter=False):
        return self.objects.get(
            f"listing:{prefix}",
            {"objects": [], "hasNext": False, "nextCursor": None},
        )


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
        sessions=[
            {
                "id": "session-1",
                "closed_at": old.isoformat(),
                "final_transcript_id": "transcript-1",
                "final_transcript_marked_at": old.isoformat(),
            }
        ],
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
        sessions=[
            {
                "id": "session-1",
                "final_transcript_id": "transcript-1",
                "final_transcript_marked_at": datetime.now(UTC).isoformat(),
            }
        ],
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
            "listing:live/": {
                "objects": [
                    {"name": "live/owner/session-1/1.aac", "id": "object-1", "created_at": old},
                    {"name": "live/owner/session-1/2.aac", "id": "object-2", "created_at": recent},
                    {
                        "name": "live/owner/orphan-session/0.aac",
                        "id": "object-3",
                        "created_at": old,
                    },
                ],
                "hasNext": False,
                "nextCursor": None,
            },
        }
    )
    worker = LiveChunkRetentionWorker(repository, storage, enabled=True)

    result = worker.run_once()

    assert result["orphan_objects_deleted"] == 1
    assert storage.deleted == ["live/owner/orphan-session/0.aac"]


def test_retention_scans_all_cursor_pages_for_orphan_objects():
    old = (datetime.now(UTC) - timedelta(hours=48)).isoformat()
    repository = FakeRepository()
    storage = FakeStorage()

    def list_objects(prefix, limit=1000, cursor=None, with_delimiter=False):
        assert prefix == "live/"
        if cursor is None:
            return {
                "objects": [{"name": "live/user/session-a/0.aac", "created_at": old}],
                "hasNext": True,
                "nextCursor": "page-2",
            }
        return {
            "objects": [{"name": "live/user/session-b/0.aac", "created_at": old}],
            "hasNext": False,
            "nextCursor": None,
        }

    storage.list_objects = list_objects
    worker = LiveChunkRetentionWorker(repository, storage, enabled=True)

    result = worker.run_once()

    assert result["orphan_objects_deleted"] == 2
    assert storage.deleted == [
        "live/user/session-a/0.aac",
        "live/user/session-b/0.aac",
    ]


def test_retention_never_deletes_closed_session_audio_without_final_transcript_marker():
    old = datetime.now(UTC) - timedelta(hours=48)
    repository = FakeRepository(
        sessions=[{"id": "session-1", "closed_at": old.isoformat()}],
        paths={"session-1": ["live/owner/session-1/0.aac"]},
    )
    storage = FakeStorage(objects={"live/owner/session-1/0.aac": {}})
    worker = LiveChunkRetentionWorker(repository, storage, enabled=True)

    result = worker.run_once()

    assert result["session_objects_deleted"] == 0
    assert storage.deleted == []
