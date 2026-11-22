from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.jobs.repository import JobRepository
from app.schemas.transcription import (
    TranscriptionCreate,
    TranscriptionJob,
    TranscriptionSource,
    TranscriptionStatus,
)


class JobLeaseLost(RuntimeError):
    """Raised when a worker no longer owns the claimed job lease."""


@dataclass(frozen=True)
class ClaimedJob:
    job: TranscriptionJob
    audio_object_path: str | None
    attempt_count: int
    max_attempts: int


class SupabaseJobRepository(JobRepository):
    """Server-side PostgREST adapter; requires a secret/service-role key."""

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
            timeout=15.0,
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
    def _to_job(row: dict[str, Any]) -> TranscriptionJob:
        return TranscriptionJob(
            job_id=row["id"],
            status=TranscriptionStatus(row["status"]),
            source=TranscriptionSource(row["source"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            provider=row.get("provider_id"),
            error_code=row.get("error_code"),
        )

    def create(
        self,
        owner_id: str,
        payload: TranscriptionCreate,
        idempotency_key: str | None = None,
    ) -> TranscriptionJob:
        row = {
            "owner_id": owner_id,
            "filename": payload.filename,
            "content_type": payload.content_type,
            "source": TranscriptionSource(payload.source).value,
            "language": payload.language,
            "requested_model": payload.model,
            "idempotency_key": idempotency_key,
        }
        params: dict[str, str] = {}
        prefer = "return=representation"
        if idempotency_key:
            params["on_conflict"] = "owner_id,idempotency_key"
            prefer = "resolution=ignore-duplicates,return=representation"
        created = self._request(
            "POST",
            "/transcription_jobs",
            params=params,
            json=row,
            headers={"Prefer": prefer},
        )
        if created:
            return self._to_job(created[0])
        if idempotency_key:
            existing = self._request(
                "GET",
                "/transcription_jobs",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "idempotency_key": f"eq.{idempotency_key}",
                    "limit": "1",
                },
            )
            if existing:
                return self._to_job(existing[0])
        raise RuntimeError("Supabase did not return the created transcription job.")

    def get(self, owner_id: str, job_id: str) -> TranscriptionJob | None:
        rows = self._request(
            "GET",
            "/transcription_jobs",
            params={
                "select": "*",
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        return self._to_job(rows[0]) if rows else None

    def cancel(self, owner_id: str, job_id: str) -> TranscriptionJob | None:
        now = datetime.now(UTC).isoformat()
        rows = self._request(
            "PATCH",
            "/transcription_jobs",
            params={
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
                "status": "eq.queued",
            },
            json={
                "status": TranscriptionStatus.CANCELLED.value,
                "updated_at": now,
            },
            headers={"Prefer": "return=representation"},
        )
        return self._to_job(rows[0]) if rows else self.get(owner_id, job_id)

    def claim_next(self, worker_id: str, lease_seconds: int) -> ClaimedJob | None:
        rows = self._request(
            "POST",
            "/rpc/claim_transcription_job",
            json={
                "p_worker_id": worker_id,
                "p_lease_seconds": lease_seconds,
            },
        )
        if not rows:
            return None
        row = rows[0]
        return ClaimedJob(
            job=self._to_job(row),
            audio_object_path=row.get("audio_object_path"),
            attempt_count=row["attempt_count"],
            max_attempts=row["max_attempts"],
        )

    def complete(
        self,
        job_id: str,
        worker_id: str,
        provider_id: str,
        result: dict[str, Any],
    ) -> None:
        now = datetime.now(UTC).isoformat()
        rows = self._request(
            "PATCH",
            "/transcription_jobs",
            params={
                "id": f"eq.{job_id}",
                "status": "eq.processing",
                "locked_by": f"eq.{worker_id}",
                "locked_until": f"gt.{now}",
            },
            json={
                "status": TranscriptionStatus.SUCCEEDED.value,
                "provider_id": provider_id,
                "result": result,
                "updated_at": now,
                "completed_at": now,
                "locked_by": None,
                "locked_until": None,
            },
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise JobLeaseLost(f"Worker {worker_id} no longer owns job {job_id}.")

    def fail(
        self,
        claimed: ClaimedJob,
        worker_id: str,
        error_code: str,
        retryable: bool,
        retry_delay_seconds: int,
    ) -> None:
        should_retry = retryable and claimed.attempt_count < claimed.max_attempts
        now = datetime.now(UTC)
        update: dict[str, Any] = {
            "status": (
                TranscriptionStatus.QUEUED.value
                if should_retry
                else TranscriptionStatus.FAILED.value
            ),
            "error_code": error_code[:100],
            "updated_at": now.isoformat(),
            "locked_by": None,
            "locked_until": None,
        }
        if should_retry:
            update["available_at"] = (now + timedelta(seconds=retry_delay_seconds)).isoformat()
        else:
            update["completed_at"] = now.isoformat()
        rows = self._request(
            "PATCH",
            "/transcription_jobs",
            params={
                "id": f"eq.{claimed.job.job_id}",
                "status": "eq.processing",
                "locked_by": f"eq.{worker_id}",
                "locked_until": f"gt.{now.isoformat()}",
            },
            json=update,
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise JobLeaseLost(f"Worker {worker_id} no longer owns job {claimed.job.job_id}.")

    def renew_lease(self, job_id: str, worker_id: str, lease_seconds: int) -> None:
        now = datetime.now(UTC)
        rows = self._request(
            "PATCH",
            "/transcription_jobs",
            params={
                "id": f"eq.{job_id}",
                "status": "eq.processing",
                "locked_by": f"eq.{worker_id}",
                "locked_until": f"gt.{now.isoformat()}",
            },
            json={
                "locked_until": (now + timedelta(seconds=lease_seconds)).isoformat(),
                "updated_at": now.isoformat(),
            },
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise JobLeaseLost(f"Worker {worker_id} no longer owns job {job_id}.")
