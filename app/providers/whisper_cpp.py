import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from app.providers.base import InferenceProvider, ProviderCapabilities
from app.worker.processor import ProcessingError


class WhisperCppProvider(InferenceProvider):
    """Local, open-source whisper.cpp CLI adapter; never calls a hosted inference API."""

    provider_id = "whisper.cpp-local"

    def __init__(
        self,
        binary: str,
        model_path: str,
        threads: int = 4,
        timeout_seconds: int = 1800,
    ) -> None:
        self.binary = binary
        self.model_path = Path(model_path).expanduser()
        self.threads = max(1, threads)
        self.timeout_seconds = max(1, timeout_seconds)

    @property
    def capabilities(self) -> ProviderCapabilities:
        executable = shutil.which(self.binary) or Path(self.binary).is_file()
        return ProviderCapabilities(
            provider_id=self.provider_id,
            display_name="whisper.cpp (local)",
            available=bool(executable and self.model_path.is_file()),
            supports_transcription=True,
            supports_diarization=False,
            execution_location="local",
        )

    @staticmethod
    def _timestamp_seconds(value: Any) -> float:
        if isinstance(value, (int, float)):
            return max(0.0, float(value) / 1000.0)
        if not isinstance(value, str):
            return 0.0
        parts = value.replace(",", ".").split(":")
        try:
            seconds = float(parts[-1])
            minutes = float(parts[-2]) if len(parts) > 1 else 0.0
            hours = float(parts[-3]) if len(parts) > 2 else 0.0
            return max(0.0, hours * 3600 + minutes * 60 + seconds)
        except (TypeError, ValueError):
            return 0.0

    def transcribe(
        self,
        audio_path: Path,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> dict[str, Any]:
        executable = shutil.which(self.binary)
        if executable is None and Path(self.binary).is_file():
            executable = str(Path(self.binary))
        if executable is None:
            raise ProcessingError("WHISPER_CPP_BINARY_NOT_FOUND")
        if not self.model_path.is_file():
            raise ProcessingError("WHISPER_CPP_MODEL_NOT_FOUND")
        if not audio_path.is_file() or audio_path.stat().st_size == 0:
            raise ProcessingError("AUDIO_FILE_VALIDATION_FAILED")

        with TemporaryDirectory(prefix="whisper-cpp-") as temporary:
            output_prefix = Path(temporary) / "transcript"
            command = [
                executable,
                "-m",
                str(self.model_path),
                "-f",
                str(audio_path),
                "-oj",
                "-of",
                str(output_prefix),
                "-t",
                str(self.threads),
                "-np",
            ]
            if language:
                command.extend(["-l", language])
            if initial_prompt:
                command.extend(["-p", initial_prompt])
            try:
                subprocess.run(
                    command,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                )
            except subprocess.TimeoutExpired as exc:
                raise ProcessingError("WHISPER_CPP_TIMEOUT", retryable=True) from exc
            except subprocess.CalledProcessError as exc:
                raise ProcessingError("WHISPER_CPP_INFERENCE_FAILED", retryable=True) from exc
            except OSError as exc:
                raise ProcessingError("WHISPER_CPP_EXECUTION_FAILED") from exc

            output_path = output_prefix.with_suffix(".json")
            try:
                payload = json.loads(output_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ProcessingError("WHISPER_CPP_OUTPUT_INVALID") from exc

        raw_segments = payload.get("transcription") or payload.get("segments") or []
        segments: list[dict[str, Any]] = []
        for row in raw_segments:
            if not isinstance(row, dict):
                continue
            offsets = row.get("offsets") if isinstance(row.get("offsets"), dict) else {}
            timestamps = row.get("timestamps") if isinstance(row.get("timestamps"), dict) else {}
            start = (
                self._timestamp_seconds(offsets["from"])
                if offsets.get("from") is not None
                else self._timestamp_seconds(timestamps.get("from"))
            )
            end = (
                self._timestamp_seconds(offsets["to"])
                if offsets.get("to") is not None
                else self._timestamp_seconds(timestamps.get("to"))
            )
            text = str(row.get("text") or "").strip()
            if not text:
                continue
            segments.append(
                {
                    "start": start,
                    "end": max(start, end),
                    "text": text,
                    "words": [],
                }
            )

        result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
        detected_language = (
            result.get("language") or payload.get("language") or language or "unknown"
        )
        text = " ".join(segment["text"] for segment in segments).strip()
        return {
            "text": text,
            "language": str(detected_language),
            "language_probability": float(
                result.get("language_probability")
                or payload.get("language_probability")
                or 0.0
            ),
            "duration_seconds": max((segment["end"] for segment in segments), default=0.0),
            "segments": segments,
            "model": self.model_path.name,
            "device": "cpu",
            "compute_type": "local",
            "gpu_name": None,
            "speakers": [],
            "diarization_provider": None,
            "diarization_model": None,
        }
