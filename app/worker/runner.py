import logging
import time
from pathlib import Path
from threading import Event, Thread
from typing import Any
from uuid import uuid4

from app.core.config import get_settings
from app.jobs.assistant_job_repository import MeetingAssistantJobRepository
from app.jobs.commitment_repository import CommitmentRepository
from app.jobs.executive_memory_repository import ExecutiveMemoryRepository
from app.jobs.live_chunk_retention_repository import LiveChunkRetentionRepository
from app.jobs.meeting_notes_repository import MeetingNotesJobRepository
from app.jobs.local_inference_repository import LocalInferenceJobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.jobs.worker_heartbeat_repository import WorkerHeartbeatRepository
from app.services.meeting_embeddings import OllamaEmbeddingService
from app.services.meeting_notes import MeetingNotesService
from app.services.local_inference_client import LocalInferenceHTTPClient
from app.services.meeting_qa import MeetingQAService
from app.storage.supabase import SupabaseStorage
from app.worker.live_chunk_retention import LiveChunkRetentionWorker
from app.worker.meeting_assistant import MeetingAssistantWorker
from app.worker.meeting_notes import MeetingNotesWorker
from app.worker.processor import ProcessingError, TranscriptionProcessor
from app.worker.scheduler import PriorityWorkerScheduler
from app.worker.upload_lifecycle_cleanup import UploadLifecycleCleanupWorker
from src.logging_utils import setup_logging

logger = logging.getLogger(__name__)


class JobWorker:
    def __init__(
        self,
        repository: SupabaseJobRepository,
        processor: TranscriptionProcessor,
        worker_id: str | None = None,
        notes_queue: MeetingNotesJobRepository | None = None,
    ) -> None:
        self.repository = repository
        self.processor = processor
        self.worker_id = worker_id or str(uuid4())
        self.notes_queue = notes_queue

    def run_once(self) -> bool:
        settings = get_settings()
        if not 0 < settings.worker_heartbeat_seconds < settings.worker_lease_seconds:
            raise RuntimeError("Worker heartbeat must be positive and shorter than the lease.")
        claimed = self.repository.claim_next(self.worker_id, settings.worker_lease_seconds)
        if claimed is None:
            return False

        stop_heartbeat = Event()
        heartbeat_errors: list[Exception] = []

        def renew_lease() -> None:
            while not stop_heartbeat.wait(settings.worker_heartbeat_seconds):
                try:
                    self.repository.renew_lease(
                        claimed.job.job_id,
                        self.worker_id,
                        settings.worker_lease_seconds,
                    )
                except Exception as exc:
                    heartbeat_errors.append(exc)
                    return

        heartbeat = Thread(target=renew_lease, daemon=True)
        heartbeat.start()
        result: dict[str, Any] | None = None
        processing_error: Exception | None = None
        try:
            result = self.processor.process(claimed)
        except Exception as exc:
            processing_error = exc
        finally:
            stop_heartbeat.set()
            heartbeat.join()

        if heartbeat_errors:
            logger.error(
                "Worker %s lost the lease for job %s; leaving recovery to the queue",
                self.worker_id,
                claimed.job.job_id,
            )
            return True

        if isinstance(processing_error, ProcessingError):
            self.repository.fail(
                claimed,
                self.worker_id,
                processing_error.code,
                processing_error.retryable,
                settings.worker_retry_delay_seconds,
            )
        elif processing_error is not None:
            logger.error(
                "Unexpected worker failure for job %s",
                claimed.job.job_id,
                exc_info=(
                    type(processing_error),
                    processing_error,
                    processing_error.__traceback__,
                ),
            )
            self.repository.fail(
                claimed,
                self.worker_id,
                "WORKER_UNEXPECTED_ERROR",
                True,
                settings.worker_retry_delay_seconds,
            )
        else:
            self.repository.complete(
                claimed,
                self.worker_id,
                self.processor.provider_id,
                result or {},
            )
            if self.notes_queue and claimed.job.meeting_id:
                try:
                    preferences = self.repository.get_auto_notes_preferences(claimed.owner_id)
                    if preferences.get("auto_generate_notes"):
                        self.notes_queue.enqueue(
                            owner_id=claimed.owner_id,
                            meeting_id=str(claimed.job.meeting_id),
                            template_id=preferences.get("default_template_id"),
                        )
                except Exception:
                    logger.exception(
                        "Automatic notes enqueue failed for meeting %s",
                        claimed.job.meeting_id,
                    )
        return True


