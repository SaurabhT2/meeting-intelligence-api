"""Authenticated task broker for the Windows Local Agent.

The API owns queue state, leases, retries and persistence. The Local Agent receives
short-lived audio URLs and performs only machine-local inference.
"""

from __future__ import annotations

import hmac
import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import Field

from app.core.config import get_settings
from app.jobs.commitment_repository import CommitmentRepository
from app.jobs.executive_memory_repository import ExecutiveMemoryRepository
from app.jobs.library_repository import LibraryRepository
from app.jobs.live_chunk_repository import ClaimedLiveChunk, LiveChunkLeaseLost, LiveChunkRepository
from app.jobs.local_inference_repository import LocalInferenceJobRepository
from app.jobs.meeting_intelligence_task_repository import MeetingIntelligenceTaskRepository
from app.jobs.meeting_notes_repository import MeetingNotesJobRepository
from app.jobs.supabase_repository import JobLeaseLost, SupabaseJobRepository
from app.jobs.worker_heartbeat_repository import WorkerHeartbeatRepository
from app.schemas.common import APIModel
from app.schemas.meeting_notes import MeetingNotes
from app.storage.supabase import SupabaseStorage

router = APIRouter(tags=["local-worker"])
logger = logging.getLogger(__name__)
DEFAULT_NOTES_TEMPLATE_ID = "00000000-0000-0000-0000-000000000001"


class ClaimRequest(APIModel):
    worker_id: str = Field(min_length=1, max_length=128)
    lease_seconds: int = Field(default=300, ge=30, le=900)


class HeartbeatRequest(APIModel):
    job_type: Literal[
        "transcription", "live_chunk", "meeting_notes", "meeting_intelligence", "ollama_inference"
    ]
    worker_id: str = Field(min_length=1, max_length=128)
    lease_seconds: int = Field(default=300, ge=30, le=900)
    job_id: str | None = Field(default=None, min_length=1, max_length=128)
    session_id: str | None = Field(default=None, min_length=1, max_length=128)
    chunk_index: int | None = Field(default=None, ge=0)


class CompleteRequest(APIModel):
    job_type: Literal["transcription", "live_chunk", "meeting_notes", "meeting_intelligence"]
    worker_id: str = Field(min_length=1, max_length=128)
    job_id: str | None = Field(default=None, min_length=1, max_length=128)
    session_id: str | None = Field(default=None, min_length=1, max_length=128)
    chunk_index: int | None = Field(default=None, ge=0)
    provider_id: str = Field(default="faster-whisper-local", min_length=1, max_length=100)
    result: dict[str, Any]


class FailRequest(APIModel):
    job_type: Literal["transcription", "live_chunk", "meeting_notes", "meeting_intelligence"]
    worker_id: str = Field(min_length=1, max_length=128)
    job_id: str | None = Field(default=None, min_length=1, max_length=128)
    session_id: str | None = Field(default=None, min_length=1, max_length=128)
    chunk_index: int | None = Field(default=None, ge=0)
    error_code: str = Field(min_length=1, max_length=100)
    retryable: bool = False
    retry_delay_seconds: int = Field(default=30, ge=0, le=3600)


class StatusRequest(APIModel):
    worker_id: str = Field(min_length=1, max_length=128)
    state: Literal["online", "offline"]


def require_local_agent(
    supplied: Annotated[str | None, Header(alias="X-Local-Agent-Token")] = None,
) -> None:
    expected = get_settings().local_agent_token
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "LOCAL_AGENT_BROKER_NOT_CONFIGURED"},
        )
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "LOCAL_AGENT_UNAUTHORIZED"},
        )


def _runtime() -> tuple[SupabaseJobRepository, LiveChunkRepository, SupabaseStorage]:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "LOCAL_AGENT_BROKER_STORAGE_NOT_CONFIGURED"},
        )
    return (
        SupabaseJobRepository(settings.supabase_url, settings.supabase_service_role_key),
        LiveChunkRepository(settings.supabase_url, settings.supabase_service_role_key),
        SupabaseStorage(
            settings.supabase_url,
            settings.supabase_service_role_key,
            settings.audio_storage_bucket,
        ),
    )


def _live_identity(session_id: str | None, chunk_index: int | None) -> ClaimedLiveChunk:
    if session_id is None or chunk_index is None:
        raise HTTPException(status_code=422, detail={"code": "LIVE_CHUNK_ID_REQUIRED"})
    return ClaimedLiveChunk(
        session_id=session_id,
        chunk_index=chunk_index,
        owner_id="",
        audio_object_path="",
        start_seconds=0,
        duration_seconds=0,
        attempt_count=0,
        max_attempts=0,
        language=None,
        requested_model=None,
        previous_text=None,
    )


