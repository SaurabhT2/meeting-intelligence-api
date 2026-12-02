from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.meeting_notes_repository import MeetingNotesJobRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.meeting_notes import (
    MeetingNotesTemplate,
    MeetingNotesTemplateCreate,
    MeetingNotesTemplateUpdate,
)

router = APIRouter(tags=["notes-templates"])
account_dependency = Depends(get_current_account)


def get_notes_template_repository() -> MeetingNotesJobRepository | None:
    settings = get_settings()
    if (
        settings.job_store_backend == "supabase"
        and settings.supabase_url
        and settings.supabase_service_role_key
    ):
        return MeetingNotesJobRepository(
            settings.supabase_url,
            settings.supabase_service_role_key,
        )
    return None


repository_dependency = Depends(get_notes_template_repository)


def require_repository(
    repository: MeetingNotesJobRepository | None,
) -> MeetingNotesJobRepository:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "NOTES_TEMPLATE_STORE_REQUIRED"})
    return repository


@router.get("", response_model=list[MeetingNotesTemplate])
def list_notes_templates(
    account: AuthenticatedAccount = account_dependency,
    repository: MeetingNotesJobRepository | None = repository_dependency,
) -> list[MeetingNotesTemplate]:
    rows = require_repository(repository).list_templates(account.user_id)
    return [MeetingNotesTemplate(**row) for row in rows]


@router.post("", response_model=MeetingNotesTemplate, status_code=status.HTTP_201_CREATED)
def create_notes_template(
    payload: MeetingNotesTemplateCreate,
    account: AuthenticatedAccount = account_dependency,
    repository: MeetingNotesJobRepository | None = repository_dependency,
) -> MeetingNotesTemplate:
    row = require_repository(repository).create_template(
        owner_id=account.user_id,
        name=payload.name,
        description=payload.description,
        prompt=payload.prompt,
        sections=[section.model_dump(mode="json") for section in payload.sections],
    )
    return MeetingNotesTemplate(**row)


@router.put("/{template_id}", response_model=MeetingNotesTemplate)
def update_notes_template(
    template_id: UUID,
    payload: MeetingNotesTemplateUpdate,
    account: AuthenticatedAccount = account_dependency,
    repository: MeetingNotesJobRepository | None = repository_dependency,
) -> MeetingNotesTemplate:
    row = require_repository(repository).update_template(
        owner_id=account.user_id,
        template_id=str(template_id),
        name=payload.name,
        description=payload.description,
        prompt=payload.prompt,
        sections=[section.model_dump(mode="json") for section in payload.sections],
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "NOTES_TEMPLATE_NOT_FOUND"})
    return MeetingNotesTemplate(**row)


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_notes_template(
    template_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: MeetingNotesJobRepository | None = repository_dependency,
) -> None:
    if not require_repository(repository).delete_template(account.user_id, str(template_id)):
        raise HTTPException(status_code=404, detail={"code": "NOTES_TEMPLATE_NOT_FOUND"})
