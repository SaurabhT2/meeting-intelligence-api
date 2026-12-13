from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api import local_worker
from app.core.config import Settings
from app.main import create_app

TOKEN = "test-local-agent-token-with-more-than-32-chars"
HEADERS = {"X-Local-Agent-Token": TOKEN}


class FakeJobs:
    def __init__(self, claimed=None):
        self.claimed = claimed
        self.completed = []
        self.failed = []
        self.renewed = []
        self.persisted_job = None
        self.get_calls = []

    def claim_next(self, worker_id, lease_seconds):
        return self.claimed

    def get_claimed_for_worker(self, job_id, worker_id):
        return self.claimed

    def get(self, owner_id, job_id):
        self.get_calls.append((owner_id, job_id))
        return self.persisted_job

    def renew_lease(self, job_id, worker_id, lease_seconds):
        self.renewed.append((job_id, worker_id, lease_seconds))

    def complete(self, claimed, worker_id, provider_id, result):
        self.completed.append((claimed, worker_id, provider_id, result))

    def fail(self, claimed, worker_id, error_code, retryable, retry_delay_seconds):
        self.failed.append((claimed, worker_id, error_code, retryable, retry_delay_seconds))


class FakeLiveChunks:
    def __init__(self, claimed=None):
        self.claimed = claimed
        self.completed = []
        self.failed = []
        self.renewed = []

    def claim_next(self, worker_id, lease_seconds):
        return self.claimed

    def renew_lease(self, claimed, worker_id, lease_seconds):
        self.renewed.append((claimed.session_id, claimed.chunk_index, worker_id, lease_seconds))

    def complete(self, claimed, worker_id, result, segments):
        self.completed.append((claimed.session_id, claimed.chunk_index, result, segments))

    def fail(self, claimed, worker_id, error_code, retryable, retry_delay_seconds):
        self.failed.append((claimed.session_id, claimed.chunk_index, error_code, retryable))


class FakeStorage:
    def create_signed_download_url(self, path, expires_in_seconds):
        return {
            "signed_url": f"https://storage.example/signed/{path}",
            "expires_in_seconds": expires_in_seconds,
        }


def configure(monkeypatch, jobs=None, live=None):
    monkeypatch.setattr(
        local_worker,
        "get_settings",
        lambda: SimpleNamespace(
            local_agent_token=TOKEN,
            supabase_url="https://project.supabase.co",
            supabase_service_role_key="server-secret",
            audio_storage_bucket="meeting-audio",
            feature_live_transcription_enabled=True,
            feature_shared_gpu_transcription_enabled=True,
        ),
    )
    fake_jobs = jobs or FakeJobs()
    fake_live = live or FakeLiveChunks()
    monkeypatch.setattr(local_worker, "_runtime", lambda: (fake_jobs, fake_live, FakeStorage()))
    return fake_jobs, fake_live


def test_local_agent_broker_fails_closed_without_token(monkeypatch):
    configure(monkeypatch)
    client = TestClient(create_app())
    assert client.get("/api/v1/local-worker/health").status_code == 401
    assert client.get("/api/v1/local-worker/health", headers=HEADERS).json() == {
        "status": "ready",
        "transcription_enabled": True,
        "live_transcription_enabled": True,
    }


