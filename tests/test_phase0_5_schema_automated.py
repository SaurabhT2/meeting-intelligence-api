"""Additional deterministic contract tests mapped to Phase 0-5 acceptance areas."""

from datetime import date

import pytest
from pydantic import ValidationError

from app.schemas.commitments import (
    CommitmentCarryForwardRequest,
    CommitmentCloseRequest,
    CommitmentReviewRequest,
)
from app.schemas.executive_memory import (
    MemoryDecisionCreate,
    MemoryDecisionRevisionCreate,
    MemoryDecisionSupersedeRequest,
    MemoryObservationReview,
    MemoryRelationshipCreate,
)
from app.schemas.phase5 import (
    AgentRunRequest,
    McpRequest,
    NotificationPreferencesUpdate,
    NotificationStatusUpdate,
    PushSubscriptionCreate,
    WebhookSubscriptionCreate,
    WorkflowCompensationCreate,
)


@pytest.mark.parametrize(
    "timezone", ["UTC", "Asia/Kolkata", "America/Los_Angeles", "Europe/London"]
)
def test_notification_timezone_accepts_valid_iana_zones(timezone):
    assert NotificationPreferencesUpdate(timezone=timezone).timezone == timezone


@pytest.mark.parametrize("timezone", ["", "Mars/Olympus", "UTC+5:30", "Not/AZone"])
def test_notification_timezone_rejects_invalid_zone(timezone):
    with pytest.raises(ValidationError):
        NotificationPreferencesUpdate(timezone=timezone)


@pytest.mark.parametrize("days", [[0], [1, 0], [7, 3, 1, 0], [2, 1, 0]])
def test_notification_lead_days_are_normalized(days):
    value = NotificationPreferencesUpdate(reminder_lead_days=days)
    assert value.reminder_lead_days == sorted(days, reverse=True)


@pytest.mark.parametrize("days", [[], [1, 1], [-1], [8], [1, 2, 3, 7, 0, 0]])
def test_notification_lead_days_reject_invalid_values(days):
    with pytest.raises(ValidationError):
        NotificationPreferencesUpdate(reminder_lead_days=days)


@pytest.mark.parametrize("status", ["read", "dismissed"])
def test_notification_status_accepts_supported_terminal_states(status):
    assert NotificationStatusUpdate(status=status).status == status


@pytest.mark.parametrize("status", ["unread", "deleted", "sent", "READ"])
def test_notification_status_rejects_unsupported_states(status):
    with pytest.raises(ValidationError):
        NotificationStatusUpdate(status=status)


@pytest.mark.parametrize("platform", ["web", "android", "ios"])
def test_push_subscription_accepts_supported_platforms(platform):
    value = PushSubscriptionCreate(platform=platform, endpoint="https://push.example.test/e")
    assert value.platform == platform


@pytest.mark.parametrize("endpoint", ["http://push.example.test/e", "ftp://push.example.test/e"])
def test_push_subscription_rejects_non_https_endpoints(endpoint):
    with pytest.raises(ValidationError):
        PushSubscriptionCreate(platform="web", endpoint=endpoint)


@pytest.mark.parametrize(
    "event",
    [
        "action.proposed",
        "approval.granted",
        "approval.rejected",
        "action.execution_started",
        "action.execution_succeeded",
        "action.execution_failed",
        "action.retry_scheduled",
        "*",
    ],
)
def test_webhook_accepts_each_supported_event(event):
    value = WebhookSubscriptionCreate(
        name="  Test Hook  ",
        target_url="https://hooks.example.test/receive",
        event_types=[event],
    )
    assert value.name == "Test Hook"
    assert value.event_types == [event]


@pytest.mark.parametrize(
    "target",
    [
        "http://hooks.example.test/receive",
        "https://localhost/receive",
        "https://localhost.localdomain/receive",
        "https://service.local/receive",
    ],
)
def test_webhook_rejects_unsafe_target_urls(target):
    with pytest.raises(ValidationError):
        WebhookSubscriptionCreate(name="Hook", target_url=target)


def test_webhook_event_list_deduplicates_without_reordering():
    value = WebhookSubscriptionCreate(
        name="Hook",
        target_url="https://hooks.example.test/receive",
        event_types=["approval.granted", "action.proposed", "approval.granted"],
    )
    assert value.event_types == ["approval.granted", "action.proposed"]


