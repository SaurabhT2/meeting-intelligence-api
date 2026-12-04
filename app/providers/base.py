from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict


class ProviderCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str
    display_name: str
    available: bool
    supports_transcription: bool
    supports_diarization: bool = False
    execution_location: str


class InferenceProvider(ABC):
    """Stable boundary between orchestration and inference implementations."""

    @property
    @abstractmethod
    def capabilities(self) -> ProviderCapabilities:
        raise NotImplementedError

    @abstractmethod
    def transcribe(
        self,
        audio_path: Path,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> dict[str, Any]:
        """Transcribe a local audio file and return normalized segment metadata."""
        raise NotImplementedError
