from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest

from app.jobs import supabase_repository as repository_module
from app.jobs.supabase_repository import (
    ClaimedJob,
    IdempotencyKeyConflict,
    SupabaseJobRepository,
)
from app.schemas.transcription import (
    TranscriptionCreate,
    TranscriptionJob,
    TranscriptionSource,
    TranscriptionStatus,
)


def test_create_uses_server_credentials_and_returns_job() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            201,
            json=[
                {
                    "id": "job-1",
                    "status": "queued",
                    "source": "web_upload",
                    "created_at": "2026-11-22T10:00:00Z",
                    "updated_at": "2026-11-22T10:00:00Z",
                }
            ],
        )

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository(
        "https://project.supabase.co",
        "server-only-secret",
        client,
    )

    job = repository.create(
        "owner-1",
        TranscriptionCreate(
            filename="meeting.wav",
            content_type="audio/wav",
            source=TranscriptionSource.WEB_UPLOAD,
        ),
    )

    assert job.job_id == "job-1"
    assert job.status == TranscriptionStatus.QUEUED
    assert calls[0].url.path == "/rest/v1/transcription_jobs"
    assert calls[0].headers["apikey"] == "server-only-secret"
    assert calls[0].headers["authorization"] == "Bearer server-only-secret"


def test_get_always_filters_by_owner_and_job_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["id"] == "eq.job-1"
        assert request.url.params["owner_id"] == "eq.owner-1"
        return httpx.Response(200, json=[])

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)

    assert repository.get("owner-1", "job-1") is None


def test_claim_maps_worker_lease_metadata() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/v1/rpc/claim_transcription_job"
        return httpx.Response(
            200,
            json=[
                {
                    "id": "job-2",
                    "owner_id": "owner-1",
                    "status": "processing",
                    "source": "android_upload",
                    "created_at": "2026-11-22T10:00:00Z",
                    "updated_at": "2026-11-22T10:01:00Z",
                    "audio_object_path": "owner-1/job-2.wav",
                    "attempt_count": 1,
                    "max_attempts": 3,
                }
            ],
        )

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)

    claimed = repository.claim_next("worker-1", 300)

    assert claimed is not None
    assert claimed.job.status == TranscriptionStatus.PROCESSING
    assert claimed.audio_object_path == "owner-1/job-2.wav"
    assert claimed.attempt_count == 1
    assert claimed.max_attempts == 3


def test_renew_lease_requires_current_worker_ownership() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "PATCH"
        assert request.url.params["id"] == "eq.job-1"
        assert request.url.params["locked_by"] == "eq.worker-1"
        assert request.url.params["locked_until"].startswith("gt.")
        return httpx.Response(200, json=[{"id": "job-1"}])

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)

    repository.renew_lease("job-1", "worker-1", 300)


def make_claimed_job(attempt_count: int = 1, max_attempts: int = 3) -> ClaimedJob:
    now = datetime.now(UTC)
    return ClaimedJob(
        job=TranscriptionJob(
            job_id="job-terminal",
            status=TranscriptionStatus.PROCESSING,
            source=TranscriptionSource.WEB_UPLOAD,
            created_at=now,
            updated_at=now,
            meeting_id="00000000-0000-4000-8000-000000000001",
        ),
        owner_id="owner-1",
        audio_object_path="owner-1/job-terminal.wav",
        attempt_count=attempt_count,
        max_attempts=max_attempts,
    )


def test_successful_transcription_enqueues_owner_scoped_deduplicated_notification() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/rpc/complete_transcription_job"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "job-terminal",
                        "meeting_id": "00000000-0000-4000-8000-000000000001",
                    }
                ],
            )
        if request.url.path.endswith("/rpc/enqueue_default_meeting_intelligence"):
            body = __import__("json").loads(request.content)
            assert body["p_owner_id"] == "owner-1"
            assert body["p_meeting_id"] == "00000000-0000-4000-8000-000000000001"
            return httpx.Response(
                200,
                json=[{"notes_job_id": "notes-1", "workflow_id": "workflow-1"}],
            )
        assert request.method == "POST"
        assert request.url.path.endswith("/notifications")
        assert request.url.params["on_conflict"] == "owner_id,dedupe_key"
        body = __import__("json").loads(request.content)
        assert body["owner_id"] == "owner-1"
        assert body["notification_type"] == "transcription.succeeded"
        assert body["dedupe_key"] == "transcription:job-terminal:succeeded"
        assert body["payload"]["meeting_id"] == "00000000-0000-4000-8000-000000000001"
        return httpx.Response(201)

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)
    repository.complete(make_claimed_job(), "worker-1", "faster-whisper-local", {"text": "done"})
    assert [call.url.path.rsplit("/", 1)[-1] for call in calls] == [
        "complete_transcription_job",
        "enqueue_default_meeting_intelligence",
        "notifications",
    ]


