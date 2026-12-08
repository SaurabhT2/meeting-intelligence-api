"""Executable Phase 5 repository acceptance tests (mocked Supabase REST/RPC)."""

import hashlib
import json

import httpx
import pytest

from app.jobs.workflow_repository import WorkflowRepository


def make_repository(handler):
    client = httpx.Client(
        base_url="https://example.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    return WorkflowRepository("https://example.supabase.co", "service-role-test", client)


def test_create_action_calls_owner_scoped_rpc_and_hashes_request():
    captured = {}

    def handler(request):
        captured["request"] = request
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"action": {"id": "a-1"}, "approval": {"id": "p-1"}, "replayed": False},
        )

    repository = make_repository(handler)
    payload = {
        "workflow_type": "follow_up",
        "trigger_type": "agent",
        "action_type": "prepare_follow_up_draft",
        "destination": "internal",
        "payload": {"draft": "Synthetic draft"},
        "evidence": [{"meeting_id": "m-1", "start_seconds": 12}],
        "idempotency_key": "test-key-0001",
    }
    result = repository.create_action("owner-a", payload)
    body = captured["body"]

    assert result["action"]["id"] == "a-1"
    assert captured["request"].url.path.endswith("/rpc/create_workflow_action")
    assert body["p_owner_id"] == "owner-a"
    assert body["p_payload"] == payload["payload"]
    assert len(body["p_request_hash"]) == 64
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    expected_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert body["p_request_hash"] == expected_hash


def test_create_action_rejects_invalid_rpc_response():
    repository = make_repository(lambda request: httpx.Response(200, json=[]))
    with pytest.raises(RuntimeError, match="invalid response"):
        repository.create_action(
            "owner-a",
            {
                "workflow_type": "follow_up",
                "trigger_type": "agent",
                "action_type": "draft",
                "destination": "internal",
                "payload": {},
                "evidence": [],
                "idempotency_key": "test-key-0002",
            },
        )


@pytest.mark.parametrize(
    ("method", "path", "expected_status"),
    [
        ("GET", "/workflow_actions", "pending"),
        ("GET", "/workflow_approvals", "pending"),
        ("GET", "/workflow_audit_events", None),
    ],
)
def test_workflow_lists_are_owner_scoped_and_limits_are_bounded(method, path, expected_status):
    captured = {}

    def handler(request):
        captured["request"] = request
        return httpx.Response(200, json=[])

    repository = make_repository(handler)
    if path.endswith("workflow_actions"):
        repository.list_actions("owner-a", status=expected_status, limit=500)
    elif path.endswith("workflow_approvals"):
        repository.list_approvals("owner-a", status=expected_status, limit=0)
    else:
        repository.list_audit_events("owner-a", limit=500)

    request = captured["request"]
    assert request.method == method
    assert request.url.params["owner_id"] == "eq.owner-a"
    assert request.url.params["limit"] in {"1", "100", "200"}
    if expected_status:
        assert request.url.params["status"] == f"eq.{expected_status}"


def test_decide_approval_passes_owner_and_decision_to_rpc():
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "approval-1", "status": "approved"})

    repository = make_repository(handler)
    result = repository.decide_approval("owner-a", "approval-1", "approved", "Reviewed")
    assert result["status"] == "approved"
    assert captured["body"] == {
        "p_owner_id": "owner-a",
        "p_approval_id": "approval-1",
        "p_decision": "approved",
        "p_reason": "Reviewed",
    }


def test_claim_action_returns_none_when_queue_is_empty():
    repository = make_repository(lambda request: httpx.Response(200, json=[]))
    assert repository.claim_action("worker-a") is None


def test_complete_and_fail_action_send_worker_fencing_identity():
    calls = []

    def handler(request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"id": "action-1", "status": "ok"})

    repository = make_repository(handler)
    repository.complete_action("action-1", "worker-a", {"done": True})
    repository.fail_action("action-1", "worker-a", "TEMP", "retry me", retry=True)

    assert calls[0][0].endswith("/rpc/complete_workflow_action")
    assert calls[0][1] == {
        "p_action_id": "action-1",
        "p_worker_id": "worker-a",
        "p_result": {"done": True},
    }
    assert calls[1][0].endswith("/rpc/fail_workflow_action")
    assert calls[1][1]["p_worker_id"] == "worker-a"
    assert calls[1][1]["p_retry"] is True


