from datetime import UTC, datetime
from typing import Any

import httpx


class LiveChunkRetentionRepository:
    """Server-only queries used by the live-audio retention worker."""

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

    def closed_sessions_before(
        self,
        cutoff: datetime,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, str]]:
        rows = self._request(
            "GET",
            "/live_sessions",
            params={
                "select": "id,closed_at,final_transcript_id,final_transcript_marked_at",
                "status": "eq.closed",
                "closed_at": f"lt.{cutoff.astimezone(UTC).isoformat()}",
                "final_transcript_id": "not.is.null",
                "final_transcript_marked_at": f"lt.{cutoff.astimezone(UTC).isoformat()}",
                "order": "closed_at.asc",
                "limit": str(limit),
                "offset": str(offset),
            },
        )
        return rows or []

    def terminal_chunk_paths(self, session_id: str) -> list[str] | None:
        paths: list[str] = []
        offset = 0
        while True:
            rows = (
                self._request(
                    "GET",
                    "/live_chunks",
                    params={
                        "select": "audio_object_path,status",
                        "session_id": f"eq.{session_id}",
                        "order": "chunk_index.asc",
                        "limit": "1000",
                        "offset": str(offset),
                    },
                )
                or []
            )
            if any(row["status"] not in {"succeeded", "failed"} for row in rows):
                return None
            paths.extend(row["audio_object_path"] for row in rows)
            if len(rows) < 1000:
                break
            offset += len(rows)
        return paths or None

    def mark_final_transcript(self, session_id: str, transcript_id: str) -> bool:
        rows = self._request(
            "POST",
            "/rpc/mark_live_session_final_transcript",
            json={
                "p_session_id": session_id,
                "p_transcript_id": transcript_id,
            },
        )
        return bool(rows)

    def has_chunk_record(self, object_path: str) -> bool:
        rows = self._request(
            "GET",
            "/live_chunks",
            params={
                "select": "session_id",
                "audio_object_path": f"eq.{object_path}",
                "limit": "1",
            },
        )
        return bool(rows)
