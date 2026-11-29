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
