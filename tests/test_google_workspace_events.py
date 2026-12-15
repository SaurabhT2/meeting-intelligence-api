import base64
import json

import pytest

from app.meeting_capture.google_workspace_events import (
    GooglePushValidationError,
    parse_google_meet_pubsub_push,
    verify_google_pubsub_push_token,
)


def _push(event: dict, *, subscription: str = "projects/mi-dev/subscriptions/meet-events") -> dict:
    return {
        "subscription": subscription,
        "message": {
            "messageId": "pubsub-message-1",
            "data": base64.b64encode(json.dumps(event).encode()).decode(),
        },
    }


def _event(**overrides) -> dict:
    event = {
        "id": "cloud-event-1",
        "type": "google.workspace.meet.transcript.v2.fileGenerated",
        "subject": "//meet.googleapis.com/spaces/space-123/conferenceRecords/conf-123",
        "data": {
            "transcript": {
                "name": "conferenceRecords/conf-123/transcripts/transcript-1"
            }
        },
    }
    event.update(overrides)
    return event


def test_parse_google_meet_pubsub_push_extracts_only_allowlisted_event() -> None:
    parsed = parse_google_meet_pubsub_push(
        _push(_event()),
        expected_project_id="mi-dev",
    )
    assert parsed.event_id == "cloud-event-1"
    assert parsed.event_type == "google.workspace.meet.transcript.v2.fileGenerated"
    assert parsed.subscription_name == "projects/mi-dev/subscriptions/meet-events"
    assert parsed.event_data["transcript"]["name"].endswith("transcript-1")


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"subscription": "projects/other/subscriptions/meet-events"},
        {"subscription": "projects/mi-dev/subscriptions/meet-events", "message": {}},
    ],
)
def test_parse_google_meet_pubsub_push_rejects_malformed_or_foreign_envelope(payload) -> None:
    with pytest.raises(GooglePushValidationError):
        parse_google_meet_pubsub_push(payload, expected_project_id="mi-dev")


def test_parse_google_meet_pubsub_push_rejects_unapproved_event_type() -> None:
    with pytest.raises(GooglePushValidationError, match="not allowed"):
        parse_google_meet_pubsub_push(
            _push(_event(type="google.workspace.meet.participant.v2.joined")),
            expected_project_id="mi-dev",
        )


def test_parse_google_meet_pubsub_push_rejects_invalid_base64() -> None:
    payload = _push(_event())
    payload["message"]["data"] = "not-base64!"
    with pytest.raises(GooglePushValidationError):
        parse_google_meet_pubsub_push(payload, expected_project_id="mi-dev")


def test_google_pubsub_push_token_requires_bearer_and_configured_identity(monkeypatch) -> None:
    class FakeKey:
        key = "test-key"

    class FakeJwks:
        def get_signing_key_from_jwt(self, token):
            assert token == "signed-token"
            return FakeKey()

    monkeypatch.setattr(
        "app.meeting_capture.google_workspace_events._jwks_client",
        FakeJwks(),
    )
    monkeypatch.setattr(
        "app.meeting_capture.google_workspace_events.jwt.decode",
        lambda *args, **kwargs: {
            "iss": "https://accounts.google.com",
            "aud": "https://api.example.test/api/v1/meeting-capture/google-workspace/events/pubsub",
            "email": "pubsub-push@mi-dev.iam.gserviceaccount.com",
            "email_verified": True,
        },
    )
    claims = verify_google_pubsub_push_token(
        "Bearer signed-token",
        audience="https://api.example.test/api/v1/meeting-capture/google-workspace/events/pubsub",
        service_account_email="pubsub-push@mi-dev.iam.gserviceaccount.com",
    )
    assert claims["email_verified"] is True


def test_google_pubsub_push_token_rejects_wrong_service_account(monkeypatch) -> None:
    class FakeKey:
        key = "test-key"

    class FakeJwks:
        def get_signing_key_from_jwt(self, token):
            return FakeKey()

    monkeypatch.setattr(
        "app.meeting_capture.google_workspace_events._jwks_client",
        FakeJwks(),
    )
    monkeypatch.setattr(
        "app.meeting_capture.google_workspace_events.jwt.decode",
        lambda *args, **kwargs: {
            "iss": "https://accounts.google.com",
            "aud": "audience",
            "email": "attacker@example.test",
            "email_verified": True,
        },
    )
    with pytest.raises(GooglePushValidationError, match="service account"):
        verify_google_pubsub_push_token(
            "Bearer signed-token",
            audience="audience",
            service_account_email="pubsub-push@mi-dev.iam.gserviceaccount.com",
        )
