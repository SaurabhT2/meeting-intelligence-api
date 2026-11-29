from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.commitment_repository import CommitmentRepository
from app.jobs.executive_memory_repository import ExecutiveMemoryRepository
from app.jobs.location_repository import LocationRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.executive_memory import (
    InteractionTimelineEntry,
    MemoryAlias,
    MemoryAliasCreate,
    MemoryDecision,
    MemoryDecisionCreate,
    MemoryDecisionRevision,
    MemoryDecisionRevisionCreate,
    MemoryDecisionSupersedeRequest,
    MemoryEntity,
    MemoryEntityCreate,
    MemoryEntityUpdate,
    MemoryObservation,
    MemoryObservationReview,
    MemoryRelationship,
    MemoryRelationshipCreate,
)

router = APIRouter(tags=["executive-memory"])


def get_executive_memory_repository() -> ExecutiveMemoryRepository | None:
    settings = get_settings()
    if (
        settings.job_store_backend == "supabase"
        and settings.supabase_url
        and settings.supabase_service_role_key
    ):
        return ExecutiveMemoryRepository(settings.supabase_url, settings.supabase_service_role_key)
    return None


def require_repository(
    repository: Annotated[
        ExecutiveMemoryRepository | None, Depends(get_executive_memory_repository)
    ],
) -> ExecutiveMemoryRepository:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "EXECUTIVE_MEMORY_STORE_REQUIRED"})
    return repository


@router.get(
    "/retention",
    dependencies=[Depends(get_current_account), Depends(require_repository)],
)
def executive_memory_retention_policy() -> dict:
    # Fixed product policy; source meetings, transcripts and commitments are excluded.
    return {
        "policy_id": "executive-memory-365d-v1",
        "retention_days": 365,
        "expiry_basis": "record_age",
        "cleanup_schedule_utc": "Daily at 02:17 UTC",
        "policy_scope": [
            "memory entities and aliases",
            "memory relationships and observations",
            "decisions and decision history",
            "interaction timeline summaries",
            "memory ingestion history",
        ],
        "excluded_data": [
            "source meetings",
            "transcripts and recordings",
            "Commitment Ledger records",
        ],
        "user_controls": ["export", "delete_all"],
    }


@router.get("/meeting-prep")
def meeting_preparation_briefing(
    entity_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> dict:
    context = repository.get_entity_context(account.user_id, str(entity_id))
    if context is None:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_ENTITY_NOT_FOUND"})
    settings = get_settings()
    open_commitments: list[dict] = []
    location_context: dict | None = None
    if settings.supabase_url and settings.supabase_service_role_key:
        commitment_repository = CommitmentRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        meeting_ids = [str(item["meeting_id"]) for item in context["recent_interactions"]]
        open_commitments = commitment_repository.list_for_meetings(
            account.user_id, meeting_ids, 100
        )
        # Location context is included only from snapshots the user explicitly
        # associated with this account/project entity and while consent remains active.
        location_repository = LocationRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        location_context = location_repository.location_briefing(
            account.user_id, str(entity_id)
        )
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        **context,
        "open_commitments": open_commitments,
        "location_context": location_context,
    }


