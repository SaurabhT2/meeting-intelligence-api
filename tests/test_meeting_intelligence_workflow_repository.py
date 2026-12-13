import json

import httpx

from app.jobs.meeting_intelligence_workflow_repository import (
    MeetingIntelligenceWorkflowRepository,
)


def test_workflow_repository_persists_claims_and_checkpoints():
    calls = []

    def handler(request):
        body = json.loads(request.content) if request.content else None
        calls.append((request.url.path.rsplit("/", 1)[-1], body))
        if request.url.path.endswith("claim_meeting_intelligence_workflow"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "workflow-1",
                        "notes_job_id": "notes-1",
                        "owner_id": "owner-1",
                        "meeting_id": "meeting-1",
                        "stage": "extract_chunk",
                        "state": {"chunk_index": 0},
                        "current_inference_job_id": None,
                        "attempt_count": 1,
                        "max_attempts": 5,
                    }
                ],
            )
        if request.url.path.endswith("resume_meeting_intelligence_after_inference"):
            return httpx.Response(200, json=[{"id": "workflow-1", "status": "queued"}])
        return httpx.Response(200, json=[{"id": "workflow-1"}])

    client = httpx.Client(
        base_url="https://db.example.com/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repo = MeetingIntelligenceWorkflowRepository("https://db.example.com", "service-role", client)

    assert repo.enqueue("notes-1")["id"] == "workflow-1"
    claimed = repo.claim_next("vercel-api", 120)
    assert claimed is not None
    assert claimed.workflow_id == "workflow-1"
    assert claimed.state == {"chunk_index": 0}
    repo.renew_lease(claimed.workflow_id, "vercel-api", 120)
    repo.wait_for_inference(
        claimed.workflow_id,
        "vercel-api",
        "inference-1",
        "extract_chunk",
        {"chunk_index": 1, "partials": []},
    )
    assert repo.resume_after_inference("inference-1")["status"] == "queued"
    repo.complete(claimed.workflow_id, "vercel-api", {"stage": "completed"})
    repo.fail(claimed.workflow_id, "vercel-api", "MODEL_UNAVAILABLE", True, 45)

    assert [name for name, _ in calls] == [
        "enqueue_meeting_intelligence_workflow",
        "claim_meeting_intelligence_workflow",
        "renew_meeting_intelligence_workflow_lease",
        "wait_meeting_intelligence_for_inference",
        "resume_meeting_intelligence_after_inference",
        "complete_meeting_intelligence_workflow",
        "fail_meeting_intelligence_workflow",
    ]
    assert calls[3][1]["p_inference_job_id"] == "inference-1"
    assert calls[3][1]["p_state"]["chunk_index"] == 1
    assert calls[-1][1]["p_error_code"] == "MODEL_UNAVAILABLE"


def test_workflow_repository_returns_none_when_queue_is_empty():
    client = httpx.Client(
        base_url="https://db.example.com/rest/v1",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[])),
    )
    repo = MeetingIntelligenceWorkflowRepository("https://db.example.com", "service-role", client)
    assert repo.claim_next("vercel-api") is None
    assert repo.resume_after_inference("unknown-inference") is None


def test_workflow_repository_validates_cron_token_with_vault_rpc():
    calls = []

    def handler(request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=True)

    client = httpx.Client(
        base_url="https://db.example.com/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repo = MeetingIntelligenceWorkflowRepository("https://db.example.com", "service-role", client)

    assert repo.validate_worker_token("cron-token") is True
    assert calls == [
        ("/rpc/validate_workflow_worker_token", {"p_token": "cron-token"})
    ]
