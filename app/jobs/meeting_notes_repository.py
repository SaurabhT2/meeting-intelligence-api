from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class ClaimedMeetingNotesJob:
    job_id: str
    owner_id: str
    meeting_id: str
    requested_model: str | None
    attempt_count: int
    max_attempts: int
    template_id: str | None = None
    tone: str = "professional"
    output_language: str = "auto"


class MeetingNotesJobRepository:
    """Server-side PostgREST adapter for durable meeting-notes inference jobs."""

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

    def enqueue(
        self,
        owner_id: str,
        meeting_id: str,
        requested_model: str | None = None,
        template_id: str | None = None,
        tone: str = "professional",
        output_language: str = "auto",
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/enqueue_meeting_notes_job",
            json={
                "p_owner_id": owner_id,
                "p_meeting_id": meeting_id,
                "p_requested_model": requested_model,
                "p_template_id": template_id,
                "p_tone": tone,
                "p_output_language": output_language,
            },
        )
        if not rows:
            raise RuntimeError("Meeting-notes queue did not return the created job.")
        return rows[0]

    def get(self, owner_id: str, meeting_id: str, job_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/meeting_notes_jobs",
            params={
                "select": (
                    "id,owner_id,meeting_id,status,artifact_id,generated_by,error_code,"
                    "created_at,updated_at,completed_at,template_id,tone,output_language"
                ),
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def get_latest(
        self,
        owner_id: str,
        meeting_id: str,
        template_id: str | None = None,
        tone: str = "professional",
        output_language: str = "auto",
    ) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/meeting_notes_jobs",
            params={
                "select": (
                    "id,owner_id,meeting_id,status,artifact_id,generated_by,error_code,"
                    "created_at,updated_at,completed_at,template_id,tone,output_language"
                ),
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "template_id": f"eq.{template_id}" if template_id else "is.null",
                "tone": f"eq.{tone}",
                "output_language": f"eq.{output_language}",
                "order": "created_at.desc",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def get_human_notes(self, owner_id: str, meeting_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_human_notes",
                params={
                    "select": "body,start_seconds,created_at",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"eq.{meeting_id}",
                    "order": "created_at.asc",
                },
            )
            or []
        )

    def get_template(self, owner_id: str, template_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/notes_templates",
            params={
                "select": "id,owner_id,name,description,prompt,sections,is_builtin",
                "id": f"eq.{template_id}",
                "or": f"(owner_id.is.null,owner_id.eq.{owner_id})",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def list_templates(self, owner_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/notes_templates",
                params={
                    "select": "id,owner_id,name,description,prompt,sections,is_builtin,created_at",
                    "or": f"(owner_id.is.null,owner_id.eq.{owner_id})",
                    "order": "is_builtin.desc,name.asc",
                },
            )
            or []
        )

    def create_template(
        self,
        owner_id: str,
        name: str,
        description: str,
        prompt: str,
        sections: list[dict[str, Any]],
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/notes_templates",
            json={
                "owner_id": owner_id,
                "name": name.strip(),
                "description": description.strip(),
                "prompt": prompt.strip(),
                "sections": sections,
                "is_builtin": False,
            },
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The meeting-notes template was not saved.")
        return rows[0]

    def update_template(
        self,
        owner_id: str,
        template_id: str,
        name: str,
        description: str,
        prompt: str,
        sections: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        rows = self._request(
            "PATCH",
            "/notes_templates",
            params={
                "id": f"eq.{template_id}",
                "owner_id": f"eq.{owner_id}",
                "is_builtin": "eq.false",
            },
            json={
                "name": name.strip(),
                "description": description.strip(),
                "prompt": prompt.strip(),
                "sections": sections,
            },
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else None

    def delete_template(self, owner_id: str, template_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/notes_templates",
            params={
                "id": f"eq.{template_id}",
                "owner_id": f"eq.{owner_id}",
                "is_builtin": "eq.false",
            },
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def claim_next(self, worker_id: str, lease_seconds: int) -> ClaimedMeetingNotesJob | None:
        rows = self._request(
            "POST",
            "/rpc/claim_meeting_notes_job",
            json={"p_worker_id": worker_id, "p_lease_seconds": lease_seconds},
        )
        if not rows:
            return None
        row = rows[0]
        return ClaimedMeetingNotesJob(
            job_id=row["id"],
            owner_id=row["owner_id"],
            meeting_id=row["meeting_id"],
            requested_model=row.get("requested_model"),
            attempt_count=row["attempt_count"],
            max_attempts=row["max_attempts"],
            template_id=row.get("template_id"),
            tone=row.get("tone") or "professional",
            output_language=row.get("output_language") or "auto",
        )

    def release_workflow_lease(self, job_id: str, worker_id: str) -> None:
        rows = self._request(
            "POST",
            "/rpc/release_meeting_notes_job_workflow_lease",
            json={"p_job_id": job_id, "p_worker_id": worker_id},
        )
        if not rows:
            raise RuntimeError(f"Worker {worker_id} no longer owns notes job {job_id}.")

    def renew_lease(self, job_id: str, worker_id: str, lease_seconds: int) -> None:
        rows = self._request(
            "POST",
            "/rpc/renew_meeting_notes_job_lease",
            json={
                "p_job_id": job_id,
                "p_worker_id": worker_id,
                "p_lease_seconds": lease_seconds,
            },
        )
        if not rows:
            raise RuntimeError(f"Worker {worker_id} no longer owns notes job {job_id}.")

    def complete(
        self,
        job_id: str,
        worker_id: str,
        notes: dict[str, Any],
        generated_by: str,
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/complete_meeting_notes_job",
            json={
                "p_job_id": job_id,
                "p_worker_id": worker_id,
                "p_notes": notes,
                "p_generated_by": generated_by,
            },
        )
        if not rows:
            raise RuntimeError(f"Worker {worker_id} no longer owns notes job {job_id}.")
        return rows[0]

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
            "/rpc/fail_meeting_notes_job",
            json={
                "p_job_id": job_id,
                "p_worker_id": worker_id,
                "p_error_code": error_code[:100],
                "p_retryable": retryable,
                "p_retry_delay_seconds": retry_delay_seconds,
            },
        )
        if not rows:
            raise RuntimeError(f"Worker {worker_id} no longer owns notes job {job_id}.")

    def get_latest_intelligence(
        self,
        owner_id: str,
        meeting_id: str,
        source_fingerprint: str,
    ) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/meeting_intelligence_versions",
            params={
                "select": "id,version,content,generated_by,source_fingerprint,created_at",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "source_fingerprint": f"eq.{source_fingerprint}",
                "order": "created_at.desc",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def save_intelligence(
        self,
        owner_id: str,
        meeting_id: str,
        transcript_id: str | None,
        source_fingerprint: str,
        intelligence: dict[str, Any],
        generated_by: str,
    ) -> dict[str, Any]:
        """Append a versioned, template-independent canonical intelligence record."""
        rows = self._request(
            "POST",
            "/meeting_intelligence_versions",
            params={"select": "id,version,created_at"},
            json={
                "owner_id": owner_id,
                "meeting_id": meeting_id,
                "transcript_id": transcript_id,
                "source_fingerprint": source_fingerprint,
                "content": intelligence,
                "generated_by": generated_by,
            },
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("Canonical meeting intelligence was not persisted.")
        return rows[0]
