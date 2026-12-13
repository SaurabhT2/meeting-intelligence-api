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


def test_transcription_completion_uses_durable_enqueue_and_advances_workflow(monkeypatch):
    claimed = SimpleNamespace(
        job=SimpleNamespace(job_id="job-1", meeting_id=None),
        owner_id="owner-1",
    )
    jobs, _ = configure(monkeypatch, jobs=FakeJobs(claimed))
    workflow_advances = []
    monkeypatch.setattr(
        local_worker,
        "run_meeting_intelligence_workflow_once",
        lambda: workflow_advances.append(True),
    )
    client = TestClient(create_app())

    response = client.post(
        "/api/v1/local-worker/complete",
        headers=HEADERS,
        json={
            "job_type": "transcription",
            "worker_id": "pc-worker",
            "job_id": "job-1",
            "provider_id": "faster-whisper-local",
            "result": {"text": "Hello", "segments": [], "speakers": []},
        },
    )

    assert response.status_code == 200
    assert len(jobs.completed) == 1
    assert workflow_advances == [True]


def test_transcription_completion_removes_impossible_whisper_repetition_loop(monkeypatch):
    claimed = SimpleNamespace(
        job=SimpleNamespace(job_id="job-repeat", meeting_id=None),
        owner_id="owner-1",
    )
    jobs, _ = configure(monkeypatch, jobs=FakeJobs(claimed))
    monkeypatch.setattr(local_worker, "run_meeting_intelligence_workflow_once", lambda: None)
    repeated_text = "Saurabh to set up for next week " + " ".join(["perfect"] * 200)
    bad_segment = {
        "start": 669.54,
        "end": 670.30,
        "text": repeated_text,
        "words": [{"word": word} for word in repeated_text.split()],
    }
    client = TestClient(create_app())

    response = client.post(
        "/api/v1/local-worker/complete",
        headers=HEADERS,
        json={
            "job_type": "transcription",
            "worker_id": "pc-worker",
            "job_id": "job-repeat",
            "provider_id": "faster-whisper-local",
            "result": {
                "text": "Opening remarks " + repeated_text + " Thank you.",
                "segments": [
                    {"start": 0.0, "end": 2.0, "text": "Opening remarks", "words": []},
                    bad_segment,
                    {"start": 670.3, "end": 670.5, "text": "Thank you.", "words": []},
                ],
            },
        },
    )

    assert response.status_code == 200
    cleaned = jobs.completed[0][3]
    assert len(cleaned["segments"]) == 2
    assert cleaned["text"] == "Opening remarks Thank you."
    assert "perfect" not in cleaned["text"]


def test_transcription_sanitizer_preserves_normal_repeated_words():
    result = {
        "text": "That was very very useful.",
        "segments": [
            {
                "start": 1.0,
                "end": 3.0,
                "text": "That was very very useful.",
                "words": [{"word": word} for word in "That was very very useful.".split()],
            }
        ],
    }

    cleaned = local_worker._sanitize_transcription_result(result)

    assert cleaned is result
    assert cleaned["text"] == "That was very very useful."


def test_ollama_inference_claim_returns_api_authored_request(monkeypatch):
    configure(monkeypatch)
    advanced = []
    monkeypatch.setattr(
        local_worker,
        "run_meeting_intelligence_workflow_once",
        lambda: advanced.append(True),
    )

    class FakeInferenceQueue:
        def __init__(self):
            self.claim_count = 0

        def claim_next(self, worker_id, lease_seconds, capabilities=None):
            assert capabilities == {"operations": ["chat_completions"], "models": ["qwen2.5:7b"]}
            self.claim_count += 1
            if self.claim_count == 1:
                return None
            return SimpleNamespace(
                job_id="infer-1",
                provider="ollama",
                operation="chat_completions",
                request={
                    "model": "qwen2.5:7b",
                    "messages": [{"role": "user", "content": "API prompt"}],
                },
                attempt_count=1,
                max_attempts=3,
            )

    monkeypatch.setattr(
        local_worker, "LocalInferenceJobRepository", lambda *args: FakeInferenceQueue()
    )
    client = TestClient(create_app())
    response = client.post(
        "/api/v1/local-worker/claim?queue=ollama_inference",
        headers=HEADERS,
        json={
            "worker_id": "pc-worker",
            "lease_seconds": 300,
            "capabilities": {
                "operations": ["chat_completions"],
                "models": ["qwen2.5:7b"],
            },
        },
    )
    assert response.status_code == 200
    assert response.json()["job"]["request"]["messages"][0]["content"] == "API prompt"
    assert advanced == [True]


