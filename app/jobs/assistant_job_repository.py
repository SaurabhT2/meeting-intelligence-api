import json
from dataclasses import dataclass
from typing import Any

import httpx


class TransitionRejected(RuntimeError):
    """A guarded workflow transition matched no row.

    The SQL transitions are compare-and-set on the job's current inference ID. A rejection
    therefore means another poll or worker already advanced (or finished) the job, not that
    the job is broken. Callers should reload the job instead of failing it.
    """


@dataclass(frozen=True)
class ClaimedMeetingAssistantJob:
    job_id: str
    owner_id: str
    meeting_ids: list[str]
    question: str
    requested_model: str | None
    attempt_count: int
    max_attempts: int
    operation: str = "ask"


class MeetingAssistantJobRepository:
    """Service-role PostgREST adapter for durable local-inference assistant jobs."""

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
        owner_id: str,
        meeting_ids: list[str],
        question: str,
        requested_model: str | None = None,
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/enqueue_meeting_assistant_job",
            json={
                "p_owner_id": owner_id,
                "p_meeting_ids": meeting_ids,
                "p_question": question,
                "p_requested_model": requested_model,
            },
        )
        if not rows:
            raise RuntimeError("Meeting assistant queue did not return the created job.")
        return rows[0]

    def enqueue_full_library(
        self,
        owner_id: str,
        meeting_ids: list[str],
        question: str,
        requested_model: str | None = None,
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/enqueue_meeting_assistant_full_library_job",
            json={
                "p_owner_id": owner_id,
                "p_meeting_ids": meeting_ids,
                "p_question": question,
                "p_requested_model": requested_model,
            },
        )
        if not rows:
            raise RuntimeError(
                "Meeting assistant full-library queue did not return the created job."
            )
        return rows[0]

    def enqueue_index(self, owner_id: str, meeting_ids: list[str]) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/enqueue_meeting_assistant_index_job",
            json={"p_owner_id": owner_id, "p_meeting_ids": meeting_ids},
        )
        if not rows:
            raise RuntimeError("Meeting assistant index queue did not return the created job.")
        return rows[0]

    def start_inference(
        self,
        job_id: str,
        owner_id: str,
        inference_job_id: str,
        workflow_state: dict[str, Any],
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/start_meeting_assistant_inference",
            json={
                "p_job_id": job_id,
                "p_owner_id": owner_id,
                "p_inference_job_id": inference_job_id,
                "p_workflow_state": workflow_state,
            },
        )
        if not rows:
            raise RuntimeError("Meeting assistant job could not checkpoint its inference request.")
        return rows[0]

    def advance_inference(
        self,
        job_id: str,
        owner_id: str,
        previous_inference_job_id: str,
        next_inference_job_id: str,
        workflow_state: dict[str, Any],
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/advance_meeting_assistant_inference",
            json={
                "p_job_id": job_id,
                "p_owner_id": owner_id,
                "p_previous_inference_job_id": previous_inference_job_id,
                "p_next_inference_job_id": next_inference_job_id,
                "p_workflow_state": workflow_state,
            },
        )
        if not rows:
            raise TransitionRejected("Ask workflow inference transition was rejected.")
        return rows[0]

    def complete_from_inference(
        self,
        job_id: str,
        owner_id: str,
        inference_job_id: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/complete_meeting_assistant_job_from_inference",
            json={
                "p_job_id": job_id,
                "p_owner_id": owner_id,
                "p_inference_job_id": inference_job_id,
                "p_result": result,
            },
        )
        if not rows:
            raise TransitionRejected("Meeting assistant inference result could not be committed.")
        return rows[0]

    def complete_metadata(
        self, job_id: str, owner_id: str, result: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/complete_meeting_assistant_metadata_job",
            json={"p_job_id": job_id, "p_owner_id": owner_id, "p_result": result},
        )
        if not rows:
            raise RuntimeError("Metadata-only assistant result could not be committed.")
        return rows[0]

    def fail_from_inference(
        self,
        job_id: str,
        owner_id: str,
        inference_job_id: str,
        error_code: str,
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/fail_meeting_assistant_job_from_inference",
            json={
                "p_job_id": job_id,
                "p_owner_id": owner_id,
                "p_inference_job_id": inference_job_id,
                "p_error_code": error_code[:100],
            },
        )
        if not rows:
            raise TransitionRejected("Meeting assistant inference failure could not be committed.")
        return rows[0]

    def get(self, owner_id: str, job_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/meeting_assistant_jobs",
            params={
                "select": (
                    "id,operation,status,result,error_code,created_at,updated_at,completed_at"
                ),
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def get_chunk_hashes(
        self, owner_id: str, meeting_id: str, embedding_model: str
    ) -> dict[int, str]:
        rows = self._request(
            "GET",
            "/meeting_assistant_chunks",
            params={
                "select": "chunk_index,content_hash",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "embedding_model": f"eq.{embedding_model}",
            },
        )
        return {int(row["chunk_index"]): row["content_hash"] for row in rows or []}

    def upsert_chunks(
        self,
        owner_id: str,
        meeting_id: str,
        embedding_model: str,
        chunks: list[dict[str, Any]],
        chunk_count: int,
    ) -> None:
        payload = [
            {
                "chunk_index": chunk["chunk_index"],
                "title": chunk["title"],
                "content_hash": chunk["content_hash"],
                "start_seconds": chunk.get("start_seconds"),
                "end_seconds": chunk.get("end_seconds"),
                "embedding": chunk["embedding"],
            }
            for chunk in chunks
        ]
        self._request(
            "POST",
            "/rpc/upsert_meeting_assistant_chunks",
            json={
                "p_owner_id": owner_id,
                "p_meeting_id": meeting_id,
                "p_embedding_model": embedding_model,
                "p_chunks": payload,
                "p_chunk_count": chunk_count,
            },
        )

    def search_chunks(
        self,
        owner_id: str,
        embedding: list[float],
        embedding_model: str,
        meeting_ids: list[str] | None,
        limit: int = 80,
    ) -> list[dict[str, Any]]:
        rows = self._request(
            "POST",
            "/rpc/search_meeting_assistant_chunks",
            json={
                "p_owner_id": owner_id,
                "p_embedding": json.dumps(embedding, separators=(",", ":")),
                "p_embedding_model": embedding_model,
                "p_meeting_ids": meeting_ids,
                "p_limit": limit,
            },
        )
        return rows or []

    def claim_next(self, worker_id: str, lease_seconds: int) -> ClaimedMeetingAssistantJob | None:
        """Claim the next job across tenants; each claimed row retains its owner_id."""
        rows = self._request(
            "POST",
            "/rpc/claim_meeting_assistant_job",
            json={
                "p_worker_id": worker_id,
                "p_lease_seconds": lease_seconds,
            },
        )
        if not rows:
            return None
        row = rows[0]
        return ClaimedMeetingAssistantJob(
            job_id=row["id"],
            owner_id=row["owner_id"],
            meeting_ids=[str(value) for value in row["meeting_ids"]],
            question=row["question"],
            requested_model=row.get("requested_model"),
            attempt_count=row["attempt_count"],
            max_attempts=row["max_attempts"],
            operation=row.get("operation", "ask"),
        )

    def renew_lease(self, job_id: str, worker_id: str, lease_seconds: int) -> None:
        rows = self._request(
            "POST",
            "/rpc/renew_meeting_assistant_job_lease",
            json={"p_job_id": job_id, "p_worker_id": worker_id, "p_lease_seconds": lease_seconds},
        )
        if not rows:
            raise RuntimeError(f"Worker {worker_id} no longer owns assistant job {job_id}.")

    def complete(self, job_id: str, worker_id: str, result: dict[str, Any]) -> None:
        rows = self._request(
            "POST",
            "/rpc/complete_meeting_assistant_job",
            json={"p_job_id": job_id, "p_worker_id": worker_id, "p_result": result},
        )
        if not rows:
            raise RuntimeError(f"Worker {worker_id} no longer owns assistant job {job_id}.")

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
            "/rpc/fail_meeting_assistant_job",
            json={
                "p_job_id": job_id,
                "p_worker_id": worker_id,
                "p_error_code": error_code[:100],
                "p_retryable": retryable,
                "p_retry_delay_seconds": retry_delay_seconds,
            },
        )
        if not rows:
            raise RuntimeError(f"Worker {worker_id} no longer owns assistant job {job_id}.")

    def claim_next_index(self) -> dict[str, Any] | None:
        rows = self._request("POST", "/rpc/claim_meeting_assistant_index_job", json={})
        return rows[0] if rows else None

    def checkpoint_index_inference(
        self, job_id: str, owner_id: str, inference_job_id: str, workflow_state: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/checkpoint_meeting_assistant_index_inference",
            json={
                "p_job_id": job_id,
                "p_owner_id": owner_id,
                "p_inference_job_id": inference_job_id,
                "p_workflow_state": workflow_state,
            },
        )
        if not rows:
            raise RuntimeError("Semantic index inference checkpoint was rejected.")
        return rows[0]

    def resume_index_after_inference(
        self, job_id: str, owner_id: str, inference_job_id: str, workflow_state: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/resume_meeting_assistant_index_job",
            json={
                "p_job_id": job_id,
                "p_owner_id": owner_id,
                "p_inference_job_id": inference_job_id,
                "p_workflow_state": workflow_state,
            },
        )
        if not rows:
            raise RuntimeError("Semantic index job could not resume after inference.")
        return rows[0]

    def complete_index(self, job_id: str, owner_id: str, result: dict[str, Any]) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/complete_meeting_assistant_index_job",
            json={"p_job_id": job_id, "p_owner_id": owner_id, "p_result": result},
        )
        if not rows:
            raise RuntimeError("Semantic index job could not be completed.")
        return rows[0]

    def list_waiting_index_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_assistant_jobs",
                params={
                    "select": "id,owner_id,meeting_ids,result,status",
                    "operation": "eq.index",
                    "status": "eq.waiting_inference",
                    "order": "updated_at.asc",
                    "limit": str(min(max(limit, 1), 100)),
                },
            )
            or []
        )

    def list_waiting_ask_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        """Oldest-first Ask jobs parked on an inference result, for the server-side advancer."""
        return (
            self._request(
                "GET",
                "/meeting_assistant_jobs",
                params={
                    "select": "id,owner_id,meeting_ids,result,status",
                    "operation": "eq.ask",
                    "status": "eq.waiting_inference",
                    "order": "updated_at.asc",
                    "limit": str(min(max(limit, 1), 100)),
                },
            )
            or []
        )

    def fail_index_from_inference(
        self, job_id: str, owner_id: str, inference_job_id: str, error_code: str
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/fail_meeting_assistant_index_job_from_inference",
            json={
                "p_job_id": job_id,
                "p_owner_id": owner_id,
                "p_inference_job_id": inference_job_id,
                "p_error_code": error_code[:100],
            },
        )
        if not rows:
            raise RuntimeError("Semantic index failure could not be committed.")
        return rows[0]
