from datetime import UTC, datetime
from typing import Any

import httpx


class PriorityStatusConflict(Exception):
    """The priority changed since the caller last read it."""


class InvalidPriorityTransition(Exception):
    """The requested lifecycle transition is not permitted."""


class EscalationStateConflict(Exception):
    """The escalation is not in a state that permits the requested change."""


# Allowed prior states for each escalation target state. Dismissed/resolved are terminal.
ESCALATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "accepted": ("suggested",),
    "dismissed": ("suggested", "accepted"),
    "resolved": ("accepted",),
}


class ExecutiveInsightsRepository:
    """Owner-scoped persistence for conflict candidates, priorities and escalations."""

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

    # ------------------------------------------------------------ decision conflicts (P4-11)

    def list_decision_conflicts(
        self, owner_id: str, review_state: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        params = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "created_at.desc",
            "limit": str(min(max(limit, 1), 200)),
        }
        if review_state:
            params["review_state"] = f"eq.{review_state}"
        return self._request("GET", "/memory_decision_conflicts", params=params) or []

    def review_decision_conflict(
        self, owner_id: str, conflict_id: str, review_state: str
    ) -> dict[str, Any] | None:
        now = datetime.now(UTC).isoformat()
        rows = self._request(
            "PATCH",
            "/memory_decision_conflicts",
            params={"id": f"eq.{conflict_id}", "owner_id": f"eq.{owner_id}"},
            json={"review_state": review_state, "reviewed_at": now, "updated_at": now},
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else None

    def scan_decision_conflicts(self, owner_id: str, limit: int = 200) -> int:
        """On-demand rescan of the owner's active decisions. Idempotent; reviews are kept."""
        from app.services.executive_insights import find_decision_conflicts

        decisions = (
            self._request(
                "GET",
                "/memory_decisions",
                params={
                    "select": "id,title,decision_text,status",
                    "owner_id": f"eq.{owner_id}",
                    "status": "in.(proposed,accepted,implemented)",
                    "order": "updated_at.desc",
                    "limit": str(min(max(limit, 1), 200)),
                },
            )
            or []
        )
        candidates = find_decision_conflicts(decisions, decisions)
        return len(self.store_decision_conflicts(owner_id, candidates))

    def store_decision_conflicts(
        self, owner_id: str, candidates: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        if not candidates:
            return []
        return (
            self._request(
                "POST",
                "/memory_decision_conflicts",
                params={"on_conflict": "owner_id,decision_a_id,decision_b_id"},
                json=[
                    {"owner_id": owner_id, "detected_by": "rules-v1", **item} for item in candidates
                ],
                headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
            )
            or []
        )

    # ------------------------------------------------------------ cross-meeting risk reviews (P4-23)

    def list_risk_reviews(self, owner_id: str, limit: int = 500) -> list[dict[str, Any]]:
        params = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "updated_at.desc",
            "limit": str(min(max(limit, 1), 500)),
        }
        return self._request("GET", "/memory_risk_reviews", params=params) or []

    def upsert_risk_review(
        self, owner_id: str, source_key: str, risk_type: str, state: str, note: str | None
    ) -> dict[str, Any] | None:
        now = datetime.now(UTC).isoformat()
        rows = self._request(
            "POST",
            "/memory_risk_reviews",
            params={"on_conflict": "owner_id,source_key"},
            json={
                "owner_id": owner_id,
                "source_key": source_key,
                "risk_type": risk_type,
                "state": state,
                "note": note,
                "updated_at": now,
            },
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        return rows[0] if rows else None

    # ------------------------------------------------------------ priorities (P4-21)

    def create_priority(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/rpc/create_memory_priority",
            json={
                "p_owner_id": owner_id,
                "p_title": payload["title"],
                "p_description": payload.get("description"),
                "p_target_date": payload.get("target_date"),
                "p_entity_id": payload.get("entity_id"),
            },
        )
        if isinstance(result, list):
            result = result[0] if result else None
        if not isinstance(result, dict):
            raise RuntimeError("The priority was not saved.")
        return result

    def list_priorities(
        self, owner_id: str, status: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        params = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "updated_at.desc",
            "limit": str(min(max(limit, 1), 200)),
        }
        if status:
            params["status"] = f"eq.{status}"
        return self._request("GET", "/memory_priorities", params=params) or []

    def get_priority(self, owner_id: str, priority_id: str) -> dict[str, Any] | None:
        rows = (
            self._request(
                "GET",
                "/memory_priorities",
                params={
                    "select": "*",
                    "id": f"eq.{priority_id}",
                    "owner_id": f"eq.{owner_id}",
                    "limit": "1",
                },
            )
            or []
        )
        return rows[0] if rows else None

    def transition_priority(
        self,
        owner_id: str,
        priority_id: str,
        expected_status: str,
        to_status: str,
        note: str | None,
    ) -> dict[str, Any] | None:
        try:
            result = self._request(
                "POST",
                "/rpc/transition_memory_priority",
                json={
                    "p_owner_id": owner_id,
                    "p_priority_id": priority_id,
                    "p_expected_status": expected_status,
                    "p_to_status": to_status,
                    "p_note": note,
                },
            )
        except httpx.HTTPStatusError as exc:
            code = _postgrest_code(exc)
            if code in ("PT409", "40001"):
                raise PriorityStatusConflict from exc
            if code == "22023":
                raise InvalidPriorityTransition from exc
            raise
        if isinstance(result, list):
            result = result[0] if result else None
        return result if isinstance(result, dict) else None

    def delete_priority(self, owner_id: str, priority_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/memory_priorities",
            params={"id": f"eq.{priority_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def list_priority_events(self, owner_id: str, priority_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/memory_priority_events",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "priority_id": f"eq.{priority_id}",
                    "order": "created_at.asc",
                    "limit": "500",
                },
            )
            or []
        )

    # ------------------------------------------------------------ risk inputs (P4-23)

    def list_risk_observations(self, owner_id: str, limit: int = 200) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/memory_observations",
                params={
                    "select": "id,source_meeting_id,observation_type,content,review_state",
                    "owner_id": f"eq.{owner_id}",
                    "observation_type": "eq.risk",
                    "review_state": "neq.rejected",
                    "order": "created_at.desc",
                    "limit": str(min(max(limit, 1), 200)),
                },
            )
            or []
        )

    # ------------------------------------------------------------ escalations (P4-24)

    def list_escalations(
        self, owner_id: str, state: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        params = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "created_at.desc",
            "limit": str(min(max(limit, 1), 200)),
        }
        if state:
            params["state"] = f"eq.{state}"
        return self._request("GET", "/memory_escalations", params=params) or []

    def store_escalations(
        self, owner_id: str, suggestions: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Insert new suggestions only. Existing rows (including dismissed) are left untouched."""
        if not suggestions:
            return []
        return (
            self._request(
                "POST",
                "/memory_escalations",
                params={"on_conflict": "owner_id,source_key"},
                json=[{"owner_id": owner_id, **item} for item in suggestions],
                headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
            )
            or []
        )

    def update_escalation_state(
        self, owner_id: str, escalation_id: str, state: str, note: str | None
    ) -> dict[str, Any] | None:
        allowed_prior = ESCALATION_TRANSITIONS[state]
        rows = self._request(
            "PATCH",
            "/memory_escalations",
            params={
                "id": f"eq.{escalation_id}",
                "owner_id": f"eq.{owner_id}",
                "state": f"in.({','.join(allowed_prior)})",
            },
            json={
                "state": state,
                "state_note": note,
                "state_changed_at": datetime.now(UTC).isoformat(),
            },
            headers={"Prefer": "return=representation"},
        )
        if rows:
            return rows[0]
        existing = self._request(
            "GET",
            "/memory_escalations",
            params={
                "select": "id",
                "id": f"eq.{escalation_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        if existing:
            raise EscalationStateConflict
        return None


def _postgrest_code(exc: httpx.HTTPStatusError) -> str | None:
    try:
        body = exc.response.json()
    except ValueError:
        return None
    return body.get("code") if isinstance(body, dict) else None
