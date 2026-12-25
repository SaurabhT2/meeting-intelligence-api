from __future__ import annotations

import base64
from email import message_from_bytes
from urllib.parse import parse_qs, urlparse

import httpx

from app.providers.google_workspace import (
    GOOGLE_SCOPES,
    GoogleCalendarEventConflictError,
    build_authorization_url,
    create_google_calendar_event,
    create_pkce_pair,
    delete_google_calendar_event,
    list_google_calendar_events,
    send_gmail_message,
    update_google_calendar_event,
)


def test_google_oauth_url_uses_state_and_pkce_s256() -> None:
    verifier, challenge = create_pkce_pair()
    url = build_authorization_url(
        "client-id", "https://api.example.com/callback", "state-value", challenge
    )
    params = parse_qs(urlparse(url).query)

    assert params["state"] == ["state-value"]
    assert params["code_challenge"] == [challenge]
    assert params["code_challenge_method"] == ["S256"]
    assert params["access_type"] == ["offline"]
    assert set(params["scope"][0].split()) == set(GOOGLE_SCOPES)
    assert len(verifier) >= 43


def test_gmail_adapter_sends_only_the_approved_message_payload() -> None:
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers["Authorization"]
        captured["raw"] = request.read().decode("utf-8")
        return httpx.Response(
            200,
            json={"id": "message-1", "threadId": "thread-1", "labelIds": ["SENT"]},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = send_gmail_message(
            client,
            "access-token",
            recipient="person@example.com",
            subject="Follow-up",
            body="Thanks for the discussion.",
        )

    encoded = captured["raw"].split('"raw":"', 1)[1].split('"', 1)[0]
    encoded += "=" * (-len(encoded) % 4)
    decoded = base64.urlsafe_b64decode(encoded)
    parsed = message_from_bytes(decoded)

    assert captured["authorization"] == "Bearer access-token"
    assert parsed["To"] == "person@example.com"
    assert parsed["Subject"] == "Follow-up"
    assert "Thanks for the discussion." in parsed.get_payload()
    assert result["message_id"] == "message-1"
    assert result["sent"] is True


def test_google_calendar_adapter_creates_event_with_explicit_times() -> None:
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.read()
        captured["authorization"] = request.headers["Authorization"]
        return httpx.Response(
            200,
            json={
                "id": "event-1",
                "htmlLink": "https://calendar.google.com/event/1",
                "status": "confirmed",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = create_google_calendar_event(
            client,
            "access-token",
            summary="Project review",
            start="2026-12-08T10:00:00+05:30",
            end="2026-12-08T10:30:00+05:30",
            timezone="Asia/Kolkata",
            attendees=["person@example.com"],
        )

    import json

    body = json.loads(captured["body"])
    assert captured["authorization"] == "Bearer access-token"
    assert body["start"]["dateTime"] == "2026-12-08T10:00:00+05:30"
    assert body["end"]["dateTime"] == "2026-12-08T10:30:00+05:30"
    assert body["attendees"] == [{"email": "person@example.com"}]
    assert result["event_id"] == "event-1"
    assert result["created"] is True


def test_google_calendar_list_supports_time_window_and_pagination() -> None:
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers["Authorization"]
        return httpx.Response(
            200,
            json={
                "items": [{"id": "event-1", "summary": "Planning"}],
                "nextPageToken": "page-2",
                "nextSyncToken": "sync-1",
                "timeZone": "Asia/Kolkata",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = list_google_calendar_events(
            client,
            "access-token",
            time_min="2026-12-01T00:00:00+05:30",
            time_max="2026-12-31T23:59:59+05:30",
            page_token="page-1",
            max_results=75,
            conference_data_version=1,
        )

    from urllib.parse import parse_qs, urlparse

    params = parse_qs(urlparse(captured["url"]).query)
    assert captured["authorization"] == "Bearer access-token"
    assert params["timeMin"] == ["2026-12-01T00:00:00+05:30"]
    assert params["timeMax"] == ["2026-12-31T23:59:59+05:30"]
    assert params["pageToken"] == ["page-1"]
    assert params["maxResults"] == ["75"]
    assert params["singleEvents"] == ["true"]
    assert params["showDeleted"] == ["true"]
    assert "orderBy" not in params
    assert params["conferenceDataVersion"] == ["1"]
    assert result["items"][0]["id"] == "event-1"
    assert result["next_page_token"] == "page-2"
    assert result["next_sync_token"] == "sync-1"


def test_google_calendar_incremental_sync_uses_sync_token_without_initial_query_params() -> None:
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(200, json={"items": [], "nextSyncToken": "sync-2"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = list_google_calendar_events(
            client, "access-token", sync_token="sync-1", page_token="page-2"
        )

    from urllib.parse import parse_qs, urlparse

    params = parse_qs(urlparse(captured["url"]).query)
    assert params["syncToken"] == ["sync-1"]
    assert params["pageToken"] == ["page-2"]
    assert "timeMin" not in params
    assert "timeMax" not in params
    assert "orderBy" not in params
    assert params["singleEvents"] == ["true"]
    assert params["showDeleted"] == ["true"]
    assert result["next_sync_token"] == "sync-2"


def test_google_calendar_incremental_sync_rejects_time_window() -> None:
    import pytest

    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200))) as client:
        with pytest.raises(ValueError):
            list_google_calendar_events(
                client,
                "access-token",
                sync_token="sync-1",
                time_min="2026-12-01T00:00:00Z",
            )


def test_gmail_history_uses_metadata_scope_compatible_incremental_endpoint() -> None:
    from app.providers.google_workspace import list_gmail_history

    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers["Authorization"]
        return httpx.Response(
            200,
            json={
                "history": [
                    {"id": "h2", "messagesAdded": [{"message": {"id": "bounce-1"}}]},
                    {"id": "h3", "messagesAdded": [{"message": {"id": "bounce-1"}}]},
                ],
                "historyId": "h4",
                "nextPageToken": "page-2",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = list_gmail_history(client, "access-token", start_history_id="h1", max_results=80)

    from urllib.parse import parse_qs, urlparse

    params = parse_qs(urlparse(captured["url"]).query)
    assert captured["authorization"] == "Bearer access-token"
    assert params["startHistoryId"] == ["h1"]
    assert params["maxResults"] == ["80"]
    assert params["historyTypes"] == ["messageAdded"]
    assert result == {
        "message_ids": ["bounce-1"],
        "next_page_token": "page-2",
        "history_id": "h4",
    }


def test_gmail_metadata_adapter_requests_headers_only() -> None:
    from app.providers.google_workspace import get_gmail_message_metadata

    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(
            200,
            json={
                "id": "bounce-1",
                "historyId": "h2",
                "labelIds": ["INBOX"],
                "payload": {
                    "headers": [
                        {
                            "name": "From",
                            "value": "Mail Delivery Subsystem <mailer-daemon@example.com>",
                        },
                        {"name": "Subject", "value": "Delivery Status Notification (Failure)"},
                        {
                            "name": "Content-Type",
                            "value": "multipart/report; report-type=delivery-status",
                        },
                        {"name": "In-Reply-To", "value": "<original@example.com>"},
                    ]
                },
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = get_gmail_message_metadata(client, "access-token", "bounce-1")

    from urllib.parse import parse_qs, urlparse

    params = parse_qs(urlparse(captured["url"]).query)
    assert params["format"] == ["metadata"]
    assert "metadataHeaders" in params
    assert result["headers"]["in-reply-to"] == "<original@example.com>"


def test_gmail_bounce_classifier_requires_daemon_and_dsn_evidence() -> None:
    from app.providers.google_workspace import classify_gmail_delivery_failure

    result = classify_gmail_delivery_failure(
        {
            "id": "bounce-1",
            "headers": {
                "from": "Mail Delivery Subsystem <mailer-daemon@example.com>",
                "subject": "Delivery Status Notification (Failure)",
                "content-type": "multipart/report; report-type=delivery-status",
                "in-reply-to": "<original@example.com>",
            },
        }
    )
    assert result is not None
    assert result["message_id"] == "bounce-1"
    assert result["in_reply_to"] == "<original@example.com>"
    assert result["evidence_type"] == "gmail_metadata_headers"
    assert (
        classify_gmail_delivery_failure(
            {
                "id": "ordinary-1",
                "headers": {
                    "from": "colleague@example.com",
                    "subject": "Delivery Status Notification",
                },
            }
        )
        is None
    )


def test_google_calendar_update_uses_approved_etag_and_patch_allowlist() -> None:
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": "event-1",
                    "etag": '"v1"',
                    "summary": "Original title",
                    "location": "Room 2",
                    "start": {"dateTime": "2026-12-26T10:00:00+05:30"},
                    "end": {"dateTime": "2026-12-26T10:30:00+05:30"},
                },
            )
        return httpx.Response(
            200,
            json={"id": "event-1", "etag": '"v2"', "status": "confirmed"},
        )

    with httpx.Client(
        base_url="https://www.googleapis.com/calendar/v3",
        transport=httpx.MockTransport(handler),
    ) as client:
        result = update_google_calendar_event(
            client,
            "access-token",
            event_id="event-1",
            expected_etag='"v1"',
            updates={"summary": "Updated review"},
            send_updates="none",
        )

    assert [request.method for request in captured] == ["GET", "PUT"]
    assert captured[1].headers["If-Match"] == '"v1"'
    assert captured[1].url.params["sendUpdates"] == "none"
    assert b'"summary":"Updated review"' in captured[1].content
    assert b'"location":"Room 2"' in captured[1].content
    assert b'"start":{"dateTime":"2026-12-26T10:00:00+05:30"}' in captured[1].content
    assert result["updated"] is True
    assert result["etag"] == '"v2"'


def test_google_calendar_update_rejects_stale_etag_before_patch() -> None:
    methods = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        return httpx.Response(200, json={"id": "event-1", "etag": '"v2"'})

    with httpx.Client(
        base_url="https://www.googleapis.com/calendar/v3",
        transport=httpx.MockTransport(handler),
    ) as client:
        import pytest

        with pytest.raises(GoogleCalendarEventConflictError) as error:
            update_google_calendar_event(
                client,
                "access-token",
                event_id="event-1",
                expected_etag='"v1"',
                updates={"summary": "Do not overwrite newer edit"},
            )

    assert methods == ["GET"]
    assert error.value.expected_etag == '"v1"'
    assert error.value.actual_etag == '"v2"'


def test_google_calendar_update_rejects_unapproved_patch_fields() -> None:
    import pytest

    with httpx.Client(
        base_url="https://www.googleapis.com/calendar/v3",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
    ) as client:
        with pytest.raises(ValueError, match="approved event fields"):
            update_google_calendar_event(
                client,
                "access-token",
                event_id="event-1",
                expected_etag='"v1"',
                updates={"organizer": {"email": "attacker@example.com"}},
            )


def test_google_calendar_delete_uses_etag_precondition_and_is_idempotent() -> None:
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"id": "event-1", "etag": '"v1"'})
        return httpx.Response(204)

    with httpx.Client(
        base_url="https://www.googleapis.com/calendar/v3",
        transport=httpx.MockTransport(handler),
    ) as client:
        result = delete_google_calendar_event(
            client,
            "access-token",
            event_id="event-1",
            expected_etag='"v1"',
            send_updates="none",
        )

    assert [request.method for request in captured] == ["GET", "DELETE"]
    assert captured[1].headers["If-Match"] == '"v1"'
    assert result["deleted"] is True
    assert result["already_absent"] is False


def test_google_calendar_update_reports_provider_race_as_conflict() -> None:
    methods = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "GET":
            etag = '"v1"' if len(methods) == 1 else '"v3"'
            return httpx.Response(200, json={"id": "event-1", "etag": etag})
        return httpx.Response(412)

    with httpx.Client(
        base_url="https://www.googleapis.com/calendar/v3",
        transport=httpx.MockTransport(handler),
    ) as client:
        import pytest

        with pytest.raises(GoogleCalendarEventConflictError) as error:
            update_google_calendar_event(
                client,
                "access-token",
                event_id="event-1",
                expected_etag='"v1"',
                updates={"summary": "Concurrent edit"},
            )

    assert methods == ["GET", "PUT", "GET"]
    assert error.value.actual_etag == '"v3"'


def test_google_calendar_delete_treats_missing_event_as_idempotent() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    with httpx.Client(
        base_url="https://www.googleapis.com/calendar/v3",
        transport=httpx.MockTransport(handler),
    ) as client:
        result = delete_google_calendar_event(
            client,
            "access-token",
            event_id="event-already-gone",
            expected_etag='"v1"',
        )

    assert result["deleted"] is True
    assert result["already_absent"] is True


def test_google_calendar_update_requires_start_and_end_together() -> None:
    import pytest

    with httpx.Client(
        base_url="https://www.googleapis.com/calendar/v3",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
    ) as client:
        with pytest.raises(ValueError, match="start and end must be updated together"):
            update_google_calendar_event(
                client,
                "access-token",
                event_id="event-1",
                expected_etag='"v1"',
                updates={"start": {"dateTime": "2026-12-26T10:00:00+05:30"}},
            )