@router.delete("")
def delete_all_executive_memory(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> dict:
    return repository.delete_all_memory(account.user_id)


@router.get("/export")
def export_executive_memory(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> dict:
    settings = get_settings()
    commitments = {"commitments": [], "commitment_events": []}
    if settings.supabase_url and settings.supabase_service_role_key:
        commitment_repository = CommitmentRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        commitments = commitment_repository.export_commitments(account.user_id)
    return {
        "format_version": 1,
        "exported_at": datetime.now(UTC).isoformat(),
        "memory": repository.export_memory(account.user_id),
        **commitments,
    }


@router.get("/search")
def search_executive_memory(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
    q: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=25, ge=1, le=50),
) -> dict:
    results = repository.search_memory(account.user_id, q, limit)
    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        commitment_repository = CommitmentRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        results["commitments"] = commitment_repository.search_commitments(account.user_id, q, limit)
    else:
        results["commitments"] = []
    return results


@router.get("/briefing")
def executive_briefing(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
    period: Literal["day", "week"] = Query(default="week"),
) -> dict:
    settings = get_settings()
    commitments: list[dict] = []
    if settings.supabase_url and settings.supabase_service_role_key:
        commitment_repository = CommitmentRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        commitments = commitment_repository.list_commitments(
            account.user_id,
            status="open",
            review_state="confirmed",
            include_history=False,
            limit=100,
        )
    generated_at = datetime.now(UTC)
    window_start = generated_at - timedelta(days=1 if period == "day" else 7)
    pending_decisions = repository.list_decisions(account.user_id, "proposed", 50)
    observations = repository.list_observations(account.user_id, "suggested", 50)
    all_interactions = repository.list_timeline(account.user_id, limit=200)
    recent_interactions = []
    for item in all_interactions:
        timestamp = item.get("occurred_at") or item.get("created_at")
        if not timestamp:
            continue
        try:
            occurred = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if occurred.tzinfo is None:
            occurred = occurred.replace(tzinfo=UTC)
        if occurred >= window_start:
            recent_interactions.append(item)
    today = generated_at.date()
    overdue_commitments = [
        item
        for item in commitments
        if item.get("due_date") and date.fromisoformat(item["due_date"]) < today
    ]
    due_soon_commitments = [
        item
        for item in commitments
        if item.get("due_date")
        and today <= date.fromisoformat(item["due_date"]) <= today + timedelta(days=7)
    ]
    return {
        "generated_at": generated_at.isoformat(),
        "period": period,
        "window_start": window_start.isoformat(),
        "summary": {
            "pending_decisions": len(pending_decisions),
            "open_commitments": len(commitments),
            "overdue_commitments": len(overdue_commitments),
            "due_soon_commitments": len(due_soon_commitments),
            "observations_to_review": len(observations),
            "recent_interactions": len(recent_interactions),
        },
        "pending_decisions": pending_decisions,
        "open_commitments": commitments,
        "overdue_commitments": overdue_commitments,
        "due_soon_commitments": due_soon_commitments,
        "observations_to_review": observations,
        "recent_interactions": recent_interactions,
    }


@router.delete("/decisions/{decision_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_decision(
    decision_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> None:
    if not repository.delete_decision(account.user_id, str(decision_id)):
        raise HTTPException(status_code=404, detail={"code": "MEMORY_DECISION_NOT_FOUND"})


@router.get("/decisions", response_model=list[MemoryDecision])
def list_decisions(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
    decision_status: (
        Literal["proposed", "accepted", "rejected", "superseded", "reversed", "implemented"] | None
    ) = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
) -> list[MemoryDecision]:
    rows = repository.list_decisions(account.user_id, decision_status, limit)
    return [MemoryDecision(**row) for row in rows]


@router.post("/decisions", response_model=MemoryDecision, status_code=status.HTTP_201_CREATED)
def create_decision(
    payload: MemoryDecisionCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> MemoryDecision:
    try:
        row = repository.create_decision(account.user_id, payload.model_dump(mode="json"))
    except Exception as exc:
        response_status = getattr(getattr(exc, "response", None), "status_code", None)
        if response_status in (400, 404):
            raise HTTPException(
                status_code=404, detail={"code": "MEMORY_DECISION_REFERENCE_NOT_FOUND"}
            ) from exc
        raise
    return MemoryDecision(**row)


@router.get("/ingestion-runs")
def list_memory_ingestion_runs(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
    run_status: Literal["processing", "succeeded", "failed"] | None = Query(
        default=None, alias="status"
    ),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[dict]:
    return repository.list_ingestion_runs(account.user_id, run_status, limit)


@router.post("/ingestion-runs/{run_id}/retry")
def retry_memory_ingestion(
    run_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> dict[str, int]:
    try:
        return repository.retry_memory_ingestion(account.user_id, str(run_id))
    except ValueError as exc:
        status_code = 409 if "Only failed" in str(exc) else 404
        raise HTTPException(
            status_code=status_code,
            detail={"code": "MEMORY_INGESTION_RETRY_UNAVAILABLE"},
        ) from exc


@router.get("/decision-links")
def list_decision_links(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
    limit: int = Query(default=200, ge=1, le=200),
) -> list[dict]:
    return repository.list_decision_links(account.user_id, limit)


@router.get("/decisions/{decision_id}", response_model=MemoryDecision)
def get_decision(
    decision_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> MemoryDecision:
    row = repository.get_decision(account.user_id, str(decision_id))
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_DECISION_NOT_FOUND"})
    return MemoryDecision(**row)


@router.get(
    "/decisions/{decision_id}/revisions",
    response_model=list[MemoryDecisionRevision],
)
def list_decision_revisions(
    decision_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> list[MemoryDecisionRevision]:
    if repository.get_decision(account.user_id, str(decision_id)) is None:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_DECISION_NOT_FOUND"})
    rows = repository.list_decision_revisions(account.user_id, str(decision_id))
    return [MemoryDecisionRevision(**row) for row in rows]


@router.post("/decisions/{decision_id}/revisions", response_model=MemoryDecision)
def append_decision_revision(
    decision_id: UUID,
    payload: MemoryDecisionRevisionCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> MemoryDecision:
    try:
        row = repository.append_decision_revision(
            account.user_id, str(decision_id), payload.model_dump(mode="json")
        )
    except Exception as exc:
        response_status = getattr(getattr(exc, "response", None), "status_code", None)
        if response_status == 409:
            raise HTTPException(
                status_code=409, detail={"code": "MEMORY_DECISION_REVISION_CONFLICT"}
            ) from exc
        raise
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_DECISION_NOT_FOUND"})
    return MemoryDecision(**row)


@router.post("/decisions/{decision_id}/supersede")
def supersede_decision(
    decision_id: UUID,
    payload: MemoryDecisionSupersedeRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> dict:
    if decision_id == payload.previous_decision_id:
        raise HTTPException(status_code=422, detail={"code": "MEMORY_DECISION_SELF_SUPERSESSION"})
    try:
        result = repository.supersede_decision(
            account.user_id,
            str(decision_id),
            str(payload.previous_decision_id),
            payload.expected_revision,
            payload.change_note,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 400:
            raise HTTPException(
                status_code=409, detail={"code": "MEMORY_DECISION_SUPERSESSION_CONFLICT"}
            ) from exc
        raise
    if not result:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_DECISION_NOT_FOUND"})
    return result


@router.get("/entities", response_model=list[MemoryEntity])
def list_entities(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
    entity_type: Literal["person", "account", "project", "topic"] | None = None,
    limit: int = Query(default=100, ge=1, le=200),
) -> list[MemoryEntity]:
    rows = repository.list_entities(account.user_id, entity_type, limit)
    return [MemoryEntity(**row) for row in rows]


@router.post("/entities", response_model=MemoryEntity, status_code=status.HTTP_201_CREATED)
def create_entity(
    payload: MemoryEntityCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> MemoryEntity:
    try:
        row = repository.create_entity(
            account.user_id,
            payload.entity_type,
            payload.canonical_name,
            payload.attributes,
        )
    except Exception as exc:
        if getattr(getattr(exc, "response", None), "status_code", None) == 409:
            raise HTTPException(
                status_code=409, detail={"code": "MEMORY_ENTITY_ALREADY_EXISTS"}
            ) from exc
        raise
    return MemoryEntity(**row)


@router.patch("/entities/{entity_id}", response_model=MemoryEntity)
def update_entity(
    entity_id: UUID,
    payload: MemoryEntityUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> MemoryEntity:
    row = repository.update_entity(
        account.user_id,
        str(entity_id),
        payload.model_dump(exclude_unset=True, exclude_none=True),
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_ENTITY_NOT_FOUND"})
    return MemoryEntity(**row)


@router.delete("/entities/{entity_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_entity(
    entity_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> None:
    if not repository.delete_entity(account.user_id, str(entity_id)):
        raise HTTPException(status_code=404, detail={"code": "MEMORY_ENTITY_NOT_FOUND"})


@router.get("/aliases", response_model=list[MemoryAlias])
def list_all_entity_aliases(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
    limit: int = Query(default=200, ge=1, le=500),
) -> list[MemoryAlias]:
    rows = repository.list_all_aliases(account.user_id, limit)
    return [MemoryAlias(**row) for row in rows]


@router.get("/entities/{entity_id}/aliases", response_model=list[MemoryAlias])
def list_aliases(
    entity_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> list[MemoryAlias]:
    rows = repository.list_aliases(account.user_id, str(entity_id))
    return [MemoryAlias(**row) for row in rows]


@router.post(
    "/entities/{entity_id}/aliases",
    response_model=MemoryAlias,
    status_code=status.HTTP_201_CREATED,
)
def create_alias(
    entity_id: UUID,
    payload: MemoryAliasCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> MemoryAlias:
    try:
        row = repository.create_alias(account.user_id, str(entity_id), payload.alias)
    except Exception as exc:
        if getattr(getattr(exc, "response", None), "status_code", None) in (404, 409):
            raise HTTPException(
                status_code=404 if exc.response.status_code == 404 else 409,
                detail={
                    "code": (
                        "MEMORY_ENTITY_NOT_FOUND"
                        if exc.response.status_code == 404
                        else "MEMORY_ALIAS_ALREADY_EXISTS"
                    )
                },
            ) from exc
        raise
    return MemoryAlias(**row)


@router.delete("/observations/{observation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_observation(
    observation_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> None:
    if not repository.delete_observation(account.user_id, str(observation_id)):
        raise HTTPException(status_code=404, detail={"code": "MEMORY_OBSERVATION_NOT_FOUND"})


@router.get("/observations", response_model=list[MemoryObservation])
def list_observations(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
    review_state: Literal["suggested", "confirmed", "corrected", "rejected"] | None = None,
    limit: int = Query(default=100, ge=1, le=200),
) -> list[MemoryObservation]:
    rows = repository.list_observations(account.user_id, review_state, limit)
    return [MemoryObservation(**row) for row in rows]


@router.patch("/observations/{observation_id}/review", response_model=MemoryObservation)
def review_observation(
    observation_id: UUID,
    payload: MemoryObservationReview,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> MemoryObservation:
    if payload.review_state == "corrected" and not payload.content:
        raise HTTPException(status_code=422, detail={"code": "CORRECTED_CONTENT_REQUIRED"})
    row = repository.review_observation(
        account.user_id,
        str(observation_id),
        payload.review_state,
        payload.content,
        str(payload.entity_id) if payload.entity_id else None,
        payload.clear_entity,
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "MEMORY_OBSERVATION_NOT_FOUND"})
    return MemoryObservation(**row)


@router.get("/relationships", response_model=list[MemoryRelationship])
def list_relationships(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
    entity_id: UUID | None = None,
    limit: int = Query(default=100, ge=1, le=200),
) -> list[MemoryRelationship]:
    rows = repository.list_relationships(
        account.user_id, str(entity_id) if entity_id else None, limit
    )
    return [MemoryRelationship(**row) for row in rows]


@router.post(
    "/relationships",
    response_model=MemoryRelationship,
    status_code=status.HTTP_201_CREATED,
)
def create_relationship(
    payload: MemoryRelationshipCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> MemoryRelationship:
    if payload.source_entity_id == payload.target_entity_id:
        raise HTTPException(status_code=422, detail={"code": "MEMORY_RELATIONSHIP_SELF_LINK"})
    try:
        row = repository.create_relationship(account.user_id, payload.model_dump(mode="json"))
    except Exception as exc:
        if getattr(getattr(exc, "response", None), "status_code", None) == 409:
            raise HTTPException(
                status_code=409, detail={"code": "MEMORY_RELATIONSHIP_CONFLICT"}
            ) from exc
        if getattr(getattr(exc, "response", None), "status_code", None) == 400:
            raise HTTPException(
                status_code=404, detail={"code": "MEMORY_RELATIONSHIP_REFERENCE_NOT_FOUND"}
            ) from exc
        raise
    return MemoryRelationship(**row)


@router.delete("/relationships/{relationship_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_relationship(
    relationship_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
) -> None:
    if not repository.delete_relationship(account.user_id, str(relationship_id)):
        raise HTTPException(status_code=404, detail={"code": "MEMORY_RELATIONSHIP_NOT_FOUND"})


@router.get("/timeline", response_model=list[InteractionTimelineEntry])
def list_interaction_timeline(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[ExecutiveMemoryRepository, Depends(require_repository)],
    entity_id: UUID | None = None,
    limit: int = Query(default=100, ge=1, le=200),
) -> list[InteractionTimelineEntry]:
    rows = repository.list_timeline(account.user_id, str(entity_id) if entity_id else None, limit)
    return [InteractionTimelineEntry(**row) for row in rows]