@router.get("/health", dependencies=[Depends(require_local_agent)])
def local_agent_health() -> dict[str, Any]:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(
            status_code=503, detail={"code": "LOCAL_AGENT_BROKER_STORAGE_NOT_CONFIGURED"}
        )
    return {
        "status": "ready",
        "transcription_enabled": settings.feature_shared_gpu_transcription_enabled,
        "live_transcription_enabled": settings.feature_live_transcription_enabled,
    }


@router.post("/claim", dependencies=[Depends(require_local_agent)])
def claim_task(
    payload: ClaimRequest,
    queue: Literal[
        "transcription", "live_chunk", "meeting_notes", "meeting_intelligence", "ollama_inference"
    ],
) -> dict[str, Any]:
    settings = get_settings()
    if queue == "live_chunk" and not settings.feature_live_transcription_enabled:
        return {"job_type": queue, "job": None}
    if queue == "transcription" and not settings.feature_shared_gpu_transcription_enabled:
        return {"job_type": queue, "job": None}
    jobs, live_chunks, storage = _runtime()
    if queue == "ollama_inference":
        inference = LocalInferenceJobRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        claimed = inference.claim_next(payload.worker_id, payload.lease_seconds)
        if claimed is None:
            return {"job_type": queue, "job": None}
        return {"job_type": queue, "job": {
            "job_id": claimed.job_id, "provider": claimed.provider,
            "operation": claimed.operation, "request": claimed.request,
            "attempt_count": claimed.attempt_count, "max_attempts": claimed.max_attempts,
        }}
    if queue == "meeting_notes":
        notes_queue = MeetingNotesJobRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        claimed_notes = notes_queue.claim_next(payload.worker_id, payload.lease_seconds)
        if claimed_notes is None:
            return {"job_type": queue, "job": None}
        meeting = jobs.get_meeting(claimed_notes.owner_id, claimed_notes.meeting_id)
        if meeting is None or not (meeting.get("transcript") or "").strip():
            notes_queue.fail(
                claimed_notes.job_id,
                payload.worker_id,
                "MEETING_TRANSCRIPT_EMPTY" if meeting else "MEETING_NOT_FOUND",
                False,
                0,
            )
            return {"job_type": queue, "job": None}
        human_notes = notes_queue.get_human_notes(claimed_notes.owner_id, claimed_notes.meeting_id)
        template = (
            notes_queue.get_template(claimed_notes.owner_id, claimed_notes.template_id)
            if claimed_notes.template_id
            else None
        )
        if claimed_notes.template_id and template is None:
            notes_queue.fail(
                claimed_notes.job_id,
                payload.worker_id,
                "MEETING_NOTES_TEMPLATE_NOT_FOUND",
                False,
                0,
            )
            return {"job_type": queue, "job": None}
        return {
            "job_type": queue,
            "job": {
                "job_id": claimed_notes.job_id,
                "owner_id": claimed_notes.owner_id,
                "meeting_id": claimed_notes.meeting_id,
                "transcript": meeting.get("transcript") or "",
                "segments": meeting.get("segments") or [],
                "speakers": meeting.get("speakers") or [],
                "human_notes": human_notes,
                "template": template,
                "requested_model": claimed_notes.requested_model,
                "tone": claimed_notes.tone,
                "output_language": claimed_notes.output_language,
                "attempt_count": claimed_notes.attempt_count,
                "max_attempts": claimed_notes.max_attempts,
            },
        }
    if queue == "meeting_intelligence":
        task_queue = MeetingIntelligenceTaskRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        task = task_queue.claim_next(payload.worker_id, payload.lease_seconds)
        if task is None:
            return {"job_type": queue, "job": None}
        meeting = jobs.get_meeting(task.owner_id, task.meeting_id)
        if meeting is None:
            task_queue.fail(task.task_id, payload.worker_id, "MEETING_NOT_FOUND", False, 0)
            return {"job_type": queue, "job": None}
        segments = [
            segment
            for segment in (meeting.get("segments") or [])
            if float(segment.get("end", segment.get("start", 0)) or 0) >= task.window_start_seconds
            and float(segment.get("start", 0) or 0) <= task.window_end_seconds
        ]
        transcript = "\n".join(str(segment.get("text", "")) for segment in segments).strip()
        return {
            "job_type": queue,
            "job": {
                "task_id": task.task_id,
                "owner_id": task.owner_id,
                "meeting_id": task.meeting_id,
                "task_type": task.task_type,
                "window_start_seconds": task.window_start_seconds,
                "window_end_seconds": task.window_end_seconds,
                "transcript_revision": task.transcript_revision,
                "transcript": transcript,
                "segments": segments,
                "attempt_count": task.attempt_count,
                "max_attempts": task.max_attempts,
            },
        }
    if queue == "live_chunk":
        claimed = live_chunks.claim_next(payload.worker_id, payload.lease_seconds)
        if claimed is None:
            return {"job_type": queue, "job": None}
        if not claimed.audio_object_path:
            live_chunks.fail(claimed, payload.worker_id, "AUDIO_OBJECT_NOT_CONFIGURED", False, 0)
            return {"job_type": queue, "job": None}
        signed = storage.create_signed_download_url(
            claimed.audio_object_path, expires_in_seconds=3600
        )
        return {
            "job_type": queue,
            "job": {
                "session_id": claimed.session_id,
                "chunk_index": claimed.chunk_index,
                "owner_id": "",
                "audio_object_path": signed["signed_url"],
                "start_seconds": claimed.start_seconds,
                "duration_seconds": claimed.duration_seconds,
                "language": claimed.language,
                "previous_text": claimed.previous_text,
                "attempt_count": claimed.attempt_count,
                "max_attempts": claimed.max_attempts,
                "requested_model": claimed.requested_model,
            },
        }

    claimed = jobs.claim_next(payload.worker_id, payload.lease_seconds)
    if claimed is None:
        return {"job_type": queue, "job": None}
    if not claimed.audio_object_path:
        jobs.fail(claimed, payload.worker_id, "AUDIO_OBJECT_NOT_CONFIGURED", False, 0)
        return {"job_type": queue, "job": None}
    signed = storage.create_signed_download_url(claimed.audio_object_path, expires_in_seconds=3600)
    return {
        "job_type": queue,
        "job": {
            "job_id": claimed.job.job_id,
            "owner_id": claimed.owner_id,
            "audio_object_path": signed["signed_url"],
            "requested_model": claimed.job.requested_model,
            "language": claimed.job.language,
            "initial_prompt": claimed.job.initial_prompt,
            "attempt_count": claimed.attempt_count,
            "max_attempts": claimed.max_attempts,
        },
    }


