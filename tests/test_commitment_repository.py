import json

import httpx

from app.jobs.commitment_repository import CommitmentRepository


def _repository(responder):
    client = httpx.Client(
        base_url="https://example.supabase.co/rest/v1",
        transport=httpx.MockTransport(responder),
    )
    return CommitmentRepository("https://example.supabase.co", "service-role-test", client)


def test_ingest_action_items_uses_atomic_owner_scoped_rpc():
    calls = []

    def responder(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"created": True, "commitment": {"id": "commitment-1"}},
            request=request,
        )

    repository = _repository(responder)
    result = repository.ingest_action_items(
        owner_id="owner-1",
        meeting_id="meeting-1",
        transcript_id="transcript-1",
        artifact_id="artifact-1",
        notes={
            "action_items": [
                {
                    "text": "Send the revised proposal",
                    "owner": "Alex",
                    "due_date": "2026-12-05",
                    "start_seconds": 12.5,
                }
            ]
        },
    )

    assert result == {"action_items_considered": 1, "commitments_created": 1}
    assert len(calls) == 1
    assert calls[0].url.path.endswith("/rpc/ingest_memory_commitment")
    payload = json.loads(calls[0].content)
    assert payload["p_owner_id"] == "owner-1"
    assert payload["p_meeting_id"] == "meeting-1"
    assert payload["p_transcript_id"] == "transcript-1"
    assert payload["p_artifact_id"] == "artifact-1"
    assert payload["p_due_date"] == "2026-12-05"
    assert payload["p_description"] == "Send the revised proposal"


def test_ingest_action_items_counts_existing_source_key_as_duplicate():
    calls = []

    def responder(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"created": False, "commitment": {"id": "commitment-1"}},
            request=request,
        )

    repository = _repository(responder)
    result = repository.ingest_action_items(
        owner_id="owner-1",
        meeting_id="meeting-1",
        transcript_id=None,
        artifact_id=None,
        notes={"action_items": [{"text": "Prepare the weekly report"}]},
    )

    assert result == {"action_items_considered": 1, "commitments_created": 0}
    assert len(calls) == 1
    assert calls[0].url.path.endswith("/rpc/ingest_memory_commitment")


def test_carry_forward_calls_atomic_owner_scoped_rpc():
    captured = {}

    def responder(request):
        captured["url"] = str(request.url)
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"id": "commitment-1", "owner_id": "owner-1"},
            request=request,
        )

    repository = _repository(responder)
    result = repository.carry_forward(
        owner_id="owner-1",
        commitment_id="commitment-1",
        meeting_id="meeting-2",
        due_date="2026-12-10",
        update_due_date=True,
    )

    assert result["id"] == "commitment-1"
    assert captured["url"].endswith("/rpc/carry_forward_memory_commitment")
    assert captured["payload"]["p_owner_id"] == "owner-1"
    assert captured["payload"]["p_to_meeting_id"] == "meeting-2"
    assert captured["payload"]["p_due_date"] == "2026-12-10"
    assert captured["payload"]["p_set_due_date"] is True
