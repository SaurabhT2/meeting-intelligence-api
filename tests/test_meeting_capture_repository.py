import json
from datetime import UTC, datetime

import httpx

from app.meeting_capture.repository import MeetingCaptureRepository


def _repository(handler) -> MeetingCaptureRepository:
    client = httpx.Client(
        base_url="https://supabase.example/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    return MeetingCaptureRepository("https://supabase.example", "service-role-test", client)


def test_oauth_state_consumption_uses_atomic_rpc() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[
                {
                    "owner_id": "owner-1",
                    "provider": "google_meet",
                    "code_verifier": "v" * 43,
                }
            ],
        )

    repository = _repository(handler)
    result = repository.consume_oauth_state("a" * 64)

    assert result["owner_id"] == "owner-1"
    assert requests[0].url.path == "/rest/v1/rpc/consume_meeting_capture_oauth_state"
    assert json.loads(requests[0].read()) == {"p_state_hash": "a" * 64}
    assert requests[0].headers["Authorization"] == "Bearer service-role-test"


def test_connection_listing_is_owner_filtered_and_excludes_secret_reference() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    _repository(handler).list_connections("owner-1")

    request = requests[0]
    assert request.url.path == "/rest/v1/meeting_capture_connections"
    assert request.url.params["owner_id"] == "eq.owner-1"
    assert "credential_secret_id" not in request.url.params["select"]


def test_pending_artifact_query_is_bounded_and_uses_retry_cutoff() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    _repository(handler).list_pending_artifacts(limit=999)

    params = requests[0].url.params
    assert params["limit"] == "200"
    assert params["status"] == "in.(discovered,queued,retryable_error)"
    assert "next_attempt_at.lte." in params["or"]


def test_google_workspace_event_delivery_uses_owner_resolving_rpc() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[{"owner_id": "owner-1", "delivery_id": "delivery-1", "duplicate": False}],
        )

    repository = _repository(handler)
    result = repository.accept_google_workspace_event(
        subscription_name="projects/mi-dev/subscriptions/meet-events",
        event_id="event-1",
        event_type="google.workspace.meet.transcript.v2.fileGenerated",
        subject="//meet.googleapis.com/spaces/space-1/conferenceRecords/conf-1",
        event_data={"transcript": {"name": "transcript-1"}},
        pubsub_message_id="pubsub-1",
    )

    assert result["delivery_id"] == "delivery-1"
    assert requests[0].url.path == "/rest/v1/rpc/accept_google_workspace_event"
    payload = json.loads(requests[0].read())
    assert payload["p_subscription_name"] == "projects/mi-dev/subscriptions/meet-events"
    assert payload["p_event_id"] == "event-1"
    assert payload["p_event_data"] == {"transcript": {"name": "transcript-1"}}


def test_google_workspace_event_claim_uses_delivery_lease_rpc() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[
                {
                    "claimed": True,
                    "delivery_status": "processing",
                    "owner_id": "owner-1",
                    "connection_id": "connection-1",
                    "external_account_id": "google-account-1",
                    "provider_resource_name": "//meet.googleapis.com/spaces/space-1",
                    "event_type": "google.workspace.meet.transcript.v2.fileGenerated",
                    "event_subject": "//meet.googleapis.com/spaces/space-1",
                    "event_data": {"transcript": {"name": "conferenceRecords/c1/transcripts/t1"}},
                }
            ],
        )

    result = _repository(handler).claim_google_workspace_event_delivery("delivery-1")

    assert result["claimed"] is True
    assert requests[0].url.path == "/rest/v1/rpc/claim_google_workspace_event_delivery"
    assert json.loads(requests[0].read()) == {"p_delivery_id": "delivery-1"}


def test_google_workspace_event_completion_uses_service_role_rpc() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=True)

    result = _repository(handler).complete_google_workspace_event_delivery(
        "delivery-1",
        success=False,
        error_code="TRANSIENT_PROVIDER_FAILURE",
    )

    assert result is True
    assert requests[0].url.path == "/rest/v1/rpc/complete_google_workspace_event_delivery"
    assert json.loads(requests[0].read()) == {
        "p_delivery_id": "delivery-1",
        "p_success": False,
        "p_error_code": "TRANSIENT_PROVIDER_FAILURE",
    }


