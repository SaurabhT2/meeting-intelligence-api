from dataclasses import dataclass
from typing import Any

import httpx


class LiveChunkLeaseLost(RuntimeError):
    """Raised when a worker no longer owns a live-chunk lease."""


@dataclass(frozen=True)
class ClaimedLiveChunk:
    session_id: str
    chunk_index: int
    owner_id: str
    audio_object_path: str
    start_seconds: float
    duration_seconds: float
    attempt_count: int
    max_attempts: int
    language: str | None
    requested_model: str | None
    previous_text: str | None


class LiveChunkRepository:
    """Server-only PostgREST adapter for the ordered live-transcription queue."""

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

    def claim_next(self, worker_id: str, lease_seconds: int) -> ClaimedLiveChunk | None:
        rows = self._request(
            "POST",
            "/rpc/claim_live_chunk",
            json={"p_worker_id": worker_id, "p_lease_seconds": lease_seconds},
        )
        if not rows:
            return None
        row = rows[0]
        return ClaimedLiveChunk(
            session_id=row["session_id"],
            chunk_index=int(row["chunk_index"]),
            owner_id=row["owner_id"],
            audio_object_path=row["audio_object_path"],
            start_seconds=float(row["start_seconds"]),
            duration_seconds=float(row["duration_seconds"]),
            attempt_count=int(row["attempt_count"]),
            max_attempts=int(row["max_attempts"]),
            language=row.get("language"),
            requested_model=row.get("requested_model"),
            previous_text=row.get("previous_text"),
        )

    def renew_lease(
        self,
        claimed: ClaimedLiveChunk,
        worker_id: str,
        lease_seconds: int,
    ) -> None:
        rows = self._request(
            "POST",
            "/rpc/renew_live_chunk_lease",
            json={
                "p_session_id": claimed.session_id,
                "p_chunk_index": claimed.chunk_index,
                "p_worker_id": worker_id,
                "p_lease_seconds": lease_seconds,
            },
        )
        if not rows:
            raise LiveChunkLeaseLost(
                f"Worker {worker_id} no longer owns live chunk "
                f"{claimed.session_id}/{claimed.chunk_index}."
            )

    def complete(
        self,
        claimed: ClaimedLiveChunk,
        worker_id: str,
        result: dict[str, Any],
        segments: list[dict[str, Any]],
    ) -> None:
        rows = self._request(
            "POST",
            "/rpc/complete_live_chunk",
            json={
                "p_session_id": claimed.session_id,
                "p_chunk_index": claimed.chunk_index,
                "p_worker_id": worker_id,
                "p_text": result.get("text", ""),
                "p_segments": segments,
                "p_language": result.get("language"),
                "p_language_probability": result.get("language_probability"),
            },
        )
        if not rows:
            raise LiveChunkLeaseLost(
                f"Worker {worker_id} lost the lease before completing "
                f"{claimed.session_id}/{claimed.chunk_index}."
            )

    def fail(
        self,
        claimed: ClaimedLiveChunk,
        worker_id: str,
        error_code: str,
        retryable: bool,
        retry_delay_seconds: int,
    ) -> None:
        rows = self._request(
            "POST",
            "/rpc/fail_live_chunk",
            json={
                "p_session_id": claimed.session_id,
                "p_chunk_index": claimed.chunk_index,
                "p_worker_id": worker_id,
                "p_error_code": error_code[:100],
                "p_retryable": retryable,
                "p_retry_delay_seconds": retry_delay_seconds,
            },
        )
        if not rows:
            raise LiveChunkLeaseLost(
                f"Worker {worker_id} lost the lease before failing "
                f"{claimed.session_id}/{claimed.chunk_index}."
            )
