from fastapi import APIRouter

from app.core.config import get_settings
from app.meeting_capture.registry import MeetingCaptureRegistry
from app.providers.registry import ProviderRegistry
from app.schemas.common import FeatureFlagsResponse, MetaResponse

router = APIRouter()
provider_registry = ProviderRegistry()


@router.get("/meta", response_model=MetaResponse, tags=["system"])
def metadata() -> MetaResponse:
    settings = get_settings()
    return MetaResponse(
        name=settings.app_name,
        version="0.8.0",
        api_version="v1",
        capabilities=[
            "shared_android_and_web_api",
            "offline_android_transcription_supported",
            "pluggable_inference_providers",
            "asynchronous_transcription_jobs",
            "durable_transcription_job_store",
            "leased_background_worker",
            "private_signed_audio_upload",
            "local_gpu_faster_whisper_inference",
            "persistent_transcripts",
            "idempotent_android_transcript_sync",
            "structured_ai_meeting_notes",
            "asynchronous_meeting_notes_jobs",
            "unified_local_inference_worker",
            "optional_speaker_diarization",
        ],
    )


@router.get("/providers", tags=["providers"])
def list_providers() -> dict[str, list]:
    return {"providers": [item.model_dump() for item in provider_registry.capabilities()]}


@router.get("/meeting-capture/providers", tags=["meeting-capture"])
def list_meeting_capture_providers() -> dict[str, list]:
    """Describe external meeting capture capabilities without enabling any provider."""
    settings = get_settings()
    google_meet_oauth_configured = bool(
        settings.google_meet_oauth_client_id
        and settings.google_meet_oauth_client_secret
        and settings.google_meet_oauth_redirect_uri
    )
    registry = MeetingCaptureRegistry(
        google_meet_oauth_configured=google_meet_oauth_configured
    )
    return {
        "providers": [item.model_dump(mode="json") for item in registry.capabilities()]
    }


@router.get("/features", response_model=FeatureFlagsResponse, tags=["system"])
def feature_flags() -> FeatureFlagsResponse:
    """Expose release-safe feature switches; no provider is activated by this endpoint."""
    settings = get_settings()
    inference_configured = bool(settings.meeting_notes_base_url)
    return FeatureFlagsResponse(
        live_transcription=settings.feature_live_transcription_enabled,
        shared_gpu_transcription=settings.feature_shared_gpu_transcription_enabled,
        meeting_notes=settings.feature_meeting_notes_enabled and inference_configured,
        meeting_assistant=settings.feature_meeting_assistant_enabled,
        cloud_inference=settings.cloud_inference_release_ready,
    )