def test_notification_preferences_return_safe_defaults_when_missing():
    repository = make_repository(lambda request: httpx.Response(200, json=[]))
    result = repository.get_notification_preferences("owner-a")
    assert result == {
        "owner_id": "owner-a",
        "timezone": "UTC",
        "reminders_enabled": True,
        "push_enabled": False,
        "reminder_lead_days": [1, 0],
    }


def test_update_notification_is_owner_scoped_and_sets_read_timestamp():
    captured = {}

    def handler(request):
        captured["request"] = request
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=[{"id": "n-1", "status": "read"}])

    repository = make_repository(handler)
    result = repository.update_notification("owner-a", "n-1", "read")
    assert result["status"] == "read"
    assert captured["request"].url.params["owner_id"] == "eq.owner-a"
    assert captured["request"].url.params["id"] == "eq.n-1"
    assert captured["body"]["status"] == "read"
    assert captured["body"]["read_at"]


def test_push_subscription_upsert_is_owner_scoped():
    captured = {}

    def handler(request):
        captured["request"] = request
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=[{"id": "push-1", "enabled": True}])

    repository = make_repository(handler)
    result = repository.upsert_push_subscription(
        "owner-a",
        {"endpoint": "https://push.example.test/e", "platform": "web"},
    )
    assert result["id"] == "push-1"
    assert captured["body"]["owner_id"] == "owner-a"
    assert captured["request"].url.params["on_conflict"] == "owner_id,endpoint"


def test_push_subscription_delete_is_owner_scoped():
    captured = {}

    def handler(request):
        captured["request"] = request
        return httpx.Response(200, json=[{"id": "push-1"}])

    repository = make_repository(handler)
    assert repository.delete_push_subscription("owner-a", "push-1") is True
    assert captured["request"].url.params["owner_id"] == "eq.owner-a"
    assert captured["request"].url.params["id"] == "eq.push-1"


def test_webhook_creation_uses_rpc_and_returns_one_time_secret():
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "hook-1", "name": "Build events"})

    repository = make_repository(handler)
    result = repository.create_webhook(
        "owner-a",
        {
            "name": "Build events",
            "target_url": "https://hooks.example.test/receive",
            "event_types": ["action.execution_succeeded"],
        },
    )
    assert result["id"] == "hook-1"
    assert len(result["secret"]) >= 40
    assert captured["body"]["p_owner_id"] == "owner-a"
    assert captured["body"]["p_secret"] == result["secret"]


def test_webhook_claim_returns_none_when_queue_is_empty():
    repository = make_repository(lambda request: httpx.Response(200, json=[]))
    assert repository.claim_webhook_delivery("worker-a") is None


def test_get_action_and_attempts_are_scoped_to_owner():
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/workflow_actions"):
            return httpx.Response(200, json=[{"id": "a-1"}])
        return httpx.Response(200, json=[])

    repository = make_repository(handler)
    assert repository.get_action("owner-a", "a-1") == {"id": "a-1"}
    assert repository.list_action_attempts("owner-a", "a-1") == []
    for request in requests:
        assert request.url.params["owner_id"] == "eq.owner-a"


def test_propose_compensation_requires_existing_action_and_preserves_evidence():
    captured = {}

    def handler(request):
        if request.method == "GET":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "a-1",
                        "action_type": "create_task",
                        "destination": "internal",
                        "evidence": [{"meeting_id": "m-1"}],
                    }
                ],
            )
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"action": {"id": "a-2"}})

    repository = make_repository(handler)
    result = repository.propose_compensation(
        "owner-a",
        "a-1",
        {
            "payload": {"task_id": "task-1"},
            "idempotency_key": "comp-key-0001",
            "reason": "Undo duplicate task",
        },
    )
    assert result["action"]["id"] == "a-2"
    assert captured["body"]["p_owner_id"] == "owner-a"
    assert captured["body"]["p_action_type"] == "compensate_create_task"
    assert captured["body"]["p_evidence"] == [{"meeting_id": "m-1"}]
    assert captured["body"]["p_payload"]["compensates_action_id"] == "a-1"


