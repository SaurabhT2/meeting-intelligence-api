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
        self.gmail_tracking: list[tuple[str, str, dict[str, Any]]] = []
        self.gmail_sync_claim: dict[str, Any] | None = None
        self.gmail_sync_completed: list[tuple[Any, ...]] = []
        self.gmail_tracking_rows: list[dict[str, Any]] = []
        self.gmail_bounces: list[tuple[Any, ...]] = []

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

    def get_google_credentials(self, owner_id: str, provider: str) -> dict[str, Any]:
        return {
            "credentials": {
                "access_token": "test-access-token",
                "refresh_token": "test-refresh-token",
                "expires_at": 4102444800,
            },
            "granted_scopes": [
                "https://www.googleapis.com/auth/gmail.send",
                "https://www.googleapis.com/auth/gmail.metadata",
                "https://www.googleapis.com/auth/calendar.events",
            ],
        }

    def create_gmail_delivery_tracking(
        self, owner_id: str, action_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.gmail_tracking.append((owner_id, action_id, payload))
        return payload

    def claim_gmail_delivery_sync(self, worker_id: str) -> dict[str, Any] | None:
        return self.gmail_sync_claim

    def complete_gmail_delivery_sync(
        self,
        owner_id: str,
        worker_id: str,
        history_id: str | None,
        page_token: str | None,
        error_code: str | None = None,
    ) -> bool:
        self.gmail_sync_completed.append((owner_id, worker_id, history_id, page_token, error_code))
        return True

    def find_gmail_delivery_tracking(
        self, owner_id: str, rfc_message_id: str
    ) -> list[dict[str, Any]]:
        return self.gmail_tracking_rows

    def mark_gmail_bounce_notice(
        self, owner_id: str, tracking_id: str, bounce_message_id: str, evidence: dict[str, Any]
    ) -> bool:
        self.gmail_bounces.append((owner_id, tracking_id, bounce_message_id, evidence))
        return True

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


def test_worker_rejects_incomplete_draft_compensation_without_side_effect() -> None:
    repository = FakeWorkflowRepository(
        {
            "action": {
                "id": "compensation-2",
                "owner_id": "owner-1",
                "destination": "internal",
                "action_type": "compensate_prepare_follow_up_draft",
                "payload": {"reason": "No longer needed."},
            }
        }
    )
    worker = WorkflowWorker(repository, "test-worker")
    assert worker.process_action() is True
    assert repository.rolled_back == []
    assert repository.failed[0][2] == "WORKFLOW_ACTION_FAILED"
    assert repository.failed[0][4] is False


def test_worker_executes_approved_gmail_action(monkeypatch) -> None:
    from types import SimpleNamespace

    import app.jobs.workflow_worker as worker_module

    repository = FakeWorkflowRepository(
        {
            "action": {
                "id": "gmail-action-1",
                "owner_id": "owner-1",
                "destination": "email",
                "action_type": "send_email",
                "payload": {
                    "to": "person@example.com",
                    "subject": "Meeting follow-up",
                    "body": "Thanks for the discussion.",
                },
            }
        }
    )
    monkeypatch.setattr(
        worker_module,
        "get_settings",
        lambda: SimpleNamespace(
            google_oauth_client_id="client-id",
            google_oauth_client_secret="client-secret",
        ),
    )
    monkeypatch.setattr(
        worker_module,
        "ensure_fresh_access_token",
        lambda client, credentials, client_id, client_secret: credentials,
    )
    monkeypatch.setattr(
        worker_module,
        "send_gmail_message",
        lambda client, access_token, **kwargs: {
            "provider": "gmail",
            "message_id": "message-1",
            "sent": True,
        },
    )
    monkeypatch.setattr(
        worker_module,
        "get_gmail_message_metadata",
        lambda client, access_token, message_id: {
            "headers": {"message-id": "<rfc-message-1@example.com>"}
        },
    )

    worker = WorkflowWorker(repository, "test-worker")
    assert worker.process_action() is True
    assert repository.completed[0][0] == "gmail-action-1"
    assert repository.completed[0][2]["message_id"] == "message-1"
    assert repository.completed[0][2]["external_side_effect"] is True
    assert repository.completed[0][2]["delivery_tracking_status"] == "sent_unconfirmed"
    assert repository.gmail_tracking[0][2]["rfc_message_id"] == "<rfc-message-1@example.com>"
    assert repository.failed == []


def test_worker_executes_approved_google_calendar_action(monkeypatch) -> None:
    from types import SimpleNamespace

    import app.jobs.workflow_worker as worker_module

    repository = FakeWorkflowRepository(
        {
            "action": {
                "id": "calendar-action-1",
                "owner_id": "owner-1",
                "destination": "calendar",
                "action_type": "create_calendar_event",
                "payload": {
                    "summary": "Project review",
                    "start": "2026-12-08T10:00:00+05:30",
                    "end": "2026-12-08T10:30:00+05:30",
                    "timezone": "Asia/Kolkata",
                },
            }
        }
    )
    monkeypatch.setattr(
        worker_module,
        "get_settings",
        lambda: SimpleNamespace(
            google_oauth_client_id="client-id",
            google_oauth_client_secret="client-secret",
        ),
    )
    monkeypatch.setattr(
        worker_module,
        "ensure_fresh_access_token",
        lambda client, credentials, client_id, client_secret: credentials,
    )
    monkeypatch.setattr(
        worker_module,
        "create_google_calendar_event",
        lambda client, access_token, **kwargs: {
            "provider": "google_calendar",
            "event_id": "event-1",
            "created": True,
        },
    )

    worker = WorkflowWorker(repository, "test-worker")
    assert worker.process_action() is True
    assert repository.completed[0][0] == "calendar-action-1"
    assert repository.completed[0][2]["event_id"] == "event-1"
    assert repository.completed[0][2]["external_side_effect"] is True
    assert repository.failed == []


def test_worker_reconciles_correlated_gmail_bounce_notice(monkeypatch) -> None:
    from types import SimpleNamespace

    import app.jobs.workflow_worker as worker_module

    repository = FakeWorkflowRepository(None)
    repository.gmail_sync_claim = {
        "owner_id": "owner-1",
        "history_id": "history-1",
        "page_token": None,
    }
    repository.gmail_tracking_rows = [{"id": "tracking-1", "recipient": "person@example.com"}]
    monkeypatch.setattr(
        worker_module,
        "get_settings",
        lambda: SimpleNamespace(
            google_oauth_client_id="client-id",
            google_oauth_client_secret="client-secret",
        ),
    )
    monkeypatch.setattr(
        worker_module,
        "ensure_fresh_access_token",
        lambda client, credentials, client_id, client_secret: credentials,
    )
    monkeypatch.setattr(
        worker_module,
        "list_gmail_history",
        lambda client, access_token, **kwargs: {
            "message_ids": ["bounce-1"],
            "next_page_token": None,
            "history_id": "history-2",
        },
    )
    monkeypatch.setattr(
        worker_module,
        "get_gmail_message_metadata",
        lambda client, access_token, message_id: {
            "id": "bounce-1",
            "headers": {
                "from": "mailer-daemon@example.com",
                "subject": "Delivery Status Notification (Failure)",
                "content-type": "multipart/report; report-type=delivery-status",
                "in-reply-to": "<original@example.com>",
            },
        },
    )
    monkeypatch.setattr(
        worker_module,
        "classify_gmail_delivery_failure",
        lambda metadata: {
            "message_id": "bounce-1",
            "in_reply_to": "<original@example.com>",
            "references": "",
            "failed_recipients": "",
            "subject": "Delivery Status Notification (Failure)",
            "evidence_type": "gmail_metadata_headers",
        },
    )

    worker = WorkflowWorker(repository, "test-worker")
    assert worker.process_gmail_delivery_sync() is True
    assert repository.gmail_bounces[0][0:3] == ("owner-1", "tracking-1", "bounce-1")
    assert repository.gmail_sync_completed == [("owner-1", "test-worker", "history-2", None, None)]



def test_worker_executes_only_approved_calendar_update_with_expected_etag(monkeypatch) -> None:
    from types import SimpleNamespace

    import app.jobs.workflow_worker as worker_module

    repository = FakeWorkflowRepository(
        {
            "action": {
                "id": "calendar-update-1",
                "owner_id": "owner-1",
                "destination": "calendar",
                "action_type": "update_calendar_event",
                "payload": {
                    "event_id": "event-1",
                    "expected_etag": '"v1"',
                    "updates": {"summary": "Revised planning"},
                    "send_updates": "none",
                },
            }
        }
    )
    captured = {}
    monkeypatch.setattr(
        worker_module,
        "get_settings",
        lambda: SimpleNamespace(
            google_oauth_client_id="client-id",
            google_oauth_client_secret="client-secret",
        ),
    )
    monkeypatch.setattr(
        worker_module,
        "ensure_fresh_access_token",
        lambda client, credentials, client_id, client_secret: credentials,
    )

    def update(client, access_token, **kwargs):
        captured.update(kwargs)
        return {
            "provider": "google_calendar",
            "event_id": kwargs["event_id"],
            "updated": True,
            "etag": '"v2"',
        }

    monkeypatch.setattr(worker_module, "update_google_calendar_event", update)
    worker = WorkflowWorker(repository, "test-worker")

    assert worker.process_action() is True
    assert captured["expected_etag"] == '"v1"'
    assert captured["updates"] == {"summary": "Revised planning"}
    assert repository.completed[0][0] == "calendar-update-1"
    assert repository.completed[0][2]["updated"] is True
    assert repository.completed[0][2]["external_side_effect"] is True
    assert repository.failed == []


def test_worker_surfaces_calendar_etag_conflict_without_retry(monkeypatch) -> None:
    from types import SimpleNamespace

    import app.jobs.workflow_worker as worker_module
    from app.providers.google_workspace import GoogleCalendarEventConflictError

    repository = FakeWorkflowRepository(
        {
            "action": {
                "id": "calendar-update-conflict",
                "owner_id": "owner-1",
                "destination": "calendar",
                "action_type": "update_calendar_event",
                "payload": {
                    "event_id": "event-1",
                    "expected_etag": '"v1"',
                    "updates": {"summary": "Stale overwrite"},
                },
            }
        }
    )
    monkeypatch.setattr(
        worker_module,
        "get_settings",
        lambda: SimpleNamespace(
            google_oauth_client_id="client-id",
            google_oauth_client_secret="client-secret",
        ),
    )
    monkeypatch.setattr(
        worker_module,
        "ensure_fresh_access_token",
        lambda client, credentials, client_id, client_secret: credentials,
    )
    monkeypatch.setattr(
        worker_module,
        "update_google_calendar_event",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            GoogleCalendarEventConflictError("event-1", '"v1"', '"v2"')
        ),
    )
    worker = WorkflowWorker(repository, "test-worker")

    assert worker.process_action() is True
    assert repository.completed == []
    assert repository.failed[0][2] == "GOOGLE_CALENDAR_EVENT_CONFLICT"
    assert repository.failed[0][4] is False


