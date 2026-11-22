from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from app.jobs.supabase_repository import ClaimedJob
from app.storage.supabase import SupabaseStorage
from app.worker.processor import ProcessingError, TranscriptionProcessor


class FasterWhisperProcessor(TranscriptionProcessor):
    """Local CUDA-capable faster-whisper inference provider."""

    provider_id = "faster-whisper-local"

    def __init__(
        self,
        storage: SupabaseStorage,
        model_size: str = "medium",
        device: str = "cuda",
        compute_type: str = "int8_float16",
        default_language: str | None = None,
    ) -> None:
        self.storage = storage
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.default_language = default_language
        self._model: Any | None = None

    def _get_model(self) -> Any:
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise ProcessingError("FASTER_WHISPER_NOT_INSTALLED") from exc
            try:
                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                )
            except Exception as exc:
                raise ProcessingError("WHISPER_MODEL_INITIALIZATION_FAILED") from exc
        return self._model

    def process(self, claimed: ClaimedJob) -> dict[str, Any]:
        if not claimed.audio_object_path:
            raise ProcessingError("AUDIO_OBJECT_NOT_CONFIGURED")
        with TemporaryDirectory(prefix="whisper-job-") as temporary_directory:
            audio_path = Path(temporary_directory) / "input-audio"
            try:
                self.storage.download(claimed.audio_object_path, audio_path)
            except Exception as exc:
                raise ProcessingError("AUDIO_DOWNLOAD_FAILED", retryable=True) from exc
            try:
                segments, info = self._get_model().transcribe(
                    str(audio_path),
                    language=claimed.job.language or self.default_language,
                    vad_filter=True,
                    beam_size=5,
                )
                serialized_segments = [
                    {
                        "start": float(segment.start),
                        "end": float(segment.end),
                        "text": segment.text.strip(),
                    }
                    for segment in segments
                ]
            except ProcessingError:
                raise
            except Exception as exc:
                raise ProcessingError("WHISPER_INFERENCE_FAILED", retryable=True) from exc
        return {
            "text": " ".join(segment["text"] for segment in serialized_segments).strip(),
            "language": info.language,
            "language_probability": float(info.language_probability),
            "duration_seconds": float(info.duration),
            "segments": serialized_segments,
            "model": self.model_size,
        }
