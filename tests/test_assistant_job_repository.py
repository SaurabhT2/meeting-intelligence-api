import json

import httpx

from app.jobs.assistant_job_repository import MeetingAssistantJobRepository


def test_enqueue_persists_owner_scope_and_meeting_ids():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.path.endswith("/rpc/enqueue_meeting_assistant_job")
        payload = json.loads(request.content)
        assert payload["p_owner_id"] == "owner-1"
        assert payload["p_meeting_ids"] == ["meeting-1", "meeting-2"]
        assert payload["p_question"] == "What did we decide?"
        return httpx.Response(200, json=[{"id": "job-1", "status": "queued"}])

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)
    result = repository.enqueue("owner-1", ["meeting-1", "meeting-2"], "What did we decide?")
    assert result["id"] == "job-1"
    assert len(calls) == 1


def test_enqueue_full_library_uses_owner_validated_rpc():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path.endswith("/rpc/enqueue_meeting_assistant_full_library_job")
        payload = json.loads(request.content)
        assert payload["p_owner_id"] == "owner-6"
        assert payload["p_meeting_ids"] == [f"meeting-{index}" for index in range(1, 251)]
        assert payload["p_question"] == "Find the latest release decision"
        return httpx.Response(200, json=[{"id": "full-library-job", "status": "queued"}])

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)
    result = repository.enqueue_full_library(
        "owner-6",
        [f"meeting-{index}" for index in range(1, 251)],
        "Find the latest release decision",
    )
    assert result["id"] == "full-library-job"


def test_job_status_is_scoped_to_owner():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.params["owner_id"] == "eq.owner-2"
        assert request.url.params["id"] == "eq.job-2"
        assert "operation" in request.url.params["select"]
        return httpx.Response(
            200, json=[{"id": "job-2", "operation": "ask", "status": "succeeded"}]
        )

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)
    assert repository.get("owner-2", "job-2")["status"] == "succeeded"
    assert repository.get("owner-2", "job-2")["operation"] == "ask"


def test_vector_chunk_search_is_owner_and_meeting_scoped():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert request.url.path.endswith("/rpc/search_meeting_assistant_chunks")
        assert payload["p_owner_id"] == "owner-3"
        assert payload["p_meeting_ids"] == ["meeting-3"]
        assert payload["p_embedding_model"] == "nomic-embed-text"
        assert payload["p_embedding"].startswith("[0.1")
        return httpx.Response(
            200,
            json=[
                {
                    "evidence_id": "meeting-3:0",
                    "meeting_id": "meeting-3",
                    "chunk_index": 0,
                    "title": "Decision",
                    "start_seconds": 1.0,
                    "end_seconds": 2.0,
                    "similarity": 0.91,
                }
            ],
        )

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)
    results = repository.search_chunks("owner-3", [0.1] * 768, "nomic-embed-text", ["meeting-3"])

    assert results[0]["evidence_id"] == "meeting-3:0"
    assert "text" not in results[0]
    assert results[0]["similarity"] == 0.91


def test_vector_chunk_upsert_sends_hashes_and_embedding():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert request.url.path.endswith("/rpc/upsert_meeting_assistant_chunks")
        assert payload["p_owner_id"] == "owner-4"
        assert payload["p_meeting_id"] == "meeting-4"
        assert payload["p_chunk_count"] == 1
        assert payload["p_chunks"][0]["content_hash"] == "hash-1"
        assert "content" not in payload["p_chunks"][0]
        assert len(payload["p_chunks"][0]["embedding"]) == 768
        return httpx.Response(200, json=1)

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)
    repository.upsert_chunks(
        "owner-4",
        "meeting-4",
        "nomic-embed-text",
        [
            {
                "chunk_index": 0,
                "title": "Review",
                "text": "Approved for release.",
                "content_hash": "hash-1",
                "start_seconds": 10.0,
                "end_seconds": 12.0,
                "embedding": [0.1] * 768,
            }
        ],
        1,
    )


def test_claim_next_is_worker_wide_and_returns_tenant_owner():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert request.url.path.endswith("/rpc/claim_meeting_assistant_job")
        assert payload == {"p_worker_id": "worker-global", "p_lease_seconds": 300}
        return httpx.Response(
            200,
            json=[
                {
                    "id": "job-5",
                    "owner_id": "tenant-5",
                    "meeting_ids": ["meeting-5"],
                    "question": "What was decided?",
                    "requested_model": None,
                    "attempt_count": 1,
                    "max_attempts": 3,
                }
            ],
        )

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)
    claimed = repository.claim_next("worker-global", 300)

    assert claimed is not None
    assert claimed.owner_id == "tenant-5"
    assert claimed.meeting_ids == ["meeting-5"]


def test_foreign_owner_cannot_retrieve_an_assistant_job():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path.endswith("/meeting_assistant_jobs")
        assert request.url.params["id"] == "eq.job-owned-by-owner-1"
        assert request.url.params["owner_id"] == "eq.owner-2"
        return httpx.Response(200, json=[])

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)

    assert repository.get("owner-2", "job-owned-by-owner-1") is None


def test_foreign_owner_vector_search_returns_no_chunks():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path.endswith("/rpc/search_meeting_assistant_chunks")
        payload = json.loads(request.content)
        assert payload["p_owner_id"] == "owner-2"
        assert payload["p_meeting_ids"] == ["meeting-owned-by-owner-1"]
        return httpx.Response(200, json=[])

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)

    assert (
        repository.search_chunks(
            "owner-2", [0.1] * 768, "nomic-embed-text", ["meeting-owned-by-owner-1"]
        )
        == []
    )


def test_vector_chunk_search_supports_owner_wide_scope():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["p_owner_id"] == "owner-7"
        assert payload["p_meeting_ids"] is None
        return httpx.Response(200, json=[])

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)
    assert repository.search_chunks("owner-7", [0.1] * 768, "nomic-embed-text", None) == []


def test_advance_inference_uses_compare_and_swap_checkpoint():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert request.url.path.endswith("/rpc/advance_meeting_assistant_inference")
        assert payload == {
            "p_job_id": "job-8",
            "p_owner_id": "owner-8",
            "p_previous_inference_job_id": "embedding-job-8",
            "p_next_inference_job_id": "answer-job-8",
            "p_workflow_state": {"stage": "answer_generation", "evidence": []},
        }
        return httpx.Response(200, json=[{"id": "job-8", "status": "waiting_inference"}])

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = MeetingAssistantJobRepository("https://supabase.local", "service-role", client)
    result = repository.advance_inference(
        "job-8",
        "owner-8",
        "embedding-job-8",
        "answer-job-8",
        {"stage": "answer_generation", "evidence": []},
    )
    assert result["status"] == "waiting_inference"
