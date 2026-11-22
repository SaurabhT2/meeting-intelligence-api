from abc import ABC, abstractmethod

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
