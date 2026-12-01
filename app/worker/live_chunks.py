import logging
from threading import Event, Thread
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from app.core.config import get_settings
from app.jobs.live_chunk_repository import (
    ClaimedLiveChunk,
    LiveChunkLeaseLost,
    LiveChunkRepository,
)
from app.worker.processor import ProcessingError, TranscriptionProcessor

logger = logging.getLogger(__name__)


class LiveChunkWorker:
    """High-priority worker for provisional transcript chunks."""

    def __init__(
        self,
        repository: LiveChunkRepository,
        processor: TranscriptionProcessor,
        worker_id: str | None = None,
    ) -> None:
        self.repository = repository
        self.processor = processor
        self.worker_id = worker_id or f"live-{uuid4()}"

    def run_once(self) -> bool:
        settings = get_settings()
        if not 0 < settings.worker_heartbeat_seconds < settings.worker_lease_seconds:
            raise RuntimeError("Worker heartbeat must be positive and shorter than the lease.")

        claimed = self.repository.claim_next(self.worker_id, settings.worker_lease_seconds)
        if claimed is None:
            return False

        stop_heartbeat = Event()
        lease_lost = Event()
        heartbeat_errors: list[Exception] = []

        def renew_lease() -> None:
            while not stop_heartbeat.wait(settings.worker_heartbeat_seconds):
                try:
                    self.repository.renew_lease(
                        claimed,
                        self.worker_id,
                        settings.worker_lease_seconds,
                    )
                except Exception as exc:
                    heartbeat_errors.append(exc)
                    lease_lost.set()
                    return

        heartbeat = Thread(target=renew_lease, daemon=True)
        heartbeat.start()
        result: dict[str, Any] | None = None
        processing_error: Exception | None = None
        try:
            result = self._process(claimed)
        except Exception as exc:
            processing_error = exc
        finally:
            stop_heartbeat.set()
            heartbeat.join()

        if lease_lost.is_set() or heartbeat_errors:
            logger.warning(
                "Live worker %s lost the lease for %s/%s; leaving recovery to the queue",
                self.worker_id,
                claimed.session_id,
                claimed.chunk_index,
            )
            return True

        if processing_error is not None:
            if isinstance(processing_error, ProcessingError):
                error_code = processing_error.code
                retryable = processing_error.retryable
            else:
                logger.exception(
                    "Unexpected live chunk failure for %s/%s",
                    claimed.session_id,
                    claimed.chunk_index,
                    exc_info=(
                        type(processing_error),
                        processing_error,
                        processing_error.__traceback__,
                    ),
                )
                error_code = "LIVE_CHUNK_WORKER_UNEXPECTED_ERROR"
                retryable = True
            try:
                self.repository.fail(
                    claimed,
                    self.worker_id,
                    error_code,
                    retryable,
                    settings.worker_retry_delay_seconds,
                )
            except LiveChunkLeaseLost:
                logger.warning("Live chunk lease expired before failure could be recorded.")
            return True

        assert result is not None
        segments = self._absolute_segments(result.get("segments", []), claimed.start_seconds)
        try:
            self.repository.complete(claimed, self.worker_id, result, segments)
        except LiveChunkLeaseLost:
            logger.warning("Live chunk lease expired before completion could be committed.")
        return True

    def _process(self, claimed: ClaimedLiveChunk) -> dict[str, Any]:
        # Reuse the normal Faster-Whisper processor and its model cache. Live chunks
        # are independent AAC files; the previous chunk is supplied as prompt context.
        synthetic_job = SimpleNamespace(
            requested_model=claimed.requested_model,
            language=claimed.language,
            initial_prompt=claimed.previous_text,
        )
        synthetic_claim = SimpleNamespace(
            job=synthetic_job,
            audio_object_path=claimed.audio_object_path,
        )
        return self.processor.process(synthetic_claim)  # type: ignore[arg-type]

    @staticmethod
    def _absolute_segments(
        segments: list[dict[str, Any]],
        offset_seconds: float,
    ) -> list[dict[str, Any]]:
        absolute: list[dict[str, Any]] = []
        for segment in segments:
            item = dict(segment)
            if item.get("start") is not None:
                item["start"] = float(item["start"]) + offset_seconds
            if item.get("end") is not None:
                item["end"] = float(item["end"]) + offset_seconds
            if isinstance(item.get("words"), list):
                item["words"] = [
                    {
                        **word,
                        **(
                            {"start": float(word["start"]) + offset_seconds}
                            if word.get("start") is not None
                            else {}
                        ),
                        **(
                            {"end": float(word["end"]) + offset_seconds}
                            if word.get("end") is not None
                            else {}
                        ),
                    }
                    for word in item["words"]
                ]
            absolute.append(item)
        return absolute