def test_propose_compensation_fails_closed_for_unknown_action():
    repository = make_repository(lambda request: httpx.Response(200, json=[]))
    with pytest.raises(LookupError, match="not found"):
        repository.propose_compensation(
            "owner-a",
            "missing",
            {
                "payload": {},
                "idempotency_key": "comp-key-0002",
                "reason": "No original action",
            },
        )


def test_my_actions_query_filters_confirmed_open_items_without_carry_forward():
    captured = {}

    def handler(request):
        captured["request"] = request
        return httpx.Response(200, json=[])

    repository = make_repository(handler)
    assert repository.list_my_actions("owner-a", limit=500) == []
    params = captured["request"].url.params
    assert params["owner_id"] == "eq.owner-a"
    assert params["status"] == "eq.open"
    assert params["review_state"] == "eq.confirmed"
    assert params["carried_to"] == "is.null"
    assert params["limit"] == "200"


def test_list_notifications_is_owner_scoped_and_can_disable_status_filter():
    captured = {}

    def handler(request):
        captured["request"] = request
        return httpx.Response(200, json=[])

    repository = make_repository(handler)
    assert repository.list_notifications("owner-a", status=None, limit=500) == []
    params = captured["request"].url.params
    assert params["owner_id"] == "eq.owner-a"
    assert params["limit"] == "100"
    assert "status" not in params


def test_save_notification_preferences_upserts_by_owner_and_returns_row():
    captured = {}

    def handler(request):
        captured["request"] = request
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=[{"owner_id": "owner-a", "timezone": "Asia/Kolkata"}])

    repository = make_repository(handler)
    result = repository.save_notification_preferences(
        "owner-a",
        {
            "timezone": "Asia/Kolkata",
            "reminders_enabled": True,
            "push_enabled": False,
            "reminder_lead_days": [1, 0],
        },
    )
    assert result["timezone"] == "Asia/Kolkata"
    assert captured["body"]["owner_id"] == "owner-a"
    assert captured["body"]["timezone"] == "Asia/Kolkata"
    assert captured["body"]["updated_at"]
    assert captured["request"].url.params["on_conflict"] == "owner_id"


def test_save_notification_preferences_fails_when_postgrest_returns_no_row():
    repository = make_repository(lambda request: httpx.Response(200, json=[]))
    with pytest.raises(RuntimeError, match="not saved"):
        repository.save_notification_preferences(
            "owner-a",
            {
                "timezone": "UTC",
                "reminders_enabled": True,
                "push_enabled": False,
                "reminder_lead_days": [1, 0],
            },
        )


def test_list_integrations_and_webhooks_are_owner_scoped():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=[])

    repository = make_repository(handler)
    assert repository.list_integrations("owner-a") == []
    assert repository.list_webhooks("owner-a") == []
    assert len(requests) == 2
    assert all(request.url.params["owner_id"] == "eq.owner-a" for request in requests)
    assert requests[0].url.path.endswith("/integration_connections")
    assert requests[1].url.path.endswith("/webhook_subscriptions")


def test_delete_webhook_is_owner_scoped_and_reports_absence():
    captured = {}

    def handler(request):
        captured["request"] = request
        return httpx.Response(200, json=[])

    repository = make_repository(handler)
    assert repository.delete_webhook("owner-a", "hook-1") is False
    assert captured["request"].url.params["owner_id"] == "eq.owner-a"
    assert captured["request"].url.params["id"] == "eq.hook-1"


def test_webhook_delivery_completion_and_failure_are_worker_scoped():
    calls = []

    def handler(request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={})

    repository = make_repository(handler)
    repository.complete_webhook_delivery("delivery-1", "worker-a", 202)
    repository.fail_webhook_delivery("delivery-1", "worker-a", 503, "temporary failure", retry=True)
    assert calls[0][0].endswith("/rpc/complete_webhook_delivery")
    assert calls[0][1] == {
        "p_delivery_id": "delivery-1",
        "p_worker_id": "worker-a",
        "p_status_code": 202,
    }
    assert calls[1][0].endswith("/rpc/fail_webhook_delivery")
    assert calls[1][1]["p_worker_id"] == "worker-a"
    assert calls[1][1]["p_status_code"] == 503
    assert calls[1][1]["p_retry"] is True


