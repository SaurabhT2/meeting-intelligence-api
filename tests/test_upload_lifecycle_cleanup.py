from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.schemas.transcription import TranscriptionStatus
from app.worker.upload_lifecycle_cleanup import (
    SIGNED_UPLOAD_TTL_SECONDS,
    UPLOAD_EXPIRY_GRACE_SECONDS,
    UploadLifecycleCleanupWorker,
)


class FakeRepository:
    def __init__(self, rows):
        self.rows = rows
        self.cutoff = None
        self.recovered = []
        self.expired = []
        self.deleted = []

    def list_expired_uploads(self, older_than, limit):
        self.cutoff = older_than
        return self.rows[:limit]

    def mark_uploaded(self, owner_id, job_id):
        self.recovered.append((owner_id, job_id))
        return SimpleNamespace(status=TranscriptionStatus.QUEUED)

    def expire_upload_pending(self, owner_id, job_id, older_than):
        self.expired.append((owner_id, job_id, older_than))
        return True

    def mark_cancelled_upload_object_deleted(self, owner_id, job_id):
        self.deleted.append((owner_id, job_id))
        return True


class FakeStorage:
    def __init__(self, existing=None):
        self.existing = set(existing or [])
        self.checked = []
        self.removed = []

    def object_exists(self, object_path):
        self.checked.append(object_path)
        return object_path in self.existing

    def delete(self, object_path):
        self.removed.append(object_path)


def row(job_id, status, path=None):
    return {
        "id": job_id,
        "owner_id": "owner-1",
        "status": status,
        "audio_object_path": path or f"owner-1/{job_id}.m4a",
    }


def test_cleanup_recovers_uploaded_pending_job_instead_of_deleting_audio():
    repository = FakeRepository([row("job-1", "upload_pending")])
    storage = FakeStorage({"owner-1/job-1.m4a"})

    result = UploadLifecycleCleanupWorker(repository, storage).run_once()

    assert result == {
        "examined": 1,
        "recovered": 1,
        "expired": 0,
        "deleted": 0,
        "errors": 0,
    }
    assert repository.recovered == [("owner-1", "job-1")]
    assert storage.removed == []


def test_cleanup_cancels_expired_pending_job_without_audio():
    repository = FakeRepository([row("job-2", "upload_pending")])
    storage = FakeStorage()

    result = UploadLifecycleCleanupWorker(repository, storage).run_once()

    assert result["expired"] == 1
    assert repository.expired
    assert storage.checked == ["owner-1/job-2.m4a"]
    assert storage.removed == []


def test_cleanup_deletes_cancelled_audio_after_signed_url_expiry():
    repository = FakeRepository([row("job-3", "cancelled")])
    storage = FakeStorage({"owner-1/job-3.m4a"})

    result = UploadLifecycleCleanupWorker(repository, storage).run_once()

    assert result["deleted"] == 1
    assert storage.removed == ["owner-1/job-3.m4a"]
    assert repository.deleted == [("owner-1", "job-3")]


def test_cleanup_uses_two_hour_expiry_plus_grace_period():
    repository = FakeRepository([])
    storage = FakeStorage()

    UploadLifecycleCleanupWorker(repository, storage).run_once()

    minimum_age = timedelta(
        seconds=SIGNED_UPLOAD_TTL_SECONDS + UPLOAD_EXPIRY_GRACE_SECONDS
    )
    assert datetime.now(UTC) - repository.cutoff >= minimum_age - timedelta(seconds=1)
