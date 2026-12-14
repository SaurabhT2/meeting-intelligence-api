import json

import httpx

from app.jobs.commitment_repository import CommitmentRepository


def _repository(responder):
    client = httpx.Client(
        base_url="https://example.supabase.co/rest/v1",
        transport=httpx.MockTransport(responder),
    )
    return CommitmentRepository("https://example.supabase.co", "service-role-test", client)



def test_ingest_action_items_uses_existing_action_items_table_and_owner_scoped_rpc():
    calls = []

    def responder(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"created": True, "action_item": {"id": "action-1"}},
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
    assert calls[0].url.path.endswith("/rpc/ingest_action_item_commitment")
    payload = json.loads(calls[0].content)
    assert payload["p_owner_id"] == "owner-1"
    assert payload["p_meeting_id"] == "meeting-1"
    assert payload["p_due_date"] == "2026-12-05"
    assert payload["p_assignee"] == "Alex"
    assert payload["p_evidence_start_seconds"] == 12.5
    assert len(payload["p_source_key"]) == 64



def test_ingest_action_items_counts_existing_source_key_as_duplicate():
    calls = []

    def responder(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"created": False, "action_item": {"id": "action-1"}},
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



def test_carry_forward_preserves_due_date_unless_explicitly_changed():
    captured = {}

    def responder(request):
        captured["url"] = str(request.url)
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"id": "action-2", "owner_id": "owner-1", "due_date": "2026-12-05"},
            request=request,
        )

    repository = _repository(responder)
    result = repository.carry_forward(
        owner_id="owner-1",
        commitment_id="action-1",
        meeting_id="meeting-2",
        due_date=None,
        update_due_date=False,
    )

    assert result["id"] == "action-2"
    assert captured["url"].endswith("/rpc/carry_forward_action_item_commitment")
    assert captured["payload"]["p_owner_id"] == "owner-1"
    assert captured["payload"]["p_action_item_id"] == "action-1"
    assert captured["payload"]["p_to_meeting_id"] == "meeting-2"
    assert captured["payload"]["p_set_due_date"] is False



def test_list_commitments_for_meeting_context_is_owner_scoped() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    repository = _repository(handler)
    try:
        result = repository.list_for_meetings(
            "owner-a",
            ["00000000-0000-0000-0000-000000000001"],
            12,
        )
    finally:
        repository._client.close()

    assert result == []
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[0].url.params["meeting_id"] == ("in.(00000000-0000-0000-0000-000000000001)")
    assert requests[0].url.params["review_state"] == "eq.confirmed"



def test_search_commitments_is_owner_scoped_and_only_returns_confirmed_open_items() -> None:
    requests: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    repository = _repository(responder)
    try:
        assert repository.search_commitments("owner-a", "proposal launch", 9) == []
    finally:
        repository._client.close()

    assert len(requests) == 1
    assert requests[0].url.path.endswith("/action_items")
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[0].url.params["or"] == ("(text.ilike.*proposal*,text.ilike.*launch*)")
    assert requests[0].url.params["review_state"] == "eq.confirmed"
    assert requests[0].url.params["status"] == "eq.open"
    assert requests[0].url.params["carried_to"] == "is.null"
    assert requests[0].url.params["limit"] == "9"



def test_carry_forward_suggestions_are_read_only_owner_scoped_and_exclude_target_meeting():
    requests: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/meetings"):
            return httpx.Response(200, json=[{"id": "target-meeting"}], request=request)
        return httpx.Response(
            200,
            json=[
                {
                    "id": "commitment-1",
                    "owner_id": "owner-a",
                    "meeting_id": "source-meeting",
                    "text": "Prepare the launch plan",
                    "status": "open",
                    "review_state": "confirmed",
                    "carried_to": None,
                }
            ],
            request=request,
        )

    repository = _repository(responder)
    try:
        rows = repository.list_carry_forward_suggestions("owner-a", "target-meeting", limit=12)
    finally:
        repository._client.close()

    assert len(rows) == 1
    assert rows[0]["id"] == "commitment-1"
    assert len(requests) == 2
    assert requests[0].url.path.endswith("/meetings")
    assert requests[0].url.params["id"] == "eq.target-meeting"
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[1].url.path.endswith("/action_items")
    assert requests[1].url.params["owner_id"] == "eq.owner-a"
    assert requests[1].url.params["meeting_id"] == "neq.target-meeting"
    assert requests[1].url.params["status"] == "eq.open"
    assert requests[1].url.params["review_state"] == "eq.confirmed"
    assert requests[1].url.params["carried_to"] == "is.null"
    assert requests[1].url.params["limit"] == "12"



def test_carry_forward_suggestions_return_none_for_unowned_target_meeting():
    requests: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[], request=request)

    repository = _repository(responder)
    try:
        rows = repository.list_carry_forward_suggestions("owner-a", "other-owner-meeting")
    finally:
        repository._client.close()

    assert rows is None
    assert len(requests) == 1
    assert requests[0].url.path.endswith("/meetings")


def test_list_open_commitments_is_owner_scoped_and_excludes_unconfirmed_or_carried_items():
    requests: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[], request=request)

    repository = _repository(responder)
    try:
        assert repository.list_open_commitments("owner-a", limit=50) == []
    finally:
        repository._client.close()

    assert len(requests) == 1
    assert requests[0].url.path.endswith("/action_items")
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[0].url.params["status"] == "eq.open"
    assert requests[0].url.params["review_state"] == "eq.confirmed"
    assert requests[0].url.params["carried_to"] == "is.null"
    assert requests[0].url.params["limit"] == "50"


def test_list_overdue_commitments_is_owner_scoped_and_filters_before_local_date():
    requests: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[], request=request)

    repository = _repository(responder)
    try:
        assert (
            repository.list_overdue_commitments("owner-a", as_of_date="2026-12-14", limit=25) == []
        )
    finally:
        repository._client.close()

    assert len(requests) == 1
    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[0].url.params["status"] == "eq.open"
    assert requests[0].url.params["review_state"] == "eq.confirmed"
    assert requests[0].url.params["carried_to"] == "is.null"
    assert requests[0].url.params["due_date"] == "lt.2026-12-14"
    assert requests[0].url.params["limit"] == "25"


def test_list_overdue_commitments_is_owner_scoped_and_before_date():
    requests: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[], request=request)

    repository = _repository(responder)
    try:
        assert repository.list_overdue_commitments("owner-a", "2026-12-14", limit=25) == []
    finally:
        repository._client.close()

    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[0].url.params["due_date"] == "lt.2026-12-14"
    assert requests[0].url.params["status"] == "eq.open"
    assert requests[0].url.params["review_state"] == "eq.confirmed"
    assert requests[0].url.params["carried_to"] == "is.null"



def test_list_overdue_for_meetings_is_scoped_to_selected_meetings():
    requests: list[httpx.Request] = []

    def responder(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[], request=request)

    repository = _repository(responder)
    try:
        assert (
            repository.list_overdue_for_meetings(
                "owner-a",
                ["00000000-0000-0000-0000-000000000001"],
                "2026-12-14",
                limit=15,
            )
            == []
        )
    finally:
        repository._client.close()

    assert requests[0].url.params["owner_id"] == "eq.owner-a"
    assert requests[0].url.params["meeting_id"] == ("in.(00000000-0000-0000-0000-000000000001)")
    assert requests[0].url.params["due_date"] == "lt.2026-12-14"
