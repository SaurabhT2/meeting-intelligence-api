"""Existing faster-whisper transcription engine with lazy segment streaming."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from src.device_utils import DeviceInfo

logger = logging.getLogger("transcribe")

LANGUAGE_NAMES = {
    "en": "English",
    "hi": "Hindi",
    "ur": "Urdu",
    "bn": "Bengali",
    "ta": "Tamil",
    "te": "Telugu",
    "mr": "Marathi",
    "gu": "Gujarati",
    "pa": "Punjabi",
}


@dataclass
class Segment:
    """A transcribed segment with timing and optional word-level evidence."""

    start: float
    end: float
    text: str
    words: list[dict[str, float | str]] | None = None


@dataclass
class TranscriptionInfo:
    """Language detection information."""

    detected_language: str
    language_confidence: float


def get_backend_versions() -> tuple[str, str]:
    """Return faster-whisper and CTranslate2 versions."""
    try:
        import faster_whisper

        fw_version = getattr(faster_whisper, "__version__", "unknown")
    except ImportError:
        fw_version = "not installed"

    try:
        import ctranslate2

        ct2_version = getattr(ctranslate2, "__version__", "unknown")
    except ImportError:
        ct2_version = "not installed"

    return fw_version, ct2_version


class TranscriptionEngine:
    """Loads a faster-whisper model and runs transcription against audio files."""

    def __init__(self, model_size: str, device_info: DeviceInfo) -> None:
        self.model_size = model_size
        self.device_info = device_info

        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError(
                "faster-whisper is not installed. Run: pip install -r requirements.txt"
            ) from exc

        logger.info(
            "Loading model '%s' on device=%s compute_type=%s ...",
            model_size,
            device_info.device,
            device_info.compute_type,
        )
        try:
            self._model = WhisperModel(
                model_size,
                device=device_info.device,
                compute_type=device_info.compute_type,
            )
        except Exception as exc:
            raise RuntimeError(
                f"Failed to load model '{model_size}' on {device_info.device} "
                f"with compute_type={device_info.compute_type}: {exc}"
            ) from exc

        logger.info("Model loaded successfully.")

    def transcribe_stream(
        self,
        audio_path: Path,
        language: str | None,
        beam_size: int,
        use_vad: bool,
        initial_prompt: str | None = None,
        word_timestamps: bool = True,
    ) -> tuple[Iterator[Segment], _LazyInfo]:
        """Return a lazy segment stream and detected language metadata."""
        try:
            segments_iter, raw_info = self._model.transcribe(
                str(audio_path),
                language=language,
                beam_size=beam_size,
                vad_filter=use_vad,
                vad_parameters={"min_silence_duration_ms": 500} if use_vad else None,
                condition_on_previous_text=True,
                initial_prompt=initial_prompt,
                word_timestamps=word_timestamps,
            )
        except Exception as exc:
            raise RuntimeError(f"Transcription failed for {audio_path}: {exc}") from exc

        lazy_info = _LazyInfo(raw_info)

        def _generator() -> Iterator[Segment]:
            for seg in segments_iter:
                words = None
                if getattr(seg, "words", None):
                    words = [
                        {
                            "start": float(word.start),
                            "end": float(word.end),
                            "word": str(word.word),
                            "probability": float(word.probability),
                        }
                        for word in seg.words
                    ]
                yield Segment(
                    start=seg.start,
                    end=seg.end,
                    text=seg.text.strip(),
                    words=words,
                )

        return _generator(), lazy_info


class _LazyInfo:
    """Thin wrapper over faster-whisper transcription metadata."""

    def __init__(self, raw_info: object) -> None:
        self._raw_info = raw_info

    @property
    def detected_language(self) -> str:
        return getattr(self._raw_info, "language", "unknown")

    @property
    def language_confidence(self) -> float:
        return float(getattr(self._raw_info, "language_probability", 0.0))
