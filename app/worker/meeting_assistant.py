import logging
from threading import Event, Thread
from uuid import uuid4

from app.core.config import get_settings
from app.jobs.assistant_job_repository import MeetingAssistantJobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.services.meeting_embeddings import (
    OllamaEmbeddingService,
    build_meeting_chunks,
    fuse_evidence,
    prepare_embedding_inputs,
)
from app.services.meeting_qa import MeetingQAService, rank_evidence
from app.worker.errors import NonRetryableJobError

logger = logging.getLogger(__name__)


class MeetingAssistantWorker:
    """Runs Q&A against the user's own meetings on the private local inference worker."""

    def __init__(
        self,
        queue: MeetingAssistantJobRepository,
        meetings: SupabaseJobRepository,
        service: MeetingQAService,
        worker_id: str | None = None,
        embedding_service: OllamaEmbeddingService | None = None,
        embedding_model: str = "nomic-embed-text",
    ) -> None:
        self.queue = queue
        self.meetings = meetings
        self.service = service
        self.worker_id = worker_id or str(uuid4())
        self.embedding_service = embedding_service
        self.embedding_model = embedding_model

    def run_once(self) -> bool:
        settings = get_settings()
        if not 0 < settings.worker_heartbeat_seconds < settings.worker_lease_seconds:
            raise RuntimeError("Worker heartbeat must be positive and shorter than the lease.")
        claimed = self.queue.claim_next(self.worker_id, settings.worker_lease_seconds)
        if claimed is None:
            return False

        stop_heartbeat = Event()
        heartbeat_errors: list[Exception] = []

        def renew_lease() -> None:
            while not stop_heartbeat.wait(settings.worker_heartbeat_seconds):
                try:
                    self.queue.renew_lease(
                        claimed.job_id, self.worker_id, settings.worker_lease_seconds
                    )
                except Exception as exc:
                    heartbeat_errors.append(exc)
                    return

        heartbeat = Thread(target=renew_lease, daemon=True)
        heartbeat.start()
        result = None
        processing_error = None
        try:
            evidence = []
            semantic_available = self.embedding_service is not None
            indexed_chunk_count = 0
            total_chunk_count = 0
            if claimed.operation == "index" and not semantic_available:
                raise RuntimeError("EMBEDDING_SERVICE_REQUIRED")
            for meeting_id in claimed.meeting_ids:
                meeting = self.meetings.get_meeting(claimed.owner_id, meeting_id)
                if meeting is None:
                    raise NonRetryableJobError("MEETING_NOT_FOUND")
                chunks = build_meeting_chunks(meeting)
                total_chunk_count += len(chunks)
                if claimed.operation != "index":
                    evidence.extend(chunks)
                if semantic_available:
                    try:
                        indexed = self.queue.get_chunk_hashes(
                            claimed.owner_id, meeting_id, self.embedding_model
                        )
                        changed = [
                            chunk
                            for chunk in chunks
                            if indexed.get(chunk["chunk_index"]) != chunk["content_hash"]
                        ]
                        batch_size = max(1, get_settings().meeting_embedding_batch_size)
                        for offset in range(0, len(changed), batch_size):
                            batch = changed[offset : offset + batch_size]
                            vectors = self.embedding_service.embed(
                                prepare_embedding_inputs(
                                    [chunk["text"] for chunk in batch],
                                    self.embedding_model,
                                    task="document",
                                )
                            )
                            for chunk, vector in zip(batch, vectors, strict=True):
                                chunk["embedding"] = vector
                        self.queue.upsert_chunks(
                            claimed.owner_id,
                            meeting_id,
                            self.embedding_model,
                            changed,
                            len(chunks),
                        )
                        indexed_chunk_count += len(changed)
                    except Exception:
                        if claimed.operation == "index":
                            raise
                        semantic_available = False
                        logger.warning(
                            "Embedding/indexing unavailable for assistant job %s; "
                            "falling back to lexical retrieval",
                            claimed.job_id,
                            exc_info=True,
                        )

            if claimed.operation == "index":
                result = {
                    "operation": "index",
                    "meeting_count": len(claimed.meeting_ids),
                    "chunk_count": total_chunk_count,
                    "new_or_updated_chunk_count": indexed_chunk_count,
                    "embedding_model": self.embedding_model,
                }
            else:
                selected = rank_evidence(claimed.question, evidence, limit=60)
                retrieval_mode = "lexical"
            if claimed.operation != "index" and semantic_available:
                try:
                    query_embedding = self.embedding_service.embed(
                        prepare_embedding_inputs(
                            [claimed.question], self.embedding_model, task="query"
                        )
                    )[0]
                    semantic_rows = self.queue.search_chunks(
                        claimed.owner_id,
                        query_embedding,
                        self.embedding_model,
                        claimed.meeting_ids,
                        limit=60,
                    )
                    chunk_lookup = {str(chunk["evidence_id"]): chunk for chunk in evidence}
                    semantic = [
                        {**row, "text": chunk_lookup[str(row["evidence_id"])]["text"]}
                        for row in semantic_rows
                        if str(row["evidence_id"]) in chunk_lookup
                    ]
                    selected = fuse_evidence(selected, semantic)
                    if semantic:
                        retrieval_mode = "hybrid"
                except Exception:
                    logger.warning(
                        "Semantic retrieval unavailable for assistant job %s; "
                        "falling back to lexical evidence",
                        claimed.job_id,
                        exc_info=True,
                    )
            if claimed.operation != "index":
                result = self.service.answer(claimed.question, selected, claimed.requested_model)
                result["retrieval_mode"] = retrieval_mode
        except Exception as exc:
            processing_error = exc
        finally:
            stop_heartbeat.set()
            heartbeat.join()

        if heartbeat_errors:
            logger.error("Worker %s lost assistant job lease %s", self.worker_id, claimed.job_id)
            return True
        if processing_error is not None:
            retryable = not isinstance(processing_error, NonRetryableJobError)
            code = (
                str(processing_error)[:100]
                if isinstance(processing_error, NonRetryableJobError)
                else "MEETING_ASSISTANT_INFERENCE_FAILED"
            )
            logger.error(
                "Meeting assistant job %s failed",
                claimed.job_id,
                exc_info=(
                    type(processing_error),
                    processing_error,
                    processing_error.__traceback__,
                ),
            )
            self.queue.fail(
                claimed.job_id,
                self.worker_id,
                code,
                retryable,
                settings.worker_retry_delay_seconds,
            )
            return True
        self.queue.complete(claimed.job_id, self.worker_id, result or {})
        logger.info("Meeting assistant job %s completed", claimed.job_id)
        return True