def test_final_transcription_failure_enqueues_notification_but_retry_does_not() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "PATCH":
            return httpx.Response(200, json=[{"id": "job-terminal"}])
        assert request.url.path.endswith("/notifications")
        body = __import__("json").loads(request.content)
        assert body["notification_type"] == "transcription.failed"
        assert body["payload"]["error_code"] == "AUDIO_DECODE_FAILED"
        return httpx.Response(201)

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)
    repository.fail(
        make_claimed_job(attempt_count=3, max_attempts=3),
        "worker-1",
        "AUDIO_DECODE_FAILED",
        False,
        30,
    )
    assert len(calls) == 2
    calls.clear()
    repository.fail(
        make_claimed_job(attempt_count=1, max_attempts=3),
        "worker-1",
        "AUDIO_DECODE_FAILED",
        True,
        30,
    )
    assert len(calls) == 1
    assert calls[0].method == "PATCH"


def test_notification_insert_failure_does_not_fail_completed_transcription() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if request.url.path.endswith("/rpc/complete_transcription_job"):
            return httpx.Response(200, json=[{"id": "job-terminal"}])
        if request.url.path.endswith("/rpc/enqueue_default_meeting_intelligence"):
            return httpx.Response(200, json=[])
        return httpx.Response(503, json={"message": "notifications unavailable"})

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)
    repository.complete(make_claimed_job(), "worker-1", "faster-whisper-local", {"text": "done"})
    assert calls == 3


def test_opted_in_owner_receives_fcm_push_for_new_terminal_notification(monkeypatch) -> None:
    sent: list[tuple[str, dict[str, str]]] = []

    class FakeNotifier:
        @classmethod
        def from_service_account_json(cls, project_id, service_account_json):
            assert project_id == "firebase-project"
            assert service_account_json == "test-service-account-json"
            return cls()

        def send(self, token, data):
            sent.append((token, data))

        def close(self):
            return None

    monkeypatch.setattr(
        repository_module,
        "get_settings",
        lambda: SimpleNamespace(
            fcm_project_id="firebase-project",
            fcm_service_account_json="test-service-account-json",
        ),
    )
    monkeypatch.setattr(repository_module, "FCMNotifier", FakeNotifier)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/rpc/complete_transcription_job"):
            return httpx.Response(200, json=[{"id": "job-terminal"}])
        if request.url.path.endswith("/rpc/enqueue_default_meeting_intelligence"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/notifications"):
            return httpx.Response(201, json=[{"id": "notification-1"}])
        if request.url.path.endswith("/notification_preferences"):
            assert request.url.params["owner_id"] == "eq.owner-1"
            return httpx.Response(200, json=[{"push_enabled": True}])
        if request.url.path.endswith("/push_subscriptions"):
            assert request.url.params["owner_id"] == "eq.owner-1"
            assert request.url.params["platform"] == "eq.android"
            return httpx.Response(
                200,
                json=[{"endpoint": "https://fcm.googleapis.com/fcm/send/device-token"}],
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)
    repository.complete(make_claimed_job(), "worker-1", "faster-whisper-local", {"text": "done"})

    assert len(sent) == 1
    assert sent[0][0] == "device-token"
    assert sent[0][1]["notification_id"] == "notification-1"
    assert sent[0][1]["notification_type"] == "transcription.succeeded"


def test_list_all_meeting_ids_uses_owner_scoped_bounded_pages():
    requested_offsets = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/rest/v1/meetings"
        assert request.url.params["owner_id"] == "eq.owner-1"
        assert request.url.params["limit"] == "2"
        requested_offsets.append(request.url.params["offset"])
        if request.url.params["offset"] == "0":
            return httpx.Response(200, json=[{"id": "meeting-1"}, {"id": "meeting-2"}])
        return httpx.Response(200, json=[{"id": "meeting-3"}])

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)

    assert repository.list_all_meeting_ids("owner-1", page_size=2) == [
        "meeting-1",
        "meeting-2",
        "meeting-3",
    ]
    assert requested_offsets == ["0", "2"]


