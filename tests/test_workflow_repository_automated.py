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
    repository = make_repository(lambda request: httpx.Response(200, json={"unexpected": True}))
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