@pytest.mark.parametrize("question", ["", "x", "  "])
def test_agent_rejects_too_short_question(question):
    with pytest.raises(ValidationError):
        AgentRunRequest(question=question)


def test_agent_rejects_more_than_twenty_meetings():
    with pytest.raises(ValidationError):
        AgentRunRequest(
            question="Summarize project status",
            meeting_ids=[str(i) for i in range(21)],
        )


def test_agent_proposal_idempotency_key_has_minimum_length():
    with pytest.raises(ValidationError):
        AgentRunRequest(
            question="Prepare a follow up",
            create_proposal=True,
            idempotency_key="short",
        )


def test_mcp_request_requires_jsonrpc_2():
    with pytest.raises(ValidationError):
        McpRequest(jsonrpc="1.0", method="tools/list")


@pytest.mark.parametrize("decision", ["confirmed", "rejected"])
def test_commitment_review_only_allows_confirm_or_reject(decision):
    assert CommitmentReviewRequest(review_state=decision).review_state == decision


def test_commitment_carry_forward_requires_uuid_meeting_id():
    with pytest.raises(ValidationError):
        CommitmentCarryForwardRequest(meeting_id="not-a-uuid")


def test_commitment_close_trims_and_requires_evidence():
    value = CommitmentCloseRequest(closure_evidence="  Verified in Jira  ")
    assert value.closure_evidence == "Verified in Jira"
    with pytest.raises(ValidationError):
        CommitmentCloseRequest(closure_evidence="   ")


def test_memory_observation_correction_requires_nonempty_replacement():
    with pytest.raises(ValidationError):
        MemoryObservationReview(review_state="corrected", content=" ")
    assert (
        MemoryObservationReview(
            review_state="corrected", content="Corrected synthetic observation"
        ).content
        == "Corrected synthetic observation"
    )


def test_memory_decision_rejects_reversed_evidence_interval():
    with pytest.raises(ValidationError):
        MemoryDecisionCreate(
            title="Launch decision",
            decision_text="Launch after readiness review",
            evidence_start_seconds=30,
            evidence_end_seconds=20,
        )


def test_memory_decision_accepts_valid_evidence_interval():
    value = MemoryDecisionCreate(
        title="Launch decision",
        decision_text="Launch after readiness review",
        evidence_start_seconds=20,
        evidence_end_seconds=30,
    )
    assert value.evidence_end_seconds >= value.evidence_start_seconds


def test_memory_decision_revision_requires_at_least_one_change():
    with pytest.raises(ValidationError):
        MemoryDecisionRevisionCreate(expected_revision=1)


def test_memory_decision_revision_rejects_reversed_evidence_interval():
    with pytest.raises(ValidationError):
        MemoryDecisionRevisionCreate(
            expected_revision=2,
            evidence_start_seconds=40,
            evidence_end_seconds=10,
        )


def test_memory_supersession_requires_nonblank_change_note():
    with pytest.raises(ValidationError):
        MemoryDecisionSupersedeRequest(
            previous_decision_id="00000000-0000-0000-0000-000000000001",
            expected_revision=1,
            change_note="   ",
        )


def test_memory_relationship_rejects_invalid_entity_identifiers():
    with pytest.raises(ValidationError):
        MemoryRelationshipCreate(
            source_entity_id="not-a-uuid",
            target_entity_id="00000000-0000-0000-0000-000000000002",
            relationship_type="works_on",
        )


def test_workflow_compensation_requires_nonblank_reason_and_key():
    with pytest.raises(ValidationError):
        WorkflowCompensationCreate(reason="  ", idempotency_key="comp-key-0001")
    with pytest.raises(ValidationError):
        WorkflowCompensationCreate(reason="Reverse duplicate task", idempotency_key=" ")
    value = WorkflowCompensationCreate(
        reason=" Reverse duplicate task ",
        idempotency_key="comp-key-0001",
    )
    assert value.reason == "Reverse duplicate task"
    assert value.idempotency_key == "comp-key-0001"


def test_date_fixture_uses_calendar_date_not_timezone_conversion():
    assert date.fromisoformat("2026-12-05").isoformat() == "2026-12-05"