def test_worker_executes_approved_calendar_deletion_with_expected_etag(monkeypatch) -> None:
    from types import SimpleNamespace

    import app.jobs.workflow_worker as worker_module

    repository = FakeWorkflowRepository(
        {
            "action": {
                "id": "calendar-delete-1",
                "owner_id": "owner-1",
                "destination": "calendar",
                "action_type": "delete_calendar_event",
                "payload": {
                    "event_id": "event-1",
                    "expected_etag": '"v3"',
                    "send_updates": "all",
                },
            }
        }
    )
    captured = {}
    monkeypatch.setattr(
        worker_module,
        "get_settings",
        lambda: SimpleNamespace(
            google_oauth_client_id="client-id",
            google_oauth_client_secret="client-secret",
        ),
    )
    monkeypatch.setattr(
        worker_module,
        "ensure_fresh_access_token",
        lambda client, credentials, client_id, client_secret: credentials,
    )

    def delete(client, access_token, **kwargs):
        captured.update(kwargs)
        return {"provider": "google_calendar", "event_id": kwargs["event_id"], "deleted": True}

    monkeypatch.setattr(worker_module, "delete_google_calendar_event", delete)
    worker = WorkflowWorker(repository, "test-worker")

    assert worker.process_action() is True
    assert captured["expected_etag"] == '"v3"'
    assert captured["send_updates"] == "all"
    assert repository.completed[0][2]["deleted"] is True
    assert repository.failed == []



