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
        self._auth_client = httpx.Client(
            base_url=f"{supabase_url.rstrip('/')}/auth/v1",
            headers=headers,
            timeout=30.0,
        )

    def close(self) -> None:
        self._client.close()
        self._auth_client.close()

    def list_candidates(
        self, table: str, after_id: str | None = None, limit: int = 500
    ) -> list[dict[str, Any]]:
        if table not in {
            "transcription_jobs",
            "transcripts",
            "meeting_assistant_chunks",
            "meeting_audio_clips",
            "local_inference_jobs",
        }:
            raise ValueError("Unsupported privacy retention table.")
        fields = {
            "transcription_jobs": (
                "id,owner_id,created_at,status,audio_object_path,audio_object_deleted_at"
            ),
            "transcripts": "id,owner_id,created_at",
            "meeting_assistant_chunks": "id,owner_id,updated_at",
            "meeting_audio_clips": "id,owner_id,created_at,object_path",
            "local_inference_jobs": "id,owner_id,created_at,status,payload_deleted_at",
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
            json={"result": None, "initial_prompt": None},
            headers={"Prefer": "return=minimal"},
        )
        self._request(
            "DELETE",
            "/transcripts",
            params={
                "id": f"eq.{transcript_id}",
                "owner_id": f"eq.{owner_id}",
            },
            headers={"Prefer": "return=minimal"},
        )

    def delete_audio_clip(self, owner_id: str, clip_id: str) -> None:
        self._request(
            "DELETE",
            "/meeting_audio_clips",
            params={"id": f"eq.{clip_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=minimal"},
        )

    def list_live_transcript_candidates(
        self,
        after_session_id: str | None = None,
        after_chunk_index: int | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "session_id,chunk_index,owner_id,created_at,transcript_deleted_at,status",
            "order": "session_id.asc,chunk_index.asc",
            "transcript_deleted_at": "is.null",
            "limit": str(limit),
        }
        if after_session_id is not None and after_chunk_index is not None:
            params["or"] = (
                f"(session_id.gt.{after_session_id},"
                f"and(session_id.eq.{after_session_id},chunk_index.gt.{after_chunk_index}))"
            )
        rows = self._request("GET", "/live_chunks", params=params)
        return rows or []

    def list_live_audio_candidates(
        self,
        after_session_id: str | None = None,
        after_chunk_index: int | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": (
                "session_id,chunk_index,owner_id,created_at,"
                "audio_object_path,audio_object_deleted_at,status"
            ),
            "order": "session_id.asc,chunk_index.asc",
            "audio_object_deleted_at": "is.null",
            "limit": str(limit),
        }
        if after_session_id is not None and after_chunk_index is not None:
            params["or"] = (
                f"(session_id.gt.{after_session_id},"
                f"and(session_id.eq.{after_session_id},chunk_index.gt.{after_chunk_index}))"
            )
        rows = self._request("GET", "/live_chunks", params=params)
        return rows or []

    def mark_live_chunk_audio_deleted(
        self, owner_id: str, session_id: str, chunk_index: int
    ) -> None:
        self._request(
            "PATCH",
            "/live_chunks",
            params={
                "owner_id": f"eq.{owner_id}",
                "session_id": f"eq.{session_id}",
                "chunk_index": f"eq.{chunk_index}",
                "audio_object_deleted_at": "is.null",
            },
            json={"audio_object_deleted_at": datetime.now(UTC).isoformat()},
            headers={"Prefer": "return=minimal"},
        )

    def clear_live_chunk_transcript(self, owner_id: str, session_id: str, chunk_index: int) -> None:
        self._request(
            "PATCH",
            "/live_chunks",
            params={
                "owner_id": f"eq.{owner_id}",
                "session_id": f"eq.{session_id}",
                "chunk_index": f"eq.{chunk_index}",
                "transcript_deleted_at": "is.null",
            },
            json={
                "text": "",
                "segments": [],
                "language": None,
                "transcript_deleted_at": datetime.now(UTC).isoformat(),
            },
            headers={"Prefer": "return=minimal"},
        )

    def scrub_local_inference_payload(self, owner_id: str, job_id: str) -> None:
        self._request(
            "PATCH",
            "/local_inference_jobs",
            params={
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
                "payload_deleted_at": "is.null",
            },
            json={
                "request": {},
                "result": None,
                "payload_deleted_at": datetime.now(UTC).isoformat(),
            },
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

    def export_owner_data(self, owner_id: str) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/rpc/export_owner_data",
            json={"p_owner_id": owner_id},
        )
        if not isinstance(result, dict):
            raise RuntimeError("Account export returned an invalid response.")
        return result

    def list_live_chunk_paths(self, owner_id: str, limit: int = 1000) -> list[str]:
        paths: list[str] = []
        offset = 0
        while True:
            rows = (
                self._request(
                    "GET",
                    "/live_chunks",
                    params={
                        "select": "audio_object_path",
                        "owner_id": f"eq.{owner_id}",
                        "order": "session_id.asc,chunk_index.asc",
                        "limit": str(limit),
                        "offset": str(offset),
                    },
                )
                or []
            )
            paths.extend(
                row["audio_object_path"]
                for row in rows
                if isinstance(row.get("audio_object_path"), str) and row["audio_object_path"]
            )
            if len(rows) < limit:
                break
            offset += len(rows)
        return list(dict.fromkeys(paths))

    def prepare_owner_account_deletion(self, owner_id: str) -> int:
        result = self._request(
            "POST",
            "/rpc/prepare_owner_account_deletion",
            json={"p_owner_id": owner_id},
        )
        return int(result or 0)

    def delete_owner_vault_secrets(self, owner_id: str) -> int:
        result = self._request(
            "POST",
            "/rpc/delete_owner_vault_secrets",
            json={"p_owner_id": owner_id},
        )
        return int(result or 0)

    def delete_auth_user(self, owner_id: str) -> None:
        response = self._auth_client.delete(f"admin/users/{owner_id}")
        if response.status_code == 404:
            return
        response.raise_for_status()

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
