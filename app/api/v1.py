from fastapi import APIRouter

from app.core.config import get_settings
from app.providers.registry import ProviderRegistry
from app.schemas.common import MetaResponse
from app.schemas.transcription import TranscriptionCreate

router = APIRouter()
provider_registry = ProviderRegistry()


@router.get("/meta", response_model=MetaResponse, tags=["system"])
def metadata() -> MetaResponse:
    settings = get_settings()
    return MetaResponse(
        name=settings.app_name,
        version="0.3.0",
        api_version="v1",
        capabilities=[
            "shared_android_and_web_api",
            "offline_android_transcription_supported",
            "pluggable_inference_providers",\n            "asynchronous_transcription_jobs",
        ],
    )


@router.get("/providers", tags=["providers"])
def list_providers() -> dict[str, list]:
    return {"providers": [item.model_dump() for item in provider_registry.capabilities()]}


@router.post("/transcriptions", status_code=501, tags=["transcriptions"])
def create_transcription_contract(payload: TranscriptionCreate) -> None:
    """Validate the request shape; job creation arrives with W0.3."""
    del payload
    from fastapi import HTTPException

    raise HTTPException(
        status_code=501,
        detail={
            "code": "TRANSCRIPTION_PIPELINE_NOT_IMPLEMENTED",
            "message": "Transcription job processing is scheduled for milestone W0.3.",
        },
    )
