from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field

from app.api.dependencies import get_current_account, require_feature_enabled
from app.api.library import get_library_repository, require_library
from app.api.transcriptions import get_job_repository, require_repository
from app.core.config import get_settings
from app.jobs.assistant_job_repository import MeetingAssistantJobRepository
from app.jobs.library_repository import LibraryRepository
from app.jobs.local_inference_repository import LocalInferenceJobRepository
from app.jobs.repository import JobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.common import APIModel
from app.schemas.meeting_assistant_job import MeetingAssistantJobRequest
from app.services.meeting_qa import MeetingQAService, build_evidence, rank_evidence
from app.services.meeting_query_intents import parse_meeting_count_period

router = APIRouter(tags=["meeting-assistant-jobs"])


class MeetingIndexRequest(APIModel):
    meeting_ids: list[UUID] = Field(min_length=1, max_length=20)


def get_assistant_job_repository() -> MeetingAssistantJobRepository | None:
    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        return MeetingAssistantJobRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
    return None


def get_local_inference_repository() -> LocalInferenceJobRepository | None:
    settings = get_settings()
    if settings.supabase_url and settings.supabase_service_role_key:
        return LocalInferenceJobRepository(
            settings.supabase_url, settings.supabase_service_role_key
        )
    return None


def _require_meeting(repository: JobRepository | None, owner_id: str, meeting_id: str) -> dict:
    durable = require_repository(repository)
    if not isinstance(durable, SupabaseJobRepository):
        raise HTTPException(status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"})
    meeting = durable.get_meeting(owner_id, meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})
    return meeting


def _public_job(job: dict) -> dict:
    """Never expose the internal prompt/evidence checkpoint while inference is pending."""
    return {
        "job_id": job["id"],
        "status": job["status"],
        "created_at": job.get("created_at"),
        "updated_at": job.get("updated_at"),
        "completed_at": job.get("completed_at"),
        "error_code": job.get("error_code"),
        "result": job.get("result") if job.get("status") == "succeeded" else None,
    }


