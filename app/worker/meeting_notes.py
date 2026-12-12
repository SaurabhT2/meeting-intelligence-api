import hashlib
import json
import logging
from threading import Event, Thread
from typing import Any
from uuid import uuid4

from app.core.config import get_settings
from app.jobs.commitment_repository import CommitmentRepository
from app.jobs.executive_memory_repository import ExecutiveMemoryRepository
from app.jobs.meeting_notes_repository import MeetingNotesJobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.meeting_notes import MeetingNotes
from app.services.meeting_notes import MeetingNotesService
from app.worker.errors import NonRetryableJobError

logger = logging.getLogger(__name__)


class MeetingNotesWorker:
    """Processes meeting-notes jobs locally and persists artifacts in Supabase."""

    def __init__(
        self,
        queue: MeetingNotesJobRepository,
        meetings: SupabaseJobRepository,
        service: MeetingNotesService,
        worker_id: str | None = None,
        memory_repository: ExecutiveMemoryRepository | None = None,
        commitment_repository: CommitmentRepository | None = None,
    ) -> None:
        self.queue = queue
        self.meetings = meetings
        self.service = service
        self.worker_id = worker_id or str(uuid4())
        self.memory_repository = memory_repository
        self.commitment_repository = commitment_repository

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
                        claimed.job_id,
                        self.worker_id,
                        settings.worker_lease_seconds,
                    )
                except Exception as exc:
                    heartbeat_errors.append(exc)
                    return

        heartbeat = Thread(target=renew_lease, daemon=True)
        heartbeat.start()
        result: tuple[dict[str, Any], str] | None = None
        processing_error: Exception | None = None

        try:
            meeting = self.meetings.get_meeting(claimed.owner_id, claimed.meeting_id)
            if meeting is None:
                raise NonRetryableJobError("MEETING_NOT_FOUND")
            transcript = meeting.get("transcript") or ""
            if not transcript.strip():
                raise NonRetryableJobError("MEETING_TRANSCRIPT_EMPTY")
            human_notes = self.queue.get_human_notes(claimed.owner_id, claimed.meeting_id)
            template = None
            if claimed.template_id:
                template = self.queue.get_template(claimed.owner_id, claimed.template_id)
                if template is None:
                    raise NonRetryableJobError("MEETING_NOTES_TEMPLATE_NOT_FOUND")
            source_material = json.dumps(
                {
                    "transcript": transcript,
                    "segments": meeting.get("segments") or [],
                    "speakers": meeting.get("speakers") or [],
                    "human_notes": human_notes,
                    "output_language": claimed.output_language,
                    "tone": claimed.tone,
                    "requested_model": claimed.requested_model,
                    "effective_model": claimed.requested_model
                    or getattr(self.service, "model", None),
                    "prompt_version": "2",
                    "schema_version": "2",
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            source_fingerprint = hashlib.sha256(source_material.encode("utf-8")).hexdigest()
            saved_intelligence = self.queue.get_latest_intelligence(
                owner_id=claimed.owner_id,
                meeting_id=claimed.meeting_id,
                source_fingerprint=source_fingerprint,
            )
            if saved_intelligence is not None:
                canonical = MeetingNotes.model_validate(saved_intelligence["content"])
                canonical_model = saved_intelligence["generated_by"]
            else:
                canonical, canonical_model = self.service.generate_chunked(
                    transcript=transcript,
                    segments=meeting.get("segments") or [],
                    speakers=meeting.get("speakers") or [],
                    model_override=claimed.requested_model,
                    template=None,
                    human_notes=human_notes,
                    tone=claimed.tone,
                    output_language=claimed.output_language,
                    chunk_chars=settings.meeting_notes_chunk_chars,
                    max_chunks=settings.meeting_notes_max_chunks,
                )
                self.queue.save_intelligence(
                    owner_id=claimed.owner_id,
                    meeting_id=claimed.meeting_id,
                    transcript_id=meeting.get("transcript_id"),
                    source_fingerprint=source_fingerprint,
                    intelligence=canonical.model_dump(mode="json"),
                    generated_by=canonical_model,
                )
            if template is not None:
                result = self.service.transform_intelligence(
                    intelligence=canonical,
                    template=template,
                    model_override=canonical_model,
                    tone=claimed.tone,
                    output_language=claimed.output_language,
                )
            else:
                result = (canonical, canonical_model)
        except Exception as exc:
            processing_error = exc
        finally:
            stop_heartbeat.set()
            heartbeat.join()

        if heartbeat_errors:
            logger.error(
                "Worker %s lost the lease for notes job %s; leaving recovery to the queue",
                self.worker_id,
                claimed.job_id,
            )
            return True

        if processing_error is not None:
            retryable = not isinstance(processing_error, NonRetryableJobError)
            error_code = str(processing_error)[:100] or "MEETING_NOTES_GENERATION_FAILED"
            logger.error(
                "Meeting notes generation failed for job %s (%s)",
                claimed.job_id,
                error_code,
                exc_info=(
                    type(processing_error),
                    processing_error,
                    processing_error.__traceback__,
                ),
            )
            self.queue.fail(
                claimed.job_id,
                self.worker_id,
                error_code,
                retryable,
                settings.worker_retry_delay_seconds,
            )
            return True

        notes, model_name = result
        notes = notes.model_copy(
            update={
                "generation_tone": claimed.tone,
                "generation_language": claimed.output_language,
            }
        )
        try:
            completed = self.queue.complete(
                claimed.job_id,
                self.worker_id,
                notes.model_dump(mode="json"),
                model_name,
            )
            if self.memory_repository is not None or self.commitment_repository is not None:
                try:
                    meeting = self.meetings.get_meeting(claimed.owner_id, claimed.meeting_id)
                    if meeting is None:
                        raise RuntimeError("MEETING_NOT_FOUND_AFTER_NOTES_COMPLETION")
                except Exception:
                    logger.exception(
                        "Could not load meeting provenance for memory ingestion: %s",
                        claimed.meeting_id,
                    )
                else:
                    notes_payload = notes.model_dump(mode="json")
                    if self.memory_repository is not None:
                        try:
                            ingestion_result = self.memory_repository.ingest_meeting_notes(
                                owner_id=claimed.owner_id,
                                meeting_id=claimed.meeting_id,
                                transcript_id=meeting.get("transcript_id"),
                                occurred_at=(
                                    meeting.get("started_at") or meeting.get("created_at")
                                ),
                                notes=notes_payload,
                                generated_by=model_name,
                                artifact_id=completed.get("artifact_id") if completed else None,
                            )
                            logger.info(
                                "Meeting memory ingested for %s: %s",
                                claimed.meeting_id,
                                ingestion_result,
                            )
                        except Exception:
                            logger.exception(
                                "Meeting memory ingestion failed for meeting %s",
                                claimed.meeting_id,
                            )
                    if self.commitment_repository is not None:
                        try:
                            commitment_result = self.commitment_repository.ingest_action_items(
                                owner_id=claimed.owner_id,
                                meeting_id=claimed.meeting_id,
                                transcript_id=meeting.get("transcript_id"),
                                artifact_id=completed.get("artifact_id") if completed else None,
                                notes=notes_payload,
                            )
                            logger.info(
                                "Commitments extracted for meeting %s: %s",
                                claimed.meeting_id,
                                commitment_result,
                            )
                        except Exception:
                            logger.exception(
                                "Commitment ingestion failed for meeting %s",
                                claimed.meeting_id,
                            )
        except Exception:
            logger.exception("Could not persist completed meeting notes for job %s", claimed.job_id)
            raise
        logger.info("Meeting notes job %s completed using %s", claimed.job_id, model_name)
        return True
