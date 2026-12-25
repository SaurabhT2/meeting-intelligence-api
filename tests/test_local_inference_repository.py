import json

import httpx

from app.jobs.local_inference_repository import LocalInferenceJobRepository


def test_local_inference_repository_enqueues_claims_and_completes():
    calls = []

    def handler(request):
        body = json.loads(request.content) if request.content else None
        calls.append((request.url.path, body))
        if request.url.path.endswith("enqueue_local_inference_job"):
            return httpx.Response(200, json=[{"id": "job-1"}])
        if request.url.path.endswith("claim_local_inference_job"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "job-2",
                        "provider": "ollama",
                        "operation": "chat_completions",
                        "request": {"model": "qwen2.5:7b"},
                        "attempt_count": 1,
                        "max_attempts": 3,
                    }
                ],
            )
        return httpx.Response(200, json=[{"id": "job-2"}])

    client = httpx.Client(
        base_url="https://db.example.com/rest/v1", transport=httpx.MockTransport(handler)
    )
    repo = LocalInferenceJobRepository("https://db.example.com", "service-role", client)
    assert (
        repo.enqueue(
            {"model": "qwen2.5:7b"},
            owner_id="11111111-1111-4111-8111-111111111111",
        )
        == "job-1"
    )
    claimed = repo.claim_next(
        "agent-1",
        300,
        capabilities={"operations": ["chat_completions"], "models": ["qwen2.5:7b"]},
    )
    assert claimed and claimed.job_id == "job-2" and claimed.request["model"] == "qwen2.5:7b"
    repo.renew_lease("job-2", "agent-1", 300)
    repo.complete("job-2", "agent-1", {"response": {"choices": []}})
    assert [path.rsplit("/", 1)[-1] for path, _ in calls] == [
        "enqueue_local_inference_job",
        "claim_local_inference_job",
        "renew_local_inference_job_lease",
        "complete_local_inference_job",
    ]
    assert calls[0][1]["p_owner_id"] == "11111111-1111-4111-8111-111111111111"
    assert calls[0][1]["p_required_capabilities"] == {
        "operations": ["chat_completions"],
        "models": ["qwen2.5:7b"],
    }
    assert calls[0][1]["p_priority"] == 100
    assert calls[0][1]["p_source_transcript_id"] is None
    assert calls[1][1]["p_capabilities"] == {
        "operations": ["chat_completions"],
        "models": ["qwen2.5:7b"],
    }
    assert calls[-1][1]["p_result"]["response"]["choices"] == []


def test_identical_requests_get_distinct_keys_unless_retry_key_is_supplied():
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=[{"id": f"job-{len(calls)}"}])

    client = httpx.Client(
        base_url="https://db.example.com/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repo = LocalInferenceJobRepository("https://db.example.com", "service-role", client)
    request = {"model": "qwen2.5:7b", "messages": [{"role": "user", "content": "same"}]}

    repo.enqueue(request, owner_id="11111111-1111-4111-8111-111111111111")
    repo.enqueue(request, owner_id="11111111-1111-4111-8111-111111111111")
    assert calls[0]["p_idempotency_key"] != calls[1]["p_idempotency_key"]

    repo.enqueue(
        request,
        owner_id="11111111-1111-4111-8111-111111111111",
        idempotency_key="workflow-retry-123",
    )
    repo.enqueue(
        request,
        owner_id="11111111-1111-4111-8111-111111111111",
        idempotency_key="workflow-retry-123",
    )
    assert calls[2]["p_idempotency_key"] == calls[3]["p_idempotency_key"] == "workflow-retry-123"



def test_local_inference_job_can_be_bound_to_source_transcript_for_retention():
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=[{"id": "job-linked"}])

    client = httpx.Client(
        base_url="https://db.example.com/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repo = LocalInferenceJobRepository("https://db.example.com", "service-role", client)

    result = repo.enqueue(
        {"model": "qwen2.5:7b"},
        owner_id="11111111-1111-4111-8111-111111111111",
        idempotency_key="translation-1:0",
        source_transcript_id="22222222-2222-4222-8222-222222222222",
    )

    assert result == "job-linked"
    assert calls[0]["p_source_transcript_id"] == "22222222-2222-4222-8222-222222222222"