def test_claim_transcription_returns_short_lived_signed_url(monkeypatch):
    claimed = SimpleNamespace(
        job=SimpleNamespace(
            job_id="job-1", requested_model="medium", language="en", initial_prompt="Keep names"
        ),
        owner_id="owner-1",
        audio_object_path="owner-1/audio.wav",
        attempt_count=1,
        max_attempts=3,
    )
    jobs, _ = configure(monkeypatch, jobs=FakeJobs(claimed))
    client = TestClient(create_app())

    response = client.post(
        "/api/v1/local-worker/claim?queue=transcription",
        headers=HEADERS,
        json={"worker_id": "pc-worker", "lease_seconds": 300},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["job_type"] == "transcription"
    assert payload["job"]["audio_object_path"] == "https://storage.example/signed/owner-1/audio.wav"
    assert payload["job"]["initial_prompt"] == "Keep names"
    assert payload["job"]["attempt_count"] == 1
    assert jobs.claimed is claimed


def test_complete_requires_current_job_lease(monkeypatch):
    claimed = SimpleNamespace(job=SimpleNamespace(meeting_id=None))
    jobs, _ = configure(monkeypatch, jobs=FakeJobs(claimed))
    client = TestClient(create_app())

    response = client.post(
        "/api/v1/local-worker/complete",
        headers=HEADERS,
        json={
            "job_type": "transcription",
            "worker_id": "pc-worker",
            "job_id": "job-1",
            "provider_id": "faster-whisper-local",
            "result": {"segments": [], "speakers": []},
        },
    )
    assert response.status_code == 200
    assert jobs.completed[0][1:] == (
        "pc-worker",
        "faster-whisper-local",
        {"segments": [], "speakers": []},
    )


def test_live_chunk_completion_is_brokered_by_api(monkeypatch):
    live = FakeLiveChunks()
    _, live = configure(monkeypatch, live=live)
    client = TestClient(create_app())

    response = client.post(
        "/api/v1/local-worker/complete",
        headers=HEADERS,
        json={
            "job_type": "live_chunk",
            "worker_id": "pc-worker",
            "session_id": "session-1",
            "chunk_index": 4,
            "result": {"text": "hello", "segments": [{"start": 1, "end": 2, "text": "hello"}]},
        },
    )
    assert response.status_code == 200
    assert live.completed[0][0:2] == ("session-1", 4)
    assert live.completed[0][3][0]["text"] == "hello"


def test_api_rejects_short_local_agent_token():
    with pytest.raises(ValidationError, match="LOCAL_AGENT_TOKEN"):
        Settings(_env_file=None, local_agent_token="too-short")


def test_transcription_completion_automatically_queues_meeting_intelligence(monkeypatch):
    claimed = SimpleNamespace(
        job=SimpleNamespace(job_id="job-1", meeting_id=None),
        owner_id="owner-1",
    )
    fake_jobs = FakeJobs(claimed)
    fake_jobs.persisted_job = SimpleNamespace(meeting_id="meeting-1")
    jobs, _ = configure(monkeypatch, jobs=fake_jobs)
    monkeypatch.setattr(
        local_worker,
        "get_settings",
        lambda: SimpleNamespace(
            local_agent_token=TOKEN,
            supabase_url="https://project.supabase.co",
            supabase_service_role_key="server-secret",
            feature_meeting_notes_enabled=True,
        ),
    )

    class FakeLibrary:
        def __init__(self, *args):
            pass

        def get_preferences(self, owner_id):
            assert owner_id == "owner-1"
            return {"default_template_id": "template-1"}

    class FakeNotesQueue:
        def __init__(self, *args):
            self.enqueued = []

        def enqueue(self, **kwargs):
            self.enqueued.append(kwargs)
            return {"id": "notes-job-1"}

    queue = FakeNotesQueue()
    monkeypatch.setattr(local_worker, "LibraryRepository", FakeLibrary)
    monkeypatch.setattr(local_worker, "MeetingNotesJobRepository", lambda *args: queue)
    client = TestClient(create_app())

    response = client.post(
        "/api/v1/local-worker/complete",
        headers=HEADERS,
        json={
            "job_type": "transcription",
            "worker_id": "pc-worker",
            "job_id": "job-1",
            "provider_id": "faster-whisper-local",
            "result": {"segments": [], "speakers": []},
        },
    )

    assert response.status_code == 200
    assert len(jobs.completed) == 1
    assert jobs.get_calls == [("owner-1", "job-1")]
    assert queue.enqueued == [
        {
            "owner_id": "owner-1",
            "meeting_id": "meeting-1",
            "template_id": "template-1",
        }
    ]


def test_automatic_notes_enqueue_uses_web_default_template_when_no_preference(monkeypatch):
    claimed = SimpleNamespace(
        job=SimpleNamespace(job_id="job-2", meeting_id=None),
        owner_id="owner-2",
    )
    fake_jobs = FakeJobs(claimed)
    fake_jobs.persisted_job = SimpleNamespace(meeting_id="meeting-2")
    jobs, _ = configure(monkeypatch, jobs=fake_jobs)
    monkeypatch.setattr(
        local_worker,
        "get_settings",
        lambda: SimpleNamespace(
            local_agent_token=TOKEN,
            supabase_url="https://project.supabase.co",
            supabase_service_role_key="server-secret",
            feature_meeting_notes_enabled=True,
        ),
    )

    class FakeLibrary:
        def __init__(self, *args):
            pass

        def get_preferences(self, owner_id):
            assert owner_id == "owner-2"
            return {"default_template_id": None}

    class FakeNotesQueue:
        def __init__(self, *args):
            self.enqueued = []

        def enqueue(self, **kwargs):
            self.enqueued.append(kwargs)
            return {"id": "notes-job-2"}

    queue = FakeNotesQueue()
    monkeypatch.setattr(local_worker, "LibraryRepository", FakeLibrary)
    monkeypatch.setattr(local_worker, "MeetingNotesJobRepository", lambda *args: queue)
    client = TestClient(create_app())

    response = client.post(
        "/api/v1/local-worker/complete",
        headers=HEADERS,
        json={
            "job_type": "transcription",
            "worker_id": "pc-worker",
            "job_id": "job-2",
            "provider_id": "faster-whisper-local",
            "result": {"segments": [], "speakers": []},
        },
    )

    assert response.status_code == 200
    assert len(jobs.completed) == 1
    assert jobs.get_calls == [("owner-2", "job-2")]
    assert queue.enqueued == [
        {
            "owner_id": "owner-2",
            "meeting_id": "meeting-2",
            "template_id": "00000000-0000-0000-0000-000000000001",
        }
    ]


def test_meeting_notes_job_claim_returns_transcript_context(monkeypatch):
    configure(monkeypatch)

    class FakeJobsWithMeeting(FakeJobs):
        def get_meeting(self, owner_id, meeting_id):
            return {
                "transcript": "We agreed to launch.",
                "segments": [{"start": 1, "text": "launch"}],
                "speakers": [],
                "transcript_id": "transcript-1",
            }

    class FakeNotesQueue:
        def claim_next(self, worker_id, lease_seconds):
            return SimpleNamespace(
                job_id="notes-1",
                owner_id="owner-1",
                meeting_id="meeting-1",
                requested_model="qwen2.5:7b",
                attempt_count=1,
                max_attempts=3,
                template_id=None,
                tone="executive",
                output_language="en",
            )

        def get_human_notes(self, owner_id, meeting_id):
            return [{"body": "Focus on launch risk"}]

        def get_template(self, owner_id, template_id):
            return None

    jobs = FakeJobsWithMeeting()
    monkeypatch.setattr(local_worker, "_runtime", lambda: (jobs, FakeLiveChunks(), FakeStorage()))
    monkeypatch.setattr(local_worker, "MeetingNotesJobRepository", lambda *args: FakeNotesQueue())
    client = TestClient(create_app())
    response = client.post(
        "/api/v1/local-worker/claim?queue=meeting_notes",
        headers=HEADERS,
        json={"worker_id": "pc-worker", "lease_seconds": 300},
    )
    assert response.status_code == 200
    assert response.json()["job"]["transcript"] == "We agreed to launch."
    assert response.json()["job"]["human_notes"][0]["body"] == "Focus on launch risk"


def test_meeting_notes_complete_validates_and_persists_result(monkeypatch):
    configure(monkeypatch)
    completed = []

    class FakeNotesQueue:
        def complete(self, job_id, worker_id, notes, generated_by):
            completed.append((job_id, worker_id, notes, generated_by))
            return {"id": job_id}

    monkeypatch.setattr(local_worker, "MeetingNotesJobRepository", lambda *args: FakeNotesQueue())
    client = TestClient(create_app())
    response = client.post(
        "/api/v1/local-worker/complete",
        headers=HEADERS,
        json={
            "job_type": "meeting_notes",
            "worker_id": "pc-worker",
            "job_id": "notes-1",
            "provider_id": "qwen2.5:7b",
            "result": {"title": "Planning", "executive_summary": "Launch approved."},
        },
    )
    assert response.status_code == 200
    assert completed[0][0:2] == ("notes-1", "pc-worker")
    assert completed[0][3] == "qwen2.5:7b"


def test_meeting_intelligence_claim_joins_window_segments_with_newlines(monkeypatch):
    configure(monkeypatch)

    class FakeJobsWithMeeting(FakeJobs):
        def get_meeting(self, owner_id, meeting_id):
            return {
                "segments": [
                    {"start": 1, "end": 2, "text": "First point"},
                    {"start": 3, "end": 4, "text": "Second point"},
                    {"start": 11, "end": 12, "text": "Outside window"},
                ],
            }

    class FakeTaskQueue:
        def claim_next(self, worker_id, lease_seconds):
            return SimpleNamespace(
                task_id="task-1",
                owner_id="owner-1",
                meeting_id="meeting-1",
                task_type="extract",
                window_start_seconds=0,
                window_end_seconds=5,
                transcript_revision="revision-1",
                attempt_count=1,
                max_attempts=3,
            )

    jobs = FakeJobsWithMeeting()
    monkeypatch.setattr(local_worker, "_runtime", lambda: (jobs, FakeLiveChunks(), FakeStorage()))
    monkeypatch.setattr(
        local_worker, "MeetingIntelligenceTaskRepository", lambda *args: FakeTaskQueue()
    )
    client = TestClient(create_app())

    response = client.post(
        "/api/v1/local-worker/claim?queue=meeting_intelligence",
        headers=HEADERS,
        json={"worker_id": "pc-worker", "lease_seconds": 300},
    )

    assert response.status_code == 200
    assert response.json()["job"]["transcript"] == "First point\nSecond point"
    assert len(response.json()["job"]["segments"]) == 2
