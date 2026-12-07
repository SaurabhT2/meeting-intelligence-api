from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.commitment_repository import CommitmentRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.commitments import (
    CommitmentCarryForwardRequest,
    CommitmentCloseRequest,
    CommitmentEventResponse,
    CommitmentResponse,
    CommitmentReviewRequest,
)

router = APIRouter(tags=["commitments"])
account_dependency = Depends(get_current_account)


def get_commitment_repository() -> CommitmentRepository | None:
    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        return CommitmentRepository(settings.supabase_url, settings.supabase_service_role_key)
    return None


repository_dependency = Depends(get_commitment_repository)


def require_repository(repository: CommitmentRepository | None) -> CommitmentRepository:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "COMMITMENT_STORE_UNAVAILABLE"})
    return repository


def translate_repository_error(exc: httpx.HTTPStatusError) -> HTTPException:
    try:
        payload = exc.response.json()
    except ValueError:
        payload = {}
    code = payload.get("code")
    message = payload.get("message") or payload.get("details") or "Commitment operation failed."
    if code == "P0002":
        return HTTPException(status_code=404, detail={"code": "COMMITMENT_OR_MEETING_NOT_FOUND"})
    if code == "55000":
        return HTTPException(status_code=409, detail={"code": "COMMITMENT_STATE_CONFLICT"})
    if code == "22023":
        return HTTPException(
            status_code=422,
            detail={"code": "INVALID_COMMITMENT_OPERATION", "message": message},
        )
    return HTTPException(
        status_code=400,
        detail={"code": "COMMITMENT_OPERATION_FAILED", "message": message},
    )


@router.get("", response_model=list[CommitmentResponse])
def list_commitments(
    status: str | None = Query(default=None),
    review_state: str | None = Query(default=None),
    include_history: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=200),
    account: AuthenticatedAccount = account_dependency,
    repository: CommitmentRepository | None = repository_dependency,
) -> list[CommitmentResponse]:
    rows = require_repository(repository).list_commitments(
        account.user_id,
        status=status,
        review_state=review_state,
        include_history=include_history,
        limit=limit,
    )
    return [CommitmentResponse(**row) for row in rows]


@router.get("/carry-forward-suggestions", response_model=list[CommitmentResponse])
def list_carry_forward_suggestions(
    meeting_id: UUID = Query(...),
    limit: int = Query(default=50, ge=1, le=100),
    account: AuthenticatedAccount = account_dependency,
    repository: CommitmentRepository | None = repository_dependency,
) -> list[CommitmentResponse]:
    rows = require_repository(repository).list_carry_forward_suggestions(
        account.user_id, str(meeting_id), limit
    )
    if rows is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})
    return [CommitmentResponse(**row) for row in rows]


@router.get("/{commitment_id}", response_model=CommitmentResponse)
def get_commitment(
    commitment_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: CommitmentRepository | None = repository_dependency,
) -> CommitmentResponse:
    row = require_repository(repository).get_commitment(account.user_id, str(commitment_id))
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "COMMITMENT_NOT_FOUND"})
    return CommitmentResponse(**row)


@router.get("/{commitment_id}/events", response_model=list[CommitmentEventResponse])
def get_commitment_events(
    commitment_id: UUID,
    account: AuthenticatedAccount = account_dependency,
    repository: CommitmentRepository | None = repository_dependency,
) -> list[CommitmentEventResponse]:
    repo = require_repository(repository)
    if repo.get_commitment(account.user_id, str(commitment_id)) is None:
        raise HTTPException(status_code=404, detail={"code": "COMMITMENT_NOT_FOUND"})
    return [
        CommitmentEventResponse(**row)
        for row in repo.list_events(account.user_id, str(commitment_id))
    ]


@router.post("/{commitment_id}/review", response_model=CommitmentResponse)
def review_commitment(
    commitment_id: UUID,
    payload: CommitmentReviewRequest,
    account: AuthenticatedAccount = account_dependency,
    repository: CommitmentRepository | None = repository_dependency,
) -> CommitmentResponse:
    try:
        row = require_repository(repository).review(
            account.user_id, str(commitment_id), payload.review_state
        )
    except httpx.HTTPStatusError as exc:
        raise translate_repository_error(exc) from exc
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "COMMITMENT_NOT_FOUND"})
    return CommitmentResponse(**row)


@router.post("/{commitment_id}/carry-forward", response_model=CommitmentResponse)
def carry_forward_commitment(
    commitment_id: UUID,
    payload: CommitmentCarryForwardRequest,
    account: AuthenticatedAccount = account_dependency,
    repository: CommitmentRepository | None = repository_dependency,
) -> CommitmentResponse:
    try:
        row = require_repository(repository).carry_forward(
            account.user_id,
            str(commitment_id),
            str(payload.meeting_id),
            payload.due_date.isoformat() if payload.due_date else None,
            payload.update_due_date,
        )
    except httpx.HTTPStatusError as exc:
        raise translate_repository_error(exc) from exc
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "COMMITMENT_NOT_FOUND"})
    return CommitmentResponse(**row)


@router.post("/{commitment_id}/close", response_model=CommitmentResponse)
def close_commitment(
    commitment_id: UUID,
    payload: CommitmentCloseRequest,
    account: AuthenticatedAccount = account_dependency,
    repository: CommitmentRepository | None = repository_dependency,
) -> CommitmentResponse:
    try:
        row = require_repository(repository).close(
            account.user_id, str(commitment_id), payload.closure_evidence
        )
    except httpx.HTTPStatusError as exc:
        raise translate_repository_error(exc) from exc
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "COMMITMENT_NOT_FOUND"})
    return CommitmentResponse(**row)