@router.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
def enqueue_meeting_assistant_job(
    payload: MeetingAssistantJobRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    job_repository: Annotated[JobRepository | None, Depends(get_job_repository)],
    assistant_repository: Annotated[
        MeetingAssistantJobRepository | None, Depends(get_assistant_job_repository)
    ],
    inference_repository: Annotated[
        LocalInferenceJobRepository | None, Depends(get_local_inference_repository)
    ],
    library_repository: Annotated[LibraryRepository | None, Depends(get_library_repository)],
) -> dict:
    require_feature_enabled("meeting_assistant")
    if assistant_repository is None:
        raise HTTPException(status_code=503, detail={"code": "ASSISTANT_JOB_STORE_REQUIRED"})

    full_library = not payload.meeting_id and not payload.meeting_ids
    evidence: list[dict] = []
    meeting_ids: list[str] = []
    metadata_query = False
    metadata_count: int | None = None
    metadata_result: dict | None = None

    if full_library:
        library = require_library(library_repository)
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
            metadata_count = int(period_data.get("meeting_count") or 0)
            meetings = period_data.get("meetings") or []
            metadata_query = True
            meeting_ids = [str(row["id"]) for row in meetings]
            titles = [str(row.get("title") or "Untitled meeting") for row in meetings]
            local_date = period_start.date().isoformat()
            answer = (
                f"There were {metadata_count} meetings recorded {period_label} "
                f"({local_date}, {timezone_name})."
            )
            if metadata_count == 0:
                answer = (
                    f"No meetings were recorded {period_label} "
                    + f"({local_date}, {timezone_name})."
                )
            if any(term in normalized_question for term in ("title", "titles", "list meetings")):
                title_list = "; ".join(titles) or "None"
                if metadata_count > len(titles):
                    title_list = f"First {len(titles)} of {metadata_count}: {title_list}"
                answer = f"{answer} Meeting titles: {title_list}."
            source_record_id = f"created_at:{period_start.isoformat()}..{period_end.isoformat()}"
            metadata_result = {
                "answer": answer,
                "citations": [
                    {
                        "evidence_id": "META-COUNT-1",
                        "meeting_id": None,
                        "title": "Meeting library metadata",
                        "start_seconds": None,
                        "quote": answer,
                        "source_type": "meeting_metadata",
                        "source_record_id": source_record_id,
                    }
                ],
                "confidence": "high",
                "abstained": False,
                "unanswered_questions": [],
                "contradictions": [],
                "unanswered_question_evidence": [],
                "contradiction_evidence": [],
                "model": "database",
                "prompt_version": "metadata-query-v1",
            }

        if not metadata_query:
            matches = library.search(account.user_id, payload.question, limit=12)
            meeting_ids = list(dict.fromkeys(str(row["meeting_id"]) for row in matches))
            if not meeting_ids:
                recent = library.list_recent_meetings(account.user_id, limit=12)
                meeting_ids = list(dict.fromkeys(str(row["id"]) for row in recent))
    elif payload.meeting_id:
        meeting_ids = [str(payload.meeting_id)]
    elif payload.meeting_ids:
        meeting_ids = list(dict.fromkeys(str(value) for value in payload.meeting_ids))

    if not meeting_ids and not metadata_query:
        raise HTTPException(status_code=422, detail={"code": "NO_RELEVANT_MEETINGS"})

    if metadata_query:
        try:
            job = assistant_repository.enqueue_full_library(
                account.user_id, meeting_ids, payload.question, None
            )
            assistant_repository.complete_metadata(
                str(job["id"]), account.user_id, metadata_result or {}
            )
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail={"code": "ASSISTANT_METADATA_RESULT_FAILED"}
            ) from exc
        return {
            "job_id": job["id"],
            "status": "succeeded",
            "created_at": job["created_at"],
            "meeting_count": metadata_count,
            "retrieval_scope": "full_library",
            "result": metadata_result,
        }

    if inference_repository is None:
        raise HTTPException(status_code=503, detail={"code": "LOCAL_INFERENCE_STORE_REQUIRED"})

    if not metadata_query:
        for index, meeting_id in enumerate(meeting_ids):
            meeting = _require_meeting(job_repository, account.user_id, meeting_id)
            evidence.extend(build_evidence(meeting, prefix=f"M{index + 1}-"))

    if not evidence:
        raise HTTPException(status_code=422, detail={"code": "MEETING_TRANSCRIPT_EMPTY"})

    selected = rank_evidence(payload.question, evidence, limit=60) or evidence[:60]
    settings = get_settings()
    model = settings.meeting_notes_model
    if payload.model and payload.model != model:
        raise HTTPException(status_code=422, detail={"code": "UNSUPPORTED_LOCAL_MODEL"})
    qa = MeetingQAService("http://local/v1", model)
    inference_request, bounded_evidence = qa.build_request(payload.question, selected, model)
    if inference_request is None:
        raise HTTPException(status_code=422, detail={"code": "MEETING_EVIDENCE_EMPTY"})

    try:
        if full_library:
            job = assistant_repository.enqueue_full_library(
                account.user_id, meeting_ids, payload.question, model
            )
        else:
            job = assistant_repository.enqueue(
                account.user_id, meeting_ids, payload.question, model
            )
        inference_job_id = inference_repository.enqueue(
            inference_request,
            operation="chat_completions",
            idempotency_key=f"meeting-assistant:{job['id']}:answer",
            priority=60,
        )
        assistant_repository.start_inference(
            str(job["id"]),
            account.user_id,
            inference_job_id,
            {
                "question": payload.question,
                "model": model,
                "evidence": bounded_evidence,
            },
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail={"code": "ASSISTANT_JOB_ENQUEUE_FAILED"}
        ) from exc

    return {
        "job_id": job["id"],
        "status": "waiting_inference",
        "created_at": job["created_at"],
        "meeting_count": metadata_count if metadata_count is not None else len(meeting_ids),
        "retrieval_scope": "full_library" if full_library else "selected_meetings",
    }


