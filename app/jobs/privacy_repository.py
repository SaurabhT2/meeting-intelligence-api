from datetime import UTC, datetime
from typing import Any

import httpx


class PrivacyRepository:
    """Owner-scoped privacy settings persistence through the server-side Supabase API."""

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

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._client.request(method, path.lstrip("/"), **kwargs)
        response.raise_for_status()
        if not response.content:
            return None
        return response.json()

    def get_retention_preferences(self, owner_id: str) -> dict[str, Any]:
        rows = self._request(
            "GET",
            "/privacy_retention_preferences",
            params={"select": "*", "owner_id": f"eq.{owner_id}", "limit": "1"},
        )
        if rows:
            return rows[0]
        return {
            "audio_retention_days": 90,
            "transcript_retention_days": 90,
            "embedding_retention_days": 90,
            "updated_at": None,
        }

    def update_retention_preferences(
        self,
        owner_id: str,
        audio_retention_days: int,
        transcript_retention_days: int,
        embedding_retention_days: int,
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/privacy_retention_preferences",
            params={"on_conflict": "owner_id"},
            json={
                "owner_id": owner_id,
                "audio_retention_days": audio_retention_days,
                "transcript_retention_days": transcript_retention_days,
                "embedding_retention_days": embedding_retention_days,
                "updated_at": datetime.now(UTC).isoformat(),
            },
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            raise RuntimeError("Privacy retention preferences were not saved.")
        return rows[0]
