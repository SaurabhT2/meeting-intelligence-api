from typing import Any

from app.jobs.workflow_worker import WorkflowWorker, _validate_webhook_target


class FakeWorkflowRepository:
    def __init__(self, action: dict[str, Any] | None) -> None:
        self.action = action
        self.completed: list[tuple[str, str, dict[str, Any]]] = []
        self.failed: list[tuple[str, str, str, str, bool]] = []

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
