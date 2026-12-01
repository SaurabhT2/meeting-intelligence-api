from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from app.jobs.supabase_repository import ClaimedJob
from app.storage.supabase import SupabaseStorage
from app.worker.diarization import PyannoteDiarizer
from app.worker.processor import ProcessingError, TranscriptionProcessor
from src.audio_utils import probe_duration_seconds, validate_input_file
from src.device_utils import resolve_device
from src.environment_check import run_environment_check
from src.transcription_engine import TranscriptionEngine, get_backend_versions


class FasterWhisperProcessor(TranscriptionProcessor):
    """Queue adapter around the user's existing local Faster-Whisper engine."""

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
        self._engine: TranscriptionEngine | None = None
        self._loaded_model_size: str | None = None

    def _get_engine(self, model_size: str) -> TranscriptionEngine:
        if model_size not in self.supported_models:
            raise ProcessingError("UNSUPPORTED_WHISPER_MODEL")
        if self._engine is not None and self._loaded_model_size == model_size:
            return self._engine

        report = run_environment_check(self.device)
        if report.is_fatal:
            raise ProcessingError("WORKER_ENVIRONMENT_INVALID")
        if self.device == "cuda" and not report.cuda_detected:
            raise ProcessingError("CUDA_DEVICE_NOT_AVAILABLE")

        device_info = resolve_device(self.device, self.compute_type, report)
        try:
            engine = TranscriptionEngine(model_size, device_info)
        except Exception as exc:
            raise ProcessingError("WHISPER_MODEL_INITIALIZATION_FAILED", retryable=True) from exc

        self._engine = engine
        self._loaded_model_size = model_size
        return engine

    def process(self, claimed: ClaimedJob) -> dict[str, Any]:
        if not claimed.audio_object_path:
            raise ProcessingError("AUDIO_OBJECT_NOT_CONFIGURED")

        selected_model = claimed.job.requested_model or self.model_size
        suffix = Path(claimed.audio_object_path).suffix.lower()
        if not suffix:
            raise ProcessingError("AUDIO_FILE_EXTENSION_MISSING")
        if suffix not in {".mp3", ".wav", ".m4a", ".aac", ".mp4", ".mkv", ".mov"}:
            raise ProcessingError("UNSUPPORTED_AUDIO_FILE")

        with TemporaryDirectory(prefix="whisper-job-") as temporary_directory:
            audio_path = Path(temporary_directory) / f"input-audio{suffix}"
            try:
                self.storage.download(claimed.audio_object_path, audio_path)
            except Exception as exc:
                raise ProcessingError("AUDIO_DOWNLOAD_FAILED", retryable=True) from exc

            try:
                validate_input_file(audio_path)
            except Exception as exc:
                raise ProcessingError("AUDIO_FILE_VALIDATION_FAILED") from exc

            engine = self._get_engine(selected_model)
            try:
                segments_iter, info = engine.transcribe_stream(
                    audio_path,
                    language=claimed.job.language or self.default_language,
                    beam_size=5,
                    use_vad=True,
                    initial_prompt=claimed.job.initial_prompt,
                    word_timestamps=True,
                )
                serialized_segments = [
                    {
                        "start": float(segment.start),
                        "end": float(segment.end),
                        "text": segment.text.strip(),
                        "words": [
                            {
                                "start": float(word.start),
                                "end": float(word.end),
                                "word": word.word,
                                "probability": float(word.probability),
                            }
                            for word in (getattr(segment, "words", None) or [])
                        ],
                    }
                    for segment in segments_iter
                ]
                diarization = (
                    self.diarizer.diarize(audio_path, serialized_segments)
                    if self.diarizer
                    else None
                )
                if diarization:
                    serialized_segments = [segment.model_dump() for segment in diarization.segments]
                detected_language = info.detected_language
                language_probability = info.language_confidence
            except ProcessingError:
                raise
            except Exception as exc:
                raise ProcessingError("WHISPER_INFERENCE_FAILED", retryable=True) from exc

            try:
                media_duration = probe_duration_seconds(audio_path)
            except Exception:
                media_duration = 0.0

        duration_seconds = media_duration or max(
            (segment["end"] for segment in serialized_segments),
            default=0.0,
        )
        faster_whisper_version, ctranslate2_version = get_backend_versions()
        return {
            "text": " ".join(segment["text"] for segment in serialized_segments).strip(),
            "language": detected_language,
            "language_probability": float(language_probability),
            "duration_seconds": float(duration_seconds),
            "segments": serialized_segments,
            "model": selected_model,
            "faster_whisper_version": faster_whisper_version,
            "ctranslate2_version": ctranslate2_version,
            "device": engine.device_info.device,
            "compute_type": engine.device_info.compute_type,
            "gpu_name": engine.device_info.gpu_name,
            "speakers": (
                [speaker.model_dump() for speaker in diarization.speakers] if diarization else []
            ),
            "diarization_provider": diarization.provider if diarization else None,
            "diarization_model": diarization.model if diarization else None,
        }
