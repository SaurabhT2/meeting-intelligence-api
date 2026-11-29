import logging
from threading import Event, Thread
from uuid import uuid4

from app.core.config import get_settings
from app.jobs.assistant_job_repository import MeetingAssistantJobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.services.meeting_qa import MeetingQAService, build_evidence, rank_evidence

logger = logging.getLogger(__name__)


class MeetingAssistantWorker:
    """Runs Q&A against the user's own meetings on the private local inference worker."""

    def __init__(
        self,
        queue: MeetingAssistantJobRepository,
        meetings: SupabaseJobRepository,
        service: MeetingQAService,
        worker_id: str | None = None,
    ) -> None:
        self.queue = queue
        self.meetings = meetings
        self.service = service
        self.worker_id = worker_id or str(uuid4())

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
            for index, meeting_id in enumerate(claimed.meeting_ids):
                meeting = self.meetings.get_meeting(claimed.owner_id, meeting_id)
                if meeting is None:
                    raise ValueError("MEETING_NOT_FOUND")
                evidence.extend(build_evidence(meeting, prefix=f"M{index + 1}-"))
            selected = rank_evidence(claimed.question, evidence)
            result = self.service.answer(claimed.question, selected, claimed.requested_model)
        except Exception as exc:
            processing_error = exc
        finally:
            stop_heartbeat.set()
            heartbeat.join()

        if heartbeat_errors:
            logger.error("Worker %s lost assistant job lease %s", self.worker_id, claimed.job_id)
            return True
        if processing_error is not None:
            retryable = not isinstance(processing_error, ValueError)
            code = (
                "MEETING_NOT_FOUND"
                if isinstance(processing_error, ValueError)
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
