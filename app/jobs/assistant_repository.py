from typing import Any

import httpx


class AssistantRepository:
    """Owner-scoped persistence for saved meeting assistant answers."""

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

    def save(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/meeting_assistant_answers",
            json={"owner_id": owner_id, **payload},
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The meeting assistant answer was not saved.")
        return rows[0]

    def list_saved(self, owner_id: str, limit: int = 50) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_assistant_answers",
                params={
                    "select": (
                        "id,title,question,answer,source_meeting_ids,citations,"
                        "confidence,prompt_version,created_at"
                    ),
                    "owner_id": f"eq.{owner_id}",
                    "order": "created_at.desc",
                    "limit": str(max(1, min(limit, 100))),
                },
            )
            or []
        )

    def delete(self, owner_id: str, answer_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/meeting_assistant_answers",
            params={"id": f"eq.{answer_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)
