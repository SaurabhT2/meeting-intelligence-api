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
