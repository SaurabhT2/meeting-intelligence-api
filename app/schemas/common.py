from datetime import datetime

from pydantic import BaseModel, ConfigDict


class APIModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        use_enum_values=True,
        str_strip_whitespace=True,
    )


class HealthResponse(APIModel):
    status: str


class WorkerHealthResponse(APIModel):
    status: str
    last_seen_at: datetime | None = None


class MetaResponse(APIModel):
    name: str
    version: str
    api_version: str
    capabilities: list[str]


class FeatureFlagsResponse(APIModel):
    live_transcription: bool
    shared_gpu_transcription: bool
    meeting_notes: bool
    meeting_assistant: bool
    cloud_inference: bool