def test_ollama_inference_completion_and_lease_renewal_are_api_owned(monkeypatch):
    configure(monkeypatch)
    calls = []

    class FakeInferenceQueue:
        def renew_lease(self, job_id, worker_id, lease_seconds):
            calls.append(("renew", job_id, worker_id, lease_seconds))

        def complete(self, job_id, worker_id, result):
            calls.append(("complete", job_id, worker_id, result))

    monkeypatch.setattr(
        local_worker,
        "LocalInferenceJobRepository",
        lambda *args: FakeInferenceQueue(),
    )
    client = TestClient(create_app())
    heartbeat = client.post(
        "/api/v1/local-worker/heartbeat",
        headers=HEADERS,
        json={"job_type": "ollama_inference", "job_id": "infer-1", "worker_id": "pc-worker"},
    )
    completed = client.post(
        "/api/v1/local-worker/complete",
        headers=HEADERS,
        json={
            "job_type": "ollama_inference",
            "job_id": "infer-1",
            "worker_id": "pc-worker",
            "provider_id": "ollama-local",
            "result": {"response": {"choices": []}},
        },
    )
    assert heartbeat.status_code == completed.status_code == 200
    assert calls[0][0] == "renew" and calls[1][0] == "complete"


def test_ollama_inference_failure_advances_api_owned_workflow(monkeypatch):
    configure(monkeypatch)
    calls = []

    class FakeInferenceQueue:
        def fail(self, job_id, worker_id, error_code, retryable, retry_delay_seconds):
            calls.append(("fail", job_id, worker_id, error_code, retryable, retry_delay_seconds))

    monkeypatch.setattr(
        local_worker, "LocalInferenceJobRepository", lambda *args: FakeInferenceQueue()
    )
    monkeypatch.setattr(
        local_worker,
        "run_meeting_intelligence_workflow_once",
        lambda: calls.append(("advance",)),
    )
    client = TestClient(create_app())

    response = client.post(
        "/api/v1/local-worker/fail",
        headers=HEADERS,
        json={
            "job_type": "ollama_inference",
            "job_id": "infer-2",
            "worker_id": "pc-worker",
            "error_code": "OLLAMA_TIMEOUT",
            "retryable": True,
            "retry_delay_seconds": 10,
        },
    )

    assert response.status_code == 200
    assert calls[0] == ("fail", "infer-2", "pc-worker", "OLLAMA_TIMEOUT", True, 10)
    assert calls[1] == ("advance",)


def test_scheduled_workflow_endpoint_advances_api_work_without_local_agent(monkeypatch):
    configure(monkeypatch)
    monkeypatch.setattr(
        local_worker,
        "get_settings",
        lambda: SimpleNamespace(
            supabase_url="https://project.supabase.co",
            supabase_service_role_key="server-secret",
        ),
    )

    class FakeWorkflowRepository:
        def __init__(self, *args):
            pass

        def validate_worker_token(self, token):
            return token == "valid-cron-token"

    monkeypatch.setattr(
        local_worker, "MeetingIntelligenceWorkflowRepository", FakeWorkflowRepository
    )
    advanced = []
    monkeypatch.setattr(
        local_worker,
        "run_meeting_intelligence_workflow_once",
        lambda: advanced.append(True) or {"advanced": True, "status": "waiting_inference"},
    )

    client = TestClient(create_app())
    response = client.post(
        "/api/v1/local-worker/meeting-intelligence/advance",
        headers={"X-Workflow-Worker-Token": "valid-cron-token"},
        json={"max_steps": 2},
    )

    assert response.status_code == 200
    assert response.json()["steps"] == 1
    assert response.json()["waiting_for_local_agent"] is True
    assert len(advanced) == 1


def test_scheduled_workflow_endpoint_rejects_invalid_cron_token(monkeypatch):
    configure(monkeypatch)
    monkeypatch.setattr(
        local_worker,
        "get_settings",
        lambda: SimpleNamespace(
            supabase_url="https://project.supabase.co",
            supabase_service_role_key="server-secret",
        ),
    )

    class FakeWorkflowRepository:
        def __init__(self, *args):
            pass

        def validate_worker_token(self, token):
            return False

    monkeypatch.setattr(
        local_worker, "MeetingIntelligenceWorkflowRepository", FakeWorkflowRepository
    )
    client = TestClient(create_app())
    response = client.post(
        "/api/v1/local-worker/meeting-intelligence/advance",
        headers={"X-Workflow-Worker-Token": "invalid"},
        json={"max_steps": 1},
    )
    assert response.status_code == 401
