import json

import httpx

from app.jobs.executive_memory_repository import ExecutiveMemoryRepository


def make_repository(handler) -> tuple[ExecutiveMemoryRepository, httpx.Client]:
    client = httpx.Client(
        base_url="https://supabase.example/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = ExecutiveMemoryRepository(
        "https://supabase.example", "service-role-test-key", client=client
    )
    return repository, client


def test_list_entities_always_filters_by_owner() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    repository, client = make_repository(handler)
    try:
        assert repository.list_entities("owner-a", "person", 7) == []
    finally:
        client.close()

    request = requests[0]
    assert request.url.path == "/rest/v1/memory_entities"
    assert request.url.params["owner_id"] == "eq.owner-a"
    assert request.url.params["entity_type"] == "eq.person"
    assert request.url.params["limit"] == "7"
    assert request.headers["apikey"] == "service-role-test-key"


def test_create_entity_uses_authenticated_owner_and_returns_representation() -> None:
    requests: list[httpx.Request] = []
    expected = {
        "id": "00000000-0000-0000-0000-000000000010",
        "owner_id": "owner-a",
        "entity_type": "project",
        "canonical_name": "Project North",
        "attributes": {},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(201, json=[expected])

    repository, client = make_repository(handler)
    try:
        result = repository.create_entity("owner-a", "project", " Project North ", {})
    finally:
        client.close()

    assert result == expected
    assert json.loads(requests[0].content)["owner_id"] == "owner-a"
    assert json.loads(requests[0].content)["canonical_name"] == "Project North"
    assert requests[0].headers["Prefer"] == "return=representation"


def test_review_observation_filters_by_owner_and_preserves_source_record() -> None:
    requests: list[httpx.Request] = []
    expected = {
        "id": "00000000-0000-0000-0000-000000000020",
        "owner_id": "owner-a",
        "review_state": "confirmed",
        "content": "The customer approved the revised launch date.",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[expected])

    repository, client = make_repository(handler)
    try:
        result = repository.review_observation("owner-a", expected["id"], "confirmed", None)
    finally:
        client.close()

    assert result == expected
    assert requests[0].url.params["id"] == f"eq.{expected['id']}"
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert "content" not in json.loads(requests[0].content)


def test_confirmed_observation_links_its_timeline_to_selected_entity() -> None:
    requests: list[httpx.Request] = []
    observation = {
        "id": "observation-1",
        "owner_id": "owner-a",
        "source_meeting_id": "meeting-a",
        "entity_id": "entity-a",
        "review_state": "confirmed",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "PATCH" and request.url.path.endswith("/memory_observations"):
            return httpx.Response(200, json=[observation])
        if request.method == "GET" and request.url.path.endswith("/interaction_timeline"):
            return httpx.Response(200, json=[{"id": "timeline-a"}])
        if request.method == "POST" and request.url.path.endswith("/interaction_timeline_entities"):
            return httpx.Response(201)
        return httpx.Response(404)

    repository, client = make_repository(handler)
    try:
        result = repository.review_observation(
            "owner-a",
            "observation-1",
            "confirmed",
            None,
            "entity-a",
        )
    finally:
        client.close()

    assert result == observation
    assert len(requests) == 3
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert json.loads(requests[0].content)["entity_id"] == "entity-a"
    assert requests[1].url.params["meeting_id"] == "eq.meeting-a"
    assert requests[2].url.path.endswith("/interaction_timeline_entities")
    assert json.loads(requests[2].content) == {
        "owner_id": "owner-a",
        "timeline_id": "timeline-a",
        "entity_id": "entity-a",
    }


def test_memory_search_uses_owner_filters_for_all_evidence_sources() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    repository, client = make_repository(handler)
    try:
        result = repository.search_memory("owner-a", "launch plan", 10)
    finally:
        client.close()

    assert result == {
        "entities": [],
        "aliases": [],
        "observations": [],
        "decisions": [],
        "timeline": [],
    }
    assert len(requests) == 5
    assert all(request.url.params["owner_id"] == "eq.owner-a" for request in requests)
    assert requests[0].url.params["or"] == (
        "(canonical_name.ilike.*launch*,canonical_name.ilike.*plan*)"
    )
    assert requests[1].url.params["or"] == "(alias.ilike.*launch*,alias.ilike.*plan*)"
    assert requests[2].url.params["or"] == "(content.ilike.*launch*,content.ilike.*plan*)"

    assert requests[2].url.params["review_state"] == "in.(confirmed,corrected)"
    assert requests[3].url.params["or"] == (
        "(title.ilike.*launch*,decision_text.ilike.*launch*,"
        "title.ilike.*plan*,decision_text.ilike.*plan*)"
    )
    assert requests[4].url.params["or"] == "(summary.ilike.*launch*,summary.ilike.*plan*)"



def test_memory_search_removes_postgrest_filter_operators_from_query() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    repository, client = make_repository(handler)
    try:
        repository.search_memory("owner-a", "launch*,status.eq.open", 5)
    finally:
        client.close()

    assert requests[0].url.params["or"] == (
        "(canonical_name.ilike.*launch*,canonical_name.ilike.*status*,"
        "canonical_name.ilike.*open*)"
    )


def test_decision_link_queries_are_owner_scoped() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    repository, client = make_repository(handler)
    try:
        assert repository.list_decision_links("owner-a", 12) == []
    finally:
        client.close()

    assert requests[0].url.path.endswith("/memory_decision_links")
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[0].url.params["limit"] == "12"


def test_supersede_decision_calls_atomic_owner_scoped_rpc() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"link_id": "link-a"})

    repository, client = make_repository(handler)
    try:
        result = repository.supersede_decision(
            "owner-a", "newer-a", "previous-a", 3, "Approved revised direction."
        )
    finally:
        client.close()

    assert result == {"link_id": "link-a"}
    assert requests[0].url.path.endswith("/rpc/supersede_memory_decision")
    assert json.loads(requests[0].content) == {
        "p_owner_id": "owner-a",
        "p_newer_decision_id": "newer-a",
        "p_superseded_decision_id": "previous-a",
        "p_expected_revision": 3,
        "p_change_note": "Approved revised direction.",
    }


