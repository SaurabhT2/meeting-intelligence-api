import hashlib
import json
from typing import Any

import httpx


class CommitmentRepository:
    """Owner-scoped persistence for commitments extracted from meeting notes."""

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
    def _rpc_row(result: Any) -> dict[str, Any] | None:
        if isinstance(result, list):
            return result[0] if result and isinstance(result[0], dict) else None
        return result if isinstance(result, dict) else None

    @staticmethod
    def _source_key(meeting_id: str, index: int, item: dict[str, Any]) -> str:
        identity = {
            "meeting_id": meeting_id,
            "index": index,
            "description": " ".join(str(item.get("text") or "").split()).casefold(),
            "assignee": " ".join(str(item.get("owner") or "").split()).casefold(),
            "due_date": str(item.get("due_date") or ""),
        }
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()

    def ingest_action_items(
        self,
        owner_id: str,
        meeting_id: str,
        transcript_id: str | None,
        artifact_id: str | None,
        notes: dict[str, Any],
    ) -> dict[str, int]:
        items = notes.get("action_items") or []
        inserted_count = 0
        for index, item in enumerate(items):
            description = str(item.get("text") or "").strip()
            if not description:
                continue
            source_key = self._source_key(meeting_id, index, item)
            result = self._request(
                "POST",
                "/rpc/ingest_memory_commitment",
                json={
                    "p_owner_id": owner_id,
                    "p_source_action_key": source_key,
                    "p_description": description,
                    "p_assignee_label": item.get("owner"),
                    "p_due_date": item.get("due_date"),
                    "p_meeting_id": meeting_id,
                    "p_transcript_id": transcript_id,
                    "p_artifact_id": artifact_id,
                    "p_evidence_start_seconds": item.get("start_seconds"),
                },
            )
            if isinstance(result, list):
                result = result[0] if result else None
            if isinstance(result, dict) and result.get("created") is True:
                inserted_count += 1
        return {
            "action_items_considered": len(items),
            "commitments_created": inserted_count,
        }

    def list_commitments(
        self,
        owner_id: str,
        status: str | None = None,
        review_state: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "updated_at.desc",
            "limit": str(min(max(limit, 1), 200)),
        }
        if status:
            params["status"] = f"eq.{status}"
        if review_state:
            params["review_state"] = f"eq.{review_state}"
        return self._request("GET", "/memory_commitments", params=params) or []

    def get_commitment(self, owner_id: str, commitment_id: str) -> dict[str, Any] | None:
        rows = (
            self._request(
                "GET",
                "/memory_commitments",
                params={
                    "select": "*",
                    "id": f"eq.{commitment_id}",
                    "owner_id": f"eq.{owner_id}",
                    "limit": "1",
                },
            )
            or []
        )
        return rows[0] if rows else None

    def list_events(self, owner_id: str, commitment_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/memory_commitment_events",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "commitment_id": f"eq.{commitment_id}",
                    "order": "created_at.asc",
                    "limit": "500",
                },
            )
            or []
        )

    def review(self, owner_id: str, commitment_id: str, review_state: str) -> dict[str, Any] | None:
        result = self._request(
            "POST",
            "/rpc/review_memory_commitment",
            json={
                "p_owner_id": owner_id,
                "p_commitment_id": commitment_id,
                "p_review_state": review_state,
                "p_actor_id": owner_id,
            },
        )
        return self._rpc_row(result)

    def carry_forward(
        self,
        owner_id: str,
        commitment_id: str,
        meeting_id: str,
        due_date: str | None,
        update_due_date: bool,
    ) -> dict[str, Any] | None:
        result = self._request(
            "POST",
            "/rpc/carry_forward_memory_commitment",
            json={
                "p_owner_id": owner_id,
                "p_commitment_id": commitment_id,
                "p_to_meeting_id": meeting_id,
                "p_due_date": due_date,
                "p_set_due_date": update_due_date,
                "p_actor_id": owner_id,
            },
        )
        return self._rpc_row(result)

    def close(
        self, owner_id: str, commitment_id: str, closure_evidence: str
    ) -> dict[str, Any] | None:
        result = self._request(
            "POST",
            "/rpc/close_memory_commitment",
            json={
                "p_owner_id": owner_id,
                "p_commitment_id": commitment_id,
                "p_closure_evidence": closure_evidence,
                "p_actor_id": owner_id,
            },
        )
        return self._rpc_row(result)
