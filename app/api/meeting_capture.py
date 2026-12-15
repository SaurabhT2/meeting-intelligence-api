from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.meeting_capture.repository import MeetingCaptureRepository
from app.schemas.account import AuthenticatedAccount

router = APIRouter(tags=["meeting-capture"])


def get_meeting_capture_repository() -> MeetingCaptureRepository | None:
    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        return MeetingCaptureRepository(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
    return None


def require_meeting_capture_repository(
    repository: Annotated[
        MeetingCaptureRepository | None,
        Depends(get_meeting_capture_repository),
    ],
) -> MeetingCaptureRepository:
    if repository is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "MEETING_CAPTURE_STORE_UNAVAILABLE"},
        )
    return repository


@router.get("/connections")
def list_meeting_capture_connections(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingCaptureRepository,
        Depends(require_meeting_capture_repository),
    ],
) -> dict:
    """List only the authenticated owner's provider connection metadata."""
    return {"connections": repository.list_connections(account.user_id)}
