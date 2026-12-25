from datetime import UTC, datetime, timedelta

from app.worker.privacy_retention import PrivacyRetentionWorker


class FakeRepository:
    def __init__(self):
        old = (datetime.now(UTC) - timedelta(days=120)).isoformat()
        recent = (datetime.now(UTC) - timedelta(days=20)).isoformat()
        self.preferences = {
            "owner-a": {
                "audio_retention_days": 90,
                "transcript_retention_days": 30,
                "embedding_retention_days": 180,
            },
            "owner-b": {
                "audio_retention_days": 365,
                "transcript_retention_days": 365,
                "embedding_retention_days": 365,
            },
        }
        self.rows = {
            "transcription_jobs": [
                {"id": "a1", "owner_id": "owner-a", "created_at": old,
                 "audio_object_path": "owner-a/old.m4a", "audio_object_deleted_at": None},
                {"id": "b1", "owner_id": "owner-b", "created_at": old,
                 "audio_object_path": "owner-b/old.m4a", "audio_object_deleted_at": None},
                {"id": "a2", "owner_id": "owner-a", "created_at": recent,
                 "audio_object_path": "owner-a/new.m4a", "audio_object_deleted_at": None},
            ],
            "transcripts": [
                {"id": "t1", "owner_id": "owner-a", "created_at": old},
                {"id": "t2", "owner_id": "owner-b", "created_at": old},
                {"id": "t3", "owner_id": "owner-a", "created_at": recent},
            ],
            "meeting_assistant_chunks": [
                {"id": "e1", "owner_id": "owner-a", "updated_at": old},
                {"id": "e2", "owner_id": "owner-b", "updated_at": old},
                {"id": "e3", "owner_id": "owner-a", "updated_at": recent},
            ],
        }
        self.deleted_transcripts = []
        self.deleted_embeddings = []
        self.marked_audio = []

    def get_retention_preferences(self, owner_id):
        return self.preferences.get(owner_id, {
            "audio_retention_days": 90,
            "transcript_retention_days": 90,
            "embedding_retention_days": 90,
        })

    def list_candidates(self, table, after_id=None, limit=500):
        rows = sorted(self.rows[table], key=lambda row: row["id"])
        if after_id:
            rows = [row for row in rows if row["id"] > after_id]
        return rows[:limit]

    def mark_audio_deleted(self, owner_id, job_id):
        self.marked_audio.append((owner_id, job_id))

    def delete_transcript(self, owner_id, transcript_id):
        self.deleted_transcripts.append((owner_id, transcript_id))

    def delete_embedding(self, owner_id, chunk_id):
        self.deleted_embeddings.append((owner_id, chunk_id))


class FakeStorage:
    def __init__(self):
        self.deleted = []

    def delete(self, path):
        self.deleted.append(path)


def test_privacy_retention_is_disabled_by_default():
    repository = FakeRepository()
    storage = FakeStorage()
    worker = PrivacyRetentionWorker(repository, storage)
    assert worker.run_once() == {
        "audio_objects_deleted": 0,
        "transcripts_deleted": 0,
        "embeddings_deleted": 0,
    }
    assert storage.deleted == []


def test_retention_windows_are_independent_and_owner_scoped():
    repository = FakeRepository()
    storage = FakeStorage()
    worker = PrivacyRetentionWorker(repository, storage, enabled=True)

    result = worker.run_once()

    assert result == {
        "audio_objects_deleted": 1,
        "transcripts_deleted": 1,
        "embeddings_deleted": 0,
    }
    assert storage.deleted == ["owner-a/old.m4a"]
    assert repository.marked_audio == [("owner-a", "a1")]
    assert repository.deleted_transcripts == [("owner-a", "t1")]
    # owner-a's embeddings are retained for 180 days, even though its transcript
    # has a 30-day window; owner-b retains all content for 365 days.
    assert repository.deleted_embeddings == []


def test_worker_does_not_treat_invalid_timestamps_as_expired():
    repository = FakeRepository()
    repository.rows["transcripts"].append(
        {"id": "t4", "owner_id": "owner-a", "created_at": "not-a-timestamp"}
    )
    worker = PrivacyRetentionWorker(repository, FakeStorage(), enabled=True)
    worker.run_once()
    assert ("owner-a", "t4") not in repository.deleted_transcripts
