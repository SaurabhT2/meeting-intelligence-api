"""PostgREST repository for incremental meeting-intelligence tasks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from app.jobs.supabase_repository import JobLeaseLost


@dataclass(frozen=True)
class ClaimedMeetingIntelligenceTask:
    task_id: str
    owner_id: str
    meeting_id: str
    task_type: str
    window_start_seconds: int
    window_end_seconds: int
    transcript_revision: str
    attempt_count: int
    max_attempts: int


class MeetingIntelligenceTaskRepository:
    """API-owned durable queue; workers only hold short-lived inference leases."""

    def __init__(
        self, supabase_url: str, service_role_key: str, client: httpx.Client | None = None
    ) -> None:
        if not supabase_url or not service_role_key:
            raise ValueError("Supabase URL and service-role key are required.")
        headers = {
            "apikey": service_role_key,
            "Authorization": f"Bearer {service_role_key}",
            "Content-Type": "application/json",
        }
        self._client = client or httpx.Client(
            base_url=f"{supabase_url.rstrip('/')}/rest/v1", headers=headers, timeout=30.0
        )
        if client is not None:
            self._client.headers.update(headers)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._client.request(method, path.lstrip("/"), **kwargs)
        response.raise_for_status()
        return response.json() if response.content else None

    def enqueue(
        self,
        *,
        owner_id: str,
        meeting_id: str,
        task_type: str,
        window_start_seconds: int,
        window_end_seconds: int,
        transcript_revision: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/enqueue_meeting_intelligence_task",
            json={
                "p_owner_id": owner_id,
                "p_meeting_id": meeting_id,
                "p_task_type": task_type,
                "p_window_start_seconds": window_start_seconds,
                "p_window_end_seconds": window_end_seconds,
                "p_transcript_revision": transcript_revision,
                "p_idempotency_key": idempotency_key,
            },
        )
        if not rows:
            raise RuntimeError("Meeting-intelligence task was not enqueued.")
        return rows[0]

    def claim_next(
        self, worker_id: str, lease_seconds: int
    ) -> ClaimedMeetingIntelligenceTask | None:
        rows = self._request(
            "POST",
            "/rpc/claim_meeting_intelligence_task",
            json={
                "p_worker_id": worker_id,
                "p_lease_seconds": lease_seconds,
            },
        )
        if not rows:
            return None
        row = rows[0]
        return ClaimedMeetingIntelligenceTask(
            task_id=row["id"],
            owner_id=row["owner_id"],
            meeting_id=row["meeting_id"],
            task_type=row["task_type"],
            window_start_seconds=row["window_start_seconds"],
            window_end_seconds=row["window_end_seconds"],
            transcript_revision=row["transcript_revision"],
            attempt_count=row["attempt_count"],
            max_attempts=row["max_attempts"],
        )

    def renew_lease(self, task_id: str, worker_id: str, lease_seconds: int) -> None:
        rows = self._request(
            "POST",
            "/rpc/renew_meeting_intelligence_task_lease",
            json={
                "p_task_id": task_id,
                "p_worker_id": worker_id,
                "p_lease_seconds": lease_seconds,
            },
        )
        if not rows:
            raise JobLeaseLost(f"Worker {worker_id} no longer owns task {task_id}.")

    def complete(self, task_id: str, worker_id: str, result: dict[str, Any]) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/complete_meeting_intelligence_task",
            json={
                "p_task_id": task_id,
                "p_worker_id": worker_id,
                "p_result": result,
            },
        )
        if not rows:
            raise RuntimeError(f"Worker {worker_id} no longer owns task {task_id}.")
        return rows[0]

    def fail(
        self,
        task_id: str,
        worker_id: str,
        error_code: str,
        retryable: bool,
        retry_delay_seconds: int,
    ) -> None:
        rows = self._request(
            "POST",
            "/rpc/fail_meeting_intelligence_task",
            json={
                "p_task_id": task_id,
                "p_worker_id": worker_id,
                "p_error_code": error_code[:100],
                "p_retryable": retryable,
                "p_retry_delay_seconds": retry_delay_seconds,
            },
        )
        if not rows:
            raise RuntimeError(f"Worker {worker_id} no longer owns task {task_id}.")
