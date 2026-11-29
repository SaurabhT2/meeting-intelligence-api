from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.library_repository import LibraryRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.library import (
    ActionItem,
    ActionItemCreate,
    ActionItemUpdate,
    HumanNote,
    HumanNoteCreate,
    MeetingMark,
    MeetingMarkCreate,
    MeetingSearchResult,
)

router = APIRouter(tags=["library"])
account_dependency = Depends(get_current_account)


def get_library_repository() -> LibraryRepository | None:
    settings = get_settings()
    if (
        settings.job_store_backend == "supabase"
        and settings.supabase_url
        and settings.supabase_service_role_key
    ):
        return LibraryRepository(settings.supabase_url, settings.supabase_service_role_key)
    return None


library_dependency = Depends(get_library_repository)


def require_library(repository: LibraryRepository | None) -> LibraryRepository:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "LIBRARY_STORE_REQUIRED"})
    return repository


@router.get("/search", response_model=list[MeetingSearchResult])
def search_meetings(
    query: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=50, ge=1, le=100),
    account: AuthenticatedAccount = account_dependency,
    repository: LibraryRepository | None = library_dependency,
) -> list[MeetingSearchResult]:
    rows = require_library(repository).search(account.user_id, query, limit)
    return [MeetingSearchResult(**row) for row in rows]


@router.get("/meetings/{meeting_id}/marks", response_model=list[MeetingMark])
def list_meeting_marks(
    meeting_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: LibraryRepository | None = library_dependency,
) -> list[MeetingMark]:
    rows = require_library(repository).list_marks(account.user_id, str(meeting_id))
    return [MeetingMark(**row) for row in rows]


@router.post(
    "/meetings/{meeting_id}/marks",
    response_model=MeetingMark,
    status_code=status.HTTP_201_CREATED,
)
def create_meeting_mark(
    meeting_id: UUID,
    payload: MeetingMarkCreate,
    account: AuthenticatedAccount = account_dependency,
    repository: LibraryRepository | None = library_dependency,
) -> MeetingMark:
    row = require_library(repository).create_mark(
        account.user_id, str(meeting_id), payload.model_dump()
    )
    return MeetingMark(**row)


@router.delete(
    "/meetings/{meeting_id}/marks/{mark_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_meeting_mark(
    meeting_id: UUID,
    mark_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: LibraryRepository | None = library_dependency,
) -> None:
    deleted = require_library(repository).delete_mark(
        account.user_id, str(meeting_id), str(mark_id)
    )
    if not deleted:
        raise HTTPException(status_code=404, detail={"code": "MEETING_MARK_NOT_FOUND"})


@router.get("/meetings/{meeting_id}/human-notes", response_model=list[HumanNote])
def list_human_notes(
    meeting_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: LibraryRepository | None = library_dependency,
) -> list[HumanNote]:
    rows = require_library(repository).list_human_notes(account.user_id, str(meeting_id))
    return [HumanNote(**row) for row in rows]


@router.post(
    "/meetings/{meeting_id}/human-notes",
    response_model=HumanNote,
    status_code=status.HTTP_201_CREATED,
)
def create_human_note(
    meeting_id: UUID,
    payload: HumanNoteCreate,
    account: AuthenticatedAccount = account_dependency,
    repository: LibraryRepository | None = library_dependency,
) -> HumanNote:
    row = require_library(repository).create_human_note(
        account.user_id, str(meeting_id), payload.model_dump()
    )
    return HumanNote(**row)


@router.delete(
    "/meetings/{meeting_id}/human-notes/{note_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_human_note(
    meeting_id: UUID,
    note_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: LibraryRepository | None = library_dependency,
) -> None:
    deleted = require_library(repository).delete_human_note(
        account.user_id, str(meeting_id), str(note_id)
    )
    if not deleted:
        raise HTTPException(status_code=404, detail={"code": "HUMAN_NOTE_NOT_FOUND"})


@router.get("/actions", response_model=list[ActionItem])
def list_actions(
    status_filter: str | None = Query(
        default=None, alias="status", pattern="^(open|done|dropped)$"
    ),
    account: AuthenticatedAccount = account_dependency,
    repository: LibraryRepository | None = library_dependency,
) -> list[ActionItem]:
    rows = require_library(repository).list_actions(account.user_id, status_filter)
    return [ActionItem(**row) for row in rows]


@router.post("/actions", response_model=ActionItem, status_code=status.HTTP_201_CREATED)
def create_action(
    payload: ActionItemCreate,
    account: AuthenticatedAccount = account_dependency,
    repository: LibraryRepository | None = library_dependency,
) -> ActionItem:
    row = require_library(repository).create_action(
        account.user_id, payload.model_dump(mode="json")
    )
    return ActionItem(**row)


@router.patch("/actions/{action_id}", response_model=ActionItem)
def update_action(
    action_id: UUID,
    payload: ActionItemUpdate,
    account: AuthenticatedAccount = account_dependency,
    repository: LibraryRepository | None = library_dependency,
) -> ActionItem:
    row = require_library(repository).update_action(
        account.user_id,
        str(action_id),
        payload.model_dump(mode="json", exclude_unset=True),
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "ACTION_ITEM_NOT_FOUND"})
    return ActionItem(**row)


@router.delete("/actions/{action_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_action(
    action_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: LibraryRepository | None = library_dependency,
) -> None:
    if not require_library(repository).delete_action(account.user_id, str(action_id)):
        raise HTTPException(status_code=404, detail={"code": "ACTION_ITEM_NOT_FOUND"})