def run_scheduler_forever(
    scheduler: PriorityWorkerScheduler,
    poll_interval_seconds: float,
) -> None:
    """Keep the local worker process alive when a queue/service call transiently fails."""
    while True:
        try:
            worked = scheduler.run_once()
        except Exception:
            logger.exception("Worker scheduler iteration failed; retrying after a short backoff")
            time.sleep(max(poll_interval_seconds, 5.0))
            continue
        if not worked:
            time.sleep(poll_interval_seconds)


def run_forever(processor: TranscriptionProcessor | None = None) -> None:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required for the worker."
        )
    if settings.worker_status_heartbeat_seconds < 1:
        raise RuntimeError("Worker status heartbeat interval must be positive.")
    if settings.live_chunk_retention_enabled:
        if settings.live_chunk_cleanup_interval_seconds < 60:
            raise RuntimeError("Live chunk cleanup interval must be at least 60 seconds.")
        if (
            settings.live_chunk_retention_hours < 1
            or settings.live_chunk_orphan_retention_hours < 1
        ):
            raise RuntimeError("Live chunk retention windows must be at least one hour.")

    storage = SupabaseStorage(
        settings.supabase_url,
        settings.supabase_service_role_key,
        settings.audio_storage_bucket,
    )
    # API owns all application workflows; the Local Agent is only the Whisper/Ollama executor.
    repository = SupabaseJobRepository(
        settings.supabase_url,
        settings.supabase_service_role_key,
    )

    notes_queue = None
    notes_worker = None
    assistant_worker = None
    if settings.supabase_url and settings.supabase_service_role_key:
        inference_repository = LocalInferenceJobRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        inference_client = LocalInferenceHTTPClient(
            inference_repository, timeout_seconds=settings.meeting_notes_timeout_seconds
        )
        notes_queue = MeetingNotesJobRepository(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
        notes_service = MeetingNotesService(
            base_url="http://local/v1",
            model=settings.meeting_notes_model,
            api_key=None,
            timeout_seconds=settings.meeting_notes_timeout_seconds,
            client=inference_client,
        )
        if getattr(settings, "meeting_notes_api_worker_enabled", True):
            memory_repository = ExecutiveMemoryRepository(
                settings.supabase_url,
                settings.supabase_service_role_key,
            )
            commitment_repository = CommitmentRepository(
                settings.supabase_url,
                settings.supabase_service_role_key,
            )
            notes_worker = MeetingNotesWorker(
                notes_queue,
                repository,
                notes_service,
                memory_repository=memory_repository,
                commitment_repository=commitment_repository,
            )
        else:
            logger.info(
                "API-side meeting notes execution disabled; Local Agent owns Ollama notes jobs."
            )

        assistant_queue = MeetingAssistantJobRepository(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
        assistant_service = MeetingQAService(
            base_url="http://local/v1",
            model=settings.meeting_notes_model,
            api_key=None,
            timeout_seconds=settings.meeting_notes_timeout_seconds,
            client=inference_client,
        )
        embedding_service = OllamaEmbeddingService(
            base_url="http://local/v1",
            model=settings.meeting_embedding_model,
            timeout_seconds=settings.meeting_notes_timeout_seconds,
            client=inference_client,
        )
        if settings.meeting_assistant_owner_id:
            assistant_worker = MeetingAssistantWorker(
                assistant_queue,
                repository,
                assistant_service,
                owner_id=settings.meeting_assistant_owner_id,
                embedding_service=embedding_service,
                embedding_model=settings.meeting_embedding_model,
            )
        else:
            logger.warning(
                "Assistant Q&A worker is disabled. Set MEETING_ASSISTANT_OWNER_ID "
                "to the intended test/development account before enabling local Q&A."
            )
        logger.info(
            "API-owned local model services enabled (model=%s, notes=%s, assistant=%s)",
            settings.meeting_notes_model,
            notes_worker.worker_id if notes_worker else "disabled",
            assistant_worker.worker_id if assistant_worker else "disabled",
        )
    else:
        logger.warning(
            "Meeting-notes and assistant workers are disabled because Supabase is not configured."
        )

    worker_id = (
        assistant_worker.worker_id
        if assistant_worker is not None
        else notes_worker.worker_id
        if notes_worker is not None
        else f"api-local-orchestrator-{uuid4()}"
    )

    # Publish liveness independently of inference so long-running jobs do not
    # make an otherwise healthy local worker appear offline.
    heartbeat_repository = WorkerHeartbeatRepository(
        settings.supabase_url,
        settings.supabase_service_role_key,
    )
    stop_status_heartbeat = Event()

    def publish_worker_status() -> None:
        while not stop_status_heartbeat.wait(settings.worker_status_heartbeat_seconds):
            try:
                heartbeat_repository.set_status(worker_id, "online")
            except Exception:
                logger.exception("Unable to publish local worker heartbeat")

    try:
        heartbeat_repository.set_status(worker_id, "online")
    except Exception:
        logger.exception("Unable to publish initial local worker heartbeat")
    status_thread = Thread(target=publish_worker_status, daemon=True)
    status_thread.start()

    stop_retention = Event()
    retention_thread = None
    if settings.live_chunk_retention_enabled:
        retention_repository = LiveChunkRetentionRepository(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
        retention_worker = LiveChunkRetentionWorker(
            retention_repository,
            storage,
            retention_hours=settings.live_chunk_retention_hours,
            orphan_retention_hours=settings.live_chunk_orphan_retention_hours,
            enabled=True,
        )

        def run_live_chunk_retention() -> None:
            while not stop_retention.wait(settings.live_chunk_cleanup_interval_seconds):
                try:
                    deleted = retention_worker.run_once()
                    if deleted["session_objects_deleted"] or deleted["orphan_objects_deleted"]:
                        logger.info("Live chunk retention completed: %s", deleted)
                except Exception:
                    logger.exception("Live chunk retention pass failed")

        retention_thread = Thread(target=run_live_chunk_retention, daemon=True)
        retention_thread.start()
        logger.info(
            "Live chunk retention enabled (session=%sh, orphan=%sh)",
            settings.live_chunk_retention_hours,
            settings.live_chunk_orphan_retention_hours,
        )
    else:
        logger.info("Live chunk retention is disabled; no live audio objects will be deleted.")

    # API-owned model workflows are serialized while awaiting Local Agent inference results.
    scheduler = PriorityWorkerScheduler([assistant_worker, notes_worker])

    # Signed upload URLs live for two hours. Sweep stale upload sessions every
    # fifteen minutes so abandoned/cancelled audio is eventually removed.
    stop_upload_cleanup = Event()
    upload_cleanup_worker = UploadLifecycleCleanupWorker(repository, storage)

    def run_upload_cleanup() -> None:
        while not stop_upload_cleanup.is_set():
            try:
                result = upload_cleanup_worker.run_once()
                if any(result[key] for key in ("recovered", "expired", "deleted", "errors")):
                    logger.info("Upload lifecycle cleanup completed: %s", result)
            except Exception:
                logger.exception("Upload lifecycle cleanup pass failed")
            if stop_upload_cleanup.wait(15 * 60):
                return

    upload_cleanup_thread = Thread(target=run_upload_cleanup, daemon=True)
    upload_cleanup_thread.start()

    try:
        run_scheduler_forever(scheduler, settings.worker_poll_interval_seconds)
    finally:
        stop_upload_cleanup.set()
        upload_cleanup_thread.join(timeout=15 * 60 + 1)
        stop_retention.set()
        if retention_thread is not None:
            retention_thread.join(timeout=settings.live_chunk_cleanup_interval_seconds + 1)
        stop_status_heartbeat.set()
        status_thread.join(timeout=settings.worker_status_heartbeat_seconds + 1)
        try:
            heartbeat_repository.set_status(worker_id, "offline")
        except Exception:
            logger.exception("Unable to publish local worker shutdown status")


if __name__ == "__main__":
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    setup_logging(log_dir=Path.home() / ".config" / "whisper-worker" / "logs")
    run_forever()
