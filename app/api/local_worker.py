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

from app.api.assistant_jobs import advance_waiting_ask_jobs
from app.core.config import get_settings
from app.jobs.live_chunk_repository import ClaimedLiveChunk, LiveChunkLeaseLost, LiveChunkRepository
from app.jobs.local_inference_repository import LocalInferenceJobRepository
from app.jobs.meeting_intelligence_workflow_executor import run_meeting_intelligence_workflow_once
from app.jobs.meeting_intelligence_workflow_repository import MeetingIntelligenceWorkflowRepository
from app.jobs.semantic_indexing_workflow import run_semantic_indexing_workflow_once
from app.jobs.supabase_repository import JobLeaseLost, SupabaseJobRepository
from app.jobs.worker_heartbeat_repository import WorkerHeartbeatRepository
from app.schemas.common import APIModel
from app.storage.supabase import SupabaseStorage

router = APIRouter(tags=["local-worker"])
logger = logging.getLogger(__name__)


class ClaimRequest(APIModel):
    worker_id: str = Field(min_length=1, max_length=128)
    lease_seconds: int = Field(default=300, ge=30, le=900)
    # Worker-advertised execution capabilities; the API queue remains authoritative.
    capabilities: dict[str, Any] = Field(default_factory=dict)


class WorkflowAdvanceRequest(APIModel):
    max_steps: int = Field(default=1, ge=1, le=2)


class AssistantAdvanceRequest(APIModel):
    limit: int = Field(default=5, ge=1, le=20)


def _advance_ask_jobs_best_effort() -> None:
    """Move parked Ask jobs forward on the server; never fail the caller's request.

    Ask jobs are otherwise advanced only when the client polls, so an answer would stall
    if the app were closed after the question was asked. Transitions are compare-and-set,
    so racing a client poll is safe.
    """
    try:
        advance_waiting_ask_jobs()
    except Exception:
        logger.exception("Unable to advance Ask Your Meetings jobs")


class HeartbeatRequest(APIModel):
    job_type: Literal["transcription", "live_chunk", "ollama_inference"]
    worker_id: str = Field(min_length=1, max_length=128)
    lease_seconds: int = Field(default=300, ge=30, le=900)
    job_id: str | None = Field(default=None, min_length=1, max_length=128)
    session_id: str | None = Field(default=None, min_length=1, max_length=128)
    chunk_index: int | None = Field(default=None, ge=0)


class CompleteRequest(APIModel):
    job_type: Literal["transcription", "live_chunk", "ollama_inference"]
    worker_id: str = Field(min_length=1, max_length=128)
    job_id: str | None = Field(default=None, min_length=1, max_length=128)
    session_id: str | None = Field(default=None, min_length=1, max_length=128)
    chunk_index: int | None = Field(default=None, ge=0)
    provider_id: str = Field(default="faster-whisper-local", min_length=1, max_length=100)
    result: dict[str, Any]


class FailRequest(APIModel):
    job_type: Literal["transcription", "live_chunk", "ollama_inference"]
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


def require_workflow_worker(
    supplied: Annotated[str | None, Header(alias="X-Workflow-Worker-Token")] = None,
) -> None:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "WORKFLOW_SCHEDULER_STORAGE_NOT_CONFIGURED"},
        )
    if not supplied:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "WORKFLOW_SCHEDULER_UNAUTHORIZED"},
        )
    try:
        valid = MeetingIntelligenceWorkflowRepository(
            settings.supabase_url, settings.supabase_service_role_key
        ).validate_worker_token(supplied)
    except Exception as exc:
        logger.exception("Unable to validate meeting-intelligence scheduler token")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "WORKFLOW_SCHEDULER_AUTH_UNAVAILABLE"},
        ) from exc
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "WORKFLOW_SCHEDULER_UNAUTHORIZED"},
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
    queue: Literal["transcription", "live_chunk", "ollama_inference"],
) -> dict[str, Any]:
    settings = get_settings()
    if queue == "live_chunk" and not settings.feature_live_transcription_enabled:
        return {"job_type": queue, "job": None}
    if queue == "transcription" and not settings.feature_shared_gpu_transcription_enabled:
        return {"job_type": queue, "job": None}
    if queue == "ollama_inference":
        inference = LocalInferenceJobRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        claimed = inference.claim_next(
            payload.worker_id, payload.lease_seconds, capabilities=payload.capabilities
        )
        if claimed is None:
            # The Local Agent only polls for inference jobs. When the queue is
            # empty, this request wakes the API-owned workflow executor; the
            # agent then claims only the inference job the API has enqueued.
            try:
                run_meeting_intelligence_workflow_once()
            except Exception:
                logger.exception("Unable to advance API workflow during inference-job polling")
            try:
                run_semantic_indexing_workflow_once()
            except Exception:
                logger.exception("Unable to advance API-owned semantic indexing workflow")
            _advance_ask_jobs_best_effort()
            claimed = inference.claim_next(
                payload.worker_id, payload.lease_seconds, capabilities=payload.capabilities
            )
        if claimed is None:
            return {"job_type": queue, "job": None}
        return {
            "job_type": queue,
            "job": {
                "job_id": claimed.job_id,
                "provider": claimed.provider,
                "operation": claimed.operation,
                "request": claimed.request,
                "attempt_count": claimed.attempt_count,
                "max_attempts": claimed.max_attempts,
            },
        }
    jobs, live_chunks, storage = _runtime()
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
            ).renew_lease(payload.job_id, payload.worker_id, payload.lease_seconds)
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


