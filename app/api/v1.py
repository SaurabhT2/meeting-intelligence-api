from fastapi import APIRouter

from app.core.config import get_settings
from app.providers.registry import ProviderRegistry
from app.schemas.common import MetaResponse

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
