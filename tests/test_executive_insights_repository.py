import json

import httpx
import pytest

from app.jobs.executive_insights_repository import (
    EscalationStateConflict,
    ExecutiveInsightsRepository,
    InvalidPriorityTransition,
    PriorityStatusConflict,
)
from app.jobs.executive_memory_repository import ExecutiveMemoryRepository
from app.services.meeting_memory_ingestion import MeetingMemoryIngestionService


def make_insights(handler) -> tuple[ExecutiveInsightsRepository, httpx.Client]:
    client = httpx.Client(
        base_url="https://supabase.example/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    return ExecutiveInsightsRepository("https://supabase.example", "service-key", client), client


def test_every_read_is_owner_scoped() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    repository, client = make_insights(handler)
    try:
        repository.list_decision_conflicts("owner-a", "open", 5)
        repository.list_priorities("owner-a", "active", 5)
        repository.get_priority("owner-a", "p1")
        repository.list_priority_events("owner-a", "p1")
        repository.list_escalations("owner-a", "suggested", 5)
        repository.list_risk_observations("owner-a")
        repository.list_risk_reviews("owner-a", 5)
    finally:
        client.close()
    assert len(requests) == 7
    assert all(r.url.params["owner_id"] == "eq.owner-a" for r in requests)
    assert all(r.headers["apikey"] == "service-key" for r in requests)


def test_conflict_storage_ignores_duplicates_so_reviews_survive_redetection() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json=[])

    repository, client = make_insights(handler)
    candidate = {
        "decision_a_id": "a",
        "decision_b_id": "b",
        "conflict_type": "antonym",
        "similarity": 1.0,
        "reasons": ["x"],
    }
    try:
        assert repository.store_decision_conflicts("owner-a", [candidate]) == []
        assert repository.store_decision_conflicts("owner-a", []) == []
    finally:
        client.close()
    assert len(seen) == 1  # no request for an empty batch
    request = seen[0]
    assert request.url.params["on_conflict"] == "owner_id,decision_a_id,decision_b_id"
    assert "ignore-duplicates" in request.headers["Prefer"]
    assert json.loads(request.content)[0]["owner_id"] == "owner-a"


def test_review_decision_conflict_updates_only_owners_row() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"id": "c1", "review_state": "dismissed"}])

    repository, client = make_insights(handler)
    try:
        row = repository.review_decision_conflict("owner-a", "c1", "dismissed")
    finally:
        client.close()
    assert row["review_state"] == "dismissed"
    request = seen[0]
    assert request.method == "PATCH"
    assert request.url.params["owner_id"] == "eq.owner-a"
    assert request.url.params["id"] == "eq.c1"
    body = json.loads(request.content)
    assert body["review_state"] == "dismissed"
    assert body["reviewed_at"]


def test_scan_stores_conflicts_between_active_decisions() -> None:
    posted: list[list[dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.params["status"] == "in.(proposed,accepted,implemented)"
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "b",
                        "title": "Approve the Pune office expansion",
                        "status": "proposed",
                        "decision_text": "Approve the Pune office expansion",
                    },
                    {
                        "id": "a",
                        "title": "Reject the Pune office expansion",
                        "status": "accepted",
                        "decision_text": "Reject the Pune office expansion",
                    },
                ],
            )
        posted.append(json.loads(request.content))
        return httpx.Response(201, json=posted[-1])

    repository, client = make_insights(handler)
    try:
        assert repository.scan_decision_conflicts("owner-a") == 1
    finally:
        client.close()
    assert (posted[0][0]["decision_a_id"], posted[0][0]["decision_b_id"]) == ("a", "b")


