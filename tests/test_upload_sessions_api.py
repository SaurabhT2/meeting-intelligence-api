from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

import app.api.dependencies as api_dependencies
from app.api.dependencies import get_current_account
from app.api.transcriptions import get_job_repository, get_storage
from app.core.config import Settings
from app.jobs.supabase_repository import IdempotencyKeyConflict, SupabaseJobRepository
from app.main import app
from app.schemas.account import AuthenticatedAccount
from app.schemas.transcription import TranscriptionJob, TranscriptionStatus

client = TestClient(app)


@pytest.fixture(autouse=True)
def enable_shared_gpu_for_upload_tests(monkeypatch: pytest.MonkeyPatch):
    settings = Settings(_env_file=None, feature_shared_gpu_transcription_enabled=True)
    monkeypatch.setattr(api_dependencies, "get_settings", lambda: settings)


class FakeSupabaseJobRepository(SupabaseJobRepository):
    def __init__(self):
        self.jobs = {}
        self.paths = {}
        self.payloads = {}
        self.next_id = 1

    def create_upload(self, owner_id, payload, object_path, idempotency_key=None):
        key = (owner_id, idempotency_key)
        if idempotency_key and key in self.jobs:
            if self.payloads[key] != payload:
                raise IdempotencyKeyConflict(
                    "Idempotency-Key was already used for a different transcription request."
                )
            return self.jobs[key]
        now = datetime.now(UTC)
        job = TranscriptionJob(
            job_id=f"job-{self.next_id}",
            status=TranscriptionStatus.UPLOAD_PENDING,
            source=payload.source,
            created_at=now,
            updated_at=now,
            language=payload.language,
            requested_model=payload.model,
            initial_prompt=payload.initial_prompt,
        )
        self.next_id += 1
        self.jobs[key] = job
        self.payloads[key] = payload
        self.paths[job.job_id] = (owner_id, object_path)
        return job

    def get_audio_path(self, owner_id, job_id):
        stored = self.paths.get(job_id)
        return stored[1] if stored and stored[0] == owner_id else None

    def get(self, owner_id, job_id):
        stored = self.paths.get(job_id)
        if not stored or stored[0] != owner_id:
            return None
        return next(job for job in self.jobs.values() if job.job_id == job_id)

    def mark_uploaded(self, owner_id, job_id):
        job = self.get(owner_id, job_id)
        if job is None:
            return None
        if job.status != TranscriptionStatus.UPLOAD_PENDING:
            return job
        updated = job.model_copy(update={"status": TranscriptionStatus.QUEUED})
        for key, current in list(self.jobs.items()):
            if current.job_id == job_id:
                self.jobs[key] = updated
                break
        return updated

    def cancel(self, owner_id, job_id):
        job = self.get(owner_id, job_id)
        if job is None:
            return None
        if job.status not in {TranscriptionStatus.UPLOAD_PENDING, TranscriptionStatus.QUEUED}:
            return job
        updated = job.model_copy(update={"status": TranscriptionStatus.CANCELLED})
        for key, current in list(self.jobs.items()):
            if current.job_id == job_id:
                self.jobs[key] = updated
                break
        return updated


class FakeStorage:
    def __init__(self, object_exists=True):
        self.signed_paths = []
        self.exists_calls = []
        self.deleted_paths = []
        self.object_exists_value = object_exists

    def create_upload_url(self, object_path):
        self.signed_paths.append(object_path)
        return {
            "signed_url": "https://storage.example.test/upload?token=test-token",
            "token": "test-token",
        }

    def object_exists(self, object_path):
        self.exists_calls.append(object_path)
        return self.object_exists_value

    def delete(self, object_path):
        self.deleted_paths.append(object_path)


def payload():
    return {
        "filename": "meeting.m4a",
        "content_type": "audio/mp4",
        "source": "android_upload",
        "language": "en",
        "model": "large-v3",
    }


def test_upload_idempotency_is_scoped_to_authenticated_owner():
    repository = FakeSupabaseJobRepository()
    storage = FakeStorage()
    owner = {"id": "user-1"}
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id=owner["id"], role="authenticated"
    )
    app.dependency_overrides[get_job_repository] = lambda: repository
    app.dependency_overrides[get_storage] = lambda: storage
    try:
        first = client.post(
            "/api/v1/transcriptions/upload",
            json=payload(),
            headers={"Idempotency-Key": "stable-upload-123"},
        )
        repeated = client.post(
            "/api/v1/transcriptions/upload",
            json=payload(),
            headers={"Idempotency-Key": "stable-upload-123"},
        )
        assert first.status_code == 201
        assert repeated.status_code == 201
        assert first.json()["job"]["job_id"] == repeated.json()["job"]["job_id"]
        assert first.json()["object_path"] == repeated.json()["object_path"]
        assert first.json()["object_path"].startswith("user-1/")
        assert first.json()["expires_in_seconds"] == 7200

        owner["id"] = "user-2"
        other_owner = client.post(
            "/api/v1/transcriptions/upload",
            json=payload(),
            headers={"Idempotency-Key": "stable-upload-123"},
        )
        assert other_owner.status_code == 201
        assert other_owner.json()["job"]["job_id"] != first.json()["job"]["job_id"]
        assert other_owner.json()["object_path"].startswith("user-2/")
        assert other_owner.json()["object_path"] != first.json()["object_path"]
    finally:
        app.dependency_overrides.clear()


