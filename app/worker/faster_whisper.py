from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from app.jobs.supabase_repository import ClaimedJob
from app.storage.supabase import SupabaseStorage
from app.worker.diarization import PyannoteDiarizer
from app.worker.processor import ProcessingError, TranscriptionProcessor


class FasterWhisperProcessor(TranscriptionProcessor):
    """Local CUDA-capable faster-whisper ASR with optional speaker diarization."""

    provider_id = "faster-whisper-local"
    supported_models = {
        "tiny",
        "base",
        "small",
        "medium",
        "large-v2",
        "large-v3",
        "large-v3-turbo",
        "distil-large-v3",
    }

    def __init__(
        self,
        storage: SupabaseStorage,
        model_size: str = "medium",
        device: str = "cuda",
        compute_type: str = "int8_float16",
        default_language: str | None = None,
        diarizer: PyannoteDiarizer | None = None,
    ) -> None:
        self.storage = storage
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.default_language = default_language
        self.diarizer = diarizer
        self._model: Any | None = None
        self._loaded_model_size: str | None = None

    def _get_model(self, model_size: str) -> Any:
        if model_size not in self.supported_models:
            raise ProcessingError("UNSUPPORTED_WHISPER_MODEL")
        if self._model is None or self._loaded_model_size != model_size:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise ProcessingError("FASTER_WHISPER_NOT_INSTALLED") from exc
            try:
                self._model = WhisperModel(
                    model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                )
                self._loaded_model_size = model_size
            except Exception as exc:
                raise ProcessingError("WHISPER_MODEL_INITIALIZATION_FAILED") from exc
        return self._model

    def process(self, claimed: ClaimedJob) -> dict[str, Any]:
        if not claimed.audio_object_path:
            raise ProcessingError("AUDIO_OBJECT_NOT_CONFIGURED")
        selected_model = claimed.job.requested_model or self.model_size
        with TemporaryDirectory(prefix="whisper-job-") as temporary_directory:
            audio_path = Path(temporary_directory) / "input-audio"
            try:
                self.storage.download(claimed.audio_object_path, audio_path)
            except Exception as exc:
                raise ProcessingError("AUDIO_DOWNLOAD_FAILED", retryable=True) from exc
            try:
                segments, info = self._get_model(selected_model).transcribe(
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
                diarization = (
                    self.diarizer.diarize(audio_path, serialized_segments)
                    if self.diarizer
                    else None
                )
                if diarization:
                    serialized_segments = [
                        segment.model_dump() for segment in diarization.segments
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
            "model": selected_model,
            "speakers": (
                [speaker.model_dump() for speaker in diarization.speakers]
                if diarization
                else []
            ),
            "diarization_provider": diarization.provider if diarization else None,
            "diarization_model": diarization.model if diarization else None,
        }
