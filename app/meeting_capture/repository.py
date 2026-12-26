from datetime import UTC, datetime
from typing import Any

import httpx


class MeetingCaptureRepository:
    """Service-role persistence for provider capture state and artifact discovery."""

    def __init__(
        self,
        supabase_url: str,
        service_role_key: str,
        client: httpx.Client | None = None,
    ) -> None:
        if not supabase_url or not service_role_key:
            raise ValueError("Supabase URL and service-role key are required.")
        headers = {
            "apikey": service_role_key,
            "Authorization": f"Bearer {service_role_key}",
            "Content-Type": "application/json",
        }
        self._client = client or httpx.Client(
            base_url=f"{supabase_url.rstrip('/')}/rest/v1",
            headers=headers,
            timeout=30.0,
        )
        if client is not None:
            self._client.headers.update(headers)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._client.request(method, path.lstrip("/"), **kwargs)
        response.raise_for_status()
        if not response.content:
            return None
        return response.json()

    @staticmethod
    def _rpc_row(result: Any) -> dict[str, Any]:
        if isinstance(result, list):
            result = result[0] if result else None
        if not isinstance(result, dict):
            raise RuntimeError("Meeting capture operation returned an invalid response.")
        return result

    def create_oauth_state(
        self,
        owner_id: str,
        provider: str,
        state_hash: str,
        code_verifier: str,
        expires_at: str,
    ) -> None:
        self._request(
            "POST",
            "/meeting_capture_oauth_states",
            json={
                "owner_id": owner_id,
                "provider": provider,
                "state_hash": state_hash,
                "code_verifier": code_verifier,
                "expires_at": expires_at,
            },
            headers={"Prefer": "return=minimal"},
        )

    def consume_oauth_state(self, state_hash: str) -> dict[str, Any] | None:
        result = self._request(
            "POST",
            "/rpc/consume_meeting_capture_oauth_state",
            json={"p_state_hash": state_hash},
        )
        if isinstance(result, list):
            result = result[0] if result else None
        return result if isinstance(result, dict) else None

    def store_credentials(
        self,
        owner_id: str,
        provider: str,
        external_account_id: str,
        scopes: list[str],
        metadata: dict[str, Any],
        access_token: str,
        refresh_token: str,
        expires_at: int,
    ) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/rpc/store_meeting_capture_credentials",
            json={
                "p_owner_id": owner_id,
                "p_provider": provider,
                "p_external_account_id": external_account_id,
                "p_granted_scopes": scopes,
                "p_metadata": metadata,
                "p_access_token": access_token,
                "p_refresh_token": refresh_token,
                "p_expires_at": expires_at,
            },
        )
        return self._rpc_row(result)

    def get_credentials(self, owner_id: str, connection_id: str) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/rpc/get_meeting_capture_credentials",
            json={"p_owner_id": owner_id, "p_connection_id": connection_id},
        )
        return self._rpc_row(result)

    def list_connections(self, owner_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_capture_connections",
                params={
                    "select": (
                        "id,provider,external_account_id,status,granted_scopes,"
                        "metadata,connected_at,last_error_code,created_at,updated_at"
                    ),
                    "owner_id": f"eq.{owner_id}",
                    "order": "updated_at.desc",
                },
            )
            or []
        )

    def upsert_external_meeting_link(
        self, owner_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/external_meeting_links",
            params={
                "on_conflict": (
                    "owner_id,provider,external_account_id,provider_meeting_id,"
                    "provider_occurrence_id"
                )
            },
            json={"owner_id": owner_id, **payload},
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            raise RuntimeError("External meeting link was not saved.")
        return rows[0]

    def upsert_artifact(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/meeting_capture_artifacts",
            params={"on_conflict": "owner_id,provider,artifact_type,provider_artifact_id"},
            json={"owner_id": owner_id, **payload},
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            raise RuntimeError("Meeting capture artifact was not saved.")
        return rows[0]

    def ingest_transcript(
        self, owner_id: str, artifact_id: str, transcript: str, language: str | None = None
    ) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/rpc/ingest_meeting_capture_transcript",
            json={
                "p_owner_id": owner_id,
                "p_artifact_id": artifact_id,
                "p_transcript": transcript,
                "p_language": language,
            },
        )
        return self._rpc_row(result)

    def list_pending_artifacts(self, limit: int = 50) -> list[dict[str, Any]]:
        retry_cutoff = datetime.now(UTC).isoformat()
        return (
            self._request(
                "GET",
                "/meeting_capture_artifacts",
                params={
                    "select": "*",
                    "status": "in.(discovered,queued,retryable_error)",
                    "or": f"(next_attempt_at.is.null,next_attempt_at.lte.{retry_cutoff})",
                    "order": "created_at.asc",
                    "limit": str(min(max(limit, 1), 200)),
                },
            )
            or []
        )

    def get_pubsub_quota_gate(self) -> dict[str, Any]:
        """Read the durable central gate; an absent row is always closed."""
        result = self._request("POST", "/rpc/get_pubsub_quota_gate", json={})
        if isinstance(result, list):
            result = result[0] if result else None
        if not isinstance(result, dict):
            return {"state": "UNKNOWN", "trip_reason": "quota_snapshot_unavailable"}
        return result

    def accept_google_workspace_event(
        self,
        *,
        subscription_name: str,
        event_id: str,
        event_type: str,
        subject: str,
        event_data: dict[str, Any],
        pubsub_message_id: str,
    ) -> dict[str, Any]:
        """Persist an authenticated push only through its active owner-scoped subscription."""
        result = self._request(
            "POST",
            "/rpc/accept_google_workspace_event",
            json={
                "p_subscription_name": subscription_name,
                "p_event_id": event_id,
                "p_event_type": event_type,
                "p_subject": subject,
                "p_event_data": event_data,
                "p_pubsub_message_id": pubsub_message_id,
            },
        )
        return self._rpc_row(result)

    def claim_google_workspace_event_delivery(self, delivery_id: str) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/rpc/claim_google_workspace_event_delivery",
            json={"p_delivery_id": delivery_id},
        )
        return self._rpc_row(result)

    def complete_google_workspace_event_delivery(
        self,
        delivery_id: str,
        *,
        success: bool,
        error_code: str | None = None,
    ) -> bool:
        result = self._request(
            "POST",
            "/rpc/complete_google_workspace_event_delivery",
            json={
                "p_delivery_id": delivery_id,
                "p_success": success,
                "p_error_code": error_code,
            },
        )
        return result is True

    def get_active_pubsub_endpoint(self, owner_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/meeting_capture_pubsub_endpoints",
            params={
                "select": "id,owner_id,pubsub_topic_name,pubsub_subscription_name,status",
                "owner_id": f"eq.{owner_id}",
                "provider": "eq.google_meet",
                "status": "eq.active",
                "order": "created_at.asc",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def list_google_workspace_event_subscriptions(self, owner_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_capture_event_subscriptions",
                params={
                    "select": (
                        "id,owner_id,connection_id,pubsub_endpoint_id,workspace_subscription_name,"
                        "workspace_operation_name,provider_resource_name,event_types,status,"
                        "expires_at,created_at,updated_at"
                    ),
                    "owner_id": f"eq.{owner_id}",
                    "provider": "eq.google_meet",
                    "order": "created_at.desc",
                },
            )
            or []
        )

    def list_due_google_workspace_event_subscriptions(
        self, expires_before: datetime, limit: int = 10
    ) -> list[dict[str, Any]]:
        """List active subscriptions nearing expiry for the trusted maintenance job."""
        bounded_limit = min(max(limit, 1), 50)
        return (
            self._request(
                "GET",
                "/meeting_capture_event_subscriptions",
                params={
                    "select": (
                        "id,owner_id,connection_id,workspace_subscription_name,"
                        "provider_resource_name,expires_at,status"
                    ),
                    "provider": "eq.google_meet",
                    "status": "eq.active",
                    "workspace_subscription_name": "not.is.null",
                    "expires_at": f"lte.{expires_before.astimezone(UTC).isoformat()}",
                    "order": "expires_at.asc",
                    "limit": str(bounded_limit),
                },
            )
            or []
        )

    def get_google_workspace_event_subscription(
        self, owner_id: str, subscription_id: str
    ) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/meeting_capture_event_subscriptions",
            params={
                "select": (
                    "id,owner_id,connection_id,pubsub_endpoint_id,workspace_subscription_name,"
                    "workspace_operation_name,provider_resource_name,event_types,status,"
                    "expires_at,created_at,updated_at"
                ),
                "owner_id": f"eq.{owner_id}",
                "id": f"eq.{subscription_id}",
                "provider": "eq.google_meet",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def get_google_workspace_event_subscription_by_resource(
        self, owner_id: str, provider_resource_name: str
    ) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/meeting_capture_event_subscriptions",
            params={
                "select": (
                    "id,owner_id,connection_id,pubsub_endpoint_id,workspace_subscription_name,"
                    "workspace_operation_name,provider_resource_name,event_types,status,"
                    "expires_at,created_at,updated_at"
                ),
                "owner_id": f"eq.{owner_id}",
                "provider_resource_name": f"eq.{provider_resource_name}",
                "provider": "eq.google_meet",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def upsert_google_workspace_event_subscription(
        self, owner_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/meeting_capture_event_subscriptions",
            params={"on_conflict": "owner_id,provider_resource_name"},
            json={"owner_id": owner_id, "provider": "google_meet", **payload},
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            raise RuntimeError("Google Workspace event subscription was not saved.")
        return rows[0]

    def update_google_workspace_event_subscription(
        self, owner_id: str, subscription_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._request(
            "PATCH",
            "/meeting_capture_event_subscriptions",
            params={"owner_id": f"eq.{owner_id}", "id": f"eq.{subscription_id}"},
            json=payload,
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("Google Workspace event subscription was not updated.")
        return rows[0]
