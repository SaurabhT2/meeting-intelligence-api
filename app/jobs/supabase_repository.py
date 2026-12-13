import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.core.config import get_settings
from app.jobs.repository import JobRepository
from app.notifications.fcm import FCMNotifier
from app.schemas.meeting import OfflineMeetingSyncRequest
from app.schemas.transcription import (
    TranscriptionCreate,
    TranscriptionJob,
    TranscriptionSource,
    TranscriptionStatus,
)

logger = logging.getLogger(__name__)


class JobLeaseLost(RuntimeError):
    """Raised when a worker no longer owns the claimed job lease."""


class IdempotencyKeyConflict(ValueError):
    """Raised when an idempotency key is reused for a different request."""


@dataclass(frozen=True)
class ClaimedJob:
    job: TranscriptionJob
    owner_id: str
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
            meeting_id=row.get("meeting_id"),
            transcript_id=row.get("transcript_id"),
            language=row.get("language"),
            requested_model=row.get("requested_model"),
            initial_prompt=row.get("initial_prompt"),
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
            "initial_prompt": payload.initial_prompt,
            "idempotency_key": idempotency_key,
        }
        return self._insert_job(row, owner_id, idempotency_key)

    def create_upload(
        self,
        owner_id: str,
        payload: TranscriptionCreate,
        object_path: str,
        idempotency_key: str | None = None,
    ) -> TranscriptionJob:
        row = {
            "owner_id": owner_id,
            "filename": payload.filename,
            "content_type": payload.content_type,
            "source": TranscriptionSource(payload.source).value,
            "language": payload.language,
            "requested_model": payload.model,
            "initial_prompt": payload.initial_prompt,
            "idempotency_key": idempotency_key,
            "status": TranscriptionStatus.UPLOAD_PENDING.value,
            "audio_object_path": object_path,
        }
        return self._insert_job(row, owner_id, idempotency_key)

    def _insert_job(
        self,
        row: dict[str, Any],
        owner_id: str,
        idempotency_key: str | None,
    ) -> TranscriptionJob:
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
                existing_row = existing[0]
                compared_fields = (
                    "filename",
                    "content_type",
                    "source",
                    "language",
                    "requested_model",
                    "initial_prompt",
                    "audio_object_path",
                )
                if any(existing_row.get(field) != row.get(field) for field in compared_fields):
                    raise IdempotencyKeyConflict(
                        "Idempotency-Key was already used for a different transcription request."
                    )
                return self._to_job(existing_row)
        raise RuntimeError("Supabase did not return the created transcription job.")

    def get_audio_path(self, owner_id: str, job_id: str) -> str | None:
        rows = self._request(
            "GET",
            "/transcription_jobs",
            params={
                "select": "audio_object_path",
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        return rows[0].get("audio_object_path") if rows else None

    def mark_uploaded(self, owner_id: str, job_id: str) -> TranscriptionJob | None:
        now = datetime.now(UTC).isoformat()
        rows = self._request(
            "PATCH",
            "/transcription_jobs",
            params={
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
                "status": "eq.upload_pending",
            },
            json={
                "status": TranscriptionStatus.QUEUED.value,
                "uploaded_at": now,
                "updated_at": now,
            },
            headers={"Prefer": "return=representation"},
        )
        if rows:
            return self._to_job(rows[0])
        return self.get(owner_id, job_id)

    def list_expired_uploads(self, older_than: datetime, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._request(
            "GET",
            "/transcription_jobs",
            params={
                "select": "id,owner_id,status,audio_object_path",
                "status": "in.(upload_pending,cancelled)",
                "created_at": f"lt.{older_than.isoformat()}",
                "audio_object_path": "not.is.null",
                "audio_object_deleted_at": "is.null",
                "order": "created_at.asc",
                "limit": str(min(max(limit, 1), 500)),
            },
        )
        return rows or []

    def expire_upload_pending(self, owner_id: str, job_id: str, older_than: datetime) -> bool:
        now = datetime.now(UTC).isoformat()
        rows = self._request(
            "PATCH",
            "/transcription_jobs",
            params={
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
                "status": "eq.upload_pending",
                "created_at": f"lt.{older_than.isoformat()}",
                "audio_object_deleted_at": "is.null",
            },
            json={
                "status": TranscriptionStatus.CANCELLED.value,
                "audio_object_deleted_at": now,
                "updated_at": now,
            },
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def mark_cancelled_upload_object_deleted(self, owner_id: str, job_id: str) -> bool:
        now = datetime.now(UTC).isoformat()
        rows = self._request(
            "PATCH",
            "/transcription_jobs",
            params={
                "id": f"eq.{job_id}",
                "owner_id": f"eq.{owner_id}",
                "status": "eq.cancelled",
                "audio_object_deleted_at": "is.null",
            },
            json={"audio_object_deleted_at": now, "updated_at": now},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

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
                "status": "in.(upload_pending,queued)",
            },
            json={"status": TranscriptionStatus.CANCELLED.value, "updated_at": now},
            headers={"Prefer": "return=representation"},
        )
        return self._to_job(rows[0]) if rows else self.get(owner_id, job_id)

    def claim_next(self, worker_id: str, lease_seconds: int) -> ClaimedJob | None:
        rows = self._request(
            "POST",
            "/rpc/claim_transcription_job",
            json={"p_worker_id": worker_id, "p_lease_seconds": lease_seconds},
        )
        if not rows:
            return None
        row = rows[0]
        return ClaimedJob(
            job=self._to_job(row),
            owner_id=row["owner_id"],
            audio_object_path=row.get("audio_object_path"),
            attempt_count=row["attempt_count"],
            max_attempts=row["max_attempts"],
        )

    def get_claimed_for_worker(self, job_id: str, worker_id: str) -> ClaimedJob | None:
        """Load a still-owned claim before accepting a worker result or failure."""
        now = datetime.now(UTC).isoformat()
        rows = self._request(
            "GET",
            "/transcription_jobs",
            params={
                "select": "*",
                "id": f"eq.{job_id}",
                "status": "eq.processing",
                "locked_by": f"eq.{worker_id}",
                "locked_until": f"gt.{now}",
                "limit": "1",
            },
        )
        if not rows:
            return None
        row = rows[0]
        return ClaimedJob(
            job=self._to_job(row),
            owner_id=row["owner_id"],
            audio_object_path=row.get("audio_object_path"),
            attempt_count=int(row["attempt_count"]),
            max_attempts=int(row["max_attempts"]),
        )

    def _deliver_push_notification(
        self,
        claimed: ClaimedJob,
        notification_id: str,
        notification_type: str,
        title: str,
        body: str,
    ) -> None:
        settings = get_settings()
        if not settings.fcm_project_id or not settings.fcm_service_account_json:
            return
        try:
            preferences = (
                self._request(
                    "GET",
                    "/notification_preferences",
                    params={
                        "select": "push_enabled",
                        "owner_id": f"eq.{claimed.owner_id}",
                        "limit": "1",
                    },
                )
                or []
            )
            if not preferences or not preferences[0].get("push_enabled"):
                return
            subscriptions = (
                self._request(
                    "GET",
                    "/push_subscriptions",
                    params={
                        "select": "endpoint",
                        "owner_id": f"eq.{claimed.owner_id}",
                        "platform": "eq.android",
                        "enabled": "eq.true",
                    },
                )
                or []
            )
            if not subscriptions:
                return
            notifier = FCMNotifier.from_service_account_json(
                settings.fcm_project_id,
                settings.fcm_service_account_json,
            )
            try:
                data = {
                    "notification_id": notification_id,
                    "notification_type": notification_type,
                    "title": title,
                    "body": body,
                }
                for subscription in subscriptions:
                    token = str(subscription.get("endpoint") or "")
                    legacy_prefix = "https://fcm.googleapis.com/fcm/send/"
                    if token.startswith(legacy_prefix):
                        token = token.removeprefix(legacy_prefix)
                    if token:
                        notifier.send(token, data)
            finally:
                notifier.close()
        except Exception:
            logger.exception(
                "Push delivery failed for transcription job %s",
                claimed.job.job_id,
            )

    def _enqueue_terminal_notification(
        self,
        claimed: ClaimedJob,
        status: str,
        error_code: str | None = None,
    ) -> None:
        succeeded = status == TranscriptionStatus.SUCCEEDED.value
        payload = {
            "job_id": str(claimed.job.job_id),
            "meeting_id": (
                str(claimed.job.meeting_id) if claimed.job.meeting_id is not None else None
            ),
            "status": status,
        }
        if error_code:
            payload["error_code"] = error_code[:100]
        title = "Transcription complete" if succeeded else "Transcription failed"
        body = (
            "Your meeting transcript is ready."
            if succeeded
            else "Your recording could not be transcribed. Review the error and retry."
        )
        try:
            rows = self._request(
                "POST",
                "/notifications",
                params={"on_conflict": "owner_id,dedupe_key"},
                json={
                    "owner_id": claimed.owner_id,
                    "notification_type": f"transcription.{status}",
                    "title": title,
                    "body": body,
                    "payload": payload,
                    "dedupe_key": f"transcription:{claimed.job.job_id}:{status}",
                },
                headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
            )
            if rows and rows[0].get("id"):
                self._deliver_push_notification(
                    claimed,
                    str(rows[0]["id"]),
                    f"transcription.{status}",
                    title,
                    body,
                )
        except Exception:
            # A notification failure must not reverse a completed transcription.
            logger.exception(
                "Unable to enqueue terminal notification for job %s",
                claimed.job.job_id,
            )

    def complete(
        self,
        claimed: ClaimedJob,
        worker_id: str,
        provider_id: str,
        result: dict[str, Any],
    ) -> None:
        rows = self._request(
            "POST",
            "/rpc/complete_transcription_job",
            json={
                "p_job_id": claimed.job.job_id,
                "p_worker_id": worker_id,
                "p_provider_id": provider_id,
                "p_result": result,
                "p_segments": result.get("segments", []),
                "p_speakers": result.get("speakers", []),
                "p_diarization_provider": result.get("diarization_provider"),
                "p_diarization_model": result.get("diarization_model"),
            },
        )
        if not rows:
            raise JobLeaseLost(f"Worker {worker_id} no longer owns job {claimed.job.job_id}.")
        completed_meeting_id = rows[0].get("meeting_id") or claimed.job.meeting_id
        if completed_meeting_id:
            try:
                self._request(
                    "POST",
                    "/rpc/enqueue_default_meeting_intelligence",
                    json={
                        "p_owner_id": claimed.owner_id,
                        "p_meeting_id": str(completed_meeting_id),
                    },
                )
            except Exception:
                # Transcription is already durable; an intelligence enqueue failure
                # must be visible in API logs without reversing the completed audio job.
                logger.exception(
                    "Unable to enqueue automatic meeting intelligence for meeting %s",
                    completed_meeting_id,
                )
        self._enqueue_terminal_notification(claimed, TranscriptionStatus.SUCCEEDED.value)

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
        if not should_retry:
            self._enqueue_terminal_notification(
                claimed,
                TranscriptionStatus.FAILED.value,
                error_code=error_code,
            )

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

    def sync_offline_meeting(
        self,
        owner_id: str,
        payload: OfflineMeetingSyncRequest,
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/rpc/sync_offline_meeting",
            json={
                "p_owner_id": owner_id,
                "p_client_event_id": str(payload.client_event_id),
                "p_device_id": payload.device_id,
                "p_title": payload.title,
                "p_started_at": payload.started_at.isoformat() if payload.started_at else None,
                "p_ended_at": payload.ended_at.isoformat() if payload.ended_at else None,
                "p_transcript": payload.transcript,
                "p_language": payload.language,
                "p_model": payload.model,
            },
        )
        if not rows:
            raise RuntimeError("Transcript sync did not return its persisted identifiers.")
        row = rows[0]
        return {
            "meeting_id": row["meeting_id"],
            "transcript_id": row["transcript_id"],
            "replayed": row["replayed"],
        }

    def mark_live_session_final_transcript(
        self,
        owner_id: str,
        meeting_id: str,
        session_id: str,
        transcript_id: str,
    ) -> str:
        """Mark a closed live session only against this owner's final meeting transcript."""
        sessions = self._request(
            "GET",
            "/live_sessions",
            params={
                "select": "id,owner_id,status,final_transcript_id",
                "id": f"eq.{session_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        if not sessions:
            return "not_found"

        transcripts = self._request(
            "GET",
            "/transcripts",
            params={
                "select": "id,owner_id,meeting_id,is_final",
                "id": f"eq.{transcript_id}",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "is_final": "eq.true",
                "limit": "1",
            },
        )
        if not transcripts:
            return "not_found"

        session = sessions[0]
        existing = session.get("final_transcript_id")
        if existing is not None:
            return "marked" if str(existing) == transcript_id else "conflict"
        if session.get("status") != "closed":
            return "not_closed"

        rows = self._request(
            "POST",
            "/rpc/mark_live_session_final_transcript",
            json={
                "p_session_id": session_id,
                "p_transcript_id": transcript_id,
            },
        )
        if not rows:
            raise RuntimeError("Final transcript marker was not persisted.")
        return "marked"

    def get_meeting(self, owner_id: str, meeting_id: str) -> dict[str, Any] | None:
        meetings = self._request(
            "GET",
            "/meetings",
            params={
                "select": "id,title,source,started_at,ended_at,created_at",
                "id": f"eq.{meeting_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        if not meetings:
            return None
        transcripts = self._request(
            "GET",
            "/transcripts",
            params={
                "select": (
                    "id,content,language,model,segments,speakers,"
                    "diarization_provider,diarization_model"
                ),
                "meeting_id": f"eq.{meeting_id}",
                "owner_id": f"eq.{owner_id}",
                "order": "created_at.desc",
                "limit": "1",
            },
        )
        meeting = meetings[0]
        transcript = transcripts[0] if transcripts else {}
        speaker_rows = transcript.get("speakers") or []
        overrides = self.get_speaker_label_overrides(owner_id, meeting_id)
        speakers = []
        for speaker in speaker_rows:
            row = dict(speaker)
            speaker_id = str(row.get("speaker_id") or "")
            if speaker_id in overrides:
                row["display_name"] = overrides[speaker_id]
            speakers.append(row)
        return {
            "meeting_id": meeting["id"],
            "title": meeting["title"],
            "source": meeting["source"],
            "started_at": meeting.get("started_at"),
            "ended_at": meeting.get("ended_at"),
            "created_at": meeting["created_at"],
            "transcript_id": transcript.get("id"),
            "transcript": transcript.get("content"),
            "language": transcript.get("language"),
            "model": transcript.get("model"),
            "segments": transcript.get("segments") or [],
            "speakers": speakers,
            "diarization_provider": transcript.get("diarization_provider"),
            "diarization_model": transcript.get("diarization_model"),
        }

    def get_speaker_label_overrides(self, owner_id: str, meeting_id: str) -> dict[str, str]:
        rows = self._request(
            "GET",
            "/meeting_speaker_labels",
            params={
                "select": "speaker_id,display_name",
                "meeting_id": f"eq.{meeting_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "100",
            },
        )
        return {
            str(row["speaker_id"]): str(row["display_name"])
            for row in rows or []
            if row.get("speaker_id") and row.get("display_name")
        }

    def set_speaker_label(
        self, owner_id: str, meeting_id: str, speaker_id: str, display_name: str
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/meeting_speaker_labels",
            params={"on_conflict": "meeting_id,owner_id,speaker_id"},
            json={
                "owner_id": owner_id,
                "meeting_id": meeting_id,
                "speaker_id": speaker_id,
                "display_name": display_name,
                "updated_at": datetime.now(UTC).isoformat(),
            },
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            raise RuntimeError("Speaker label update did not return a persisted row.")
        return rows[0]

    def delete_speaker_label(self, owner_id: str, meeting_id: str, speaker_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/meeting_speaker_labels",
            params={
                "meeting_id": f"eq.{meeting_id}",
                "owner_id": f"eq.{owner_id}",
                "speaker_id": f"eq.{speaker_id}",
            },
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def list_meeting_ids(self, owner_id: str, limit: int = 20) -> list[str]:
        rows = self._request(
            "GET",
            "/meetings",
            params={
                "select": "id",
                "owner_id": f"eq.{owner_id}",
                "order": "created_at.desc",
                "limit": str(min(max(limit, 1), 100)),
            },
        )
        return [str(row["id"]) for row in rows or []]

    def list_all_meeting_ids(self, owner_id: str, page_size: int = 500) -> list[str]:
        """Return every meeting ID visible to this owner, using bounded PostgREST pages."""
        size = min(max(page_size, 1), 1000)
        meeting_ids: list[str] = []
        offset = 0
        while True:
            rows = (
                self._request(
                    "GET",
                    "/meetings",
                    params={
                        "select": "id",
                        "owner_id": f"eq.{owner_id}",
                        "order": "id.asc",
                        "limit": str(size),
                        "offset": str(offset),
                    },
                )
                or []
            )
            meeting_ids.extend(str(row["id"]) for row in rows)
            if len(rows) < size:
                break
            offset += len(rows)
        return meeting_ids

    def save_meeting_notes(
        self,
        owner_id: str,
        meeting_id: str,
        notes: dict[str, Any],
        model_name: str,
    ) -> str:
        rows = self._request(
            "POST",
            "/meeting_artifacts",
            json={
                "owner_id": owner_id,
                "meeting_id": meeting_id,
                "artifact_type": "custom",
                "content": {
                    "kind": "meeting_notes",
                    "schema_version": "1.0",
                    "notes": notes,
                },
                "generated_by": model_name,
            },
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("Meeting notes artifact was not persisted.")
        return rows[0]["id"]

    def get_meeting_notes(
        self, owner_id: str, meeting_id: str, template_id: str | None = None
    ) -> dict[str, Any] | None:
        params = {
            "select": "id,content,generated_by,template_id",
            "owner_id": f"eq.{owner_id}",
            "meeting_id": f"eq.{meeting_id}",
            "artifact_type": "eq.custom",
            "content->>kind": "eq.meeting_notes",
            "order": "created_at.desc",
            "limit": "1",
            "template_id": f"eq.{template_id}" if template_id else "is.null",
        }
        rows = self._request("GET", "/meeting_artifacts", params=params)
        if not rows:
            return None
        row = rows[0]
        return {
            "artifact_id": row["id"],
            "generated_by": row.get("generated_by") or "unknown",
            "template_id": row.get("template_id"),
            "template_name": row["content"].get("template_name"),
            "notes": row["content"].get("notes", {}),
        }

    def get_meeting_notes_list(self, owner_id: str, meeting_id: str) -> list[dict[str, Any]]:
        rows = self._request(
            "GET",
            "/meeting_artifacts",
            params={
                "select": "id,content,generated_by,template_id,created_at",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "artifact_type": "eq.custom",
                "content->>kind": "eq.meeting_notes",
                "order": "created_at.desc",
            },
        )
        return [
            {
                "artifact_id": row["id"],
                "generated_by": row.get("generated_by") or "unknown",
                "template_id": row.get("template_id"),
                "template_name": row["content"].get("template_name"),
                "created_at": row.get("created_at"),
                "notes": row["content"].get("notes", {}),
            }
            for row in rows or []
        ]