def test_create_priority_uses_atomic_rpc_with_owner() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "p1", "status": "proposed"})

    repository, client = make_insights(handler)
    try:
        row = repository.create_priority(
            "owner-a", {"title": "Ship v2", "description": None, "target_date": "2027-01-31"}
        )
    finally:
        client.close()
    assert row["id"] == "p1"
    assert seen[0].url.path.endswith("/rpc/create_memory_priority")
    body = json.loads(seen[0].content)
    assert body["p_owner_id"] == "owner-a"
    assert body["p_target_date"] == "2027-01-31"


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("PT409", PriorityStatusConflict),
        ("40001", PriorityStatusConflict),
        ("22023", InvalidPriorityTransition),
    ],
)
def test_priority_transition_maps_database_errors(code, expected) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409 if code in ("PT409", "40001") else 400, json={"code": code})

    repository, client = make_insights(handler)
    try:
        with pytest.raises(expected):
            repository.transition_priority("owner-a", "p1", "active", "paused", None)
    finally:
        client.close()


def test_priority_transition_returns_none_for_unknown_priority() -> None:
    repository, client = make_insights(lambda request: httpx.Response(200, json=None))
    try:
        assert repository.transition_priority("owner-a", "p1", "active", "paused", None) is None
    finally:
        client.close()


def test_risk_review_list_is_owner_scoped_and_bounded() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"source_key": "k", "state": "dismissed"}])

    repository, client = make_insights(handler)
    try:
        rows = repository.list_risk_reviews("owner-a", 600)
    finally:
        client.close()
    assert rows[0]["state"] == "dismissed"
    assert seen[0].url.path.endswith("/memory_risk_reviews")
    assert seen[0].url.params["owner_id"] == "eq.owner-a"
    assert seen[0].url.params["limit"] == "500"


def test_risk_review_upsert_is_idempotent_on_owner_and_source_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"source_key": "k", "state": "dismissed"}])

    repository, client = make_insights(handler)
    try:
        row = repository.upsert_risk_review(
            "owner-a", "k", "overdue_commitment", "dismissed", "reviewed"
        )
    finally:
        client.close()
    assert row["state"] == "dismissed"
    request = seen[0]
    assert request.method == "POST"
    assert request.url.params["on_conflict"] == "owner_id,source_key"
    assert "merge-duplicates" in request.headers["Prefer"]
    payload = json.loads(request.content)
    assert payload["owner_id"] == "owner-a"
    assert payload["source_key"] == "k"


def test_escalation_storage_never_overwrites_existing_rows() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json=[])

    repository, client = make_insights(handler)
    try:
        repository.store_escalations("owner-a", [{"source_key": "k", "title": "t"}])
    finally:
        client.close()
    assert seen[0].url.params["on_conflict"] == "owner_id,source_key"
    assert "ignore-duplicates" in seen[0].headers["Prefer"]
    assert "merge-duplicates" not in seen[0].headers["Prefer"]


@pytest.mark.parametrize(
    ("target", "allowed_prior"),
    [
        ("accepted", "suggested"),
        ("dismissed", "suggested,accepted"),
        ("resolved", "accepted"),
    ],
)
def test_escalation_state_update_is_guarded_by_prior_state(target, allowed_prior) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"id": "e1", "state": target}])

    repository, client = make_insights(handler)
    try:
        row = repository.update_escalation_state("owner-a", "e1", target, "note")
    finally:
        client.close()
    assert row["state"] == target
    assert seen[0].url.params["state"] == f"in.({allowed_prior})"
    assert seen[0].url.params["owner_id"] == "eq.owner-a"


def test_escalation_state_update_distinguishes_conflict_from_missing() -> None:
    def make(existing: list[dict]):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=[] if request.method == "PATCH" else existing)

        return handler

    repository, client = make_insights(make([{"id": "e1"}]))
    try:
        with pytest.raises(EscalationStateConflict):
            repository.update_escalation_state("owner-a", "e1", "resolved", None)
    finally:
        client.close()

    repository, client = make_insights(make([]))
    try:
        assert repository.update_escalation_state("owner-a", "missing", "dismissed", None) is None
    finally:
        client.close()


# ----------------------------------------------------------------- ingestion integration