def test_active_pubsub_endpoint_lookup_is_owner_and_provider_scoped() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[
                {
                    "id": "endpoint-1",
                    "owner_id": "owner-1",
                    "pubsub_topic_name": "projects/mi-dev/topics/owner-1",
                    "pubsub_subscription_name": "projects/mi-dev/subscriptions/owner-1",
                    "status": "active",
                }
            ],
        )

    result = _repository(handler).get_active_pubsub_endpoint("owner-1")

    assert result["id"] == "endpoint-1"
    assert requests[0].url.path == "/rest/v1/meeting_capture_pubsub_endpoints"
    assert requests[0].url.params["owner_id"] == "eq.owner-1"
    assert requests[0].url.params["provider"] == "eq.google_meet"
    assert requests[0].url.params["status"] == "eq.active"


def test_workspace_subscription_upsert_is_owner_resource_idempotent() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            201,
            json=[
                {
                    "id": "subscription-1",
                    "owner_id": "owner-1",
                    "provider_resource_name": "//meet.googleapis.com/spaces/space-1",
                    "status": "pending",
                }
            ],
        )

    result = _repository(handler).upsert_google_workspace_event_subscription(
        "owner-1",
        {
            "connection_id": "connection-1",
            "pubsub_endpoint_id": "endpoint-1",
            "workspace_subscription_name": None,
            "workspace_operation_name": "operations/op-1",
            "provider_resource_name": "//meet.googleapis.com/spaces/space-1",
            "event_types": ["google.workspace.meet.transcript.v2.fileGenerated"],
            "status": "pending",
            "expires_at": None,
        },
    )

    assert result["status"] == "pending"
    assert requests[0].url.path == "/rest/v1/meeting_capture_event_subscriptions"
    assert requests[0].url.params["on_conflict"] == "owner_id,provider_resource_name"
    assert requests[0].headers["Prefer"] == "resolution=merge-duplicates,return=representation"
    body = json.loads(requests[0].read())
    assert body["owner_id"] == "owner-1"
    assert body["workspace_operation_name"] == "operations/op-1"


def test_workspace_subscription_lookup_and_update_are_owner_filtered() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[{"id": "subscription-1", "owner_id": "owner-1", "status": "active"}],
        )

    repository = _repository(handler)
    row = repository.get_google_workspace_event_subscription_by_resource(
        "owner-1", "//meet.googleapis.com/spaces/space-1"
    )
    updated = repository.update_google_workspace_event_subscription(
        "owner-1", "subscription-1", {"status": "revoked"}
    )

    assert row["id"] == "subscription-1"
    assert updated["status"] == "active"
    assert requests[0].url.params["owner_id"] == "eq.owner-1"
    assert requests[0].url.params["provider_resource_name"] == (
        "eq.//meet.googleapis.com/spaces/space-1"
    )
    assert requests[1].method == "PATCH"
    assert requests[1].url.params["owner_id"] == "eq.owner-1"
    assert requests[1].url.params["id"] == "eq.subscription-1"


def test_due_workspace_subscription_query_is_owner_agnostic_and_bounded() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    cutoff = datetime(2026, 12, 20, tzinfo=UTC)
    repository = _repository(handler)
    result = repository.list_due_google_workspace_event_subscriptions(cutoff, limit=500)

    assert result == []
    request = requests[0]
    assert request.url.path == "/rest/v1/meeting_capture_event_subscriptions"
    assert request.url.params["provider"] == "eq.google_meet"
    assert request.url.params["status"] == "eq.active"
    assert request.url.params["workspace_subscription_name"] == "not.is.null"
    assert request.url.params["expires_at"] == "lte.2026-12-20T00:00:00+00:00"
    assert request.url.params["order"] == "expires_at.asc"
    assert request.url.params["limit"] == "50"



def test_pubsub_quota_gate_uses_fail_closed_rpc_when_no_snapshot_exists() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[])

    result = _repository(handler).get_pubsub_quota_gate()

    assert result["state"] == "UNKNOWN"
    assert requests[0].url.path == "/rest/v1/rpc/get_pubsub_quota_gate"
    assert json.loads(requests[0].read()) == {}
