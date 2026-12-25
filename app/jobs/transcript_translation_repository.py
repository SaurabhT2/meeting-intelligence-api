from typing import Any

import httpx


class TranscriptTranslationRepository:
    """Owner-scoped PostgREST access for separately stored transcript translations."""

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
        return response.json() if response.content else None

    def get_source_transcript(
        self, owner_id: str, meeting_id: str, transcript_id: str
    ) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/transcripts",
            params={
                "select": "id,meeting_id,owner_id,content,language,segments,speakers,created_at",
                "id": f"eq.{transcript_id}",
                "meeting_id": f"eq.{meeting_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def create(
        self,
        owner_id: str,
        meeting_id: str,
        transcript_id: str,
        source_language: str,
        target_language: str,
        model: str,
        idempotency_key: str,
        source_fingerprint: str,
    ) -> dict[str, Any]:
        try:
            rows = self._request(
                "POST",
                "/transcript_translations",
                json={
                    "owner_id": owner_id,
                    "meeting_id": meeting_id,
                    "transcript_id": transcript_id,
                    "source_language": source_language,
                    "target_language": target_language,
                    "model": model,
                    "idempotency_key": idempotency_key,
                    "source_fingerprint": source_fingerprint,
                    "status": "queued",
                },
                headers={"Prefer": "return=representation"},
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 409:
                raise
            rows = None
        if rows:
            return rows[0]
        existing = self.get_by_idempotency(owner_id, idempotency_key)
        if existing is None:
            raise RuntimeError("Transcript translation job was not created.")
        if (
            existing["transcript_id"] != transcript_id
            or existing["target_language"] != target_language
        ):
            raise ValueError("IDEMPOTENCY_KEY_REUSED")
        return existing

    def get_by_idempotency(self, owner_id: str, idempotency_key: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/transcript_translations",
            params={
                "select": "*",
                "owner_id": f"eq.{owner_id}",
                "idempotency_key": f"eq.{idempotency_key}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def get(self, owner_id: str, meeting_id: str, translation_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/transcript_translations",
            params={
                "select": "*",
                "id": f"eq.{translation_id}",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def update(
        self, owner_id: str, translation_id: str, values: dict[str, Any]
    ) -> dict[str, Any] | None:
        rows = self._request(
            "PATCH",
            "/transcript_translations",
            params={"id": f"eq.{translation_id}", "owner_id": f"eq.{owner_id}"},
            json=values,
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else None
