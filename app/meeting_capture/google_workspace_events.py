"""Authenticated Google Workspace Events Pub/Sub push validation.

This module validates the transport envelope only. It does not infer an owner from
provider payload data; ownership is resolved from the registered subscription in MI.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from typing import Any

import jwt

GOOGLE_OIDC_CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}
ALLOWED_MEET_EVENT_TYPES = {
    "google.workspace.meet.conference.v2.started",
    "google.workspace.meet.transcript.v2.fileGenerated",
}
_SUBSCRIPTION_PATTERN = re.compile(
    r"^projects/([A-Za-z0-9:._-]{1,256})/subscriptions/([A-Za-z0-9._~-]{1,255})$"
)
_jwks_client = jwt.PyJWKClient(GOOGLE_OIDC_CERTS_URL, cache_jwk_set=True)


class GooglePushValidationError(ValueError):
    """The push request is not an authenticated, supported Workspace event."""


@dataclass(frozen=True)
class GoogleMeetPushEvent:
    subscription_name: str
    pubsub_message_id: str
    event_id: str
    event_type: str
    subject: str
    event_data: dict[str, Any]


def verify_google_pubsub_push_token(
    authorization: str | None,
    *,
    audience: str,
    service_account_email: str,
) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise GooglePushValidationError("Missing bearer token.")
    token = authorization[7:].strip()
    if not token or len(token) > 16384:
        raise GooglePushValidationError("Invalid bearer token.")
    try:
        signing_key = _jwks_client.get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token,
            signing_key,
            algorithms=["RS256"],
            audience=audience,
            options={"require": ["exp", "iat", "aud", "iss", "email"]},
            leeway=30,
        )
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise GooglePushValidationError("Google push token verification failed.") from exc

    if claims.get("iss") not in GOOGLE_ISSUERS:
        raise GooglePushValidationError("Unexpected token issuer.")
    if claims.get("email") != service_account_email:
        raise GooglePushValidationError("Unexpected push service account.")
    if claims.get("email_verified") not in (True, "true"):
        raise GooglePushValidationError("Push service account email is not verified.")
    return claims


def parse_google_meet_pubsub_push(
    payload: Any,
    *,
    expected_project_id: str,
) -> GoogleMeetPushEvent:
    if not isinstance(payload, dict):
        raise GooglePushValidationError("Pub/Sub push body must be an object.")
    subscription_name = payload.get("subscription")
    match = (
        _SUBSCRIPTION_PATTERN.fullmatch(subscription_name)
        if isinstance(subscription_name, str)
        else None
    )
    if not match or match.group(1) != expected_project_id:
        raise GooglePushValidationError("Unexpected Pub/Sub subscription resource.")

    message = payload.get("message")
    if not isinstance(message, dict):
        raise GooglePushValidationError("Pub/Sub message is missing.")
    pubsub_message_id = message.get("messageId")
    encoded_data = message.get("data")
    if not isinstance(pubsub_message_id, str) or not (1 <= len(pubsub_message_id) <= 256):
        raise GooglePushValidationError("Invalid Pub/Sub message ID.")
    if not isinstance(encoded_data, str) or len(encoded_data) > 400_000:
        raise GooglePushValidationError("Invalid Pub/Sub message data.")
    try:
        decoded = base64.b64decode(encoded_data, validate=True)
        event = json.loads(decoded)
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GooglePushValidationError("Pub/Sub data is not valid base64 JSON.") from exc

    if not isinstance(event, dict):
        raise GooglePushValidationError("Workspace event must be a JSON object.")
    event_id = event.get("id")
    event_type = event.get("type")
    subject = event.get("subject")
    event_data = event.get("data")
    if not isinstance(event_id, str) or not (1 <= len(event_id) <= 256):
        raise GooglePushValidationError("Workspace event ID is invalid.")
    if not isinstance(event_type, str) or event_type not in ALLOWED_MEET_EVENT_TYPES:
        raise GooglePushValidationError("Workspace event type is not allowed.")
    if not isinstance(subject, str) or not (1 <= len(subject) <= 1024):
        raise GooglePushValidationError("Workspace event subject is invalid.")
    if not isinstance(event_data, dict):
        raise GooglePushValidationError("Workspace event data must be an object.")
    if len(json.dumps(event_data, separators=(",", ":"))) > 256_000:
        raise GooglePushValidationError("Workspace event data exceeds the size limit.")

    return GoogleMeetPushEvent(
        subscription_name=subscription_name,
        pubsub_message_id=pubsub_message_id,
        event_id=event_id,
        event_type=event_type,
        subject=subject,
        event_data=event_data,
    )
