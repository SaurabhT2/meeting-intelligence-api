from abc import ABC, abstractmethod
from typing import Any

from app.jobs.supabase_repository import ClaimedJob


class ProcessingError(RuntimeError):
    def __init__(self, code: str, retryable: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class TranscriptionProcessor(ABC):
    """Inference boundary invoked by the durable job worker."""

    provider_id: str

    @abstractmethod
    def process(self, claimed: ClaimedJob) -> dict[str, Any]:
        raise NotImplementedError


class UnconfiguredTranscriptionProcessor(TranscriptionProcessor):
    """Safe default until audio storage and a concrete inference provider exist."""

    provider_id = "unconfigured"

    def process(self, claimed: ClaimedJob) -> dict[str, Any]:
        if not claimed.audio_object_path:
            raise ProcessingError("AUDIO_SOURCE_NOT_CONFIGURED")
        raise ProcessingError("TRANSCRIPTION_PROVIDER_NOT_CONFIGURED")