def test_other_owner_cannot_complete_or_probe_upload_object():
    repository = FakeSupabaseJobRepository()
    storage = FakeStorage()
    owner = {"id": "user-1"}
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id=owner["id"], role="authenticated"
    )
    app.dependency_overrides[get_job_repository] = lambda: repository
    app.dependency_overrides[get_storage] = lambda: storage
    try:
        created = client.post(
            "/api/v1/transcriptions/upload",
            json=payload(),
            headers={"Idempotency-Key": "owner-check"},
        )
        assert created.status_code == 201
        job_id = created.json()["job"]["job_id"]

        owner["id"] = "user-2"
        response = client.post(f"/api/v1/transcriptions/{job_id}/complete-upload")
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "TRANSCRIPTION_JOB_NOT_FOUND"
        assert storage.exists_calls == [created.json()["object_path"]]
    finally:
        app.dependency_overrides.clear()


def test_owner_can_complete_an_uploaded_object():
    repository = FakeSupabaseJobRepository()
    storage = FakeStorage()
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="user-1", role="authenticated"
    )
    app.dependency_overrides[get_job_repository] = lambda: repository
    app.dependency_overrides[get_storage] = lambda: storage
    try:
        created = client.post("/api/v1/transcriptions/upload", json=payload())
        job_id = created.json()["job"]["job_id"]
        response = client.post(f"/api/v1/transcriptions/{job_id}/complete-upload")
        assert response.status_code == 200
        assert response.json()["status"] == "queued"
        assert storage.exists_calls == [
            created.json()["object_path"],
            created.json()["object_path"],
        ]
    finally:
        app.dependency_overrides.clear()


def test_retry_upload_session_reports_existing_object_without_creating_duplicate_job():
    repository = FakeSupabaseJobRepository()
    storage = FakeStorage(object_exists=False)
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="user-1", role="authenticated"
    )
    app.dependency_overrides[get_job_repository] = lambda: repository
    app.dependency_overrides[get_storage] = lambda: storage
    try:
        headers = {"Idempotency-Key": "retry-existing-object"}
        first = client.post("/api/v1/transcriptions/upload", json=payload(), headers=headers)
        storage.object_exists_value = True
        retry = client.post("/api/v1/transcriptions/upload", json=payload(), headers=headers)

        assert first.status_code == 201
        assert first.json()["audio_object_exists"] is False
        assert retry.status_code == 201
        assert retry.json()["audio_object_exists"] is True
        assert retry.json()["job"]["job_id"] == first.json()["job"]["job_id"]
        assert retry.json()["object_path"] == first.json()["object_path"]
    finally:
        app.dependency_overrides.clear()


def test_upload_idempotency_key_reuse_with_different_payload_returns_conflict():
    repository = FakeSupabaseJobRepository()
    storage = FakeStorage()
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="user-1", role="authenticated"
    )
    app.dependency_overrides[get_job_repository] = lambda: repository
    app.dependency_overrides[get_storage] = lambda: storage
    try:
        first = client.post(
            "/api/v1/transcriptions/upload",
            json=payload(),
            headers={"Idempotency-Key": "stable-upload-conflict"},
        )
        changed = payload()
        changed["content_type"] = "audio/wav"
        response = client.post(
            "/api/v1/transcriptions/upload",
            json=changed,
            headers={"Idempotency-Key": "stable-upload-conflict"},
        )

        assert first.status_code == 201
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    finally:
        app.dependency_overrides.clear()


def test_complete_upload_rejects_cancelled_job_even_if_object_exists():
    repository = FakeSupabaseJobRepository()
    storage = FakeStorage()
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="user-1", role="authenticated"
    )
    app.dependency_overrides[get_job_repository] = lambda: repository
    app.dependency_overrides[get_storage] = lambda: storage
    try:
        created = client.post("/api/v1/transcriptions/upload", json=payload())
        job_id = created.json()["job"]["job_id"]
        cancelled = repository.cancel("user-1", job_id)
        assert cancelled.status == TranscriptionStatus.CANCELLED

        response = client.post(f"/api/v1/transcriptions/{job_id}/complete-upload")

        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "UPLOAD_STATE_CONFLICT"
    finally:
        app.dependency_overrides.clear()


def test_cancelling_upload_removes_audio_object_best_effort():
    repository = FakeSupabaseJobRepository()
    storage = FakeStorage()
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="user-1", role="authenticated"
    )
    app.dependency_overrides[get_job_repository] = lambda: repository
    app.dependency_overrides[get_storage] = lambda: storage
    try:
        created = client.post("/api/v1/transcriptions/upload", json=payload())
        job_id = created.json()["job"]["job_id"]
        object_path = created.json()["object_path"]

        response = client.post(f"/api/v1/transcriptions/{job_id}/cancel")

        assert response.status_code == 200
        assert response.json()["status"] == "cancelled"
        assert storage.deleted_paths == [object_path]
    finally:
        app.dependency_overrides.clear()