def test_list_all_meeting_ids_caps_page_size_at_postgrest_maximum():
    requested_offsets = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.params["owner_id"] == "eq.owner-2"
        assert request.url.params["limit"] == "1000"
        requested_offsets.append(request.url.params["offset"])
        if request.url.params["offset"] == "0":
            return httpx.Response(
                200,
                json=[{"id": f"meeting-{index}"} for index in range(1000)],
            )
        return httpx.Response(200, json=[])

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)

    meeting_ids = repository.list_all_meeting_ids("owner-2", page_size=5000)

    assert len(meeting_ids) == 1000
    assert requested_offsets == ["0", "1000"]


def test_upload_idempotency_key_reuse_with_different_metadata_is_rejected() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(201, json=[])
        assert request.method == "GET"
        assert request.url.params["owner_id"] == "eq.owner-1"
        assert request.url.params["idempotency_key"] == "eq.stable-upload"
        return httpx.Response(
            200,
            json=[
                {
                    "id": "job-existing",
                    "status": "upload_pending",
                    "source": "web_upload",
                    "created_at": "2026-12-01T10:00:00Z",
                    "updated_at": "2026-12-01T10:00:00Z",
                    "filename": "original.wav",
                    "content_type": "audio/wav",
                    "language": "en",
                    "requested_model": "large-v3",
                    "initial_prompt": None,
                    "audio_object_path": "owner-1/original.wav",
                }
            ],
        )

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)

    with pytest.raises(IdempotencyKeyConflict, match="different transcription request"):
        repository.create_upload(
            "owner-1",
            TranscriptionCreate(
                filename="replacement.mp3",
                content_type="audio/mpeg",
                source=TranscriptionSource.WEB_UPLOAD,
                language="en",
                model="large-v3",
            ),
            "owner-1/replacement.mp3",
            idempotency_key="stable-upload",
        )

    assert [call.method for call in calls] == ["POST", "GET"]


def test_complete_persists_word_timestamps_and_optional_probability() -> None:
    segments = [
        {
            "start": 0.0,
            "end": 1.0,
            "text": "Hello world",
            "words": [
                {"word": "Hello", "start": 0.1, "end": 0.4, "probability": 0.98},
                {"word": "world", "start": 0.5, "end": 0.9, "probability": None},
            ],
        }
    ]
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/rpc/complete_transcription_job"):
            body = __import__("json").loads(request.content)
            assert body["p_segments"] == segments
            assert body["p_result"]["segments"] == segments
            return httpx.Response(200, json=[{"id": "job-terminal"}])
        if request.url.path.endswith("/rpc/enqueue_default_meeting_intelligence"):
            return httpx.Response(200, json=[])
        assert request.url.path.endswith("/notifications")
        return httpx.Response(201)

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)

    repository.complete(
        make_claimed_job(),
        "worker-1",
        "faster-whisper-local",
        {"text": "Hello world", "segments": segments},
    )

    assert [call.url.path.rsplit("/", 1)[-1] for call in calls] == [
        "complete_transcription_job",
        "enqueue_default_meeting_intelligence",
        "notifications",
    ]


def test_get_meeting_returns_persisted_word_timestamps_and_confidence() -> None:
    segments = [
        {
            "start": 0.0,
            "end": 1.0,
            "text": "Hello world",
            "words": [
                {"word": "Hello", "start": 0.1, "end": 0.4, "probability": 0.98},
                {"word": "world", "start": 0.5, "end": 0.9, "probability": None},
            ],
        }
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/meetings"):
            assert request.url.params["owner_id"] == "eq.owner-1"
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "00000000-0000-4000-8000-000000000001",
                        "title": "Test meeting",
                        "source": "web",
                        "created_at": "2026-12-07T00:00:00Z",
                    }
                ],
            )
        if request.url.path.endswith("/transcripts"):
            assert request.url.params["owner_id"] == "eq.owner-1"
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "transcript-1",
                        "content": "Hello world",
                        "language": "en",
                        "model": "large-v3",
                        "segments": segments,
                        "speakers": [],
                    }
                ],
            )
        if request.url.path.endswith("/meeting_speaker_labels"):
            return httpx.Response(200, json=[])
        raise AssertionError(f"Unexpected request: {request.url}")

    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository("https://project.supabase.co", "secret", client)

    meeting = repository.get_meeting("owner-1", "00000000-0000-4000-8000-000000000001")

    assert meeting is not None
    assert meeting["segments"] == segments
