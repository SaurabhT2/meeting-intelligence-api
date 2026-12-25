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
    # Separate OAuth client/redirect so Meet read-only consent never expands Workspace grants.
    google_meet_oauth_client_id: str | None = None
    google_meet_oauth_client_secret: str | None = None
    google_meet_oauth_redirect_uri: str | None = None
    # Separate callback for the explicit read-only Calendar consent step.
    google_meet_calendar_oauth_redirect_uri: str | None = None
    # Optional fixed Web Integrations landing page after successful Meet consent.
    google_meet_oauth_success_redirect_uri: str | None = None
    # Google Workspace Events push ingress is disabled until an owner-scoped
    # subscription and the matching Google push identity/audience are configured.
    google_workspace_events_enabled: bool = False
    google_workspace_events_project_id: str | None = None
    google_workspace_events_push_audience: str | None = None
    google_workspace_events_push_service_account_email: str | None = None
    # Vercel Cron bearer secret; scheduled maintenance stays disabled without it.
    cron_secret: str | None = None
    # Keep destructive privacy cleanup opt-in until migration and acceptance pass.
    privacy_retention_enabled: bool = False

    @field_validator("google_meet_calendar_oauth_redirect_uri")
    @classmethod
    def _validate_google_meet_calendar_redirect(cls, value: str | None) -> str | None:
        if value:
            from urllib.parse import urlsplit

            parsed = urlsplit(value)
            local_http = parsed.scheme == "http" and parsed.hostname in {
                "localhost",
                "127.0.0.1",
            }
            invalid_scheme = parsed.scheme != "https" and not local_http
            if invalid_scheme or not parsed.netloc or parsed.query or parsed.fragment:
                raise ValueError(
                    "GOOGLE_MEET_CALENDAR_OAUTH_REDIRECT_URI must be an HTTPS app URL "
                    "(or localhost) without query or fragment."
                )
        return value

    @field_validator("google_meet_oauth_success_redirect_uri")
    @classmethod
    def _validate_google_meet_success_redirect(cls, value: str | None) -> str | None:
        if value:
            from urllib.parse import urlsplit

            parsed = urlsplit(value)
            local_http = parsed.scheme == "http" and parsed.hostname in {
                "localhost",
                "127.0.0.1",
            }
            invalid_scheme = parsed.scheme != "https" and not local_http
            if invalid_scheme or not parsed.netloc or parsed.query or parsed.fragment:
                raise ValueError(
                    "GOOGLE_MEET_OAUTH_SUCCESS_REDIRECT_URI must be an HTTPS app URL "
                    "(or localhost) without query or fragment."
                )
        return value

    @field_validator("local_agent_token")
    @classmethod
    def _validate_local_agent_token(cls, value: str | None) -> str | None:
        if value and len(value) < 32:
            raise ValueError("LOCAL_AGENT_TOKEN must contain at least 32 characters.")
        return value

    audio_storage_bucket: str = "meeting-audio"
    photo_storage_bucket: str = "meeting-photos"
    photo_max_size_bytes: int = 10_485_760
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
    feature_meeting_assistant_enabled: bool = True
    feature_cloud_inference_enabled: bool = False

    # Cloud inference remains unavailable until provider, region, endpoint,
    # retention policy and explicit deployment approval are configured together.
    cloud_inference_provider_id: str | None = None
    cloud_inference_region: str | None = None
    cloud_inference_endpoint: str | None = None
    cloud_inference_retention_days: int | None = None
    cloud_inference_provider_approved: bool = False

    @field_validator("cloud_inference_retention_days")
    @classmethod
    def _validate_cloud_inference_retention(cls, value: int | None) -> int | None:
        if value is not None and not 1 <= value <= 365:
            raise ValueError("CLOUD_INFERENCE_RETENTION_DAYS must be between 1 and 365.")
        return value

    @field_validator("cloud_inference_endpoint")
    @classmethod
    def _validate_cloud_inference_endpoint(cls, value: str | None) -> str | None:
        if value:
            from urllib.parse import urlsplit

            parsed = urlsplit(value)
            if parsed.scheme != "https" or not parsed.netloc:
                raise ValueError("CLOUD_INFERENCE_ENDPOINT must be an HTTPS URL.")
        return value

    @property
    def cloud_inference_release_ready(self) -> bool:
        return bool(
            self.feature_cloud_inference_enabled
            and self.cloud_inference_provider_approved
            and self.cloud_inference_provider_id
            and self.cloud_inference_region
            and self.cloud_inference_endpoint
            and self.cloud_inference_retention_days is not None
        )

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
    meeting_notes_api_worker_enabled: bool = True
    meeting_notes_base_url: str | None = None
    meeting_notes_api_key: str | None = None
    meeting_notes_model: str = "qwen2.5:7b"
    meeting_notes_timeout_seconds: int = 240
    meeting_embedding_model: str = "nomic-embed-text"
    # Multilingual retrieval is opt-in until the Local Agent has pulled the model
    # and the language-stratified recall acceptance suite has passed.
    meeting_multilingual_embeddings_enabled: bool = False
    meeting_multilingual_embedding_model: str = "nomic-embed-text-v2-moe"
    meeting_embedding_batch_size: int = 16
    # Must match the vector column and the embedding model; validated on every Ask request.
    meeting_embedding_dimensions: int = 768
    # Used only when an owner has no stored timezone or an invalid one. Resolved once per
    # Ask job and reused by every stage so counts, to-dos and retrieval share day boundaries.
    ask_default_timezone: str = "Asia/Kolkata"
    # Deprecated: worker-wide queue; retained for environment compatibility.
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
