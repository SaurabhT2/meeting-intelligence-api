import logging
import time
from typing import Any
from uuid import uuid4

from app.core.config import get_settings
from app.jobs.supabase_repository import SupabaseJobRepository
from app.worker.processor import (
    ProcessingError,
    TranscriptionProcessor,
)

logger = logging.getLogger(__name__)


class JobWorker:
    def __init__(
        self,
        repository: SupabaseJobRepository,
        processor: TranscriptionProcessor,
        worker_id: str | None = None,
    ) -> None:
        self.repository = repository
        self.processor = processor
        self.worker_id = worker_id or str(uuid4())

    def run_once(self) -> bool:
        settings = get_settings()
        claimed = self.repository.claim_next(
            self.worker_id,
            settings.worker_lease_seconds,
        )
        if claimed is None:
            return False

        try:
            result: dict[str, Any] = self.processor.process(claimed)
        except ProcessingError as exc:
            self.repository.fail(
                claimed,
                self.worker_id,
                exc.code,
                exc.retryable,
                settings.worker_retry_delay_seconds,
            )
            logger.warning(
                "Transcription job %s failed: %s",
                claimed.job.job_id,
                exc.code,
            )
        except Exception:
            logger.exception("Unexpected worker failure for job %s", claimed.job.job_id)
            self.repository.fail(
                claimed,
                self.worker_id,
                "WORKER_UNEXPECTED_ERROR",
                True,
                settings.worker_retry_delay_seconds,
            )
        else:
            self.repository.complete(
                claimed.job.job_id,
                self.worker_id,
                self.processor.provider_id,
                result,
            )
        return True


def run_forever(processor: TranscriptionProcessor | None = None) -> None:
    if processor is None:
        raise RuntimeError(
            "No transcription processor is registered. Configure audio storage and "
            "an inference provider before starting the worker."
        )
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required for the worker."
        )
    repository = SupabaseJobRepository(
        settings.supabase_url,
        settings.supabase_service_role_key,
    )
    worker = JobWorker(repository, processor)
    logger.info("Starting transcription worker %s", worker.worker_id)
    while True:
        if not worker.run_once():
            time.sleep(settings.worker_poll_interval_seconds)


if __name__ == "__main__":
    logging.basicConfig(level=get_settings().log_level)
    run_forever()
