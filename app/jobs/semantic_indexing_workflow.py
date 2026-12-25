"""API-owned resumable semantic indexing via the Local Agent embeddings queue."""

from __future__ import annotations

import logging
from typing import Any

from app.core.config import get_settings
from app.jobs.assistant_job_repository import MeetingAssistantJobRepository
from app.jobs.local_inference_repository import LocalInferenceJobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.services.meeting_embeddings import (
    build_meeting_chunks,
    configured_embedding_model,
    prepare_embedding_inputs,
    validate_embedding_response,
)

logger = logging.getLogger(__name__)


def _repositories() -> tuple[
    MeetingAssistantJobRepository, LocalInferenceJobRepository, SupabaseJobRepository
]:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise RuntimeError("Semantic indexing storage is not configured.")
    return (
        MeetingAssistantJobRepository(settings.supabase_url, settings.supabase_service_role_key),
        LocalInferenceJobRepository(settings.supabase_url, settings.supabase_service_role_key),
        SupabaseJobRepository(settings.supabase_url, settings.supabase_service_role_key),
    )


def _advance(
    job: dict[str, Any],
    assistant: MeetingAssistantJobRepository,
    inference: LocalInferenceJobRepository,
    meetings: SupabaseJobRepository,
) -> dict[str, Any]:
    settings = get_settings()
    state = job.get("result") or {}
    embedding_model = str(
        state.get("embedding_model") or configured_embedding_model(settings)
    )
    owner_id = str(job["owner_id"])
    meeting_ids = [str(value) for value in job["meeting_ids"]]
    meeting_index = int(state.get("meeting_index", 0))
    batch_offset = int(state.get("batch_offset", 0))

    while meeting_index < len(meeting_ids):
        meeting_id = meeting_ids[meeting_index]
        meeting = meetings.get_meeting(owner_id, meeting_id)
        if meeting is None:
            raise RuntimeError("INDEX_MEETING_NOT_FOUND")
        chunks = build_meeting_chunks(meeting)
        existing = assistant.get_chunk_hashes(
            owner_id, meeting_id, embedding_model
        )
        pending = [
            chunk for chunk in chunks if existing.get(chunk["chunk_index"]) != chunk["content_hash"]
        ]
        if not pending:
            # Also removes stale trailing chunks after transcript edits or truncation.
            assistant.upsert_chunks(
                owner_id, meeting_id, embedding_model, [], len(chunks)
            )
            meeting_index += 1
            batch_offset = 0
            state = {
                "meeting_index": meeting_index,
                "batch_offset": 0,
                "embedding_model": embedding_model,
            }
            continue

        batch_size = max(1, min(settings.meeting_embedding_batch_size, 64))
        # Persisted batches disappear from pending on the next pass; always take its head.
        batch = pending[:batch_size]
        request = {
            "model": embedding_model,
            "input": prepare_embedding_inputs(
                [chunk["text"] for chunk in batch], embedding_model, task="document"
            ),
            "truncate": True,
        }
        idempotency_key = (
            f"meeting-index:{job['id']}:{meeting_id}:{embedding_model}:"
            f"{batch[0]['content_hash']}:{batch[-1]['content_hash']}"
        )
        inference_id = inference.enqueue(
            request,
            operation="embeddings",
            idempotency_key=idempotency_key,
            priority=80,
        )
        assistant.checkpoint_index_inference(
            str(job["id"]),
            owner_id,
            inference_id,
            {
                "meeting_index": meeting_index,
                "batch_offset": batch_offset,
                "meeting_id": meeting_id,
                "chunks": batch,
                "chunk_count": len(chunks),
                "model": embedding_model,
            },
        )
        return {
            "advanced": True,
            "status": "waiting_inference",
            "meeting_id": meeting_id,
            "batch_count": len(batch),
        }

    assistant.complete_index(
        str(job["id"]),
        owner_id,
        {
            "indexed_meetings": len(meeting_ids),
            "embedding_model": embedding_model,
            "status": "succeeded",
        },
    )
    return {"advanced": True, "status": "succeeded", "meeting_count": len(meeting_ids)}


def run_semantic_indexing_workflow_once() -> dict[str, Any]:
    """Resume one completed embedding batch, then enqueue/complete one index job step."""
    assistant, inference, meetings = _repositories()

    for job in assistant.list_waiting_index_jobs(limit=20):
        checkpoint = job.get("result") or {}
        inference_id = str(checkpoint.get("local_inference_job_id") or "")
        state = checkpoint.get("workflow_state") or {}
        if not inference_id:
            continue
        inference_job = inference.get(inference_id)
        if not inference_job or inference_job.get("status") not in {
            "succeeded",
            "failed",
            "cancelled",
        }:
            continue
        if inference_job.get("status") != "succeeded":
            assistant.fail_index_from_inference(
                str(job["id"]),
                str(job["owner_id"]),
                inference_id,
                str(inference_job.get("error_code") or "LOCAL_EMBEDDING_FAILED"),
            )
            return {"advanced": True, "status": "failed", "job_id": job["id"]}

        payload = (inference_job.get("result") or {}).get("response")
        try:
            if not isinstance(payload, dict):
                raise RuntimeError("LOCAL_EMBEDDING_RESPONSE_INVALID")
            vectors = validate_embedding_response(
                payload,
                len(state.get("chunks") or []),
                get_settings().meeting_embedding_dimensions,
            )
        except (RuntimeError, TypeError, ValueError):
            assistant.fail_index_from_inference(
                str(job["id"]),
                str(job["owner_id"]),
                inference_id,
                "LOCAL_EMBEDDING_RESPONSE_INVALID",
            )
            return {"advanced": True, "status": "failed", "job_id": job["id"]}

        chunks = [
            dict(chunk, embedding=vector)
            for chunk, vector in zip(state.get("chunks") or [], vectors, strict=True)
        ]
        assistant.upsert_chunks(
            str(job["owner_id"]),
            str(state["meeting_id"]),
            str(state["model"]),
            chunks,
            int(state["chunk_count"]),
        )
        next_state = {
            "meeting_index": int(state["meeting_index"]),
            "batch_offset": int(state["batch_offset"]) + len(chunks),
            "embedding_model": str(state["model"]),
        }
        assistant.resume_index_after_inference(
            str(job["id"]), str(job["owner_id"]), inference_id, next_state
        )
        return {
            "advanced": True,
            "status": "batch_persisted",
            "job_id": job["id"],
            "batch_count": len(chunks),
        }

    job = assistant.claim_next_index()
    if not job:
        return {"advanced": False, "status": "idle"}
    return _advance(job, assistant, inference, meetings)
