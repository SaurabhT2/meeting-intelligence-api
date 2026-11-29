import logging
import time
from pathlib import Path
from threading import Event, Thread
from typing import Any
from uuid import uuid4

from app.core.config import get_settings
from app.jobs.meeting_notes_repository import MeetingNotesJobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.services.meeting_notes import MeetingNotesService
from app.storage.supabase import SupabaseStorage
from app.worker.diarization import PyannoteDiarizer
from app.worker.faster_whisper import FasterWhisperProcessor
from app.worker.meeting_notes import MeetingNotesWorker
from app.worker.processor import ProcessingError, TranscriptionProcessor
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
    active_processor = processor or FasterWhisperProcessor(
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
        notes_worker = MeetingNotesWorker(notes_queue, repository, notes_service)
        logger.info(
            "Meeting-notes worker %s is enabled (model=%s)",
            notes_worker.worker_id,
            settings.meeting_notes_model,
        )
    else:
        logger.warning(
            "Meeting-notes worker is disabled because MEETING_NOTES_BASE_URL is not configured."
        )

    worker = JobWorker(repository, active_processor, notes_queue=notes_queue)
    logger.info("Starting transcription worker %s", worker.worker_id)

    prefer_notes = True
    while True:
        processed = False
        if notes_worker and prefer_notes:
            processed = notes_worker.run_once()
        if not processed:
            processed = worker.run_once()
        if not processed and notes_worker and not prefer_notes:
            processed = notes_worker.run_once()

        if processed:
            prefer_notes = not prefer_notes
        else:
            time.sleep(settings.worker_poll_interval_seconds)


if __name__ == "__main__":
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    setup_logging(log_dir=Path.home() / ".config" / "whisper-worker" / "logs")
    run_forever()