def _sanitize_transcription_result(result: dict[str, Any]) -> dict[str, Any]:
    """Drop impossible Whisper repetition loops before persisting transcript evidence."""
    segments = result.get("segments")
    if not isinstance(segments, list) or not segments:
        return result

    kept_segments: list[dict[str, Any]] = []
    removed_count = 0
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        text = str(segment.get("text") or "").strip()
        tokens = [
            "".join(character for character in token.lower() if character.isalnum())
            for token in text.split()
        ]
        longest_repeat = 0
        previous_token = None
        repeat_count = 0
        for token in tokens:
            if token and token == previous_token:
                repeat_count += 1
            else:
                repeat_count = 1 if token else 0
                previous_token = token
            longest_repeat = max(longest_repeat, repeat_count)

        try:
            duration = max(0.0, float(segment.get("end", 0)) - float(segment.get("start", 0)))
        except (TypeError, ValueError):
            duration = 0.0
        words = segment.get("words")
        word_count = len(words) if isinstance(words, list) and words else len(tokens)
        words_per_second = word_count / max(duration, 0.1)

        if longest_repeat >= 12 and words_per_second >= 25:
            removed_count += 1
            logger.warning(
                "Discarding malformed Whisper segment with runaway repetition "
                "(start=%s, words=%s, duration=%.2fs)",
                segment.get("start"),
                word_count,
                duration,
            )
            continue
        kept_segments.append(segment)

    if not removed_count:
        return result
    cleaned = dict(result)
    cleaned["segments"] = kept_segments
    cleaned["text"] = " ".join(
        str(segment.get("text") or "").strip() for segment in kept_segments
    ).strip()
    logger.warning("Removed %s malformed transcription segment(s)", removed_count)
    return cleaned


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
            ).complete(payload.job_id, payload.worker_id, payload.result)
            try:
                run_meeting_intelligence_workflow_once()
            except Exception:
                logger.exception("Unable to advance API-owned meeting-intelligence workflow")
            try:
                run_semantic_indexing_workflow_once()
            except Exception:
                logger.exception(
                    "Unable to resume semantic indexing after local inference completion"
                )
            _advance_ask_jobs_best_effort()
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
            cleaned_result = _sanitize_transcription_result(payload.result)
            jobs.complete(claimed, payload.worker_id, payload.provider_id, cleaned_result)
            try:
                # The durable completion path enqueues the default intelligence job and
                # workflow atomically. This call only advances API-owned orchestration.
                run_meeting_intelligence_workflow_once()
            except Exception:
                logger.exception(
                    "Unable to advance API-owned workflow after transcription completion"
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
                payload.job_id,
                payload.worker_id,
                payload.error_code,
                payload.retryable,
                payload.retry_delay_seconds,
            )
            try:
                run_meeting_intelligence_workflow_once()
            except Exception:
                logger.exception(
                    "Unable to advance meeting-intelligence workflow after inference failure"
                )
            try:
                run_semantic_indexing_workflow_once()
            except Exception:
                logger.exception("Unable to resume semantic indexing after inference failure")
            _advance_ask_jobs_best_effort()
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


@router.post("/meeting-intelligence/advance", dependencies=[Depends(require_workflow_worker)])
def advance_meeting_intelligence(payload: WorkflowAdvanceRequest) -> dict[str, Any]:
    """Advance queued API-owned meeting-intelligence workflows on the server."""
    results: list[dict[str, Any]] = []
    for _ in range(payload.max_steps):
        result = run_meeting_intelligence_workflow_once()
        results.append(result)
        if not result.get("advanced") or result.get("status") == "waiting_inference":
            break
    return {
        "ok": True,
        "steps": len(results),
        "results": results,
        "waiting_for_local_agent": any(
            result.get("status") == "waiting_inference" for result in results
        ),
    }


@router.post("/assistant/advance", dependencies=[Depends(require_workflow_worker)])
def advance_assistant_jobs(payload: AssistantAdvanceRequest) -> dict[str, Any]:
    """Advance Ask Your Meetings jobs whose inference result is ready, without a client."""
    outcome = advance_waiting_ask_jobs(payload.limit)
    return {"ok": True, **outcome}
