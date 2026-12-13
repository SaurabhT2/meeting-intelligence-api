"""PostgREST repository for durable API-owned meeting-intelligence workflows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class ClaimedMeetingIntelligenceWorkflow:
    workflow_id: str
    notes_job_id: str
    owner_id: str
    meeting_id: str
    stage: str
    state: dict[str, Any]
    current_inference_job_id: str | None
    attempt_count: int
    max_attempts: int


class MeetingIntelligenceWorkflowRepository:
    """Persists workflow checkpoints independently of any API or Local Agent process."""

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
            base_url=f"{supabase_url.rstrip('/')}/rest/v1",
            headers=headers,
            timeout=30.0,
        )
        if client is not None:
            self._client.headers.update(headers)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._client.request(method, path.lstrip("/"), **kwargs)
        response.raise_for_status()
        return response.json() if response.content else None

    @staticmethod
    def _claimed(row: dict[str, Any]) -> ClaimedMeetingIntelligenceWorkflow:
        return ClaimedMeetingIntelligenceWorkflow(
            workflow_id=row["id"],
            notes_job_id=row["notes_job_id"],
            owner_id=row["owner_id"],
            meeting_id=row["meeting_id"],
            stage=row["stage"],
            state=row.get("state") or {},
            current_inference_job_id=row.get("current_inference_job_id"),
            attempt_count=row["attempt_count"],
            max_attempts=row["max_attempts"],
        )

    def validate_worker_token(self, token: str) -> bool:
        """Validate the shared cron-to-API token against the existing Supabase Vault secret."""
        if not token:
            return False
        return (
            self._request(
                "POST",
                "/rpc/validate_workflow_worker_token",
                json={"p_token": token},
            )
            is True
        )

    def enqueue(self, notes_job_id: str) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/enqueue_meeting_intelligence_workflow",
            json={"p_notes_job_id": notes_job_id},
        )
        if not rows:
            raise RuntimeError("Meeting-intelligence workflow was not created.")
        return rows[0]

    def claim_next(
        self, worker_id: str, lease_seconds: int = 120
    ) -> ClaimedMeetingIntelligenceWorkflow | None:
        rows = self._request(
            "POST",
            "/rpc/claim_meeting_intelligence_workflow",
            json={"p_worker_id": worker_id, "p_lease_seconds": lease_seconds},
        )
        return self._claimed(rows[0]) if rows else None

    def renew_lease(self, workflow_id: str, worker_id: str, lease_seconds: int = 120) -> None:
        rows = self._request(
            "POST",
            "/rpc/renew_meeting_intelligence_workflow_lease",
            json={
                "p_workflow_id": workflow_id,
                "p_worker_id": worker_id,
                "p_lease_seconds": lease_seconds,
            },
        )
        if not rows:
            raise RuntimeError("Meeting-intelligence workflow lease was lost.")

    def wait_for_inference(
        self,
        workflow_id: str,
        worker_id: str,
        inference_job_id: str,
        stage: str,
        state: dict[str, Any],
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/wait_meeting_intelligence_for_inference",
            json={
                "p_workflow_id": workflow_id,
                "p_worker_id": worker_id,
                "p_inference_job_id": inference_job_id,
                "p_stage": stage,
                "p_state": state,
            },
        )
        if not rows:
            raise RuntimeError("Could not checkpoint the pending inference step.")
        return rows[0]

    def resume_after_inference(self, inference_job_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "POST",
            "/rpc/resume_meeting_intelligence_after_inference",
            json={"p_inference_job_id": inference_job_id},
        )
        return rows[0] if rows else None

    def complete(self, workflow_id: str, worker_id: str, state: dict[str, Any]) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/complete_meeting_intelligence_workflow",
            json={"p_workflow_id": workflow_id, "p_worker_id": worker_id, "p_state": state},
        )
        if not rows:
            raise RuntimeError("Meeting-intelligence workflow lease was lost before completion.")
        return rows[0]

    def fail(
        self,
        workflow_id: str,
        worker_id: str,
        error_code: str,
        retryable: bool = True,
        retry_delay_seconds: int = 30,
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/fail_meeting_intelligence_workflow",
            json={
                "p_workflow_id": workflow_id,
                "p_worker_id": worker_id,
                "p_error_code": error_code[:100],
                "p_retryable": retryable,
                "p_retry_delay_seconds": retry_delay_seconds,
            },
        )
        if not rows:
            raise RuntimeError("Meeting-intelligence workflow lease was lost before failure.")
        return rows[0]
