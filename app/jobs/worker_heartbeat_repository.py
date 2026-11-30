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
            },
        )
        if not rows:
            return {"status": "unknown", "last_seen_at": None}

        now = datetime.now(UTC)
        heartbeats: list[tuple[str, datetime]] = []
        for row in rows:
            last_seen = datetime.fromisoformat(row["last_seen_at"].replace("Z", "+00:00"))
            if last_seen.tzinfo is None:
                last_seen = last_seen.replace(tzinfo=UTC)
            heartbeats.append((row["status"], last_seen))

        # A healthy worker instance must not be hidden by a newer shutdown
        # record from a different instance. The endpoint represents whether
        # at least one local GPU worker is currently available.
        fresh_online = [
            last_seen
            for status, last_seen in heartbeats
            if status == "online" and now - last_seen <= timedelta(seconds=stale_after_seconds)
        ]
        if fresh_online:
            last_seen = max(fresh_online)
            return {"status": "online", "last_seen_at": last_seen.isoformat()}

        last_seen = max(timestamp for _, timestamp in heartbeats)
        return {"status": "offline", "last_seen_at": last_seen.isoformat()}
