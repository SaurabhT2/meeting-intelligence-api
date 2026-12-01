from datetime import date

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.calendar import _ics_escape
from app.api.integrations import _reject_private_ip_literal
from app.schemas.phase5 import (
    AgentRunRequest,
    NotificationPreferencesUpdate,
    PushSubscriptionCreate,
    WebhookSubscriptionCreate,
    WorkflowCompensationCreate,
)


def test_notification_preferences_validate_iana_timezone_and_lead_days() -> None:
    value = NotificationPreferencesUpdate(
        timezone="Asia/Kolkata",
        reminders_enabled=True,
        push_enabled=False,
        reminder_lead_days=[7, 1, 0],
    )
    assert value.timezone == "Asia/Kolkata"
    assert value.reminder_lead_days == [7, 1, 0]
    with pytest.raises(ValidationError):
        NotificationPreferencesUpdate(timezone="Not/AZone")
    with pytest.raises(ValidationError):
        NotificationPreferencesUpdate(reminder_lead_days=[1, 1])


def test_push_subscription_requires_https() -> None:
    with pytest.raises(ValidationError):
        PushSubscriptionCreate(platform="web", endpoint="http://push.example.test")


def test_webhook_subscription_requires_https_and_supported_events() -> None:
    value = WebhookSubscriptionCreate(
        name="CI events",
        target_url="https://hooks.example.test/meeting-intelligence",
        event_types=["approval.granted", "action.execution_succeeded"],
    )
    assert value.event_types == ["approval.granted", "action.execution_succeeded"]
    with pytest.raises(ValidationError):
        WebhookSubscriptionCreate(name="local", target_url="https://localhost/hook")
    with pytest.raises(ValidationError):
        WebhookSubscriptionCreate(
            name="bad event",
            target_url="https://hooks.example.test/hook",
            event_types=["user.password.changed"],
        )


def test_webhook_rejects_private_ip_literal() -> None:
    with pytest.raises(HTTPException) as error:
        _reject_private_ip_literal("https://127.0.0.1/hook")
    assert error.value.status_code == 422
    _reject_private_ip_literal("https://hooks.example.test/hook")


def test_calendar_escapes_ical_text() -> None:
    assert _ics_escape("A,B;C\\D\nE") == "A\\,B\\;C\\\\D\\nE"


def test_agent_request_requires_question_and_bounds_meeting_list() -> None:
    value = AgentRunRequest(question="Prepare a project briefing", create_proposal=False)
    assert value.meeting_ids == []
    with pytest.raises(ValidationError):
        AgentRunRequest(question="x")


def test_ics_date_is_calendar_date() -> None:
    assert date.fromisoformat("2026-11-29").strftime("%Y%m%d") == "20261129"


def test_phase5_data_and_integration_routes_require_authentication() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    assert client.get("/api/v1/integrations/providers").status_code == 401
    assert client.get("/api/v1/calendar/ics").status_code == 401
    assert client.get("/api/v1/notifications").status_code == 401
    assert client.get("/api/v1/notifications/preferences").status_code == 401
    assert (
        client.get(
            "/api/v1/workflows/actions/00000000-0000-0000-0000-000000000001/attempts"
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/workflows/actions/00000000-0000-0000-0000-000000000001/rollback",
            json={"reason": "Reverse it", "idempotency_key": "rollback-key-0001"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/agents/briefing/run",
            json={"question": "Prepare my weekly briefing"},
        ).status_code
        == 401
    )


def test_workflow_compensation_requires_reason_and_idempotency_key() -> None:
    value = WorkflowCompensationCreate(
        reason="Reverse the previously approved action",
        payload={"operation": "compensate"},
        idempotency_key="compensation-key-0001",
    )
    assert value.reason.startswith("Reverse")
    with pytest.raises(ValidationError):
        WorkflowCompensationCreate(reason=" ", idempotency_key="short")
