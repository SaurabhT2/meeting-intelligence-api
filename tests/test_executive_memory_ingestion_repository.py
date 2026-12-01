import json

import httpx

from app.jobs.executive_memory_repository import ExecutiveMemoryRepository


def test_ingest_meeting_notes_uses_owner_scoped_idempotent_writes() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET" and request.url.path.endswith("/memory_entities"):
            return httpx.Response(200, json=[{"id": "entity-1", "canonical_name": "Launch Plan"}])
        if request.method == "GET" and request.url.path.endswith("/memory_entity_aliases"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/memory_observations"):
            return httpx.Response(201, json=[{"id": "observation-1"}])
        if request.url.path.endswith("/interaction_timeline"):
            return httpx.Response(201, json=[{"id": "timeline-1"}])
        if request.url.path.endswith("/rpc/start_memory_ingestion"):
            return httpx.Response(200, json="run-a")
        if request.url.path.endswith("/rpc/finish_memory_ingestion"):
            return httpx.Response(200, json={"id": "run-a", "status": "succeeded"})
        if request.url.path.endswith("/rpc/ingest_memory_decision"):
            return httpx.Response(200, json={"decision": {"id": "decision-1"}, "inserted": True})
        if request.method == "GET" and request.url.path.endswith("/memory_decisions"):
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    client = httpx.Client(
        base_url="https://supabase.example/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = ExecutiveMemoryRepository(
        "https://supabase.example", "service-role-test-key", client=client
    )
    try:
        result = repository.ingest_meeting_notes(
            owner_id="owner-a",
            meeting_id="meeting-a",
            transcript_id="transcript-a",
            occurred_at="2026-11-29T10:00:00+00:00",
            notes={
                "title": "Account review",
                "executive_summary": "The launch plan was approved.",
                "decisions": [{"text": "Approve the launch plan", "start_seconds": 15}],
            },
            generated_by="qwen2.5:7b",
            artifact_id="artifact-a",
        )
    finally:
        client.close()

    assert result == {
        "observations_considered": 1,
        "observations_inserted": 1,
        "timeline_rows": 1,
        "decisions_considered": 1,
        "decisions_inserted": 1,
        "decision_conflicts_detected": 0,
    }
    (
        start_request,
        entities_request,
        aliases_request,
        observation_request,
        timeline_request,
        decision_request,
        conflict_lookup_request,
        finish_request,
    ) = requests
    assert conflict_lookup_request.url.path.endswith("/memory_decisions")
    assert conflict_lookup_request.url.params["owner_id"] == "eq.owner-a"
    assert observation_request.url.params["on_conflict"] == "owner_id,source_key"
    assert observation_request.headers["Prefer"] == (
        "resolution=ignore-duplicates,return=representation"
    )
    observation_payload = json.loads(observation_request.content)[0]
    assert observation_payload["owner_id"] == "owner-a"
    assert observation_payload["source_meeting_id"] == "meeting-a"
    assert observation_payload["source_transcript_id"] == "transcript-a"
    assert observation_payload["review_state"] == "suggested"
    assert observation_payload["entity_id"] == "entity-1"
    assert entities_request.url.params["owner_id"] == "eq.owner-a"
    assert aliases_request.url.params["owner_id"] == "eq.owner-a"

    assert timeline_request.url.params["on_conflict"] == "meeting_id,owner_id"
    timeline_payload = json.loads(timeline_request.content)
    assert timeline_payload["owner_id"] == "owner-a"
    assert timeline_payload["meeting_id"] == "meeting-a"
    assert timeline_payload["summary"] == "The launch plan was approved."
    assert timeline_payload["metadata"]["artifact_id"] == "artifact-a"

    assert decision_request.url.path.endswith("/rpc/ingest_memory_decision")
    decision_payload = json.loads(decision_request.content)
    assert decision_payload["p_owner_id"] == "owner-a"
    assert decision_payload["p_source_meeting_id"] == "meeting-a"
    assert decision_payload["p_source_transcript_id"] == "transcript-a"
    assert decision_payload["p_title"] == "Approve the launch plan"
    assert start_request.url.path.endswith("/rpc/start_memory_ingestion")
    start_payload = json.loads(start_request.content)
    assert start_payload["p_owner_id"] == "owner-a"
    assert start_payload["p_artifact_id"] == "artifact-a"
    assert finish_request.url.path.endswith("/rpc/finish_memory_ingestion")
    finish_payload = json.loads(finish_request.content)
    assert finish_payload["p_run_id"] == "run-a"
    assert finish_payload["p_status"] == "succeeded"
    assert finish_payload["p_decisions_inserted"] == 1


def test_entity_candidate_matching_leaves_ambiguous_matches_unlinked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/memory_entities"):
            return httpx.Response(
                200,
                json=[
                    {"id": "entity-a", "canonical_name": "Launch Plan"},
                    {"id": "entity-b", "canonical_name": "Launch Plan 2"},
                ],
            )
        if request.url.path.endswith("/memory_entity_aliases"):
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    client = httpx.Client(
        base_url="https://supabase.example/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = ExecutiveMemoryRepository(
        "https://supabase.example", "service-role-test-key", client=client
    )
    observations = [{"content": "The Launch Plan 2 was approved."}]
    try:
        repository._suggest_observation_entities("owner-a", observations)
    finally:
        client.close()

    assert "entity_id" not in observations[0]
