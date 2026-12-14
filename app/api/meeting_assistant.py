from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.dependencies import get_current_account, require_feature_enabled
from app.api.library import get_library_repository, require_library
from app.api.transcriptions import get_job_repository, require_repository
from app.core.config import get_settings
from app.jobs.assistant_repository import AssistantRepository
from app.jobs.commitment_repository import CommitmentRepository
from app.jobs.executive_memory_repository import ExecutiveMemoryRepository
from app.jobs.library_repository import LibraryRepository
from app.jobs.repository import JobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.meeting_qa import (
    MeetingQuestionRequest,
    MeetingReportRequest,
    SaveMeetingAnswerRequest,
)
from app.services.meeting_qa import MeetingQAService, build_evidence, rank_evidence
from app.services.meeting_query_intents import (
    build_meeting_count_result,
    parse_meeting_count_period,
)

router = APIRouter(tags=["meeting-assistant"])


def _executive_memory_evidence(
    results: dict[str, list[dict]],
    commitments: list[dict],
) -> list[dict]:
    evidence: list[dict] = []
    for item in results.get("entities", []):
        entity_type = item.get("entity_type") or "entity"
        name = item.get("canonical_name") or "Unnamed entity"
        evidence.append(
            {
                "evidence_id": f"P4-entity-{item['id']}",
                "meeting_id": None,
                "source_type": "memory_entity",
                "source_record_id": item["id"],
                "title": f"Executive memory entity · {entity_type}",
                "start_seconds": None,
                "text": f"{entity_type}: {name}",
            }
        )
    for item in results.get("aliases", []):
        entity = item.get("entity") or {}
        evidence.append(
            {
                "evidence_id": f"P4-alias-{item['id']}",
                "meeting_id": None,
                "source_type": "memory_alias",
                "source_record_id": item["id"],
                "title": f"Known alias · {entity.get('canonical_name') or 'Entity'}",
                "start_seconds": None,
                "text": (
                    f"Alias {item.get('alias')} refers to "
                    f"{entity.get('canonical_name') or 'a known entity'}."
                ),
            }
        )
    for item in results.get("observations", []):
        evidence.append(
            {
                "evidence_id": f"P4-observation-{item['id']}",
                "meeting_id": item.get("source_meeting_id"),
                "source_type": "memory_observation",
                "source_record_id": item["id"],
                "title": f"Confirmed memory · {item.get('observation_type') or 'observation'}",
                "start_seconds": item.get("evidence_start_seconds"),
                "text": str(item.get("content") or ""),
            }
        )
    for item in results.get("decisions", []):
        evidence.append(
            {
                "evidence_id": f"P4-decision-{item['id']}",
                "meeting_id": item.get("source_meeting_id"),
                "source_type": "memory_decision",
                "source_record_id": item["id"],
                "title": (
                    f"Decision · {item.get('title') or 'Untitled'} · "
                    f"{item.get('status') or 'unknown status'}"
                ),
                "start_seconds": item.get("evidence_start_seconds"),
                "text": str(item.get("decision_text") or ""),
            }
        )
    for item in results.get("timeline", []):
        evidence.append(
            {
                "evidence_id": f"P4-timeline-{item['id']}",
                "meeting_id": item.get("meeting_id"),
                "source_type": "interaction_timeline",
                "source_record_id": item["id"],
                "title": "Interaction timeline",
                "start_seconds": None,
                "text": str(item.get("summary") or ""),
            }
        )
    for item in commitments:
        evidence.append(
            {
                "evidence_id": f"P4-commitment-{item['id']}",
                "meeting_id": item.get("meeting_id"),
                "source_type": "commitment",
                "source_record_id": item["id"],
                "title": (
                    f"Confirmed open commitment · due {item.get('due_date') or 'date not set'}"
                ),
                "start_seconds": item.get("evidence_start_seconds"),
                "text": str(item.get("text") or ""),
            }
        )
    return [item for item in evidence if item["text"].strip() and item.get("meeting_id")]