def make_memory(handler) -> tuple[ExecutiveMemoryRepository, httpx.Client]:
    client = httpx.Client(
        base_url="https://supabase.example/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    return ExecutiveMemoryRepository("https://supabase.example", "service-key", client), client


def test_ingestion_stores_conflict_candidates_for_new_decisions() -> None:
    stored: list[httpx.Request] = []
    new_decision = {
        "id": "zzz-new",
        "title": "Approve the Pune office expansion",
        "decision_text": "Approve the Pune office expansion",
        "status": "proposed",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/memory_decision_conflicts"):
            stored.append(request)
            return httpx.Response(201, json=json.loads(request.content))
        if request.method == "GET" and path.endswith("/memory_decisions"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "aaa-old",
                        "title": "Reject the Pune office expansion",
                        "decision_text": "Reject the Pune office expansion",
                        "status": "accepted",
                    },
                    new_decision,
                ],
            )
        if path.endswith("/rpc/ingest_memory_decision"):
            return httpx.Response(200, json={"decision": new_decision, "inserted": True})
        if path.endswith("/interaction_timeline"):
            return httpx.Response(201, json=[{"id": "t"}])
        if path.endswith("/memory_observations"):
            return httpx.Response(201, json=[])
        return httpx.Response(200, json=[])

    repository, client = make_memory(handler)
    try:
        result = repository._ingest_meeting_notes(
            "owner-a",
            "meeting-a",
            None,
            None,
            {
                "executive_summary": "s",
                "decisions": [{"text": "Approve the Pune office expansion"}],
            },
            "model",
        )
    finally:
        client.close()
    assert result["decision_conflicts_detected"] == 1
    payload = json.loads(stored[0].content)[0]
    assert payload["owner_id"] == "owner-a"
    assert (payload["decision_a_id"], payload["decision_b_id"]) == ("aaa-old", "zzz-new")
    assert payload["conflict_type"] == "antonym"
    assert "ignore-duplicates" in stored[0].headers["Prefer"]


def test_conflict_detection_failure_does_not_fail_ingestion() -> None:
    new_decision = {"id": "d1", "title": "T", "decision_text": "T", "status": "proposed"}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/memory_decisions"):
            return httpx.Response(500, json={"message": "boom"})
        if path.endswith("/rpc/ingest_memory_decision"):
            return httpx.Response(200, json={"decision": new_decision, "inserted": True})
        if path.endswith("/interaction_timeline"):
            return httpx.Response(201, json=[{"id": "t"}])
        return httpx.Response(200, json=[])

    repository, client = make_memory(handler)
    try:
        result = repository._ingest_meeting_notes(
            "owner-a",
            "m",
            None,
            None,
            {"executive_summary": "s", "decisions": [{"text": "T"}]},
            "x",
        )
    finally:
        client.close()
    assert result["decisions_inserted"] == 1
    assert result["decision_conflicts_detected"] == 0


# ----------------------------------------------------------------- risk observations


def test_risk_and_blocker_sections_become_reviewable_risk_observations() -> None:
    notes = {
        "sections": [
            {
                "key": "risks_blockers",
                "heading": "Risks and blockers",
                "items": [
                    {"text": "Vendor delivery may slip", "start_seconds": 42},
                    {"text": "   "},
                    {"text": "Negative offset ignored", "start_seconds": -1},
                ],
            },
            {"key": "next_steps", "heading": "Next steps", "items": [{"text": "Ship it"}]},
        ]
    }
    service = MeetingMemoryIngestionService()
    observations = service.build_observations("m1", "t1", notes, "model")
    assert len(observations) == 1
    risk = observations[0]
    assert risk["observation_type"] == "risk"
    assert risk["review_state"] == "suggested"
    assert risk["evidence_start_seconds"] == 42.0
    assert risk["source_meeting_id"] == "m1"
    # Deterministic key makes retries idempotent.
    again = service.build_observations("m1", "t1", notes, "model")
    assert again[0]["source_key"] == risk["source_key"]