def test_worker_rejects_calendar_mutation_without_calendar_scope(monkeypatch) -> None:
    from types import SimpleNamespace

    import app.jobs.workflow_worker as worker_module

    repository = FakeWorkflowRepository(
        {
            "action": {
                "id": "calendar-no-scope",
                "owner_id": "owner-1",
                "destination": "calendar",
                "action_type": "update_calendar_event",
                "payload": {
                    "event_id": "event-1",
                    "expected_etag": '"v1"',
                    "updates": {"summary": "No scope"},
                },
            }
        }
    )
    repository.get_google_credentials = lambda owner_id, provider: {
        "credentials": {"access_token": "token"},
        "granted_scopes": ["https://www.googleapis.com/auth/gmail.metadata"],
    }
    monkeypatch.setattr(
        worker_module,
        "get_settings",
        lambda: SimpleNamespace(
            google_oauth_client_id="client-id",
            google_oauth_client_secret="client-secret",
        ),
    )
    worker = WorkflowWorker(repository, "test-worker")

    assert worker.process_action() is True
    assert repository.completed == []
    assert repository.failed[0][2] == "WORKFLOW_ACTION_FAILED"
    assert "permissions require reconnecting" in repository.failed[0][3]



def test_calendar_worker_uses_google_meet_oauth_client_fallback(monkeypatch) -> None:
    from types import SimpleNamespace

    import app.jobs.workflow_worker as worker_module

    repository = FakeWorkflowRepository(
        {
            "action": {
                "id": "calendar-fallback-client",
                "owner_id": "owner-1",
                "destination": "calendar",
                "action_type": "update_calendar_event",
                "payload": {
                    "event_id": "event-1",
                    "expected_etag": '"v1"',
                    "updates": {"summary": "Fallback client test"},
                },
            }
        }
    )
    monkeypatch.setattr(
        worker_module,
        "get_settings",
        lambda: SimpleNamespace(
            google_oauth_client_id=None,
            google_oauth_client_secret=None,
            google_meet_oauth_client_id="meet-client-id",
            google_meet_oauth_client_secret="meet-client-secret",
        ),
    )

    def ensure(client, credentials, client_id, client_secret):
        assert client_id == "meet-client-id"
        assert client_secret == "meet-client-secret"
        return credentials

    monkeypatch.setattr(worker_module, "ensure_fresh_access_token", ensure)
    monkeypatch.setattr(
        worker_module,
        "update_google_calendar_event",
        lambda client, access_token, **kwargs: {
            "provider": "google_calendar",
            "event_id": kwargs["event_id"],
            "updated": True,
        },
    )
    worker = WorkflowWorker(repository, "test-worker")

    assert worker.process_action() is True
    assert repository.completed[0][2]["updated"] is True
    assert repository.failed == []