def get_qa_service() -> MeetingQAService:
    require_feature_enabled("meeting_assistant")
    settings = get_settings()
    if not settings.meeting_notes_base_url:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "MEETING_ASSISTANT_MODEL_NOT_CONFIGURED",
                "message": ("Configure the local OpenAI-compatible model endpoint to enable Ask."),
            },
        )
    return MeetingQAService(
        settings.meeting_notes_base_url,
        settings.meeting_notes_model,
        settings.meeting_notes_api_key,
        settings.meeting_notes_timeout_seconds,
    )


def _meeting(
    owner_id: str,
    meeting_id: str,
    repository: JobRepository | None,
) -> dict:
    durable = require_repository(repository)
    if not isinstance(durable, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    meeting = durable.get_meeting(owner_id, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})
    return meeting


@router.post("/meetings/{meeting_id}/ask")
def ask_about_meeting(
    meeting_id: UUID,
    payload: MeetingQuestionRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[JobRepository | None, Depends(get_job_repository)],
    service: Annotated[MeetingQAService, Depends(get_qa_service)],
) -> dict:
    meeting = _meeting(account.user_id, str(meeting_id), repository)
    evidence = rank_evidence(payload.question, build_evidence(meeting))
    if not evidence:
        raise HTTPException(status_code=422, detail={"code": "MEETING_TRANSCRIPT_EMPTY"})
    return service.answer(payload.question, evidence, payload.model)


