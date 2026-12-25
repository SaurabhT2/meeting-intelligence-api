from datetime import UTC, datetime
from typing import Any

import httpx


class PrivacyRepository:
    """Owner-scoped privacy settings persistence through the server-side Supabase API."""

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

    def close(self) -> None:
        self._client.close()

    def list_candidates(
        self, table: str, after_id: str | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        if table not in {"transcription_jobs", "transcripts", "meeting_assistant_chunks"}:
            raise ValueError("Unsupported privacy retention table.")
        fields = {
            "transcription_jobs": (
                "id,owner_id,created_at,audio_object_path,audio_object_deleted_at"
            ),
            "transcripts": "id,owner_id,created_at",
            "meeting_assistant_chunks": "id,owner_id,updated_at",
        }
        params: dict[str, str] = {
            "select": fields[table],
            "order": "id.asc",
            "limit": str(limit),
        }
        if after_id:
            params["id"] = f"gt.{after_id}"
        if table == "transcription_jobs":
            params["audio_object_path"] = "not.is.null"
            params["audio_object_deleted_at"] = "is.null"
        rows = self._request("GET", f"/{table}", params=params)
        return rows or []

    def mark_audio_deleted(self, owner_id: str, job_id: str) -> None:
        self._request(
            "PATCH",
            "/transcription_jobs",
            params={
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
                "audio_object_deleted_at": "is.null",
            },
            json={"audio_object_deleted_at": datetime.now(UTC).isoformat()},
            headers={"Prefer": "return=minimal"},
        )

    def delete_transcript(self, owner_id: str, transcript_id: str) -> None:
        # Transcription job results duplicate transcript text; scrub that copy too.
        self._request(
            "PATCH",
            "/transcription_jobs",
            params={"transcript_id": f"eq.{transcript_id}", "owner_id": f"eq.{owner_id}"},
            json={"result": None},
            headers={"Prefer": "return=minimal"},
        )
        self._request(
            "DELETE",
            "/transcripts",
            params={"id": f"eq.{transcript_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=minimal"},
        )

    def delete_embedding(self, owner_id: str, chunk_id: str) -> None:
        self._request(
            "DELETE",
            "/meeting_assistant_chunks",
            params={"id": f"eq.{chunk_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=minimal"},
        )

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._client.request(method, path.lstrip("/"), **kwargs)
        response.raise_for_status()
        if not response.content:
            return None
        return response.json()

    def get_retention_preferences(self, owner_id: str) -> dict[str, Any]:
        rows = self._request(
            "GET",
            "/privacy_retention_preferences",
            params={"select": "*", "owner_id": f"eq.{owner_id}", "limit": "1"},
        )
        if rows:
            return rows[0]
        return {
            "audio_retention_days": 90,
            "transcript_retention_days": 90,
            "embedding_retention_days": 90,
            "updated_at": None,
        }

    def update_retention_preferences(
        self,
        owner_id: str,
        audio_retention_days: int,
        transcript_retention_days: int,
        embedding_retention_days: int,
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/privacy_retention_preferences",
            params={"on_conflict": "owner_id"},
            json={
                "owner_id": owner_id,
                "audio_retention_days": audio_retention_days,
                "transcript_retention_days": transcript_retention_days,
                "embedding_retention_days": embedding_retention_days,
                "updated_at": datetime.now(UTC).isoformat(),
            },
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            raise RuntimeError("Privacy retention preferences were not saved.")
        return rows[0]