def test_failed_memory_ingestion_can_retry_from_original_artifact() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET" and request.url.path.endswith("/memory_ingestion_runs"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "run-failed",
                        "owner_id": "owner-a",
                        "meeting_id": "meeting-a",
                        "artifact_id": "artifact-a",
                        "transcript_id": "transcript-a",
                        "occurred_at": "2026-11-29T09:00:00Z",
                        "generated_by": "test-model",
                        "status": "failed",
                    }
                ],
            )
        if request.method == "GET" and request.url.path.endswith("/memory_entities"):
            return httpx.Response(200, json=[])
        if request.method == "GET" and request.url.path.endswith("/memory_entity_aliases"):
            return httpx.Response(200, json=[])
        if request.method == "GET" and request.url.path.endswith("/meeting_artifacts"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "artifact-a",
                        "meeting_id": "meeting-a",
                        "owner_id": "owner-a",
                        "generated_by": "test-model",
                        "content": {"notes": {"decisions": [{"text": "Retry the decision"}]}},
                    }
                ],
            )
        if request.url.path.endswith("/rpc/start_memory_ingestion"):
            return httpx.Response(200, json="run-retry")
        if request.url.path.endswith("/memory_observations"):
            return httpx.Response(201, json=[{"id": "observation-retry"}])
        if request.url.path.endswith("/interaction_timeline"):
            return httpx.Response(201, json=[{"id": "timeline-retry"}])
        if request.url.path.endswith("/rpc/ingest_memory_decision"):
            return httpx.Response(
                200, json={"decision": {"id": "decision-retry"}, "inserted": True}
            )
        if request.url.path.endswith("/rpc/finish_memory_ingestion"):
            return httpx.Response(200, json={"id": "run-retry", "status": "succeeded"})
        return httpx.Response(404)

    repository, client = make_repository(handler)
    try:
        result = repository.retry_memory_ingestion("owner-a", "run-failed")
    finally:
        client.close()

    assert result["decisions_considered"] == 1
    assert result["decisions_inserted"] == 1
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[1].url.params["owner_id"] == "eq.owner-a"
    assert requests[-1].url.path.endswith("/rpc/finish_memory_ingestion")


def test_alias_listing_is_owner_scoped() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    repository, client = make_repository(handler)
    try:
        assert repository.list_all_aliases("owner-a", 17) == []
    finally:
        client.close()

    assert requests[0].url.path.endswith("/memory_entity_aliases")
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[0].url.params["limit"] == "17"


