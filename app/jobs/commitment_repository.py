import hashlib
import json
import re
from typing import Any
from uuid import UUID

import httpx


class CommitmentRepository:
    """Owner-scoped Commitment Ledger backed by the existing action_items table."""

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
            "text": " ".join(str(item.get("text") or "").split()).casefold(),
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
        # Provenance is the meeting ID and evidence offset on action_items.
        del transcript_id, artifact_id
        items = notes.get("action_items") or []
        inserted_count = 0
        for index, item in enumerate(items):
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            result = self._request(
                "POST",
                "/rpc/ingest_action_item_commitment",
                json={
                    "p_owner_id": owner_id,
                    "p_meeting_id": meeting_id,
                    "p_text": text,
                    "p_assignee": item.get("owner"),
                    "p_due_date": item.get("due_date"),
                    "p_evidence_start_seconds": item.get("start_seconds"),
                    "p_source_key": self._source_key(meeting_id, index, item),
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

    def export_commitments(self, owner_id: str) -> dict[str, list[dict[str, Any]]]:
        exported: dict[str, list[dict[str, Any]]] = {}
        for name, path, order in (
            ("commitments", "/action_items", "created_at.asc"),
            ("commitment_events", "/action_item_events", "created_at.asc"),
        ):
            rows: list[dict[str, Any]] = []
            offset = 0
            while offset < 100000:
                page = (
                    self._request(
                        "GET",
                        path,
                        params={
                            "select": "*",
                            "owner_id": f"eq.{owner_id}",
                            "order": order,
                            "limit": "1000",
                            "offset": str(offset),
                        },
                    )
                    or []
                )
                rows.extend(page)
                if len(page) < 1000:
                    break
                offset += 1000
            exported[name] = rows
        return exported

    def list_commitments(
        self,
        owner_id: str,
        status: str | None = None,
        review_state: str | None = None,
        include_history: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "updated_at.desc",
            "limit": str(min(max(limit, 1), 200)),
        }
        if not include_history:
            params["carried_to"] = "is.null"
        if status:
            params["status"] = f"eq.{status}"
        if review_state:
            params["review_state"] = f"eq.{review_state}"
        return self._request("GET", "/action_items", params=params) or []

    def search_commitments(
        self, owner_id: str, query: str, limit: int = 25
    ) -> list[dict[str, Any]]:
        cleaned = re.sub(r"[%*(),\\\\]", " ", query)
        stopwords = {
            "a",
            "an",
            "and",
            "are",
            "as",
            "at",
            "be",
            "before",
            "between",
            "by",
            "can",
            "could",
            "did",
            "do",
            "does",
            "for",
            "from",
            "had",
            "has",
            "have",
            "he",
            "her",
            "how",
            "i",
            "in",
            "into",
            "is",
            "it",
            "meeting",
            "meetings",
            "of",
            "on",
            "or",
            "our",
            "she",
            "should",
            "that",
            "the",
            "their",
            "them",
            "there",
            "these",
            "they",
            "this",
            "those",
            "to",
            "was",
            "we",
            "were",
            "what",
            "when",
            "where",
            "which",
            "who",
            "why",
            "will",
            "with",
            "would",
            "you",
            "your",
        }
        terms = list(
            dict.fromkeys(
                token
                for token in re.findall(r"[\w'-]+", cleaned.casefold())
                if len(token) >= 3 and token not in stopwords
            )
        )[:6]
        if not terms:
            terms = [cleaned.strip()]
        if not terms or not terms[0]:
            return []
        clauses = ",".join(f"text.ilike.*{term}*" for term in terms)
        return (
            self._request(
                "GET",
                "/action_items",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "or": f"({clauses})",
                    "review_state": "eq.confirmed",
                    "status": "eq.open",
                    "carried_to": "is.null",
                    "order": "due_date.asc.nullslast,updated_at.desc",
                    "limit": str(min(max(limit, 1), 50)),
                },
            )
            or []
        )

    def list_open_commitments(
        self, owner_id: str, limit: int = 50, include_suggested: bool = False
    ) -> list[dict[str, Any]]:
        """Return open, uncarried commitments; suggestions are opt-in."""
        return (
            self._request(
                "GET",
                "/action_items",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "status": "eq.open",
                    "review_state": (
                        "in.(confirmed,suggested)" if include_suggested else "eq.confirmed"
                    ),
                    "carried_to": "is.null",
                    "order": "due_date.asc.nullslast,updated_at.desc",
                    "limit": str(min(max(limit, 1), 200)),
                },
            )
            or []
        )

    def list_overdue_commitments(
        self, owner_id: str, as_of_date: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Return confirmed open commitments whose due date is before the owner's date."""
        return (
            self._request(
                "GET",
                "/action_items",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "status": "eq.open",
                    "review_state": "eq.confirmed",
                    "carried_to": "is.null",
                    "due_date": f"lt.{as_of_date}",
                    "order": "due_date.asc,updated_at.desc",
                    "limit": str(min(max(limit, 1), 200)),
                },
            )
            or []
        )

    def list_overdue_for_meetings(
        self,
        owner_id: str,
        meeting_ids: list[str],
        as_of_date: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Return overdue commitments restricted to the selected owned meetings."""
        safe_ids = [str(UUID(meeting_id)) for meeting_id in meeting_ids]
        if not safe_ids:
            return []
        return (
            self._request(
                "GET",
                "/action_items",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"in.({','.join(safe_ids)})",
                    "status": "eq.open",
                    "review_state": "eq.confirmed",
                    "carried_to": "is.null",
                    "due_date": f"lt.{as_of_date}",
                    "order": "due_date.asc,updated_at.desc",
                    "limit": str(min(max(limit, 1), 200)),
                },
            )
            or []
        )

    def list_for_meetings(
        self,
        owner_id: str,
        meeting_ids: list[str],
        limit: int = 100,
        include_suggested: bool = False,
    ) -> list[dict[str, Any]]:
        safe_ids = [str(UUID(meeting_id)) for meeting_id in meeting_ids]
        if not safe_ids:
            return []
        return (
            self._request(
                "GET",
                "/action_items",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"in.({','.join(safe_ids)})",
                    "status": "eq.open",
                    "review_state": (
                        "in.(confirmed,suggested)" if include_suggested else "eq.confirmed"
                    ),
                    "carried_to": "is.null",
                    "order": "due_date.asc.nullslast,updated_at.desc",
                    "limit": str(min(max(limit, 1), 200)),
                },
            )
            or []
        )

    def list_carry_forward_suggestions(
        self, owner_id: str, target_meeting_id: str, limit: int = 50
    ) -> list[dict[str, Any]] | None:
        """Discover eligible commitments for a meeting without mutating the ledger.

        Returns None when the target meeting is not owned by the caller. The caller
        must explicitly approve each suggested carry-forward through the existing RPC.
        """
        target = (
            self._request(
                "GET",
                "/meetings",
                params={
                    "select": "id",
                    "id": f"eq.{target_meeting_id}",
                    "owner_id": f"eq.{owner_id}",
                    "limit": "1",
                },
            )
            or []
        )
        if not target:
            return None
        return (
            self._request(
                "GET",
                "/action_items",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"neq.{target_meeting_id}",
                    "status": "eq.open",
                    "review_state": "eq.confirmed",
                    "carried_to": "is.null",
                    "order": "due_date.asc.nullslast,updated_at.desc",
                    "limit": str(min(max(limit, 1), 100)),
                },
            )
            or []
        )

    def get_commitment(self, owner_id: str, commitment_id: str) -> dict[str, Any] | None:
        rows = (
            self._request(
                "GET",
                "/action_items",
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
                "/action_item_events",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "or": (
                        f"(action_item_id.eq.{commitment_id},"
                        f"from_action_item_id.eq.{commitment_id},"
                        f"to_action_item_id.eq.{commitment_id})"
                    ),
                    "order": "created_at.asc",
                    "limit": "500",
                },
            )
            or []
        )

    def review(self, owner_id: str, commitment_id: str, review_state: str) -> dict[str, Any] | None:
        result = self._request(
            "POST",
            "/rpc/review_action_item_commitment",
            json={
                "p_owner_id": owner_id,
                "p_action_item_id": commitment_id,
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
            "/rpc/carry_forward_action_item_commitment",
            json={
                "p_owner_id": owner_id,
                "p_action_item_id": commitment_id,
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
            "/rpc/close_action_item_commitment",
            json={
                "p_owner_id": owner_id,
                "p_action_item_id": commitment_id,
                "p_closure_evidence": closure_evidence,
                "p_actor_id": owner_id,
            },
        )
        return self._rpc_row(result)