@router.post("/heartbeat", dependencies=[Depends(require_local_agent)])
def heartbeat(payload: HeartbeatRequest) -> dict[str, bool]:
    jobs, live_chunks, _ = _runtime()
    try:
        if payload.job_type == "ollama_inference":
            if not payload.job_id:
                raise HTTPException(status_code=422, detail={"code": "INFERENCE_JOB_ID_REQUIRED"})
            settings = get_settings()
            LocalInferenceJobRepository(
                settings.supabase_url, settings.supabase_service_role_key
            ).renew_lease(
                payload.job_id, payload.worker_id, payload.lease_seconds
            )
        elif payload.job_type == "meeting_intelligence":
            if not payload.job_id:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "MEETING_INTELLIGENCE_TASK_ID_REQUIRED"},
                )
            settings = get_settings()
            MeetingIntelligenceTaskRepository(
                settings.supabase_url, settings.supabase_service_role_key
            ).renew_lease(payload.job_id, payload.worker_id, payload.lease_seconds)
        elif payload.job_type == "meeting_notes":
            if not payload.job_id:
                raise HTTPException(
                    status_code=422, detail={"code": "MEETING_NOTES_JOB_ID_REQUIRED"}
                )
            settings = get_settings()
            notes_queue = MeetingNotesJobRepository(
                settings.supabase_url, settings.supabase_service_role_key
            )
            notes_queue.renew_lease(payload.job_id, payload.worker_id, payload.lease_seconds)
        elif payload.job_type == "live_chunk":
            live_chunks.renew_lease(
                _live_identity(payload.session_id, payload.chunk_index),
                payload.worker_id,
                payload.lease_seconds,
            )
        else:
            if not payload.job_id:
                raise HTTPException(
                    status_code=422, detail={"code": "TRANSCRIPTION_JOB_ID_REQUIRED"}
                )
            jobs.renew_lease(payload.job_id, payload.worker_id, payload.lease_seconds)
    except (JobLeaseLost, LiveChunkLeaseLost):
        raise HTTPException(status_code=409, detail={"code": "WORKER_LEASE_LOST"}) from None
    return {"ok": True}


