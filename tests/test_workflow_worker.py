from typing import Any

from app.jobs.workflow_worker import WorkflowWorker, _validate_webhook_target


class FakeWorkflowRepository:
    def __init__(self, action: dict[str, Any] | None) -> None:
        self.action = action
        self.completed: list[tuple[str, str, dict[str, Any]]] = []
        self.failed: list[tuple[str, str, str, str, bool]] = []
        self.rolled_back: list[tuple[str, str, str, str, str]] = []
        self.compensations: list[tuple[Any, ...]] = []
        self.originals: dict[tuple[str, str], dict[str, Any]] = {}

    def claim_action(self, worker_id: str) -> dict[str, Any] | None:
        return self.action

    def complete_action(
        self, action_id: str, worker_id: str, result: dict[str, Any]
    ) -> dict[str, Any]:
        self.completed.append((action_id, worker_id, result))
        return {}

    def fail_action(
        self,
        action_id: str,
        worker_id: str,
        error_code: str,
        error_message: str,
        retry: bool = True,
    ) -> dict[str, Any]:
        self.failed.append((action_id, worker_id, error_code, error_message, retry))
        return {}

    def get_action(self, owner_id: str, action_id: str) -> dict[str, Any] | None:
        return self.originals.get((owner_id, action_id))

    def rollback_prepared_follow_up_draft(
        self,
        owner_id: str,
        original_action_id: str,
        compensation_action_id: str,
        worker_id: str,
        reason: str,
    ) -> dict[str, Any]:
        self.rolled_back.append(
            (owner_id, original_action_id, compensation_action_id, worker_id, reason)
        )
        return {"status": "rolled_back", "original_action_id": original_action_id}

    def complete_workflow_compensation(
        self,
        owner_id: str,
        original_action_id: str,
        compensation_action_id: str,
        worker_id: str,
        reason: str,
        outcome: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        self.compensations.append(
            (
                owner_id,
                original_action_id,
                compensation_action_id,
                worker_id,
                reason,
                outcome,
                result,
            )
        )
        return {
            "status": "rolled_back" if outcome == "reversed" else "manual_reconciliation_required",
            "original_action_id": original_action_id,
            "original_action_preserved": outcome == "manual_required",
        }


def _external_compensation_action() -> dict[str, Any]:
    return {
        "action": {
            "id": "compensation-3",
            "owner_id": "owner-1",
            "destination": "calendar",
            "action_type": "compensate_create_calendar_event",
            "payload": {
                "compensates_action_id": "original-3",
                "reason": "The calendar event was created in error.",
            },
        }
    }


def test_worker_executes_only_the_approved_internal_prepared_draft_compensation() -> None:
    repository = FakeWorkflowRepository(
        {
            "action": {
                "id": "compensation-1",
                "owner_id": "owner-1",
                "destination": "internal",
                "action_type": "compensate_prepare_follow_up_draft",
                "payload": {
                    "compensates_action_id": "original-1",
                    "reason": "The draft is no longer required.",
                },
            }
        }
    )
    repository.originals[("owner-1", "original-1")] = {
        "id": "original-1",
        "action_type": "prepare_follow_up_draft",
        "destination": "internal",
        "status": "succeeded",
        "compensation_action_id": "compensation-1",
    }
    worker = WorkflowWorker(repository, "test-worker")
    assert worker.process_action() is True
    assert repository.rolled_back == [
        (
            "owner-1",
            "original-1",
            "compensation-1",
            "test-worker",
            "The draft is no longer required.",
        )
    ]
    assert repository.completed[0][0] == "compensation-1"
    assert repository.completed[0][2]["status"] == "rolled_back"


def test_external_compensation_without_adapter_requires_manual_reconciliation() -> None:
    repository = FakeWorkflowRepository(_external_compensation_action())
    repository.originals[("owner-1", "original-3")] = {
        "id": "original-3",
        "action_type": "create_calendar_event",
        "destination": "calendar",
        "status": "succeeded",
        "compensation_action_id": "compensation-3",
    }
    worker = WorkflowWorker(repository, "test-worker")
    assert worker.process_action() is True
    assert repository.compensations[0][5] == "manual_required"
    assert repository.compensations[0][6]["adapter_configured"] is False
    assert repository.completed == []
    assert repository.failed[0][2] == "COMPENSATION_MANUAL_REQUIRED"
    assert repository.failed[0][4] is False


def test_external_compensation_adapter_can_confirm_a_reversal() -> None:
    repository = FakeWorkflowRepository(_external_compensation_action())
    repository.originals[("owner-1", "original-3")] = {
        "id": "original-3",
        "action_type": "create_calendar_event",
        "destination": "calendar",
        "status": "succeeded",
        "compensation_action_id": "compensation-3",
    }
    adapter_calls: list[str] = []

    def delete_calendar_event(original: dict, compensation: dict) -> dict:
        adapter_calls.append(original["id"])
        return {"outcome": "reversed", "provider_operation_id": "calendar-delete-123"}

    worker = WorkflowWorker(
        repository,
        "test-worker",
        compensation_adapters={("calendar", "create_calendar_event"): delete_calendar_event},
    )
    assert worker.process_action() is True
    assert adapter_calls == ["original-3"]
    assert repository.compensations[0][5] == "reversed"
    assert repository.completed[0][2]["status"] == "rolled_back"
    assert repository.failed == []


def test_ambiguous_external_compensation_is_never_automatically_replayed() -> None:
    repository = FakeWorkflowRepository(_external_compensation_action())
    repository.originals[("owner-1", "original-3")] = {
        "id": "original-3",
        "action_type": "create_calendar_event",
        "destination": "calendar",
        "status": "succeeded",
        "compensation_action_id": "compensation-3",
    }

    def ambiguous_provider_result(original: dict, compensation: dict) -> dict:
        raise TimeoutError("Provider response timed out after request submission.")

    worker = WorkflowWorker(
        repository,
        "test-worker",
        compensation_adapters={("calendar", "create_calendar_event"): ambiguous_provider_result},
    )
    assert worker.process_action() is True
    assert repository.compensations[0][5] == "manual_required"
    assert repository.compensations[0][6]["reason"].startswith(
        "Provider compensation outcome is ambiguous"
    )
    assert repository.completed == []
    assert repository.failed[0][2] == "COMPENSATION_MANUAL_REQUIRED"
    assert repository.failed[0][4] is False


def test_worker_rejects_mismatched_compensation_type_without_side_effect() -> None:
    repository = FakeWorkflowRepository(_external_compensation_action())
    repository.originals[("owner-1", "original-3")] = {
        "id": "original-3",
        "action_type": "send_email",
        "destination": "email",
        "status": "succeeded",
        "compensation_action_id": "compensation-3",
    }
    worker = WorkflowWorker(repository, "test-worker")
    assert worker.process_action() is True
    assert repository.compensations == []
    assert repository.failed[0][2] == "WORKFLOW_ACTION_FAILED"
    assert repository.failed[0][4] is False


def test_worker_completes_only_approved_internal_followup_draft() -> None:
    repository = FakeWorkflowRepository(
        {
            "action": {
                "id": "action-1",
                "destination": "internal",
                "action_type": "prepare_follow_up_draft",
                "payload": {"draft": "Thanks for the discussion.", "agent": "follow-up"},
            }
        }
    )
    worker = WorkflowWorker(repository, "test-worker")
    assert worker.process_action() is True
    assert repository.completed[0][0] == "action-1"
    assert repository.completed[0][2]["external_send"] is False
    assert repository.completed[0][2]["ready_for_user_review"] is True


def test_worker_fails_unknown_action_without_retry() -> None:
    repository = FakeWorkflowRepository(
        {
            "action": {
                "id": "action-2",
                "destination": "internal",
                "action_type": "delete_customer_data",
                "payload": {},
            }
        }
    )
    worker = WorkflowWorker(repository, "test-worker")
    assert worker.process_action() is True
    assert repository.failed[0][0] == "action-2"
    assert repository.failed[0][2] == "WORKFLOW_ACTION_FAILED"
    assert repository.failed[0][4] is False


def test_webhook_target_rejects_non_https_and_local_hosts() -> None:
    import pytest

    with pytest.raises(ValueError):
        _validate_webhook_target("http://example.com/hook")
    with pytest.raises(ValueError):
        _validate_webhook_target("https://localhost/hook")


def test_worker_sends_hmac_signed_webhook(monkeypatch) -> None:
    import hashlib
    import hmac

    import httpx

    import app.jobs.workflow_worker as worker_module

    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.content
        captured["signature"] = request.headers["X-Meeting-Intelligence-Signature"]
        return httpx.Response(204)

    class WebhookRepository(FakeWorkflowRepository):
        def claim_webhook_delivery(self, worker_id: str) -> dict[str, Any]:
            return {
                "delivery": {"id": "delivery-1"},
                "subscription": {"target_url": "https://hooks.example.test/receive"},
                "event": {
                    "id": "event-1",
                    "event_type": "action.execution_succeeded",
                    "owner_id": "owner-1",
                    "details": {"ok": True},
                    "evidence": [],
                },
                "secret": "test-signing-secret",
            }

        def complete_webhook_delivery(
            self, delivery_id: str, worker_id: str, status_code: int
        ) -> None:
            captured["completed"] = (delivery_id, worker_id, status_code)

        def fail_webhook_delivery(
            self,
            delivery_id: str,
            worker_id: str,
            status_code: int | None,
            error: str,
            retry: bool = True,
        ) -> None:
            raise AssertionError(error)

    monkeypatch.setattr(
        worker_module,
        "_validate_webhook_target",
        lambda url: ("203.0.113.10",),
    )
    client = httpx.Client(transport=httpx.MockTransport(handler))
    repository = WebhookRepository(None)
    worker = WorkflowWorker(repository, "test-worker", client=client)

    assert worker.process_webhook() is True
    expected = hmac.new(b"test-signing-secret", captured["body"], hashlib.sha256).hexdigest()
    assert captured["signature"] == f"sha256={expected}"
    assert captured["completed"] == ("delivery-1", "test-worker", 204)
