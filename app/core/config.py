from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Whisper Platform API"
    app_env: str = "development"
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    # Comma-separated exact browser origins; do not use "*" with credentials.
    cors_allowed_origins: str = "http://localhost:3000"
    supabase_url: str | None = None
    supabase_jwt_audience: str = "authenticated"
    job_store_backend: Literal["disabled", "memory", "supabase"] = "disabled"
    supabase_service_role_key: str | None = None
    # Dedicated machine credential for the Windows Local Agent broker API.
    local_agent_token: str | None = None
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: str | None = None
    google_oauth_redirect_uri: str | None = None

    @field_validator("local_agent_token")
    @classmethod
    def _validate_local_agent_token(cls, value: str | None) -> str | None:
        if value and len(value) < 32:
            raise ValueError("LOCAL_AGENT_TOKEN must contain at least 32 characters.")
        return value

    audio_storage_bucket: str = "meeting-audio"
    # Supabase Free projects currently cap global upload size at 50 MB.
    audio_max_size_bytes: int = 52428800
    worker_poll_interval_seconds: int = 2
    worker_lease_seconds: int = 300
    worker_heartbeat_seconds: int = 60
    worker_status_heartbeat_seconds: int = 15
    worker_status_stale_after_seconds: int = 45
    worker_retry_delay_seconds: int = 30
    live_chunk_retention_enabled: bool = False
    live_chunk_retention_hours: int = 24
    live_chunk_orphan_retention_hours: int = 24
    live_chunk_cleanup_interval_seconds: int = 3600
    feature_live_transcription_enabled: bool = False
    feature_shared_gpu_transcription_enabled: bool = False
    feature_meeting_notes_enabled: bool = False
    feature_meeting_assistant_enabled: bool = False
    feature_cloud_inference_enabled: bool = False
    whisper_provider: Literal["faster-whisper", "whisper.cpp"] = "faster-whisper"
    whisper_cpp_binary: str = "whisper-cli"
    whisper_cpp_model_path: str | None = None
    whisper_cpp_threads: int = 4
    whisper_cpp_timeout_seconds: int = 1800
    whisper_model_size: str = "medium"
    whisper_device: Literal["cuda", "cpu"] = "cuda"
    whisper_compute_type: str = "int8_float16"
    whisper_default_language: str | None = None
    fcm_project_id: str | None = None
    fcm_service_account_json: str | None = None
    diarization_enabled: bool = False
    diarization_model: str = "pyannote/speaker-diarization-3.1"
    diarization_hf_token: str | None = None
    diarization_device: Literal["cuda", "cpu"] = "cpu"
    diarization_min_speakers: int | None = None
    diarization_max_speakers: int | None = None
    meeting_notes_base_url: str | None = None
    meeting_notes_api_key: str | None = None
    meeting_notes_model: str = "qwen2.5:7b"
    meeting_notes_timeout_seconds: int = 240
    meeting_embedding_model: str = "nomic-embed-text"
    meeting_embedding_batch_size: int = 16
    meeting_assistant_owner_id: str | None = None
    meeting_notes_max_transcript_chars: int = 640000
    meeting_notes_chunk_chars: int = 16000
    meeting_notes_max_chunks: int = 40

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
