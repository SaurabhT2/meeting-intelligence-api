from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_current_account
from app.api.transcriptions import get_job_repository, require_repository
from app.jobs.repository import JobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.meeting import MeetingDetail, MeetingSyncResponse, OfflineMeetingSyncRequest

router = APIRouter(tags=["meetings"])
account_dependency = Depends(get_current_account)
repository_dependency = Depends(get_job_repository)


@router.post("/sync", response_model=MeetingSyncResponse)
def sync_offline_meeting(
    payload: OfflineMeetingSyncRequest,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> MeetingSyncResponse:
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    result = durable_repository.sync_offline_meeting(account.user_id, payload)
    return MeetingSyncResponse(**result)


@router.get("/{meeting_id}", response_model=MeetingDetail)
def get_meeting(
    meeting_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: JobRepository | None = repository_dependency,
) -> MeetingDetail:
    durable_repository = require_repository(repository)
    if not isinstance(durable_repository, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    result = durable_repository.get_meeting(account.user_id, meeting_id)
    if result is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "MEETING_NOT_FOUND", "message": "The meeting was not found."},
        )
    return MeetingDetail(**result)
