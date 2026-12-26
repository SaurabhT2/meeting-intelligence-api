"""API-owned durable queue for model inference executed by the Local Agent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx

from app.jobs.supabase_repository import JobLeaseLost


@dataclass(frozen=True)
class ClaimedLocalInferenceJob:
    job_id: str
    provider: str
    operation: str
    request: dict[str, Any]
    attempt_count: int
    max_attempts: int


class LocalInferenceJobRepository:
    def __init__(
        self, supabase_url: str, service_role_key: str, client: httpx.Client | None = None
    ):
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
        request: dict[str, Any],
        owner_id: str,
        operation: str = "chat_completions",
        idempotency_key: str | None = None,
        priority: int = 100,
        source_transcript_id: str | None = None,
    ) -> str:
        # Identical prompts can be legitimate independent calls across meetings.
        # Deduplicate only when the API workflow supplies a stable retry key.
        idempotency_key = idempotency_key or str(uuid4())
        model = request.get("model")
        required_capabilities: dict[str, Any] = {"operations": [operation]}
        if isinstance(model, str) and model:
            required_capabilities["models"] = [model]
        rows = self._request(
            "POST",
            "/rpc/enqueue_local_inference_job",
            json={
                "p_provider": "ollama",
                "p_operation": operation,
                "p_owner_id": owner_id,
                "p_request": request,
                "p_idempotency_key": idempotency_key,
                "p_max_attempts": 3,
                "p_required_capabilities": required_capabilities,
                "p_priority": priority,
                "p_source_transcript_id": source_transcript_id,
            },
        )
        if not rows:
            raise RuntimeError("Local inference job was not enqueued.")
        return str(rows[0]["id"])

    def claim_next(
        self,
        worker_id: str,
        lease_seconds: int,
        capabilities: dict[str, Any] | None = None,
    ) -> ClaimedLocalInferenceJob | None:
        rows = self._request(
            "POST",
            "/rpc/claim_local_inference_job",
            json={
                "p_worker_id": worker_id,
                "p_lease_seconds": lease_seconds,
                "p_capabilities": capabilities or {},
            },
        )
        if not rows:
            return None
        row = rows[0]
        return ClaimedLocalInferenceJob(
            row["id"],
            row["provider"],
            row["operation"],
            row["request"],
            row["attempt_count"],
            row["max_attempts"],
        )

    def get(self, job_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/local_inference_jobs",
            params={
                "select": "id,status,result,error_code,provider,operation",
                "id": f"eq.{job_id}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def renew_lease(self, job_id: str, worker_id: str, lease_seconds: int) -> None:
        rows = self._request(
            "POST",
            "/rpc/renew_local_inference_job_lease",
            json={"p_job_id": job_id, "p_worker_id": worker_id, "p_lease_seconds": lease_seconds},
        )
        if not rows:
            raise JobLeaseLost("Local inference job lease was lost.")

    def complete(self, job_id: str, worker_id: str, result: dict[str, Any]) -> None:
        rows = self._request(
            "POST",
            "/rpc/complete_local_inference_job",
            json={"p_job_id": job_id, "p_worker_id": worker_id, "p_result": result},
        )
        if not rows:
            raise JobLeaseLost("Local inference job lease was lost.")

    def fail(
        self,
        job_id: str,
        worker_id: str,
        error_code: str,
        retryable: bool,
        retry_delay_seconds: int,
    ) -> None:
        rows = self._request(
            "POST",
            "/rpc/fail_local_inference_job",
            json={
                "p_job_id": job_id,
                "p_worker_id": worker_id,
                "p_error_code": error_code,
                "p_retryable": retryable,
                "p_retry_delay_seconds": retry_delay_seconds,
            },
        )
        if not rows:
            raise JobLeaseLost("Local inference job lease was lost.")