def test_webhook_delivery_failure_truncates_untrusted_error_text():
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={})

    repository = make_repository(handler)
    repository.fail_webhook_delivery("delivery-1", "worker-a", None, "x" * 3000, retry=False)
    assert len(captured["body"]["p_error"]) == 2000
    assert captured["body"]["p_retry"] is False


def test_repository_propagates_supabase_http_errors():
    repository = make_repository(
        lambda request: httpx.Response(403, json={"message": "permission denied"})
    )
    with pytest.raises(httpx.HTTPStatusError):
        repository.list_actions("owner-a")


def test_rollback_prepared_draft_rpc_is_owner_and_worker_fenced():
    captured = {}

    def handler(request):
        captured["request"] = request
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"status": "rolled_back", "original_action_id": "a-1"})

    repository = make_repository(handler)
    result = repository.rollback_prepared_follow_up_draft(
        "owner-a", "a-1", "comp-1", "worker-a", "Draft is no longer required"
    )
    assert result["status"] == "rolled_back"
    assert captured["request"].url.path.endswith("/rpc/rollback_prepared_follow_up_draft")
    assert captured["body"] == {
        "p_owner_id": "owner-a",
        "p_original_action_id": "a-1",
        "p_compensation_action_id": "comp-1",
        "p_worker_id": "worker-a",
        "p_reason": "Draft is no longer required",
    }


def test_google_calendar_sync_state_is_owner_scoped_and_upserted():
    captured = {}

    def handler(request):
        captured["request"] = request
        captured["body"] = json.loads(request.content) if request.content else None
        if request.method == "GET":
            return httpx.Response(200, json=[{"owner_id": "owner-a", "sync_token": "cursor-1"}])
        return httpx.Response(200, json=[{"owner_id": "owner-a", "last_sync_status": "synced"}])

    repository = make_repository(handler)
    state = repository.get_google_calendar_sync_state("owner-a")
    assert state["sync_token"] == "cursor-1"
    assert captured["request"].url.params["owner_id"] == "eq.owner-a"

    saved = repository.save_google_calendar_sync_state(
        "owner-a",
        {
            "sync_token": "cursor-2",
            "pending_page_token": None,
            "pending_time_min": None,
            "pending_time_max": None,
            "last_sync_status": "synced",
            "last_synced_at": "2026-12-08T00:00:00+00:00",
        },
    )
    assert saved["last_sync_status"] == "synced"
    assert captured["request"].url.params["on_conflict"] == "owner_id"
    assert captured["body"]["owner_id"] == "owner-a"
    assert captured["body"]["sync_token"] == "cursor-2"


def test_google_calendar_event_upsert_and_list_are_owner_scoped():
    requests = []

    def handler(request):
        requests.append(request)
        if request.method == "POST":
            return httpx.Response(200, json=[{"provider_event_id": "event-1"}])
        return httpx.Response(200, json=[{"provider_event_id": "event-1", "status": "confirmed"}])

    repository = make_repository(handler)
    count = repository.upsert_google_calendar_events(
        "owner-a",
        [{"provider_event_id": "event-1", "status": "confirmed", "summary": "Planning"}],
    )
    events = repository.list_synced_google_calendar_events("owner-a", limit=900)

    assert count == 1
    assert events[0]["provider_event_id"] == "event-1"
    assert requests[0].url.params["on_conflict"] == "owner_id,provider_event_id"
    assert requests[0].headers["Prefer"] == "resolution=merge-duplicates,return=representation"
    assert json.loads(requests[0].content)[0]["owner_id"] == "owner-a"
    assert requests[1].url.params["owner_id"] == "eq.owner-a"
    assert requests[1].url.params["limit"] == "500"


def test_google_calendar_event_upsert_skips_empty_batch():
    repository = make_repository(
        lambda request: (_ for _ in ()).throw(AssertionError("No request expected"))
    )
    assert repository.upsert_google_calendar_events("owner-a", []) == 0