@router.post("/ask")
def ask_across_meetings(
    payload: MeetingQuestionRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(get_library_repository)],
    job_repository: Annotated[JobRepository | None, Depends(get_job_repository)],
    service: Annotated[MeetingQAService, Depends(get_qa_service)],
) -> dict:
    library = require_library(repository)
    normalized_question = payload.question.casefold()
    timezone_name = "Asia/Kolkata"
    if "today" in normalized_question or "yesterday" in normalized_question:
        timezone_name = library.get_owner_timezone(account.user_id)
    period = parse_meeting_count_period(payload.question, timezone_name)
    if period:
        period_start, period_end, period_label = period
        period_data = library.get_meetings_between(
            account.user_id, period_start, period_end, limit=1000
        )
        return build_meeting_count_result(
            payload.question,
            int(period_data.get("meeting_count") or 0),
            period_data.get("meetings") or [],
            period_start,
            period_end,
            timezone_name,
            period_label,
        )

    matches = library.search(account.user_id, payload.question, limit=12)
    evidence: list[dict] = []
    durable = require_repository(job_repository)
    if not isinstance(durable, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    for index, match in enumerate(matches[:12]):
        meeting = durable.get_meeting(account.user_id, str(match["meeting_id"]))
        if meeting:
            evidence.extend(build_evidence(meeting, prefix=f"M{index + 1}-"))

    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        memory_repository = ExecutiveMemoryRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        memory_matches = memory_repository.search_memory(
            account.user_id, payload.question, limit=12
        )
        commitment_repository = CommitmentRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
        commitments = commitment_repository.search_commitments(
            account.user_id, payload.question, limit=12
        )
        evidence.extend(_executive_memory_evidence(memory_matches, commitments))

    if not evidence:
        return service.answer(payload.question, [])
    selected = rank_evidence(payload.question, evidence)
    return service.answer(payload.question, selected, payload.model)


@router.post("/reports")
def create_meeting_report(
    payload: MeetingReportRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[JobRepository | None, Depends(get_job_repository)],
    service: Annotated[MeetingQAService, Depends(get_qa_service)],
) -> dict:
    evidence: list[dict] = []
    for index, meeting_id in enumerate(payload.meeting_ids):
        meeting = _meeting(account.user_id, str(meeting_id), repository)
        evidence.extend(build_evidence(meeting, prefix=f"M{index + 1}-"))
    selected = rank_evidence(payload.question, evidence)
    result = service.answer(payload.question, selected, payload.model)
    return {**result, "report": True, "meeting_count": len(payload.meeting_ids)}


@router.post("/analyze")
def analyze_meetings(
    payload: MeetingReportRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[JobRepository | None, Depends(get_job_repository)],
    service: Annotated[MeetingQAService, Depends(get_qa_service)],
) -> dict:
    """Identify unresolved questions and contradictory claims across selected meetings."""
    evidence: list[dict] = []
    for index, meeting_id in enumerate(payload.meeting_ids):
        meeting = _meeting(account.user_id, str(meeting_id), repository)
        evidence.extend(build_evidence(meeting, prefix=f"M{index + 1}-"))
    question = (
        "Across the supplied meeting evidence, identify unanswered questions, "
        "contradictions between meetings, and the evidence-supported status of each. "
        "Do not treat proposals as confirmed decisions. " + payload.question
    )
    result = service.answer(question, rank_evidence(question, evidence), payload.model)
    return {**result, "analysis": True, "meeting_count": len(payload.meeting_ids)}


def get_assistant_repository() -> AssistantRepository | None:
    settings = get_settings()
    if (
        settings.job_store_backend == "supabase"
        and settings.supabase_url
        and settings.supabase_service_role_key
    ):
        return AssistantRepository(settings.supabase_url, settings.supabase_service_role_key)
    return None


@router.post("/answers", status_code=status.HTTP_201_CREATED)
def save_assistant_answer(
    payload: SaveMeetingAnswerRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[JobRepository | None, Depends(get_job_repository)],
    assistant_repository: Annotated[AssistantRepository | None, Depends(get_assistant_repository)],
) -> dict:
    if assistant_repository is None:
        raise HTTPException(status_code=503, detail={"code": "ASSISTANT_ANSWER_STORE_REQUIRED"})
    # Verify every cited source meeting belongs to the authenticated owner.
    for meeting_id in payload.meeting_ids:
        _meeting(account.user_id, str(meeting_id), repository)
    row = assistant_repository.save(
        account.user_id,
        {
            "title": payload.title or "Saved meeting answer",
            "question": payload.question,
            "answer": payload.answer,
            "source_meeting_ids": [str(item) for item in payload.meeting_ids],
            "citations": payload.citations,
            "confidence": payload.confidence,
            "prompt_version": payload.prompt_version,
        },
    )
    return row


@router.get("/answers")
def list_assistant_answers(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    assistant_repository: Annotated[AssistantRepository | None, Depends(get_assistant_repository)],
) -> list[dict]:
    if assistant_repository is None:
        raise HTTPException(status_code=503, detail={"code": "ASSISTANT_ANSWER_STORE_REQUIRED"})
    return assistant_repository.list_saved(account.user_id)


@router.delete("/answers/{answer_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_assistant_answer(
    answer_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    assistant_repository: Annotated[AssistantRepository | None, Depends(get_assistant_repository)],
) -> None:
    if assistant_repository is None:
        raise HTTPException(status_code=503, detail={"code": "ASSISTANT_ANSWER_STORE_REQUIRED"})
    if not assistant_repository.delete(account.user_id, str(answer_id)):
        raise HTTPException(status_code=404, detail={"code": "ASSISTANT_ANSWER_NOT_FOUND"})


@router.get("/capabilities")
def assistant_capabilities() -> dict:
    settings = get_settings()
    enabled = settings.feature_meeting_assistant_enabled
    local_inference_configured = bool(
        settings.local_agent_token
        and settings.supabase_url
        and settings.supabase_service_role_key
        and settings.meeting_notes_model
    )
    return {
        "per_meeting_qa": enabled and local_inference_configured,
        "cross_meeting_qa": enabled and local_inference_configured,
        "evidence_citations": enabled,
        "audio_timestamp_navigation": enabled,
        "abstention": enabled,
        "reports_from_selected_meetings": enabled and local_inference_configured,
        "semantic_vector_retrieval": (
            enabled and local_inference_configured and bool(settings.meeting_embedding_model)
        ),
        "hybrid_lexical_vector_retrieval": (
            enabled and local_inference_configured and bool(settings.meeting_embedding_model)
        ),
        "entity_aware_retrieval": enabled and local_inference_configured,
        "evidence_fusion": enabled and local_inference_configured,
        "multilingual_vector_retrieval": False,
        "assistant_job_queue": enabled and local_inference_configured,
        "local_inference_worker_required": True,
        "retrieval_candidate_meeting_limit": 12,
        "full_library_indexing": False,
        "saved_answers": True,
        "unanswered_question_detection": enabled and local_inference_configured,
        "contradiction_detection": enabled and local_inference_configured,
        "cloud_model_fallback": False,
        "model_configured": local_inference_configured,
    }
