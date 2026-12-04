import httpx

from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.transcription import (
    TranscriptionCreate,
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