@router.post("/complete", dependencies=[Depends(require_local_agent)])
def complete_task(payload: CompleteRequest) -> dict[str, bool]:
    jobs, live_chunks, _ = _runtime()
    try:
        if payload.job_type == "ollama_inference":
            if not payload.job_id:
                raise HTTPException(status_code=422, detail={"code": "INFERENCE_JOB_ID_REQUIRED"})
            settings = get_settings()
            LocalInferenceJobRepository(
                settings.supabase_url, settings.supabase_service_role_key
            ).complete(
                payload.job_id, payload.worker_id, payload.result
            )
        elif payload.job_type == "meeting_intelligence":
            if not payload.job_id:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "MEETING_INTELLIGENCE_TASK_ID_REQUIRED"},
                )
            settings = get_settings()
            MeetingIntelligenceTaskRepository(
                settings.supabase_url, settings.supabase_service_role_key
            ).complete(payload.job_id, payload.worker_id, payload.result)
        elif payload.job_type == "meeting_notes":
            if not payload.job_id:
                raise HTTPException(
                    status_code=422, detail={"code": "MEETING_NOTES_JOB_ID_REQUIRED"}
                )
            settings = get_settings()
            try:
                validated_notes = MeetingNotes.model_validate(payload.result)
            except Exception as exc:
                raise HTTPException(
                    status_code=422, detail={"code": "MEETING_NOTES_INVALID_RESULT"}
                ) from exc
            notes_queue = MeetingNotesJobRepository(
                settings.supabase_url, settings.supabase_service_role_key
            )
            completed = notes_queue.complete(
                payload.job_id,
                payload.worker_id,
                validated_notes.model_dump(mode="json"),
                payload.provider_id,
            )
            # Preserve post-generation workflows from the former API worker.
            owner_id = completed.get("owner_id") if completed else None
            meeting_id = completed.get("meeting_id") if completed else None
            if owner_id and meeting_id:
                meeting = jobs.get_meeting(owner_id, meeting_id)
                if meeting is not None:
                    notes_payload = validated_notes.model_dump(mode="json")
                    artifact_id = completed.get("artifact_id") if completed else None
                    try:
                        ExecutiveMemoryRepository(
                            settings.supabase_url, settings.supabase_service_role_key
                        ).ingest_meeting_notes(
                            owner_id=owner_id,
                            meeting_id=meeting_id,
                            transcript_id=meeting.get("transcript_id"),
                            occurred_at=meeting.get("started_at") or meeting.get("created_at"),
                            notes=notes_payload,
                            generated_by=payload.provider_id,
                            artifact_id=artifact_id,
                        )
                    except Exception:
                        logger.exception("Meeting memory ingestion failed for %s", meeting_id)
                    try:
                        CommitmentRepository(
                            settings.supabase_url, settings.supabase_service_role_key
                        ).ingest_action_items(
                            owner_id=owner_id,
                            meeting_id=meeting_id,
                            transcript_id=meeting.get("transcript_id"),
                            artifact_id=artifact_id,
                            notes=notes_payload,
                        )
                    except Exception:
                        logger.exception("Commitment ingestion failed for %s", meeting_id)
        elif payload.job_type == "live_chunk":
            claimed = _live_identity(payload.session_id, payload.chunk_index)
            live_chunks.complete(
                claimed,
                payload.worker_id,
                payload.result,
                payload.result.get("segments", []),
            )
        else:
            if not payload.job_id:
                raise HTTPException(
                    status_code=422, detail={"code": "TRANSCRIPTION_JOB_ID_REQUIRED"}
                )
            claimed = jobs.get_claimed_for_worker(payload.job_id, payload.worker_id)
            if claimed is None:
                raise HTTPException(status_code=409, detail={"code": "WORKER_LEASE_LOST"})
            jobs.complete(claimed, payload.worker_id, payload.provider_id, payload.result)
            settings = get_settings()
            if (
                getattr(settings, "feature_meeting_notes_enabled", False)
                and settings.supabase_url
                and settings.supabase_service_role_key
            ):
                meeting_id = None
                try:
                    # The completion RPC creates/links the meeting while persisting the
                    # transcript. The claimed job is a pre-completion snapshot and can
                    # still have meeting_id=None, so reload the committed job before
                    # deciding whether to enqueue intelligence.
                    completed_job = jobs.get(claimed.owner_id, payload.job_id)
                    meeting_id = completed_job.meeting_id if completed_job else None
                    if not meeting_id:
                        logger.warning(
                            "Automatic meeting intelligence was not queued for transcription "
                            "job %s: completed job has no meeting_id",
                            payload.job_id,
                        )
                        return {"ok": True}
                    preferences = LibraryRepository(
                        settings.supabase_url,
                        settings.supabase_service_role_key,
                    ).get_preferences(claimed.owner_id)
                    notes_queue = MeetingNotesJobRepository(
                        settings.supabase_url,
                        settings.supabase_service_role_key,
                    )
                    # Match the web client's default template when the owner has not
                    # explicitly selected a preferred template. A NULL template_id creates
                    # a queue row that the default-template status endpoint cannot find.
                    notes_job = notes_queue.enqueue(
                        owner_id=claimed.owner_id,
                        meeting_id=str(meeting_id),
                        template_id=(
                            preferences.get("default_template_id") or DEFAULT_NOTES_TEMPLATE_ID
                        ),
                    )
                    logger.info(
                        "Automatically queued meeting intelligence for meeting %s (job %s)",
                        meeting_id,
                        notes_job.get("id"),
                    )
                except Exception:
                    # Transcription is already committed. Keep it successful and log
                    # the intelligence enqueue failure for worker-side recovery/monitoring.
                    logger.exception(
                        "Automatic meeting intelligence enqueue failed for meeting %s",
                        meeting_id or "unknown",
                    )
            elif not getattr(settings, "feature_meeting_notes_enabled", False):
                logger.warning(
                    "Automatic meeting intelligence was not queued for transcription job %s: "
                    "FEATURE_MEETING_NOTES_ENABLED is disabled",
                    payload.job_id,
                )
    except (JobLeaseLost, LiveChunkLeaseLost):
        raise HTTPException(status_code=409, detail={"code": "WORKER_LEASE_LOST"}) from None
    return {"ok": True}


