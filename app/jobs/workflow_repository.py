import hashlib
import json
from typing import Any

import httpx


class WorkflowRepository:
    """Owner-scoped workflow proposals and approval state backed by Supabase."""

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
            raise RuntimeError("Workflow operation returned an invalid response.")
        return result

    def create_action(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        request_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        result = self._request(
            "POST",
            "/rpc/create_workflow_action",
            json={
                "p_owner_id": owner_id,
                "p_workflow_type": payload["workflow_type"],
                "p_trigger_type": payload["trigger_type"],
                "p_action_type": payload["action_type"],
                "p_destination": payload["destination"],
                "p_payload": payload["payload"],
                "p_evidence": payload["evidence"],
                "p_source_meeting_id": payload.get("source_meeting_id"),
                "p_source_commitment_id": payload.get("source_commitment_id"),
                "p_source_decision_id": payload.get("source_decision_id"),
                "p_idempotency_key": payload["idempotency_key"],
                "p_request_hash": request_hash,
            },
        )
        return self._rpc_row(result)

    def list_actions(
        self, owner_id: str, status: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "created_at.desc",
            "limit": str(min(max(limit, 1), 100)),
        }
        if status:
            params["status"] = f"eq.{status}"
        return self._request("GET", "/workflow_actions", params=params) or []

    def list_approvals(
        self, owner_id: str, status: str = "pending", limit: int = 50
    ) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/workflow_approvals",
                params={
                    "select": "*,action:workflow_actions(*)",
                    "owner_id": f"eq.{owner_id}",
                    "status": f"eq.{status}",
                    "order": "requested_at.desc",
                    "limit": str(min(max(limit, 1), 100)),
                },
            )
            or []
        )

    def decide_approval(
        self, owner_id: str, approval_id: str, decision: str, reason: str | None
    ) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/rpc/decide_workflow_approval",
            json={
                "p_owner_id": owner_id,
                "p_approval_id": approval_id,
                "p_decision": decision,
                "p_reason": reason,
            },
        )
        return self._rpc_row(result)

    def list_audit_events(
        self, owner_id: str, action_id: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "created_at.desc",
            "limit": str(min(max(limit, 1), 200)),
        }
        if action_id:
            params["action_id"] = f"eq.{action_id}"
        return self._request("GET", "/workflow_audit_events", params=params) or []

    def claim_action(self, worker_id: str) -> dict[str, Any] | None:
        result = self._request(
            "POST", "/rpc/claim_workflow_action", json={"p_worker_id": worker_id}
        )
        if isinstance(result, list):
            result = result[0] if result else None
        return result if isinstance(result, dict) else None

    def complete_action(
        self, action_id: str, worker_id: str, result: dict[str, Any]
    ) -> dict[str, Any]:
        response = self._request(
            "POST",
            "/rpc/complete_workflow_action",
            json={"p_action_id": action_id, "p_worker_id": worker_id, "p_result": result},
        )
        return self._rpc_row(response)

    def fail_action(
        self,
        action_id: str,
        worker_id: str,
        error_code: str,
        error_message: str,
        retry: bool = True,
    ) -> dict[str, Any]:
        response = self._request(
            "POST",
            "/rpc/fail_workflow_action",
            json={
                "p_action_id": action_id,
                "p_worker_id": worker_id,
                "p_error_code": error_code,
                "p_error_message": error_message,
                "p_retry": retry,
            },
        )
        return self._rpc_row(response)

    def list_my_actions(self, owner_id: str, limit: int = 100) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/action_items",
                params={
                    "select": "*,meeting:meetings(id,title,started_at)",
                    "owner_id": f"eq.{owner_id}",
                    "status": "eq.open",
                    "review_state": "eq.confirmed",
                    "carried_to": "is.null",
                    "order": "due_date.asc.nullslast,created_at.desc",
                    "limit": str(min(max(limit, 1), 200)),
                },
            )
            or []
        )

    def list_notifications(
        self, owner_id: str, status: str | None = "unread", limit: int = 50
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "created_at.desc",
            "limit": str(min(max(limit, 1), 100)),
        }
        if status:
            params["status"] = f"eq.{status}"
        return self._request("GET", "/notifications", params=params) or []

    def update_notification(
        self, owner_id: str, notification_id: str, status: str
    ) -> dict[str, Any] | None:
        from datetime import UTC, datetime

        rows = self._request(
            "PATCH",
            "/notifications",
            params={"id": f"eq.{notification_id}", "owner_id": f"eq.{owner_id}"},
            json={
                "status": status,
                "read_at": datetime.now(UTC).isoformat() if status == "read" else None,
            },
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else None

    def get_notification_preferences(self, owner_id: str) -> dict[str, Any]:
        rows = self._request(
            "GET",
            "/notification_preferences",
            params={"select": "*", "owner_id": f"eq.{owner_id}", "limit": "1"},
        )
        return (
            rows[0]
            if rows
            else {
                "owner_id": owner_id,
                "timezone": "UTC",
                "reminders_enabled": True,
                "push_enabled": False,
                "reminder_lead_days": [1, 0],
            }
        )

    def save_notification_preferences(
        self, owner_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        from datetime import UTC, datetime

        rows = self._request(
            "POST",
            "/notification_preferences",
            params={"on_conflict": "owner_id"},
            json={"owner_id": owner_id, **payload, "updated_at": datetime.now(UTC).isoformat()},
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            raise RuntimeError("Notification preferences were not saved.")
        return rows[0]

    def upsert_push_subscription(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        from datetime import UTC, datetime

        rows = self._request(
            "POST",
            "/push_subscriptions",
            params={"on_conflict": "owner_id,endpoint"},
            json={"owner_id": owner_id, **payload, "last_seen_at": datetime.now(UTC).isoformat()},
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            raise RuntimeError("Push subscription was not saved.")
        return rows[0]

    def delete_push_subscription(self, owner_id: str, subscription_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/push_subscriptions",
            params={"id": f"eq.{subscription_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def list_integrations(self, owner_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/integration_connections",
                params={
                    "select": (
                        "id,provider,status,granted_scopes,external_account_id,"
                        "metadata,connected_at,updated_at"
                    ),
                    "owner_id": f"eq.{owner_id}",
                    "order": "updated_at.desc",
                },
            )
            or []
        )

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
            "/integration_oauth_states",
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
        from datetime import UTC, datetime

        rows = self._request(
            "PATCH",
            "/integration_oauth_states",
            params={
                "state_hash": f"eq.{state_hash}",
                "used_at": "is.null",
                "expires_at": f"gt.{datetime.now(UTC).isoformat()}",
            },
            json={"used_at": datetime.now(UTC).isoformat()},
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else None

    def store_google_credentials(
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
            "/rpc/store_integration_oauth_credentials",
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

    def store_google_workspace_credentials(
        self,
        owner_id: str,
        external_account_id: str,
        metadata: dict[str, Any],
        access_token: str,
        refresh_token: str,
        expires_at: int,
        scopes: list[str],
    ) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/rpc/store_google_workspace_credentials",
            json={
                "p_owner_id": owner_id,
                "p_external_account_id": external_account_id,
                "p_metadata": metadata,
                "p_access_token": access_token,
                "p_refresh_token": refresh_token,
                "p_expires_at": expires_at,
                "p_granted_scopes": scopes,
            },
        )
        return self._rpc_row(result)

    def get_google_credentials(self, owner_id: str, provider: str) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/rpc/get_integration_oauth_credentials",
            json={"p_owner_id": owner_id, "p_provider": provider},
        )
        return self._rpc_row(result)

    def acquire_google_calendar_sync_lease(self, owner_id: str, worker_id: str) -> bool:
        result = self._request(
            "POST",
            "/rpc/acquire_google_calendar_sync_lease",
            json={"p_owner_id": owner_id, "p_worker_id": worker_id},
        )
        return result is True

    def release_google_calendar_sync_lease(self, owner_id: str, worker_id: str) -> bool:
        result = self._request(
            "POST",
            "/rpc/release_google_calendar_sync_lease",
            json={"p_owner_id": owner_id, "p_worker_id": worker_id},
        )
        return result is True

    def get_google_calendar_sync_state(self, owner_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/google_calendar_sync_state",
            params={"select": "*", "owner_id": f"eq.{owner_id}", "limit": "1"},
        )
        return rows[0] if rows else None

    def save_google_calendar_sync_state(
        self, owner_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        from datetime import UTC, datetime

        rows = self._request(
            "POST",
            "/google_calendar_sync_state",
            params={"on_conflict": "owner_id"},
            json={
                "owner_id": owner_id,
                **payload,
                "updated_at": datetime.now(UTC).isoformat(),
            },
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            raise RuntimeError("Google Calendar sync state was not saved.")
        return rows[0]

    def upsert_google_calendar_events(self, owner_id: str, events: list[dict[str, Any]]) -> int:
        if not events:
            return 0
        rows = self._request(
            "POST",
            "/google_calendar_events",
            params={"on_conflict": "owner_id,provider_event_id"},
            json=[{"owner_id": owner_id, **event} for event in events],
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        return len(rows or [])

    def list_synced_google_calendar_events(
        self, owner_id: str, limit: int = 100
    ) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/google_calendar_events",
                params={
                    "select": (
                        "provider_event_id,status,summary,description,location,"
                        "start_value,start_timezone,end_value,end_timezone,html_link,"
                        "provider_updated_at,etag,updated_at"
                    ),
                    "owner_id": f"eq.{owner_id}",
                    "order": "start_value.asc.nullslast,provider_event_id.asc",
                    "limit": str(min(max(limit, 1), 500)),
                },
            )
            or []
        )


    def initialize_gmail_delivery_sync(self, owner_id: str, history_id: str) -> bool:
        from datetime import UTC, datetime

        rows = self._request(
            "PATCH",
            "/gmail_delivery_sync_state",
            params={"owner_id": f"eq.{owner_id}", "history_id": "is.null"},
            json={"history_id": history_id, "updated_at": datetime.now(UTC).isoformat()},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def claim_gmail_delivery_sync(self, worker_id: str) -> dict[str, Any] | None:
        result = self._request(
            "POST", "/rpc/claim_gmail_delivery_sync", json={"p_worker_id": worker_id}
        )
        if isinstance(result, list):
            result = result[0] if result else None
        return result if isinstance(result, dict) else None

    def complete_gmail_delivery_sync(
        self,
        owner_id: str,
        worker_id: str,
        history_id: str | None,
        page_token: str | None,
        error_code: str | None = None,
    ) -> bool:
        result = self._request(
            "POST",
            "/rpc/complete_gmail_delivery_sync",
            json={
                "p_owner_id": owner_id,
                "p_worker_id": worker_id,
                "p_history_id": history_id,
                "p_page_token": page_token,
                "p_error_code": error_code,
            },
        )
        return result is True

    def create_gmail_delivery_tracking(
        self, owner_id: str, action_id: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        rows = self._request(
            "POST",
            "/gmail_delivery_tracking",
            params={"on_conflict": "owner_id,action_id"},
            json={"owner_id": owner_id, "action_id": action_id, **payload},
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        return rows[0] if rows else None

    def find_gmail_delivery_tracking(
        self, owner_id: str, rfc_message_id: str
    ) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/gmail_delivery_tracking",
                params={
                    "select": "id,action_id,recipient,delivery_status",
                    "owner_id": f"eq.{owner_id}",
                    "rfc_message_id": f"eq.{rfc_message_id}",
                    "limit": "20",
                },
            )
            or []
        )

    def mark_gmail_bounce_notice(
        self, owner_id: str, tracking_id: str, bounce_message_id: str, evidence: dict[str, Any]
    ) -> bool:
        from datetime import UTC, datetime

        rows = self._request(
            "PATCH",
            "/gmail_delivery_tracking",
            params={"id": f"eq.{tracking_id}", "owner_id": f"eq.{owner_id}"},
            json={
                "delivery_status": "bounce_notice_detected",
                "bounce_message_id": bounce_message_id,
                "bounce_detected_at": datetime.now(UTC).isoformat(),
                "evidence": evidence,
            },
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def list_gmail_delivery_tracking(self, owner_id: str, limit: int = 100) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/gmail_delivery_tracking",
                params={
                    "select": (
                        "action_id,provider_message_id,recipient,delivery_status,sent_at,"
                        "bounce_detected_at,bounce_message_id,evidence"
                    ),
                    "owner_id": f"eq.{owner_id}",
                    "order": "sent_at.desc",
                    "limit": str(min(max(limit, 1), 200)),
                },
            )
            or []
        )

    def list_webhooks(self, owner_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/webhook_subscriptions",
                params={
                    "select": "id,name,target_url,event_types,enabled,created_at,updated_at",
                    "owner_id": f"eq.{owner_id}",
                    "order": "created_at.desc",
                },
            )
            or []
        )

    def delete_webhook(self, owner_id: str, webhook_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/webhook_subscriptions",
            params={"id": f"eq.{webhook_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def create_webhook(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        import secrets

        signing_secret = secrets.token_urlsafe(48)
        response = self._request(
            "POST",
            "/rpc/create_webhook_subscription",
            json={
                "p_owner_id": owner_id,
                "p_name": payload["name"],
                "p_target_url": payload["target_url"],
                "p_event_types": payload["event_types"],
                "p_secret": signing_secret,
            },
        )
        result = self._rpc_row(response)
        result["secret"] = signing_secret
        return result

    def claim_webhook_delivery(self, worker_id: str) -> dict[str, Any] | None:
        result = self._request(
            "POST", "/rpc/claim_webhook_delivery", json={"p_worker_id": worker_id}
        )
        if isinstance(result, list):
            result = result[0] if result else None
        return result if isinstance(result, dict) else None

    def complete_webhook_delivery(self, delivery_id: str, worker_id: str, status_code: int) -> None:
        self._request(
            "POST",
            "/rpc/complete_webhook_delivery",
            json={
                "p_delivery_id": delivery_id,
                "p_worker_id": worker_id,
                "p_status_code": status_code,
            },
        )

    def fail_webhook_delivery(
        self,
        delivery_id: str,
        worker_id: str,
        status_code: int | None,
        error: str,
        retry: bool = True,
    ) -> None:
        self._request(
            "POST",
            "/rpc/fail_webhook_delivery",
            json={
                "p_delivery_id": delivery_id,
                "p_worker_id": worker_id,
                "p_status_code": status_code,
                "p_error": error[:2000],
                "p_retry": retry,
            },
        )

    def get_action(self, owner_id: str, action_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/workflow_actions",
            params={
                "select": "*",
                "id": f"eq.{action_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def list_action_attempts(self, owner_id: str, action_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/workflow_action_attempts",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "action_id": f"eq.{action_id}",
                    "order": "started_at.asc",
                    "limit": "100",
                },
            )
            or []
        )

    def propose_compensation(
        self, owner_id: str, action_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        import hashlib
        import json

        original = self.get_action(owner_id, action_id)
        if original is None:
            raise LookupError("Workflow action not found.")
        action_type = f"compensate_{original['action_type']}"[:120]
        request_body = {
            "owner_id": owner_id,
            "action_id": action_id,
            "action_type": action_type,
            "destination": original["destination"],
            "payload": payload["payload"],
            "evidence": original.get("evidence") or [],
            "idempotency_key": payload["idempotency_key"],
            "reason": payload["reason"],
        }
        canonical = json.dumps(request_body, sort_keys=True, separators=(",", ":"), default=str)
        request_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        result = self._request(
            "POST",
            "/rpc/propose_workflow_compensation",
            json={
                "p_owner_id": owner_id,
                "p_action_id": action_id,
                "p_action_type": action_type,
                "p_destination": original["destination"],
                "p_payload": {
                    **payload["payload"],
                    "compensates_action_id": action_id,
                    "reason": payload["reason"],
                },
                "p_evidence": original.get("evidence") or [],
                "p_idempotency_key": payload["idempotency_key"],
                "p_request_hash": request_hash,
            },
        )
        return self._rpc_row(result)

    def rollback_prepared_follow_up_draft(
        self,
        owner_id: str,
        original_action_id: str,
        compensation_action_id: str,
        worker_id: str,
        reason: str,
    ) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/rpc/rollback_prepared_follow_up_draft",
            json={
                "p_owner_id": owner_id,
                "p_original_action_id": original_action_id,
                "p_compensation_action_id": compensation_action_id,
                "p_worker_id": worker_id,
                "p_reason": reason,
            },
        )
        return self._rpc_row(result)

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
        response = self._request(
            "POST",
            "/rpc/complete_workflow_compensation",
            json={
                "p_owner_id": owner_id,
                "p_original_action_id": original_action_id,
                "p_compensation_action_id": compensation_action_id,
                "p_worker_id": worker_id,
                "p_reason": reason,
                "p_outcome": outcome,
                "p_result": result,
            },
        )
        return self._rpc_row(response)
