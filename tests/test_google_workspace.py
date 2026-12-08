from __future__ import annotations

import base64
from email import message_from_bytes
from urllib.parse import parse_qs, urlparse

import httpx

from app.providers.google_workspace import (
    GOOGLE_SCOPES,
    build_authorization_url,
    create_google_calendar_event,
    create_pkce_pair,
    list_google_calendar_events,
    send_gmail_message,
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
        )

    from urllib.parse import parse_qs, urlparse

    params = parse_qs(urlparse(captured["url"]).query)
    assert captured["authorization"] == "Bearer access-token"
    assert params["timeMin"] == ["2026-12-01T00:00:00+05:30"]
    assert params["timeMax"] == ["2026-12-31T23:59:59+05:30"]
    assert params["pageToken"] == ["page-1"]
    assert params["maxResults"] == ["75"]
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
    assert "singleEvents" not in params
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
