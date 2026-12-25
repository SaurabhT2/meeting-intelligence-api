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
                {
                    "id": "a1",
                    "owner_id": "owner-a",
                    "created_at": old,
                    "audio_object_path": "owner-a/old.m4a",
                    "audio_object_deleted_at": None,
                    "status": "succeeded",
                },
                {
                    "id": "b1",
                    "owner_id": "owner-b",
                    "created_at": old,
                    "audio_object_path": "owner-b/old.m4a",
                    "audio_object_deleted_at": None,
                    "status": "succeeded",
                },
                {
                    "id": "a2",
                    "owner_id": "owner-a",
                    "created_at": recent,
                    "audio_object_path": "owner-a/new.m4a",
                    "audio_object_deleted_at": None,
                    "status": "succeeded",
                },
                {
                    "id": "a3",
                    "owner_id": "owner-a",
                    "created_at": old,
                    "audio_object_path": "owner-a/processing.m4a",
                    "audio_object_deleted_at": None,
                    "status": "processing",
                },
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
            "local_inference_jobs": [
                {
                    "id": "i1",
                    "owner_id": "owner-a",
                    "created_at": old,
                    "payload_deleted_at": None,
                    "status": "succeeded",
                },
                {
                    "id": "i2",
                    "owner_id": "owner-b",
                    "created_at": old,
                    "payload_deleted_at": None,
                    "status": "succeeded",
                },
                {
                    "id": "i3",
                    "owner_id": "owner-a",
                    "created_at": old,
                    "payload_deleted_at": None,
                    "status": "processing",
                },
            ],
            "meeting_audio_clips": [
                {
                    "id": "c1",
                    "owner_id": "owner-a",
                    "created_at": old,
                    "object_path": "owner-a/meeting/clips/old.wav",
                },
                {
                    "id": "c2",
                    "owner_id": "owner-b",
                    "created_at": old,
                    "object_path": "owner-b/meeting/clips/old.wav",
                },
            ],
        }
        self.live_audio = [
            {
                "session_id": "session-a",
                "chunk_index": 0,
                "owner_id": "owner-a",
                "created_at": old,
                "audio_object_path": "owner-a/live/old.wav",
                "audio_object_deleted_at": None,
                "status": "succeeded",
            },
            {
                "session_id": "session-b",
                "chunk_index": 0,
                "owner_id": "owner-b",
                "created_at": old,
                "audio_object_path": "owner-b/live/old.wav",
                "audio_object_deleted_at": None,
                "status": "succeeded",
            },
            {
                "session_id": "session-c",
                "chunk_index": 0,
                "owner_id": "owner-a",
                "created_at": old,
                "audio_object_path": "owner-a/live/processing.wav",
                "audio_object_deleted_at": None,
                "status": "processing",
            },
        ]
        self.live_transcripts = [
            {
                "session_id": "session-a",
                "chunk_index": 0,
                "owner_id": "owner-a",
                "created_at": old,
                "status": "succeeded",
            },
            {
                "session_id": "session-b",
                "chunk_index": 0,
                "owner_id": "owner-b",
                "created_at": old,
                "status": "succeeded",
            },
            {
                "session_id": "session-c",
                "chunk_index": 0,
                "owner_id": "owner-a",
                "created_at": old,
                "status": "processing",
            },
        ]
        self.deleted_transcripts = []
        self.deleted_embeddings = []
        self.marked_audio = []
        self.deleted_audio_clips = []
        self.cleared_live_transcripts = []
        self.scrubbed_inference_payloads = []

    def get_retention_preferences(self, owner_id):
        return self.preferences.get(
            owner_id,
            {
                "audio_retention_days": 90,
                "transcript_retention_days": 90,
                "embedding_retention_days": 90,
            },
        )

    def list_candidates(self, table, after_id=None, limit=500):
        rows = sorted(self.rows[table], key=lambda row: row["id"])
        if after_id:
            rows = [row for row in rows if row["id"] > after_id]
        return rows[:limit]

    def mark_audio_deleted(self, owner_id, job_id):
        self.marked_audio.append((owner_id, job_id))

    def delete_transcript(self, owner_id, transcript_id):
        self.deleted_transcripts.append((owner_id, transcript_id))

    def delete_audio_clip(self, owner_id, clip_id):
        self.deleted_audio_clips.append((owner_id, clip_id))

    def list_live_transcript_candidates(
        self, after_session_id=None, after_chunk_index=None, limit=500
    ):
        rows = sorted(
            self.live_transcripts,
            key=lambda row: (row["session_id"], row["chunk_index"]),
        )
        if after_session_id is not None:
            rows = [
                row
                for row in rows
                if (row["session_id"], row["chunk_index"]) > (after_session_id, after_chunk_index)
            ]
        return rows[:limit]

    def list_live_audio_candidates(self, after_session_id=None, after_chunk_index=None, limit=500):
        rows = sorted(
            self.live_audio,
            key=lambda row: (row["session_id"], row["chunk_index"]),
        )
        if after_session_id is not None:
            rows = [
                row
                for row in rows
                if (row["session_id"], row["chunk_index"]) > (after_session_id, after_chunk_index)
            ]
        return rows[:limit]

    def mark_live_chunk_audio_deleted(self, owner_id, session_id, chunk_index):
        self.marked_audio.append((owner_id, session_id, chunk_index))

    def clear_live_chunk_transcript(self, owner_id, session_id, chunk_index):
        self.cleared_live_transcripts.append((owner_id, session_id, chunk_index))

    def scrub_local_inference_payload(self, owner_id, job_id):
        self.scrubbed_inference_payloads.append((owner_id, job_id))

    def delete_embedding(self, owner_id, chunk_id):
        self.deleted_embeddings.append((owner_id, chunk_id))


class FakeStorage:
    def __init__(self):
        self.deleted = []

    def object_exists(self, path):
        return True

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
        "inference_payloads_deleted": 0,
    }
    assert storage.deleted == []


def test_retention_windows_are_independent_and_owner_scoped():
    repository = FakeRepository()
    storage = FakeStorage()
    worker = PrivacyRetentionWorker(repository, storage, enabled=True)

    result = worker.run_once()

    assert result == {
        "audio_objects_deleted": 3,
        "transcripts_deleted": 2,
        "embeddings_deleted": 0,
        "inference_payloads_deleted": 1,
    }
    assert storage.deleted == [
        "owner-a/old.m4a",
        "owner-a/meeting/clips/old.wav",
        "owner-a/live/old.wav",
    ]
    assert repository.marked_audio == [
        ("owner-a", "a1"),
        ("owner-a", "session-a", 0),
    ]
    assert repository.deleted_audio_clips == [("owner-a", "c1")]
    assert repository.deleted_transcripts == [("owner-a", "t1")]
    assert repository.cleared_live_transcripts == [("owner-a", "session-a", 0)]
    # Embeddings use their own 180-day window, independent of transcript expiry.
    assert repository.deleted_embeddings == []
    assert repository.scrubbed_inference_payloads == [("owner-a", "i1")]


def test_worker_does_not_treat_invalid_timestamps_as_expired():
    repository = FakeRepository()
    repository.rows["transcripts"].append(
        {"id": "t4", "owner_id": "owner-a", "created_at": "not-a-timestamp"}
    )
    worker = PrivacyRetentionWorker(repository, FakeStorage(), enabled=True)
    worker.run_once()
    assert ("owner-a", "t4") not in repository.deleted_transcripts
