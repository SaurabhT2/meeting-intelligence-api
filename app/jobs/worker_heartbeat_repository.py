from datetime import UTC, datetime, timedelta
from typing import Any

import httpx


class WorkerHeartbeatRepository:
    """Server-only PostgREST adapter for local worker liveness records."""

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
            timeout=10.0,
        )
        if client is not None:
            self._client.headers.update(headers)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._client.request(method, path.lstrip("/"), **kwargs)
        response.raise_for_status()
        if not response.content:
            return None
        return response.json()

    def set_status(self, worker_id: str, status: str) -> None:
        if not worker_id or len(worker_id) > 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters.")
        if status not in {"online", "offline"}:
            raise ValueError("Worker status must be online or offline.")
        now = datetime.now(UTC).isoformat()
        self._request(
            "POST",
            "/worker_heartbeats",
            params={"on_conflict": "worker_id"},
            json={
                "worker_id": worker_id,
                "worker_type": "local_gpu",
                "status": status,
                "last_seen_at": now,
                "updated_at": now,
            },
            headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
        )

    def get_status(self, stale_after_seconds: int) -> dict[str, str | None]:
        if stale_after_seconds < 1:
            raise ValueError("Worker stale threshold must be positive.")
        rows = self._request(
            "GET",
            "/worker_heartbeats",
            params={
                "select": "status,last_seen_at",
                "order": "last_seen_at.desc",
                "limit": "1",
            },
        )
        if not rows:
            return {"status": "unknown", "last_seen_at": None}

        last_seen = datetime.fromisoformat(rows[0]["last_seen_at"].replace("Z", "+00:00"))
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=UTC)
        is_fresh = datetime.now(UTC) - last_seen <= timedelta(seconds=stale_after_seconds)
        status = "online" if rows[0]["status"] == "online" and is_fresh else "offline"
        return {"status": status, "last_seen_at": last_seen.isoformat()}