@router.post("/index", status_code=status.HTTP_202_ACCEPTED)
def enqueue_meeting_semantic_index(
    payload: MeetingIndexRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    job_repository: Annotated[JobRepository | None, Depends(get_job_repository)],
    assistant_repository: Annotated[
        MeetingAssistantJobRepository | None, Depends(get_assistant_job_repository)
    ],
) -> dict:
    """Queue owner-scoped semantic indexing for asynchronous API/Local Agent execution."""
    require_feature_enabled("meeting_assistant")
    if assistant_repository is None:
        raise HTTPException(status_code=503, detail={"code": "ASSISTANT_JOB_STORE_REQUIRED"})
    ids = [str(value) for value in payload.meeting_ids]
    for meeting_id in ids:
        _require_meeting(job_repository, account.user_id, meeting_id)
    try:
        job = assistant_repository.enqueue_index(account.user_id, ids)
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail={"code": "ASSISTANT_INDEX_ENQUEUE_FAILED"}
        ) from exc
    return {
        "job_id": job["id"],
        "status": job["status"],
        "meeting_count": len(ids),
        "operation": "index",
    }


@router.get("/jobs/{job_id}")
def get_meeting_assistant_job(
    job_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[
        MeetingAssistantJobRepository | None, Depends(get_assistant_job_repository)
    ],
    inference_repository: Annotated[
        LocalInferenceJobRepository | None, Depends(get_local_inference_repository)
    ],
) -> dict:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "ASSISTANT_JOB_STORE_REQUIRED"})
    job = repository.get(account.user_id, str(job_id))
    if job is None:
        raise HTTPException(status_code=404, detail={"code": "ASSISTANT_JOB_NOT_FOUND"})

    if job.get("status") == "waiting_inference" and job.get("operation") == "ask":
        if inference_repository is None:
            raise HTTPException(status_code=503, detail={"code": "LOCAL_INFERENCE_STORE_REQUIRED"})
        checkpoint = job.get("result") or {}
        inference_job_id = str(checkpoint.get("local_inference_job_id") or "")
        workflow_state = checkpoint.get("workflow_state") or {}
        if not inference_job_id:
            raise HTTPException(
                status_code=500,
                detail={"code": "ASSISTANT_INFERENCE_CHECKPOINT_INVALID"},
            )
        inference_job = inference_repository.get(inference_job_id)
        if inference_job is None:
            return _public_job(job)

        if inference_job.get("status") == "succeeded":
            response = (inference_job.get("result") or {}).get("response")
            if not isinstance(response, dict):
                repository.fail_from_inference(
                    str(job_id),
                    account.user_id,
                    inference_job_id,
                    "LOCAL_INFERENCE_RESPONSE_INVALID",
                )
            else:
                model = str(workflow_state.get("model") or get_settings().meeting_notes_model)
                qa = MeetingQAService("http://local/v1", model)
                try:
                    result = qa.parse_response(
                        str(workflow_state.get("question") or ""),
                        workflow_state.get("evidence") or [],
                        response,
                        model,
                    )
                    repository.complete_from_inference(
                        str(job_id), account.user_id, inference_job_id, result
                    )
                except (KeyError, TypeError, ValueError):
                    repository.fail_from_inference(
                        str(job_id),
                        account.user_id,
                        inference_job_id,
                        "ASSISTANT_RESPONSE_VALIDATION_FAILED",
                    )
        elif inference_job.get("status") in {"failed", "cancelled"}:
            repository.fail_from_inference(
                str(job_id),
                account.user_id,
                inference_job_id,
                str(inference_job.get("error_code") or "LOCAL_INFERENCE_FAILED"),
            )

        job = repository.get(account.user_id, str(job_id)) or job

    return _public_job(job)
