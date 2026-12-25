from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import UTC, datetime
from email.message import EmailMessage
from typing import Any
from urllib.parse import quote, urlencode

import httpx

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
GOOGLE_CALENDAR_EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
GOOGLE_SCOPES = (
    "openid",
    "email",
    "profile",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.metadata",
    "https://www.googleapis.com/auth/calendar.events",
)


def create_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def build_authorization_url(
    client_id: str, redirect_uri: str, state: str, code_challenge: str
) -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(GOOGLE_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def exchange_authorization_code(
    client: httpx.Client,
    *,
    code: str,
    verifier: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> dict[str, Any]:
    response = client.post(
        GOOGLE_TOKEN_URL,
        data={
            "code": code,
            "code_verifier": verifier,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
    )
    response.raise_for_status()
    token = response.json()
    if not isinstance(token.get("access_token"), str):
        raise ValueError("Google did not return an access token.")
    if not isinstance(token.get("refresh_token"), str):
        raise ValueError(
            "Google did not return a refresh token. Revoke the previous app grant and reconnect."
        )
    return token


def fetch_google_profile(client: httpx.Client, access_token: str) -> dict[str, Any]:
    response = client.get(
        GOOGLE_USERINFO_URL,
        headers={"Authorization": f"Bearer {access_token}"},
    )
    response.raise_for_status()
    profile = response.json()
    if not profile.get("email") or profile.get("email_verified") is not True:
        raise ValueError("Google account email could not be verified.")
    return profile


def refresh_google_access_token(
    client: httpx.Client, credentials: dict[str, Any], client_id: str, client_secret: str
) -> dict[str, Any]:
    response = client.post(
        GOOGLE_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": credentials["refresh_token"],
            "grant_type": "refresh_token",
        },
    )
    response.raise_for_status()
    refreshed = response.json()
    access_token = refreshed.get("access_token")
    if not isinstance(access_token, str):
        raise ValueError("Google token refresh did not return an access token.")
    expires_at = int(datetime.now(UTC).timestamp()) + int(refreshed.get("expires_in", 3600))
    return {
        **credentials,
        "access_token": access_token,
        "refresh_token": credentials["refresh_token"],
        "expires_at": expires_at,
    }


def ensure_fresh_access_token(
    client: httpx.Client,
    credentials: dict[str, Any],
    client_id: str,
    client_secret: str,
) -> dict[str, Any]:
    expires_at = int(credentials.get("expires_at") or 0)
    if expires_at > int(datetime.now(UTC).timestamp()) + 90:
        return credentials
    return refresh_google_access_token(client, credentials, client_id, client_secret)


def send_gmail_message(
    client: httpx.Client,
    access_token: str,
    *,
    recipient: str,
    subject: str,
    body: str,
    cc: list[str] | None = None,
    reply_to: str | None = None,
) -> dict[str, Any]:
    message = EmailMessage()
    message["To"] = recipient
    message["Subject"] = subject
    if cc:
        message["Cc"] = ", ".join(cc)
    if reply_to:
        message["Reply-To"] = reply_to
    message.set_content(body)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii").rstrip("=")
    response = client.post(
        GMAIL_SEND_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        json={"raw": raw},
    )
    response.raise_for_status()
    result = response.json()
    return {
        "provider": "gmail",
        "message_id": result.get("id"),
        "thread_id": result.get("threadId"),
        "label_ids": result.get("labelIds", []),
        "sent": True,
    }


def list_google_calendar_events(
    client: httpx.Client,
    access_token: str,
    *,
    time_min: str | None = None,
    time_max: str | None = None,
    page_token: str | None = None,
    sync_token: str | None = None,
    max_results: int = 100,
    conference_data_version: int | None = None,
) -> dict[str, Any]:
    """List one page or fetch an incremental primary-calendar sync page."""
    params: dict[str, Any] = {"maxResults": min(max(max_results, 1), 2500)}
    # Keep the recurrence-expansion and deletion parameters identical across the
    # initial and incremental requests. Google forbids orderBy with syncToken.
    params["singleEvents"] = "true"
    params["showDeleted"] = "true"
    if sync_token:
        if time_min or time_max:
            raise ValueError("time_min/time_max cannot be combined with a sync token.")
        params["syncToken"] = sync_token
    else:
        if time_min:
            params["timeMin"] = time_min
        if time_max:
            params["timeMax"] = time_max
    if page_token:
        params["pageToken"] = page_token
    if conference_data_version is not None:
        if conference_data_version not in (0, 1):
            raise ValueError("conference_data_version must be 0 or 1.")
        params["conferenceDataVersion"] = conference_data_version
    response = client.get(
        GOOGLE_CALENDAR_EVENTS_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        params=params,
    )
    response.raise_for_status()
    result = response.json()
    return {
        "provider": "google_calendar",
        "items": result.get("items", []),
        "next_page_token": result.get("nextPageToken"),
        "next_sync_token": result.get("nextSyncToken"),
        "time_zone": result.get("timeZone"),
    }


def create_google_calendar_event(
    client: httpx.Client,
    access_token: str,
    *,
    summary: str,
    start: str,
    end: str,
    timezone: str = "UTC",
    description: str | None = None,
    location: str | None = None,
    attendees: list[str] | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "summary": summary,
        "start": {"dateTime": start, "timeZone": timezone},
        "end": {"dateTime": end, "timeZone": timezone},
    }
    if event_id:
        event["id"] = event_id
    if description:
        event["description"] = description
    if location:
        event["location"] = location
    if attendees:
        event["attendees"] = [{"email": email} for email in attendees]
    response = client.post(
        GOOGLE_CALENDAR_EVENTS_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        json=event,
    )
    if response.status_code == 409 and event_id:
        existing = client.get(
            f"{GOOGLE_CALENDAR_EVENTS_URL}/{event_id}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        existing.raise_for_status()
        result = existing.json()
        replayed = True
    else:
        response.raise_for_status()
        result = response.json()
        replayed = False
    return {
        "provider": "google_calendar",
        "event_id": result.get("id"),
        "html_link": result.get("htmlLink"),
        "status": result.get("status"),
        "created": True,
        "idempotent_replay": replayed,
    }


class GoogleCalendarEventConflictError(RuntimeError):
    """An event changed after the approved action was prepared."""

    def __init__(self, event_id: str, expected_etag: str, actual_etag: str | None) -> None:
        self.event_id = event_id
        self.expected_etag = expected_etag
        self.actual_etag = actual_etag
        super().__init__(
            f"Calendar event {event_id} changed after approval "
            f"(expected ETag {expected_etag}, current ETag {actual_etag or 'unavailable'}). "
            "Review the latest event and submit a new approved action."
        )


def get_google_calendar_event(
    client: httpx.Client, access_token: str, event_id: str
) -> dict[str, Any]:
    if not isinstance(event_id, str) or not event_id.strip() or len(event_id) > 1024:
        raise ValueError("A valid Google Calendar event ID is required.")
    response = client.get(
        f"{GOOGLE_CALENDAR_EVENTS_URL}/{quote(event_id, safe='')}",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or not isinstance(result.get("id"), str):
        raise ValueError("Google Calendar returned an invalid event.")
    return result


def update_google_calendar_event(
    client: httpx.Client,
    access_token: str,
    *,
    event_id: str,
    expected_etag: str,
    updates: dict[str, Any],
    send_updates: str = "none",
) -> dict[str, Any]:
    """Update approved fields using a GET/PUT ETag precondition and preserve other fields."""
    allowed_fields = {"summary", "description", "location", "start", "end", "attendees"}
    if not isinstance(expected_etag, str) or not expected_etag.strip() or len(expected_etag) > 512:
        raise ValueError("The approved Calendar update must include the event ETag.")
    if not isinstance(updates, dict) or not updates or set(updates) - allowed_fields:
        raise ValueError("Calendar updates must contain only approved event fields.")
    if send_updates not in {"none", "all", "externalOnly"}:
        raise ValueError("Unsupported Calendar attendee notification mode.")
    if "summary" in updates and (
        not isinstance(updates["summary"], str) or not updates["summary"].strip()
    ):
        raise ValueError("Calendar event summary must not be blank.")
    if ("start" in updates) != ("end" in updates):
        raise ValueError("Calendar event start and end must be updated together.")
    for field in ("start", "end"):
        if field in updates:
            value = updates[field]
            if not isinstance(value, dict) or not any(
                isinstance(value.get(key), str) and value[key].strip()
                for key in ("dateTime", "date")
            ):
                raise ValueError(f"Calendar event {field} must include dateTime or date.")
    for field in ("description", "location"):
        if field in updates and updates[field] is not None and not isinstance(updates[field], str):
            raise ValueError(f"Calendar event {field} must be a string or null.")
    if "attendees" in updates:
        attendees = updates["attendees"]
        if not isinstance(attendees, list) or any(
            not isinstance(item, dict)
            or not isinstance(item.get("email"), str)
            or "@" not in item["email"]
            for item in attendees
        ):
            raise ValueError("Calendar attendees must be a list of email objects.")

    current = get_google_calendar_event(client, access_token, event_id)
    actual_etag = current.get("etag")
    if actual_etag != expected_etag:
        raise GoogleCalendarEventConflictError(event_id, expected_etag, actual_etag)

    # Google recommends GET + conditional PUT for lower quota use than PATCH.
    # Merge only approved changes into the full provider resource so unrelated fields survive.
    updated_event = {**current, **updates}
    response = client.put(
        f"{GOOGLE_CALENDAR_EVENTS_URL}/{quote(event_id, safe='')}",
        headers={
            "Authorization": f"Bearer {access_token}",
            "If-Match": expected_etag,
        },
        params={"sendUpdates": send_updates},
        json=updated_event,
    )
    if response.status_code == 412:
        latest = None
        try:
            latest = get_google_calendar_event(client, access_token, event_id).get("etag")
        except httpx.HTTPError:
            pass
        raise GoogleCalendarEventConflictError(event_id, expected_etag, latest)
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or result.get("id") != event_id:
        raise ValueError("Google Calendar returned an invalid update response.")
    return {
        "provider": "google_calendar",
        "event_id": result.get("id"),
        "html_link": result.get("htmlLink"),
        "status": result.get("status"),
        "etag": result.get("etag"),
        "updated": True,
        "send_updates": send_updates,
    }


def delete_google_calendar_event(
    client: httpx.Client,
    access_token: str,
    *,
    event_id: str,
    expected_etag: str,
    send_updates: str = "none",
) -> dict[str, Any]:
    """Delete only the exact event version approved by the owner."""
    if not isinstance(expected_etag, str) or not expected_etag.strip() or len(expected_etag) > 512:
        raise ValueError("The approved Calendar deletion must include the event ETag.")
    if send_updates not in {"none", "all", "externalOnly"}:
        raise ValueError("Unsupported Calendar attendee notification mode.")
    try:
        current = get_google_calendar_event(client, access_token, event_id)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return {
                "provider": "google_calendar",
                "event_id": event_id,
                "deleted": True,
                "already_absent": True,
            }
        raise
    actual_etag = current.get("etag")
    if actual_etag != expected_etag:
        raise GoogleCalendarEventConflictError(event_id, expected_etag, actual_etag)
    response = client.delete(
        f"{GOOGLE_CALENDAR_EVENTS_URL}/{quote(event_id, safe='')}",
        headers={
            "Authorization": f"Bearer {access_token}",
            "If-Match": expected_etag,
        },
        params={"sendUpdates": send_updates},
    )
    if response.status_code == 412:
        latest = None
        try:
            latest = get_google_calendar_event(client, access_token, event_id).get("etag")
        except httpx.HTTPError:
            pass
        raise GoogleCalendarEventConflictError(event_id, expected_etag, latest)
    if response.status_code == 404:
        return {
            "provider": "google_calendar",
            "event_id": event_id,
            "deleted": True,
            "already_absent": True,
        }
    response.raise_for_status()
    return {
        "provider": "google_calendar",
        "event_id": event_id,
        "deleted": True,
        "already_absent": False,
        "send_updates": send_updates,
    }


GMAIL_PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
GMAIL_HISTORY_URL = "https://gmail.googleapis.com/gmail/v1/users/me/history"
GMAIL_MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
GMAIL_DELIVERY_METADATA_HEADERS = (
    "From",
    "Subject",
    "Content-Type",
    "Auto-Submitted",
    "Message-ID",
    "In-Reply-To",
    "References",
    "X-Failed-Recipients",
    "Final-Recipient",
    "Action",
    "Status",
)


def get_gmail_profile_history_id(client: httpx.Client, access_token: str) -> str:
    response = client.get(
        GMAIL_PROFILE_URL,
        headers={"Authorization": f"Bearer {access_token}"},
    )
    response.raise_for_status()
    history_id = response.json().get("historyId")
    if not isinstance(history_id, str) or not history_id:
        raise ValueError("Gmail profile did not return a history cursor.")
    return history_id


def list_gmail_history(
    client: httpx.Client,
    access_token: str,
    *,
    start_history_id: str,
    page_token: str | None = None,
    max_results: int = 100,
) -> dict[str, Any]:
    if not start_history_id:
        raise ValueError("A Gmail history cursor is required.")
    params: dict[str, Any] = {
        "startHistoryId": start_history_id,
        "maxResults": min(max(max_results, 1), 500),
        "historyTypes": "messageAdded",
    }
    if page_token:
        params["pageToken"] = page_token
    response = client.get(
        GMAIL_HISTORY_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        params=params,
    )
    response.raise_for_status()
    result = response.json()
    message_ids: list[str] = []
    seen: set[str] = set()
    for record in result.get("history", []):
        for added in record.get("messagesAdded", []):
            message = added.get("message") or {}
            message_id = message.get("id")
            if isinstance(message_id, str) and message_id and message_id not in seen:
                seen.add(message_id)
                message_ids.append(message_id)
    return {
        "message_ids": message_ids,
        "next_page_token": result.get("nextPageToken"),
        "history_id": result.get("historyId") or start_history_id,
    }


def get_gmail_message_metadata(
    client: httpx.Client, access_token: str, message_id: str
) -> dict[str, Any]:
    response = client.get(
        f"{GMAIL_MESSAGES_URL}/{message_id}",
        headers={"Authorization": f"Bearer {access_token}"},
        params={
            "format": "metadata",
            "metadataHeaders": list(GMAIL_DELIVERY_METADATA_HEADERS),
        },
    )
    response.raise_for_status()
    message = response.json()
    headers = {
        str(item.get("name", "")).lower(): str(item.get("value", ""))
        for item in (message.get("payload") or {}).get("headers", [])
        if item.get("name")
    }
    return {
        "id": message.get("id"),
        "thread_id": message.get("threadId"),
        "history_id": message.get("historyId"),
        "label_ids": message.get("labelIds", []),
        "headers": headers,
    }


def classify_gmail_delivery_failure(metadata: dict[str, Any]) -> dict[str, str] | None:
    """Recognize a DSN from headers only; never reads a message body."""
    headers = metadata.get("headers") or {}
    sender = str(headers.get("from") or "").lower()
    subject = str(headers.get("subject") or "").lower()
    content_type = str(headers.get("content-type") or "").lower()
    action = str(headers.get("action") or "").lower()
    status = str(headers.get("status") or "").strip()
    failed_recipients = str(headers.get("x-failed-recipients") or "")
    final_recipient = str(headers.get("final-recipient") or "")
    daemon_sender = "mailer-daemon" in sender or "postmaster" in sender
    dsn_subject = any(
        phrase in subject
        for phrase in (
            "delivery status notification",
            "undelivered mail",
            "mail delivery failed",
            "delivery failure",
            "delivery incomplete",
        )
    )
    dsn_content_type = "multipart/report" in content_type and "delivery-status" in content_type
    explicit_failure = action == "failed" and status.startswith("5.")
    if not daemon_sender or not (dsn_subject or dsn_content_type or explicit_failure):
        return None
    return {
        "message_id": str(metadata.get("id") or ""),
        "in_reply_to": str(headers.get("in-reply-to") or ""),
        "references": str(headers.get("references") or ""),
        "failed_recipients": failed_recipients or final_recipient,
        "subject": str(headers.get("subject") or "")[:240],
        "evidence_type": "gmail_metadata_headers",
    }