@router.post("/fail", dependencies=[Depends(require_local_agent)])
def fail_task(payload: FailRequest) -> dict[str, bool]:
    jobs, live_chunks, _ = _runtime()
    try:
        if payload.job_type == "ollama_inference":
            if not payload.job_id:
                raise HTTPException(status_code=422, detail={"code": "INFERENCE_JOB_ID_REQUIRED"})
            settings = get_settings()
            LocalInferenceJobRepository(
                settings.supabase_url, settings.supabase_service_role_key
            ).fail(
                payload.job_id, payload.worker_id, payload.error_code,
                payload.retryable, payload.retry_delay_seconds
            )
        elif payload.job_type == "meeting_intelligence":
            if not payload.job_id:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "MEETING_INTELLIGENCE_TASK_ID_REQUIRED"},
                )
            settings = get_settings()
            MeetingIntelligenceTaskRepository(
                settings.supabase_url, settings.supabase_service_role_key
            ).fail(
                payload.job_id,
                payload.worker_id,
                payload.error_code,
                payload.retryable,
                payload.retry_delay_seconds,
            )
        elif payload.job_type == "meeting_notes":
            if not payload.job_id:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "MEETING_NOTES_JOB_ID_REQUIRED"},
                )
            settings = get_settings()
            notes_queue = MeetingNotesJobRepository(
                settings.supabase_url, settings.supabase_service_role_key
            )
            notes_queue.fail(
                payload.job_id,
                payload.worker_id,
                payload.error_code,
                payload.retryable,
                payload.retry_delay_seconds,
            )
        elif payload.job_type == "live_chunk":
            live_chunks.fail(
                _live_identity(payload.session_id, payload.chunk_index),
                payload.worker_id,
                payload.error_code,
                payload.retryable,
                payload.retry_delay_seconds,
            )
        else:
            if not payload.job_id:
                raise HTTPException(
                    status_code=422, detail={"code": "TRANSCRIPTION_JOB_ID_REQUIRED"}
                )
            claimed = jobs.get_claimed_for_worker(payload.job_id, payload.worker_id)
            if claimed is None:
                raise HTTPException(status_code=409, detail={"code": "WORKER_LEASE_LOST"})
            jobs.fail(
                claimed,
                payload.worker_id,
                payload.error_code,
                payload.retryable,
                payload.retry_delay_seconds,
            )
    except (JobLeaseLost, LiveChunkLeaseLost):
        raise HTTPException(status_code=409, detail={"code": "WORKER_LEASE_LOST"}) from None
    return {"ok": True}


@router.post("/status", dependencies=[Depends(require_local_agent)])
def set_worker_status(payload: StatusRequest) -> dict[str, bool]:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(
            status_code=503, detail={"code": "LOCAL_AGENT_BROKER_STORAGE_NOT_CONFIGURED"}
        )
    WorkerHeartbeatRepository(
        settings.supabase_url,
        settings.supabase_service_role_key,
    ).set_status(payload.worker_id, payload.state)
    return {"ok": True}