def test_memory_export_pages_each_collection_with_owner_filter() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    repository, client = make_repository(handler)
    try:
        result = repository.export_memory("owner-a")
    finally:
        client.close()

    assert set(result) == {
        "entities",
        "aliases",
        "relationships",
        "observations",
        "timeline",
        "timeline_entity_links",
        "decisions",
        "decision_revisions",
        "decision_links",
        "decision_conflicts",
        "priorities",
        "priority_events",
        "escalations",
        "ingestion_runs",
    }
    assert all(value == [] for value in result.values())
    assert len(requests) == 14
    assert all(request.url.params["owner_id"] == "eq.owner-a" for request in requests)
    assert all(request.url.params["limit"] == "1000" for request in requests)


def test_memory_record_deletions_are_owner_scoped() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[{"id": request.url.params["id"][4:]}])

    repository, client = make_repository(handler)
    try:
        assert repository.delete_observation("owner-a", "observation-a") is True
        assert repository.delete_decision("owner-a", "decision-a") is True
    finally:
        client.close()

    assert [request.method for request in requests] == ["DELETE", "DELETE"]
    assert requests[0].url.path.endswith("/memory_observations")
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[1].url.path.endswith("/memory_decisions")
    assert requests[1].url.params["owner_id"] == "eq.owner-a"
    assert all(request.headers["Prefer"] == "return=representation" for request in requests)


def test_append_decision_revision_passes_entity_association_to_rpc() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"id": "decision-a", "current_revision": 2})

    repository, client = make_repository(handler)
    try:
        result = repository.append_decision_revision(
            "owner-a",
            "decision-a",
            {
                "expected_revision": 1,
                "entity_id": "entity-a",
                "change_note": "Associate with the account.",
            },
        )
    finally:
        client.close()

    assert result["current_revision"] == 2
    assert requests[0].url.path.endswith("/rpc/append_memory_decision_revision")
    payload = json.loads(requests[0].content)
    assert payload["p_owner_id"] == "owner-a"
    assert payload["p_entity_id"] == "entity-a"


def test_observation_entity_suggestion_requires_a_unique_exact_name_or_alias_match() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/memory_entities"):
            return httpx.Response(
                200,
                json=[
                    {"id": "entity-acme", "canonical_name": "Acme Corporation"},
                    {"id": "entity-beta", "canonical_name": "Beta Project"},
                ],
            )
        if request.url.path.endswith("/memory_entity_aliases"):
            return httpx.Response(
                200,
                json=[{"entity_id": "entity-acme", "alias": "ACME"}],
            )
        return httpx.Response(404)

    repository, client = make_repository(handler)
    observations = [
        {"content": "ACME approved the pilot."},
        {"content": "Beta Project will start next week."},
        {"content": "Acme Corporation and Beta Project need a joint review."},
        {"content": "AcmeCo should not be assumed from an incomplete AcmeCo mention."},
    ]
    try:
        repository._suggest_observation_entities("owner-a", observations)
    finally:
        client.close()

    assert observations[0]["entity_id"] == "entity-acme"
    assert observations[1]["entity_id"] == "entity-beta"
    assert "entity_id" not in observations[2]
    assert "entity_id" not in observations[3]
    assert len(requests) == 2
    assert all(request.url.params["owner_id"] == "eq.owner-a" for request in requests)


def test_observation_review_can_clear_a_suggested_entity_link() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[{"id": "observation-a", "entity_id": None, "review_state": "confirmed"}],
        )

    repository, client = make_repository(handler)
    try:
        result = repository.review_observation(
            "owner-a",
            "observation-a",
            "confirmed",
            None,
            clear_entity=True,
        )
    finally:
        client.close()

    assert result is not None
    assert json.loads(requests[0].content)["entity_id"] is None
    assert requests[0].url.params["owner_id"] == "eq.owner-a"


def test_full_memory_deletion_is_owner_scoped_and_orders_parent_cascades() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[{"id": f"row-{len(requests)}"}])

    repository, client = make_repository(handler)
    try:
        result = repository.delete_all_memory("owner-a")
    finally:
        client.close()

    assert result == {
        "observations": 1,
        "decisions": 1,
        "priorities": 1,
        "escalations": 1,
        "timeline": 1,
        "entities": 1,
        "ingestion_runs": 1,
    }
    assert [request.url.path.rsplit("/", 1)[-1] for request in requests] == [
        "memory_observations",
        "memory_decisions",
        "memory_priorities",
        "memory_escalations",
        "interaction_timeline",
        "memory_entities",
        "memory_ingestion_runs",
    ]
    assert all(request.method == "DELETE" for request in requests)
    assert all(request.url.params["owner_id"] == "eq.owner-a" for request in requests)
