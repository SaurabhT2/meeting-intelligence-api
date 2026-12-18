"""Google Workspace Events API adapter for Meet per-space subscriptions."""

from __future__ import annotations

import re
from typing import Any

import httpx

GOOGLE_WORKSPACE_EVENTS_BASE_URL = "https://workspaceevents.googleapis.com/v1"
MEET_WORKSPACE_EVENT_TYPES = (
    "google.workspace.meet.conference.v2.started",
    "google.workspace.meet.transcript.v2.fileGenerated",
)
_MEET_SPACE_PATTERN = re.compile(r"^//meet\.googleapis\.com/spaces/[A-Za-z0-9_-]+$")
_PUBSUB_TOPIC_PATTERN = re.compile(r"^projects/[A-Za-z0-9:._-]+/topics/[A-Za-z0-9._~-]+$")
_SUBSCRIPTION_PATTERN = re.compile(r"^subscriptions/[A-Za-z0-9_-]+$")
_OPERATION_PATTERN = re.compile(r"^operations/[A-Za-z0-9_-]+$")


class GoogleWorkspaceEventsAdapter:
    """Create, inspect, renew and delete a user's Meet Workspace Events subscription."""

    def __init__(self, *, access_token: str, client: httpx.AsyncClient) -> None:
        self._access_token = access_token
        self._client = client

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._access_token}"}

    async def create_meet_space_subscription(
        self,
        *,
        target_resource: str,
        pubsub_topic_name: str,
        ttl_seconds: int = 604800,
    ) -> dict[str, Any]:
        if not _MEET_SPACE_PATTERN.fullmatch(target_resource):
            raise ValueError("Meet target resource must be a canonical space resource.")
        if not _PUBSUB_TOPIC_PATTERN.fullmatch(pubsub_topic_name):
            raise ValueError("Pub/Sub topic must be a full Google Cloud topic resource.")
        if not 60 <= ttl_seconds <= 604800:
            raise ValueError("Meet Workspace Event TTL must be between 60 seconds and 7 days.")

        response = await self._client.post(
            "/subscriptions",
            headers=self._headers(),
            json={
                "targetResource": target_resource,
                "eventTypes": list(MEET_WORKSPACE_EVENT_TYPES),
                "notificationEndpoint": {"pubsubTopic": pubsub_topic_name},
                "ttl": f"{ttl_seconds}s",
            },
        )
        response.raise_for_status()
        operation = response.json()
        if not isinstance(operation, dict) or not isinstance(operation.get("name"), str):
            raise RuntimeError("Google Workspace Events API returned no operation resource.")
        return operation

    async def create_meet_user_subscription(
        self,
        *,
        target_resource: str,
        pubsub_topic_name: str,
        ttl_seconds: int = 604800,
    ) -> dict[str, Any]:
        """Subscribe to conferences owned by the authenticated Google user."""
        if not re.fullmatch(
            r"//cloudidentity\.googleapis\.com/users/[0-9]+", target_resource
        ):
            raise ValueError(
                "Meet user target resource must be a canonical Cloud Identity user resource."
            )
        if not _PUBSUB_TOPIC_PATTERN.fullmatch(pubsub_topic_name):
            raise ValueError("Pub/Sub topic must be a full Google Cloud topic resource.")
        if not 60 <= ttl_seconds <= 604800:
            raise ValueError("Meet Workspace Event TTL must be between 60 seconds and 7 days.")

        response = await self._client.post(
            "/subscriptions",
            headers=self._headers(),
            json={
                "targetResource": target_resource,
                "eventTypes": list(MEET_WORKSPACE_EVENT_TYPES),
                "notificationEndpoint": {"pubsubTopic": pubsub_topic_name},
                "ttl": f"{ttl_seconds}s",
            },
        )
        response.raise_for_status()
        operation = response.json()
        if not isinstance(operation, dict) or not isinstance(operation.get("name"), str):
            raise RuntimeError("Google Workspace Events API returned no operation resource.")
        return operation

    async def get_operation(self, operation_name: str) -> dict[str, Any]:
        if not _OPERATION_PATTERN.fullmatch(operation_name):
            raise ValueError("Workspace Events operation name is invalid.")
        response = await self._client.get(
            f"/{operation_name}",
            headers=self._headers(),
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise RuntimeError("Google Workspace Events operation response is invalid.")
        return result

    async def get_subscription(self, subscription_name: str) -> dict[str, Any]:
        if not _SUBSCRIPTION_PATTERN.fullmatch(subscription_name):
            raise ValueError("Workspace Events subscription name is invalid.")
        response = await self._client.get(
            f"/{subscription_name}",
            headers=self._headers(),
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise RuntimeError("Google Workspace Events subscription response is invalid.")
        return result

    async def renew_subscription(
        self,
        subscription_name: str,
        *,
        ttl_seconds: int = 604800,
    ) -> dict[str, Any]:
        if not _SUBSCRIPTION_PATTERN.fullmatch(subscription_name):
            raise ValueError("Workspace Events subscription name is invalid.")
        if not 60 <= ttl_seconds <= 604800:
            raise ValueError("Meet Workspace Event TTL must be between 60 seconds and 7 days.")
        response = await self._client.patch(
            f"/{subscription_name}",
            headers=self._headers(),
            params={"updateMask": "ttl"},
            json={"ttl": f"{ttl_seconds}s"},
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise RuntimeError("Google Workspace Events renewal response is invalid.")
        return result

    async def delete_subscription(self, subscription_name: str) -> dict[str, Any]:
        if not _SUBSCRIPTION_PATTERN.fullmatch(subscription_name):
            raise ValueError("Workspace Events subscription name is invalid.")
        response = await self._client.delete(
            f"/{subscription_name}",
            headers=self._headers(),
        )
        response.raise_for_status()
        if not response.content:
            return {}
        result = response.json()
        if not isinstance(result, dict):
            raise RuntimeError("Google Workspace Events deletion response is invalid.")
        return result
