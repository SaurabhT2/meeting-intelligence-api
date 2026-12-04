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
from app.jobs.live_chunk_repository import LiveChunkRepository
from app.jobs.live_chunk_retention_repository import LiveChunkRetentionRepository
from app.jobs.meeting_notes_repository import MeetingNotesJobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.jobs.worker_heartbeat_repository import WorkerHeartbeatRepository
from app.providers.whisper_cpp import WhisperCppProvider
from app.services.meeting_embeddings import OllamaEmbeddingService
from app.services.meeting_notes import MeetingNotesService
from app.services.meeting_qa import MeetingQAService
from app.storage.supabase import SupabaseStorage
from app.worker.diarization import PyannoteDiarizer
from app.worker.faster_whisper import FasterWhisperProcessor
from app.worker.live_chunk_retention import LiveChunkRetentionWorker
from app.worker.live_chunks import LiveChunkWorker
from app.worker.meeting_assistant import MeetingAssistantWorker
from app.worker.meeting_notes import MeetingNotesWorker
from app.worker.processor import ProcessingError, TranscriptionProcessor
from app.worker.scheduler import PriorityWorkerScheduler
from app.worker.whisper_cpp import WhisperCppProcessor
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
    diarizer = None
    if settings.diarization_enabled:
        if not settings.diarization_hf_token:
            raise RuntimeError("DIARIZATION_HF_TOKEN is required when diarization is enabled.")
        diarizer = PyannoteDiarizer(
            model_name=settings.diarization_model,
            hf_token=settings.diarization_hf_token,
            device=settings.diarization_device,
            min_speakers=settings.diarization_min_speakers,
            max_speakers=settings.diarization_max_speakers,
        )
    if processor is not None:
        active_processor = processor
    elif getattr(settings, "whisper_provider", "faster-whisper") == "whisper.cpp":
        if not settings.whisper_cpp_model_path:
            raise RuntimeError(
                "WHISPER_CPP_MODEL_PATH is required when WHISPER_PROVIDER=whisper.cpp."
            )
        provider = WhisperCppProvider(
            binary=settings.whisper_cpp_binary,
            model_path=settings.whisper_cpp_model_path,
            threads=settings.whisper_cpp_threads,
            timeout_seconds=settings.whisper_cpp_timeout_seconds,
        )
        active_processor = WhisperCppProcessor(
            storage=storage,
            provider=provider,
            diarizer=diarizer,
        )
    else:
        active_processor = FasterWhisperProcessor(
            storage=storage,
            model_size=settings.whisper_model_size,
            device=settings.whisper_device,
            compute_type=settings.whisper_compute_type,
            default_language=settings.whisper_default_language,
            diarizer=diarizer,
        )
    repository = SupabaseJobRepository(
        settings.supabase_url,
        settings.supabase_service_role_key,
    )

    notes_queue = None
    notes_worker = None
    assistant_worker = None
    if settings.meeting_notes_base_url:
        notes_queue = MeetingNotesJobRepository(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
        notes_service = MeetingNotesService(
            base_url=settings.meeting_notes_base_url,
            model=settings.meeting_notes_model,
            api_key=settings.meeting_notes_api_key,
            timeout_seconds=settings.meeting_notes_timeout_seconds,
        )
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

        assistant_queue = MeetingAssistantJobRepository(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
        assistant_service = MeetingQAService(
            base_url=settings.meeting_notes_base_url,
            model=settings.meeting_notes_model,
            api_key=settings.meeting_notes_api_key,
            timeout_seconds=settings.meeting_notes_timeout_seconds,
        )
        embedding_service = OllamaEmbeddingService(
            base_url=settings.meeting_notes_base_url,
            model=settings.meeting_embedding_model,
            timeout_seconds=settings.meeting_notes_timeout_seconds,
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
            "Local inference workers enabled (model=%s, notes=%s, assistant=%s)",
            settings.meeting_notes_model,
            notes_worker.worker_id,
            assistant_worker.worker_id if assistant_worker else "disabled",
        )
    else:
        logger.warning(
            "Meeting-notes and assistant workers are disabled because "
            "MEETING_NOTES_BASE_URL is not configured."
        )

    worker = JobWorker(repository, active_processor, notes_queue=notes_queue)
    live_chunk_repository = LiveChunkRepository(
        settings.supabase_url,
        settings.supabase_service_role_key,
    )
    live_worker = LiveChunkWorker(live_chunk_repository, active_processor)
    logger.info(
        "Starting workers: live=%s transcription=%s",
        live_worker.worker_id,
        worker.worker_id,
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
                heartbeat_repository.set_status(worker.worker_id, "online")
            except Exception:
                logger.exception("Unable to publish local worker heartbeat")

    try:
        heartbeat_repository.set_status(worker.worker_id, "online")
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

    # Strict queue priority: live chunks, interactive Q&A, meeting notes, then
    # batch transcription. Only one inference task runs at a time in this process,
    # so local Whisper/Ollama GPU allocations cannot overlap accidentally.
    scheduler = PriorityWorkerScheduler([live_worker, assistant_worker, notes_worker, worker])
    try:
        while True:
            if not scheduler.run_once():
                time.sleep(settings.worker_poll_interval_seconds)
    finally:
        stop_retention.set()
        if retention_thread is not None:
            retention_thread.join(timeout=settings.live_chunk_cleanup_interval_seconds + 1)
        stop_status_heartbeat.set()
        status_thread.join(timeout=settings.worker_status_heartbeat_seconds + 1)
        try:
            heartbeat_repository.set_status(worker.worker_id, "offline")
        except Exception:
            logger.exception("Unable to publish local worker shutdown status")


if __name__ == "__main__":
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    setup_logging(log_dir=Path.home() / ".config" / "whisper-worker" / "logs")
    run_forever()
