from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Whisper Platform API"
    app_env: str = "development"
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    supabase_url: str | None = None
    supabase_jwt_audience: str = "authenticated"
    job_store_backend: Literal["disabled", "memory", "supabase"] = "disabled"
    supabase_service_role_key: str | None = None
    audio_storage_bucket: str = "meeting-audio"
    audio_max_size_bytes: int = 524288000
    worker_poll_interval_seconds: int = 2
    worker_lease_seconds: int = 300
    worker_heartbeat_seconds: int = 60
    worker_retry_delay_seconds: int = 30
    whisper_model_size: str = "medium"
    whisper_device: Literal["cuda", "cpu"] = "cuda"
    whisper_compute_type: str = "int8_float16"
    whisper_default_language: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
