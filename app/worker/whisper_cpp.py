from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from app.jobs.supabase_repository import ClaimedJob
from app.providers.registry import ProviderRegistry
from app.providers.whisper_cpp import WhisperCppProvider
from app.storage.supabase import SupabaseStorage
from app.worker.diarization import PyannoteDiarizer
from app.worker.processor import ProcessingError, TranscriptionProcessor
from src.audio_utils import probe_duration_seconds, validate_input_file


class WhisperCppProcessor(TranscriptionProcessor):
    """Queue adapter that routes jobs through the local whisper.cpp provider registry."""

    provider_id = WhisperCppProvider.provider_id
    supported_extensions = {".mp3", ".wav", ".m4a", ".aac", ".mp4", ".mkv", ".mov"}

    def __init__(
        self,
        storage: SupabaseStorage,
        provider: WhisperCppProvider,
        diarizer: PyannoteDiarizer | None = None,
    ) -> None:
        self.storage = storage
        self.registry = ProviderRegistry()
        self.registry.register(provider)
        self.provider = self.registry.get(self.provider_id)
        self.diarizer = diarizer
        if self.provider is None or not self.provider.capabilities.available:
            raise ValueError("whisper.cpp binary and model file must be available locally.")

    def process(self, claimed: ClaimedJob) -> dict[str, Any]:
        if not claimed.audio_object_path:
            raise ProcessingError("AUDIO_OBJECT_NOT_CONFIGURED")
        suffix = Path(claimed.audio_object_path).suffix.lower()
        if suffix not in self.supported_extensions:
            raise ProcessingError("UNSUPPORTED_AUDIO_FILE")

        with TemporaryDirectory(prefix="whisper-cpp-job-") as temporary:
            audio_path = Path(temporary) / f"input-audio{suffix}"
            try:
                self.storage.download(claimed.audio_object_path, audio_path)
            except Exception as exc:
                raise ProcessingError("AUDIO_DOWNLOAD_FAILED", retryable=True) from exc
            try:
                validate_input_file(audio_path)
            except Exception as exc:
                raise ProcessingError("AUDIO_FILE_VALIDATION_FAILED") from exc

            result = self.provider.transcribe(
                audio_path,
                language=claimed.job.language,
                initial_prompt=claimed.job.initial_prompt,
            )
            diarization = (
                self.diarizer.diarize(audio_path, result["segments"])
                if self.diarizer
                else None
            )
            if diarization:
                result["segments"] = [segment.model_dump() for segment in diarization.segments]
                result["speakers"] = [speaker.model_dump() for speaker in diarization.speakers]
                result["diarization_provider"] = diarization.provider
                result["diarization_model"] = diarization.model
            try:
                media_duration = probe_duration_seconds(audio_path)
            except Exception:
                media_duration = 0.0

        result["duration_seconds"] = media_duration or result["duration_seconds"]
        return result
