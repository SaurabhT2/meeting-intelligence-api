from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import Field

from app.api.dependencies import get_current_account, require_feature_enabled
from app.api.library import get_library_repository, require_library
from app.api.transcriptions import get_job_repository, require_repository
from app.core.config import get_settings
from app.jobs.assistant_job_repository import MeetingAssistantJobRepository, TransitionRejected
from app.jobs.commitment_repository import CommitmentRepository
from app.jobs.executive_memory_repository import ExecutiveMemoryRepository
from app.jobs.library_repository import LibraryRepository
from app.jobs.local_inference_repository import LocalInferenceJobRepository
from app.jobs.repository import JobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.common import APIModel
from app.schemas.meeting_assistant_job import MeetingAssistantJobRequest
from app.services.ask_intent_planner import (
    compose_intent_results,
    is_deterministic_request_fully_covered,
    plan_ask_intents,
    unavailable_semantic_result,
)
from app.services.ask_semantic_planner import (
    build_intent_planning_request,
    parse_intent_plan_response,
)
from app.services.meeting_embeddings import (
    configured_embedding_model,
    prepare_embedding_inputs,
    validate_embedding_response,
)
from app.services.meeting_qa import MeetingQAService, build_evidence, rank_evidence
from app.services.meeting_query_intents import (
    append_open_todos,
    append_overdue_todos,
    build_meeting_count_result,
    extract_assignee_filter,
    parse_meeting_count_period,
)

router = APIRouter(tags=["meeting-assistant-jobs"])


def _usable_timezone(name: Any) -> str | None:
    if not isinstance(name, str) or not name.strip():
        return None
    try:
        ZoneInfo(name.strip())
    except Exception:
        return None
    return name.strip()


def _resolve_owner_timezone(library: LibraryRepository | None, owner_id: str) -> str:
    """Resolve the owner's timezone once, falling back to the configured default.

    An unknown or invalid zone never silently becomes a different person's day boundary:
    the chain is owner preference, then ``ask_default_timezone``, then UTC.
    """
    stored: Any = None
    if library is not None:
        try:
            stored = library.get_owner_timezone(owner_id)
        except Exception:
            stored = None
    return (
        _usable_timezone(stored)
        or _usable_timezone(getattr(get_settings(), "ask_default_timezone", None))
        or "UTC"
    )


def _state_timezone(workflow_state: dict, library: LibraryRepository | None, owner_id: str) -> str:
    """Return the timezone fixed at job creation; resolve now only for older checkpoints."""
    return _usable_timezone(workflow_state.get("timezone")) or _resolve_owner_timezone(
        library, owner_id
    )


@dataclass(frozen=True)
class ScopeResolution:
    """An intent's meeting boundary plus how much of the library it actually covers."""

    meeting_ids: list[str] | None  # None means the whole library
    meetings_in_scope: int | None  # exact count when known
    truncated: bool = False  # the ID list was capped below the exact count


def _resolve_intent_scope(
    owner_id: str,
    intent: dict,
    full_library: bool,
    selected_meeting_ids: list[str],
    library: LibraryRepository | None,
    timezone_name: str,
) -> ScopeResolution:
    """Resolve an intent's meeting boundary; selected meetings remain an outer restriction."""
    scope = intent.get("scope") if isinstance(intent.get("scope"), dict) else {}
    kind = scope.get("kind", "unspecified")
    selected = list(dict.fromkeys(str(value) for value in selected_meeting_ids))
    if kind in {"relative_day", "date_range"}:
        if library is None:
            raise RuntimeError("ASK_SCOPE_LIBRARY_REQUIRED")
        zone = ZoneInfo(timezone_name)
        today = datetime.now(zone).date()
        relative_day = scope.get("relative_day")
        if kind == "date_range":
            start_date = datetime.fromisoformat(str(scope["start_date"])).date()
            end_date = datetime.fromisoformat(str(scope["end_date"])).date()
        elif relative_day == "today":
            start_date, end_date = today, today
        elif relative_day == "yesterday":
            start_date = end_date = today - timedelta(days=1)
        elif relative_day == "this_week":
            start_date = today - timedelta(days=today.weekday())
            end_date = start_date + timedelta(days=6)
        elif relative_day == "last_week":
            end_date = today - timedelta(days=today.weekday()) - timedelta(days=1)
            start_date = end_date - timedelta(days=6)
        elif relative_day == "this_month":
            start_date = today.replace(day=1)
            next_month = (start_date.replace(day=28) + timedelta(days=4)).replace(day=1)
            end_date = next_month - timedelta(days=1)
        elif relative_day == "last_month":
            this_month = today.replace(day=1)
            end_date = this_month - timedelta(days=1)
            start_date = end_date.replace(day=1)
        else:
            raise ValueError("Unsupported relative date scope")
        period_start = datetime.combine(start_date, datetime.min.time(), tzinfo=zone)
        period_end = datetime.combine(
            end_date + timedelta(days=1), datetime.min.time(), tzinfo=zone
        )
        rows = library.get_meetings_between(owner_id, period_start, period_end, limit=1000)
        in_period = list(
            dict.fromkeys(str(row["id"]) for row in rows.get("meetings") or [] if row.get("id"))
        )
        truncated = bool(rows.get("truncated"))
        if full_library:
            exact = rows.get("meeting_count")
            return ScopeResolution(
                in_period, int(exact) if exact is not None else len(in_period), truncated
            )
        selected_set = set(selected)
        inside = [meeting_id for meeting_id in in_period if meeting_id in selected_set]
        return ScopeResolution(inside, len(inside), truncated)
    if kind == "selected_meetings" or not full_library:
        return ScopeResolution(selected, len(selected))
    if kind in {"all_time", "unspecified"}:
        return ScopeResolution(None, None)
    raise ValueError("Unsupported intent scope")


def _meeting_ids_for_intent_scope(
    owner_id: str,
    intent: dict,
    full_library: bool,
    selected_meeting_ids: list[str],
    library: LibraryRepository | None,
    timezone_name: str,
) -> list[str] | None:
    """Resolve an intent's meeting boundary; selected meetings remain an outer restriction."""
    return _resolve_intent_scope(
        owner_id, intent, full_library, selected_meeting_ids, library, timezone_name
    ).meeting_ids


_SCOPE_ERROR_TEXT = {
    "unsupported_relative_period": "that time period isn't one I can filter by yet",
    "missing_relative_period": "the time period was unclear",
    "invalid_date": "a date wasn't in a valid format",
    "invalid_calendar_date": "a date doesn't exist on the calendar",
    "incomplete_date_range": "the date range was missing a start or end",
    "reversed_date_range": "the date range ended before it started",
    "scope_resolution_failed": "I couldn't determine which meetings this covers",
}


def _unavailable_scope_fragment(intent: dict, reason: str) -> dict:
    """An isolated result for one intent whose scope could not be resolved.

    The intent is not searched at all: an unresolved scope must never widen into the whole
    library. Other intents in the same question are unaffected.
    """
    label = intent.get("label") or intent.get("id") or "This part"
    detail = _SCOPE_ERROR_TEXT.get(reason, "the scope was unclear")
    return {
        "answer": (
            f"{label}: I didn't search for this because {detail}. "
            "Try a specific date range, for example 'between 1 and 14 December'."
        ),
        "citations": [],
        "status": "unavailable",
    }


_MEETING_LIST_DISPLAY_LIMIT = 20


def _meeting_list_fragment(
    intent_id: str, rows: list[dict], total: int, period_label: str, truncated: bool
) -> dict:
    """Deterministic meeting list from library metadata, with a citation per meeting."""
    shown = rows[:_MEETING_LIST_DISPLAY_LIMIT]
    if total == 0:
        answer = f"You have no meetings recorded {period_label}."
    else:
        lines = [
            f"{index}. {row.get('title') or 'Untitled meeting'}"
            for index, row in enumerate(shown, 1)
        ]
        header = f"You have {total} meeting{'s' if total != 1 else ''} recorded {period_label}:"
        answer = header + "\n" + "\n".join(lines)
        hidden = total - len(shown)
        if hidden > 0:
            answer += f"\n…and {hidden} more."
        if truncated:
            answer += "\nThis window is very large, so the list covers only the newest meetings."
    citations = [
        {
            "evidence_id": f"META-LIST-{intent_id}-{index}",
            "meeting_id": str(row["id"]),
            "title": str(row.get("title") or "Untitled meeting"),
            "start_seconds": None,
            "quote": str(row.get("title") or "Untitled meeting"),
            "source_type": "meeting_metadata",
            "source_record_id": str(row["id"]),
        }
        for index, row in enumerate(shown, 1)
    ]
    return {
        "answer": answer,
        "citations": citations,
        "confidence": "high",
        "abstained": False,
        "status": "completed",
    }


def _merge_scope_outcomes(
    base: Any,
    scope_failures: dict[str, str],
    semantic_intents: list[dict],
    scope_coverage: dict[str, dict],
) -> dict:
    """Fold per-intent scope failures and coverage into the checkpointed deterministic result."""
    merged = dict(base) if isinstance(base, dict) else {}
    by_intent = dict(merged.get("by_intent") or {})
    labels = {str(item.get("id") or ""): item for item in semantic_intents}
    for intent_id, reason in scope_failures.items():
        by_intent[intent_id] = _unavailable_scope_fragment(labels.get(intent_id, {}), reason)
    if by_intent:
        merged["by_intent"] = by_intent
    coverage = {**(merged.get("scope_coverage") or {}), **scope_coverage}
    if coverage:
        merged["scope_coverage"] = coverage
    return merged


def _evidence_key(item: dict) -> tuple[str, str]:
    return (
        str(item.get("meeting_id") or ""),
        " ".join(str(item.get("text") or "").casefold().split()),
    )


def _dedupe_union(
    selected_by_id: dict[str, dict], intent_evidence: dict[str, list[str]]
) -> tuple[list[dict], dict[str, list[str]]]:
    """Collapse the same passage retrieved for several intents into one evidence record.

    Evidence IDs are prefixed per intent, so identical text would otherwise occupy several
    slots of the shared 60-item, 48,000-character budget. Every intent keeps the right to
    cite the shared record: its allowlist is remapped onto the surviving ID.
    """
    canonical: dict[tuple[str, str], str] = {}
    alias: dict[str, str] = {}
    for evidence_id, item in selected_by_id.items():
        key = _evidence_key(item)
        if not key[1]:
            continue
        if key in canonical:
            alias[evidence_id] = canonical[key]
        else:
            canonical[key] = evidence_id
    union = [item for evidence_id, item in selected_by_id.items() if evidence_id not in alias]
    remapped = {
        intent_id: list(dict.fromkeys(alias.get(value, value) for value in values))
        for intent_id, values in intent_evidence.items()
    }
    return union, remapped


def _memory_evidence_for_question(
    owner_id: str,
    question: str,
    memory: ExecutiveMemoryRepository,
    commitments: CommitmentRepository,
) -> tuple[list[dict], list[dict]]:
    """Retrieve owner-scoped memory once, then expand a bounded entity neighborhood."""
    collections = {
        "entities": {},
        "aliases": {},
        "observations": {},
        "decisions": {},
        "timeline": {},
        "relationships": {},
    }
    found = memory.search_memory(owner_id, question, limit=12)
    entity_ids: list[str] = []
    for name in collections:
        for row in found.get(name, []):
            if name == "decisions" and row.get("status") not in {
                None,
                "proposed",
                "accepted",
                "implemented",
            }:
                continue
            collections[name].setdefault(str(row.get("id")), row)
    for row in found.get("entities", []):
        entity_ids.append(str(row.get("id")))
    for row in found.get("aliases", []):
        entity = row.get("entity") or {}
        if entity.get("id"):
            entity_ids.append(str(entity["id"]))

    commitment_rows = {
        str(row.get("id")): row
        for row in commitments.search_commitments(owner_id, question, limit=12)
    }
    related_entity_ids: list[str] = []
    expanded_records: set[tuple[str, str]] = set()
    for entity_id in list(dict.fromkeys(entity_ids))[:2]:
        context = memory.get_entity_context(owner_id, entity_id, limit=20)
        if not context:
            continue
        entity = context.get("entity")
        if entity:
            entity_record_id = str(entity.get("id"))
            collections["entities"].setdefault(entity_record_id, entity)
            expanded_records.add(("entities", entity_record_id))
        for name, key in (
            ("aliases", "aliases"),
            ("observations", "observations"),
            ("decisions", "decisions"),
        ):
            for row in context.get(key, []):
                if name == "decisions" and row.get("status") not in {
                    "proposed",
                    "accepted",
                    "implemented",
                }:
                    continue
                record_id = str(row.get("id"))
                collections[name].setdefault(record_id, row)
                expanded_records.add((name, record_id))
        for row in context.get("recent_interactions", []):
            record_id = str(row.get("id"))
            collections["timeline"].setdefault(record_id, row)
            expanded_records.add(("timeline", record_id))
        for row in context.get("relationships", []):
            record_id = str(row.get("id"))
            collections["relationships"].setdefault(record_id, row)
            expanded_records.add(("relationships", record_id))
            source_id = str(row.get("source_entity_id") or "")
            target_id = str(row.get("target_entity_id") or "")
            related_id = target_id if source_id == entity_id else source_id
            if related_id and related_id != entity_id:
                related_entity_ids.append(related_id)

    # Follow only one bounded relationship hop to avoid an unbounded graph walk.
    for related_id in list(dict.fromkeys(related_entity_ids))[:1]:
        context = memory.get_entity_context(owner_id, related_id, limit=12)
        if not context:
            continue
        entity = context.get("entity")
        if entity:
            entity_record_id = str(entity.get("id"))
            collections["entities"].setdefault(entity_record_id, entity)
            expanded_records.add(("entities", entity_record_id))
        for name, key in (
            ("aliases", "aliases"),
            ("observations", "observations"),
            ("decisions", "decisions"),
        ):
            for row in context.get(key, []):
                if name == "decisions" and row.get("status") not in {
                    "proposed",
                    "accepted",
                    "implemented",
                }:
                    continue
                record_id = str(row.get("id"))
                collections[name].setdefault(record_id, row)
                expanded_records.add((name, record_id))
        for row in context.get("recent_interactions", []):
            record_id = str(row.get("id"))
            collections["timeline"].setdefault(record_id, row)
            expanded_records.add(("timeline", record_id))

    evidence: list[dict] = []
    for name, rows in collections.items():
        for row in rows.values():
            if name == "entities":
                entity_type = row.get("entity_type") or "entity"
                text = f"{entity_type}: {row.get('canonical_name') or 'Unnamed entity'}"
                source_type = "memory_entity"
            elif name == "aliases":
                entity = row.get("entity") or {}
                canonical_name = entity.get("canonical_name") or "a known entity"
                text = f"Alias {row.get('alias')} refers to {canonical_name}."
                source_type = "memory_alias"
            elif name == "observations":
                text = str(row.get("content") or "")
                source_type = "memory_observation"
            elif name == "decisions":
                text = str(row.get("decision_text") or "")
                source_type = "memory_decision"
            elif name == "timeline":
                text = str(row.get("summary") or "")
                source_type = "interaction_timeline"
            else:
                text = (
                    f"Entity relationship: {row.get('source_entity_id')} "
                    f"{row.get('relationship_type') or 'related_to'} "
                    f"{row.get('target_entity_id')}."
                )
                source_type = "memory_relationship"
            if not text.strip():
                continue
            evidence.append(
                {
                    "evidence_id": f"P4-{name}-{row.get('id')}",
                    "meeting_id": row.get("source_meeting_id") or row.get("meeting_id"),
                    "source_type": source_type,
                    "source_record_id": row.get("id"),
                    "entity_expanded": (name, str(row.get("id"))) in expanded_records,
                    "title": (
                        "Decision · "
                        f"{row.get('title') or 'Untitled'} · "
                        f"{row.get('status') or 'unknown'}"
                        if name == "decisions"
                        else f"Executive memory · {name[:-1] if name.endswith('s') else name}"
                    ),
                    "start_seconds": row.get("evidence_start_seconds"),
                    "text": text,
                }
            )

    for row in commitment_rows.values():
        text = str(row.get("text") or "")
        due_date = row.get("due_date") or "date not set"
        if text.strip():
            evidence.append(
                {
                    "evidence_id": f"P4-commitment-{row.get('id')}",
                    "meeting_id": row.get("meeting_id"),
                    "source_type": "commitment",
                    "source_record_id": row.get("id"),
                    "title": f"Confirmed open commitment · due {due_date}",
                    "start_seconds": row.get("evidence_start_seconds"),
                    "text": text,
                }
            )
    return evidence, list(commitment_rows.values())


def _fuse_ask_evidence(
    question: str,
    lexical: list[dict],
    semantic: list[dict],
    memory: list[dict],
    limit: int = 60,
) -> list[dict]:
    """Reciprocal-rank fusion with duplicate suppression and source diversity."""
    rankings = [
        rank_evidence(question, lexical, limit=120),
        semantic[:120],
        rank_evidence(question, memory, limit=100),
        [item for item in memory if item.get("entity_expanded")][:60],
    ]
    merged: dict[str, dict] = {}
    canonical: dict[tuple, str] = {}
    scores: dict[str, float] = {}
    first_seen: dict[str, int] = {}
    sequence = 0
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            evidence_id = str(item.get("evidence_id") or "")
            text = " ".join(str(item.get("text") or "").casefold().split())
            if not evidence_id or not text:
                continue
            source_type = str(item.get("source_type") or "transcript")
            meeting_id = str(item.get("meeting_id") or "")
            # Every user-facing citation must resolve to a real meeting so the
            # web client can navigate to its transcript/audio and save the answer.
            if not meeting_id:
                continue
            dedupe_key = (
                ("meeting", meeting_id, text)
                if meeting_id
                else (source_type, str(item.get("source_record_id") or evidence_id))
            )
            key = canonical.get(dedupe_key)
            if key is None:
                key = evidence_id
                canonical[dedupe_key] = key
                merged[key] = dict(item)
                first_seen[key] = sequence
                sequence += 1
            else:
                for field in (
                    "title",
                    "start_seconds",
                    "end_seconds",
                ):
                    if item.get(field) is not None:
                        merged[key][field] = item[field]
            scores[key] = scores.get(key, 0.0) + 1.0 / (60 + rank)
    ordered = sorted(merged, key=lambda key: (-scores[key], first_seen[key]))
    selected: list[dict] = []
    per_meeting: dict[str, int] = {}
    for key in ordered:
        item = merged[key]
        meeting_id = str(item.get("meeting_id") or "")
        if meeting_id and per_meeting.get(meeting_id, 0) >= 12:
            continue
        selected.append(item)
        if meeting_id:
            per_meeting[meeting_id] = per_meeting.get(meeting_id, 0) + 1
        if len(selected) >= limit:
            break
    return selected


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
    meeting_ids: list[str] = []
    metadata_query = False
    metadata_count: int | None = None
    metadata_result: dict | None = None
    intent_plan = plan_ask_intents(payload.question)
    requested_assignee = extract_assignee_filter(payload.question)
    # An explicit meeting selection is an outer, authoritative scope. Within that
    # scope, an assignee-filtered action list can be served from the commitments
    # repository without semantic inference. Keep owner-wide qualified requests
    # on the grounded path because they may refer to an unbounded meeting subset.
    if requested_assignee and (payload.meeting_id or payload.meeting_ids):
        for intent in intent_plan:
            if intent.get("type", intent.get("id")) == "open_todos":
                intent["execution"] = "deterministic_commitments"
    deterministic_result: dict | None = None
    # Resolved once and stored in the workflow checkpoint, so every later stage computes
    # "today", "last week" and overdue dates in the same zone.
    owner_timezone = _resolve_owner_timezone(library_repository, account.user_id)

    if full_library:
        library = require_library(library_repository)
        timezone_name = owner_timezone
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
            metadata_result = build_meeting_count_result(
                payload.question,
                metadata_count,
                meetings,
                period_start,
                period_end,
                timezone_name,
                period_label,
            )

        if not metadata_query:
            intent_plan = [
                {
                    **item,
                    "execution": (
                        "grounded_semantic"
                        if item.get("type", item.get("id")) == "meeting_count"
                        else item.get("execution")
                    ),
                }
                for item in intent_plan
            ]
            matches = library.search(account.user_id, payload.question, limit=12)
            meeting_ids = list(dict.fromkeys(str(row["meeting_id"]) for row in matches))
            if not meeting_ids:
                recent = library.list_recent_meetings(account.user_id, limit=12)
                meeting_ids = list(dict.fromkeys(str(row["id"]) for row in recent))
    elif payload.meeting_id:
        meeting_ids = [str(payload.meeting_id)]
    elif payload.meeting_ids:
        meeting_ids = list(dict.fromkeys(str(value) for value in payload.meeting_ids))

    if not meeting_ids and not metadata_query and not full_library:
        raise HTTPException(status_code=422, detail={"code": "NO_RELEVANT_MEETINGS"})

    if not full_library and not metadata_query:
        for meeting_id in meeting_ids:
            _require_meeting(job_repository, account.user_id, meeting_id)

    if not full_library and any(
        item.get("type", item.get("id")) == "meeting_count" for item in intent_plan
    ):
        metadata_count = len(meeting_ids)
        metadata_query = True
        answer = f"There are {metadata_count} meetings in the selected scope."
        metadata_result = {
            "answer": answer,
            "citations": [
                {
                    "evidence_id": "META-SELECTED-COUNT",
                    "meeting_id": None,
                    "title": "Selected meeting metadata",
                    "start_seconds": None,
                    "quote": answer,
                    "source_type": "meeting_metadata",
                    "source_record_id": "selected_meeting_ids",
                }
            ],
            "confidence": "high",
            "abstained": False,
            "model": "database",
            "prompt_version": "selected-metadata-v1",
        }
        deterministic_result = metadata_result

    # Preserve the zero-inference path when the deterministic classifier fully
    # covers the request. Any semantic intent still goes through LLM planning.
    deterministic_only = all(
        item.get("execution") != "grounded_semantic" for item in intent_plan
    ) and is_deterministic_request_fully_covered(payload.question)
    # Only unqualified to-do requests use the owner-wide commitment listing. A request that
    # names an entity or topic is planned as grounded retrieval (see execution_for_intent).
    open_todo_requested = any(
        item.get("type", item.get("id")) == "open_todos"
        and item.get("execution") == "deterministic_commitments"
        for item in intent_plan
    )
    overdue_todo_requested = any(
        item.get("type", item.get("id")) == "overdue_todos"
        and item.get("execution") == "deterministic_commitments"
        for item in intent_plan
    )
    if open_todo_requested or overdue_todo_requested:
        deterministic_result = metadata_result or {
            "answer": "",
            "citations": [],
            "confidence": "high",
            "abstained": False,
            "unanswered_questions": [],
            "contradictions": [],
        }
        settings = get_settings()
        commitment_store = None
        if settings.supabase_url and settings.supabase_service_role_key:
            try:
                commitment_store = CommitmentRepository(
                    settings.supabase_url, settings.supabase_service_role_key
                )
            except Exception:
                commitment_store = None

        if open_todo_requested:
            try:
                if commitment_store is None:
                    raise RuntimeError("COMMITMENT_STORE_UNAVAILABLE")
                if full_library:
                    open_items = (
                        commitment_store.list_open_commitments(
                            account.user_id, limit=50, include_suggested=True
                        )
                        if requested_assignee
                        else commitment_store.list_open_commitments(account.user_id, limit=50)
                    )
                else:
                    open_items = (
                        commitment_store.list_for_meetings(
                            account.user_id, meeting_ids, limit=50, include_suggested=True
                        )
                        if requested_assignee
                        else commitment_store.list_for_meetings(
                            account.user_id, meeting_ids, limit=50
                        )
                    )
                if requested_assignee:
                    normalized_assignee = requested_assignee.casefold()
                    open_items = [
                        item
                        for item in open_items
                        if str(item.get("assignee") or item.get("owner") or "").strip().casefold()
                        == normalized_assignee
                    ]
                deterministic_result = append_open_todos(deterministic_result, open_items)
            except Exception:
                deterministic_result = append_open_todos(
                    deterministic_result, [], retrieval_error=True
                )

        if overdue_todo_requested:
            try:
                if commitment_store is None:
                    raise RuntimeError("COMMITMENT_STORE_UNAVAILABLE")
                timezone_name = owner_timezone
                as_of_date = datetime.now(ZoneInfo(timezone_name)).date().isoformat()
                overdue_items = (
                    commitment_store.list_overdue_commitments(account.user_id, as_of_date, limit=50)
                    if full_library
                    else commitment_store.list_overdue_for_meetings(
                        account.user_id, meeting_ids, as_of_date, limit=50
                    )
                )
                deterministic_result = append_overdue_todos(deterministic_result, overdue_items)
            except Exception:
                deterministic_result = append_overdue_todos(
                    deterministic_result, [], retrieval_error=True
                )

    if metadata_query and deterministic_result is None:
        deterministic_result = metadata_result

    if deterministic_only:
        try:
            if full_library:
                job = assistant_repository.enqueue_full_library(
                    account.user_id, meeting_ids, payload.question, None
                )
            else:
                job = assistant_repository.enqueue(
                    account.user_id, meeting_ids, payload.question, None
                )
            completed_result = (
                deterministic_result
                or metadata_result
                or {
                    "answer": "No deterministic result was available for this question.",
                    "citations": [],
                    "confidence": "low",
                    "abstained": True,
                }
            )
            assistant_repository.complete_metadata(
                str(job["id"]), account.user_id, completed_result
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
            "retrieval_scope": "full_library" if full_library else "selected_meetings",
            "result": completed_result,
        }

    if inference_repository is None:
        raise HTTPException(status_code=503, detail={"code": "LOCAL_INFERENCE_STORE_REQUIRED"})

    settings = get_settings()
    model = settings.meeting_notes_model
    embedding_model = configured_embedding_model(settings)
    if payload.model and payload.model != model:
        raise HTTPException(status_code=422, detail={"code": "UNSUPPORTED_LOCAL_MODEL"})

    # First inference stage: decompose the complete request through the Local Agent.
    # The API then embeds each semantic intent independently before grounded retrieval.
    semantic_intents = [
        item for item in intent_plan if item.get("execution") == "grounded_semantic"
    ]
    if not semantic_intents:
        semantic_intents = [
            {
                "id": "general_question",
                "label": "General meeting intelligence question",
                "query": payload.question,
                "execution": "grounded_semantic",
            }
        ]
    planning_request = build_intent_planning_request(payload.question, model)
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
            planning_request,
            owner_id=account.user_id,
            operation="chat_completions",
            idempotency_key=f"meeting-assistant:{job['id']}:intent-planning",
            priority=75,
        )
        assistant_repository.start_inference(
            str(job["id"]),
            account.user_id,
            inference_job_id,
            {
                "stage": "intent_planning",
                "question": payload.question,
                "intent_plan": intent_plan,
                "deterministic_result": deterministic_result,
                "meeting_count": metadata_count,
                "model": model,
                "embedding_model": embedding_model,
                "scope": "full_library" if full_library else "selected_meetings",
                "meeting_ids": meeting_ids,
                "timezone": owner_timezone,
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
        "retrieval_stage": "intent_planning",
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


def _advance_ask_job_once(
    account: Any,
    job: dict,
    job_id: UUID,
    repository: MeetingAssistantJobRepository,
    inference_repository: LocalInferenceJobRepository | None,
    job_repository: JobRepository | None,
    library_repository: LibraryRepository | None,
) -> dict:
    """Advance one Ask job by at most one workflow transition and return its latest state.

    ``account`` only needs a ``user_id`` so the same code serves a client poll and the
    server-side advancer.
    """
    if job.get("status") == "waiting_inference" and job.get("operation") == "ask":
        if inference_repository is None:
            raise HTTPException(status_code=503, detail={"code": "LOCAL_INFERENCE_STORE_REQUIRED"})
        checkpoint = job.get("result") or {}
        inference_job_id = str(checkpoint.get("local_inference_job_id") or "")
        workflow_state = checkpoint.get("workflow_state") or {}
        stage = str(workflow_state.get("stage") or "answer_generation")
        if not inference_job_id:
            raise HTTPException(
                status_code=500,
                detail={"code": "ASSISTANT_INFERENCE_CHECKPOINT_INVALID"},
            )
        inference_job = inference_repository.get(inference_job_id)
        if inference_job is None:
            return job

        if inference_job.get("status") == "succeeded":
            response = (inference_job.get("result") or {}).get("response")
            if not isinstance(response, dict):
                repository.fail_from_inference(
                    str(job_id),
                    account.user_id,
                    inference_job_id,
                    "LOCAL_INFERENCE_RESPONSE_INVALID",
                )
            elif stage == "intent_planning":
                try:
                    planned = parse_intent_plan_response(
                        response, str(workflow_state.get("question") or "")
                    )
                    intent_plan = planned["intents"]
                    question = str(workflow_state.get("question") or "")
                    full_library = workflow_state.get("scope") == "full_library"
                    scoped_ids = workflow_state.get("meeting_ids") or []
                    deterministic_result = (
                        workflow_state.get("deterministic_result")
                        if isinstance(workflow_state.get("deterministic_result"), dict)
                        else {}
                    )
                    meeting_count = workflow_state.get("meeting_count")
                    deterministic_by_intent: dict[str, dict] = {}
                    deterministic_errors: dict[str, str] = {}
                    library = require_library(library_repository) if full_library else None
                    timezone_name = _state_timezone(
                        workflow_state, library_repository, account.user_id
                    )
                    zone = ZoneInfo(timezone_name)
                    now_date = datetime.now(zone).date()

                    def intent_period(intent: dict) -> tuple[datetime, datetime, str]:
                        scope = intent.get("scope") or {}
                        kind = scope.get("kind")
                        if kind == "relative_day":
                            relative_day = scope.get("relative_day")
                            if relative_day == "today":
                                start_date, end_date = now_date, now_date + timedelta(days=1)
                            elif relative_day == "yesterday":
                                start_date = now_date - timedelta(days=1)
                                end_date = now_date
                            elif relative_day == "this_week":
                                start_date = now_date - timedelta(days=now_date.weekday())
                                end_date = start_date + timedelta(days=7)
                            elif relative_day == "last_week":
                                end_date = now_date - timedelta(days=now_date.weekday())
                                start_date = end_date - timedelta(days=7)
                            elif relative_day == "this_month":
                                start_date = now_date.replace(day=1)
                                end_date = (
                                    start_date.replace(year=start_date.year + 1, month=1)
                                    if start_date.month == 12
                                    else start_date.replace(month=start_date.month + 1)
                                )
                            elif relative_day == "last_month":
                                end_date = now_date.replace(day=1)
                                start_date = (
                                    end_date.replace(year=end_date.year - 1, month=12)
                                    if end_date.month == 1
                                    else end_date.replace(month=end_date.month - 1)
                                )
                            else:
                                raise ValueError("Unsupported relative date scope")
                            label = str(relative_day).replace("_", " ")
                        elif kind == "date_range":
                            start_date = datetime.fromisoformat(str(scope["start_date"])).date()
                            end_date = datetime.fromisoformat(
                                str(scope["end_date"])
                            ).date() + timedelta(days=1)
                            label = "in the requested date range"
                        elif kind in {"all_time", "unspecified"}:
                            start_date = datetime(1970, 1, 1).date()
                            end_date = datetime(2100, 1, 1).date()
                            label = "across your library"
                        else:
                            raise ValueError("Unsupported intent scope")
                        return (
                            datetime.combine(start_date, datetime.min.time(), tzinfo=zone),
                            datetime.combine(end_date, datetime.min.time(), tzinfo=zone),
                            label,
                        )

                    # An intent whose scope the planner could not express is reported on its
                    # own and is never searched, so it cannot widen to the whole library or
                    # fail the other intents in the same question.
                    for intent in intent_plan:
                        scope_error = intent.get("scope_error")
                        if scope_error:
                            intent["execution"] = "scope_unresolved"
                            deterministic_by_intent[str(intent.get("id") or "")] = (
                                _unavailable_scope_fragment(intent, str(scope_error))
                            )

                    for intent in intent_plan:
                        intent_id = str(intent.get("id") or "")
                        intent_type = intent.get("type", intent.get("id"))
                        if (
                            intent_type == "meeting_count"
                            and intent.get("execution") == "deterministic_metadata"
                        ):
                            try:
                                scope_kind = (intent.get("scope") or {}).get("kind")
                                if full_library or scope_kind in {"relative_day", "date_range"}:
                                    scope_library = library or require_library(library_repository)
                                    period_start, period_end, period_label = intent_period(intent)
                                    period_data = scope_library.get_meetings_between(
                                        account.user_id, period_start, period_end, limit=1000
                                    )
                                    period_ids = {
                                        str(row["id"])
                                        for row in period_data.get("meetings") or []
                                        if row.get("id")
                                    }
                                    count = (
                                        int(period_data.get("meeting_count") or 0)
                                        if full_library
                                        else sum(1 for value in scoped_ids if value in period_ids)
                                    )
                                    source_record_id = (
                                        f"created_at:{period_start.isoformat()}.."
                                        f"{period_end.isoformat()}"
                                    )
                                else:
                                    count = len(scoped_ids)
                                    period_label = "in the selected meetings"
                                    source_record_id = "selected_meeting_ids"
                                answer = f"You have {count} meetings recorded {period_label}."
                                deterministic_by_intent[intent_id] = {
                                    "answer": answer,
                                    "citations": [
                                        {
                                            "evidence_id": f"META-COUNT-{intent_id}",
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
                                    "model": "database",
                                    "prompt_version": "semantic-metadata-v2",
                                }
                                meeting_count = count
                            except Exception as exc:
                                deterministic_errors[intent_id] = str(exc)
                                deterministic_by_intent[intent_id] = {
                                    "answer": (
                                        f"{intent.get('label') or 'Meeting count'}: "
                                        "unavailable for this scope."
                                    ),
                                    "citations": [],
                                    "status": "unavailable",
                                }

                    for intent in intent_plan:
                        intent_id = str(intent.get("id") or "")
                        if (
                            intent.get("type", intent.get("id")) != "meeting_list"
                            or intent.get("execution") != "deterministic_metadata"
                        ):
                            continue
                        try:
                            scope_library = library or require_library(library_repository)
                            period_start, period_end, period_label = intent_period(intent)
                            period_data = scope_library.get_meetings_between(
                                account.user_id, period_start, period_end, limit=1000
                            )
                            rows = [
                                row for row in period_data.get("meetings") or [] if row.get("id")
                            ]
                            if full_library:
                                total = int(period_data.get("meeting_count") or len(rows))
                            else:
                                selected_set = set(scoped_ids)
                                rows = [row for row in rows if str(row["id"]) in selected_set]
                                total = len(rows)
                            # Newest first reads naturally for "my meetings last week".
                            rows = list(reversed(rows))
                            deterministic_by_intent[intent_id] = _meeting_list_fragment(
                                intent_id,
                                rows,
                                total,
                                period_label,
                                bool(period_data.get("truncated")),
                            )
                        except Exception as exc:
                            deterministic_errors[intent_id] = str(exc)
                            deterministic_by_intent[intent_id] = {
                                "answer": (
                                    f"{intent.get('label') or 'Meeting list'}: "
                                    "unavailable for this scope."
                                ),
                                "citations": [],
                                "status": "unavailable",
                            }

                    todo_intents = [
                        item
                        for item in intent_plan
                        if item.get("type", item.get("id")) in {"open_todos", "overdue_todos"}
                        and item.get("execution") == "deterministic_commitments"
                    ]
                    if todo_intents:
                        settings = get_settings()
                        commitment_store = (
                            CommitmentRepository(
                                settings.supabase_url,
                                settings.supabase_service_role_key,
                            )
                            if settings.supabase_url and settings.supabase_service_role_key
                            else None
                        )
                        for intent in todo_intents:
                            intent_id = str(intent.get("id") or "")
                            intent_type = intent.get("type", intent.get("id"))
                            try:
                                if commitment_store is None:
                                    raise RuntimeError("COMMITMENT_STORE_UNAVAILABLE")
                                scope_kind = (intent.get("scope") or {}).get("kind")
                                intent_meeting_ids = list(scoped_ids)
                                if scope_kind in {"relative_day", "date_range"}:
                                    scope_library = library or require_library(library_repository)
                                    period_start, period_end, _ = intent_period(intent)
                                    period_data = scope_library.get_meetings_between(
                                        account.user_id, period_start, period_end, limit=1000
                                    )
                                    period_meeting_ids = {
                                        str(row["id"])
                                        for row in period_data.get("meetings") or []
                                        if row.get("id")
                                    }
                                    intent_meeting_ids = (
                                        sorted(period_meeting_ids)
                                        if full_library
                                        else [
                                            value
                                            for value in scoped_ids
                                            if value in period_meeting_ids
                                        ]
                                    )
                                if intent_type == "open_todos":
                                    items = (
                                        commitment_store.list_open_commitments(
                                            account.user_id, limit=50
                                        )
                                        if full_library
                                        and scope_kind in {"all_time", "unspecified"}
                                        else commitment_store.list_for_meetings(
                                            account.user_id, intent_meeting_ids, limit=50
                                        )
                                    )
                                    fragment = append_open_todos(
                                        {
                                            "answer": "",
                                            "citations": [],
                                            "confidence": "high",
                                            "abstained": False,
                                        },
                                        items,
                                    )
                                    fragment["status"] = (
                                        "unavailable"
                                        if fragment.get("todo_retrieval_status") == "unavailable"
                                        else "completed"
                                    )
                                else:
                                    as_of_date = now_date.isoformat()
                                    items = (
                                        commitment_store.list_overdue_commitments(
                                            account.user_id, as_of_date, limit=50
                                        )
                                        if full_library
                                        and scope_kind in {"all_time", "unspecified"}
                                        else commitment_store.list_overdue_for_meetings(
                                            account.user_id,
                                            intent_meeting_ids,
                                            as_of_date,
                                            limit=50,
                                        )
                                    )
                                    fragment = append_overdue_todos(
                                        {
                                            "answer": "",
                                            "citations": [],
                                            "confidence": "high",
                                            "abstained": False,
                                        },
                                        items,
                                    )
                                    fragment["status"] = (
                                        "unavailable"
                                        if fragment.get("overdue_todo_retrieval_status")
                                        == "unavailable"
                                        else "completed"
                                    )
                                deterministic_by_intent[intent_id] = fragment
                            except Exception as exc:
                                deterministic_errors[intent_id] = str(exc)
                                deterministic_by_intent[intent_id] = {
                                    "answer": (
                                        f"{intent.get('label') or intent_type}: "
                                        "retrieval is currently unavailable."
                                    ),
                                    "citations": [],
                                    "status": "unavailable",
                                }

                    deterministic_result = {
                        "by_intent": deterministic_by_intent,
                        "errors": deterministic_errors,
                        "clarifications": planned.get("clarifications") or [],
                    }
                    semantic_intents = [
                        item for item in intent_plan if item.get("execution") == "grounded_semantic"
                    ]
                    if not semantic_intents:
                        result = compose_intent_results(
                            {"answer": "", "citations": [], "intent_results": []},
                            deterministic_result,
                            intent_plan,
                        )
                        repository.complete_from_inference(
                            str(job_id), account.user_id, inference_job_id, result
                        )
                    else:
                        settings = get_settings()
                        embedding_model = configured_embedding_model(settings)
                        embedding_request = {
                            "model": embedding_model,
                            "input": prepare_embedding_inputs(
                                [
                                    str(item.get("query") or question)
                                    for item in semantic_intents
                                ],
                                embedding_model,
                                task="query",
                            ),
                            "truncate": True,
                        }
                        next_inference_id = inference_repository.enqueue(
                            embedding_request,
                            owner_id=account.user_id,
                            operation="embeddings",
                            idempotency_key=f"meeting-assistant:{job_id}:query-embedding",
                            priority=70,
                        )
                        next_state = {
                            "stage": "query_embedding",
                            "question": question,
                            "intent_plan": intent_plan,
                            "deterministic_result": deterministic_result,
                            "meeting_count": meeting_count,
                            "model": workflow_state.get("model") or settings.meeting_notes_model,
                            "embedding_model": embedding_model,
                            "scope": workflow_state.get("scope"),
                            "meeting_ids": scoped_ids,
                        }
                        repository.advance_inference(
                            str(job_id),
                            account.user_id,
                            inference_job_id,
                            next_inference_id,
                            next_state,
                        )
                except TransitionRejected:
                    # Another poll already advanced this job; the caller reloads it.
                    raise
                except Exception:
                    fallback_plan = workflow_state.get("intent_plan") or plan_ask_intents(
                        str(workflow_state.get("question") or "")
                    )
                    partial = unavailable_semantic_result(
                        fallback_plan,
                        (
                            "I couldn't understand and route this request reliably. "
                            "Please rephrase it."
                        ),
                    )
                    partial = compose_intent_results(
                        partial,
                        workflow_state.get("deterministic_result")
                        if isinstance(workflow_state.get("deterministic_result"), dict)
                        else {},
                        fallback_plan,
                    )
                    partial["retrieval_mode"] = "intent_planning_failed"
                    repository.complete_from_inference(
                        str(job_id), account.user_id, inference_job_id, partial
                    )
            elif stage == "query_embedding":
                try:
                    settings = get_settings()
                    embedding_model = str(
                        workflow_state.get("embedding_model")
                        or configured_embedding_model(settings)
                    )
                    question = str(workflow_state.get("question") or "")
                    intent_plan = workflow_state.get("intent_plan") or plan_ask_intents(question)
                    semantic_intents = [
                        item for item in intent_plan if item.get("execution") == "grounded_semantic"
                    ]
                    if not semantic_intents:
                        semantic_intents = [
                            {
                                "id": "general_question",
                                "label": "General meeting intelligence question",
                                "query": question,
                                "execution": "grounded_semantic",
                            }
                        ]
                    vectors = validate_embedding_response(
                        response,
                        len(semantic_intents),
                        getattr(settings, "meeting_embedding_dimensions", 768),
                    )
                    full_library = workflow_state.get("scope") == "full_library"
                    scoped_ids = workflow_state.get("meeting_ids") or []
                    durable = require_repository(job_repository)
                    if not isinstance(durable, SupabaseJobRepository):
                        raise RuntimeError("DURABLE_SYNC_STORE_REQUIRED")
                    needs_scope_library = full_library or any(
                        (item.get("scope") or {}).get("kind") in {"relative_day", "date_range"}
                        for item in semantic_intents
                    )
                    library = require_library(library_repository) if needs_scope_library else None
                    settings = get_settings()
                    memory = None
                    commitment_store = None
                    if settings.supabase_url and settings.supabase_service_role_key:
                        memory = ExecutiveMemoryRepository(
                            settings.supabase_url, settings.supabase_service_role_key
                        )
                        commitment_store = CommitmentRepository(
                            settings.supabase_url, settings.supabase_service_role_key
                        )

                    intent_evidence: dict[str, list[str]] = {}
                    selected_by_id: dict[str, dict] = {}
                    scope_failures: dict[str, str] = {}
                    scope_coverage: dict[str, dict] = {}
                    retrieval_counts = {
                        "semantic": 0,
                        "lexical": 0,
                        "memory": 0,
                    }
                    per_intent_limit = max(3, 60 // max(len(semantic_intents), 1))
                    timezone_name = _state_timezone(
                        workflow_state, library_repository, account.user_id
                    )
                    for intent, vector in zip(semantic_intents, vectors, strict=True):
                        intent_id = str(intent.get("id") or "intent")
                        intent_question = str(intent.get("query") or question)
                        # Scope is resolved per intent: one intent whose scope cannot be
                        # resolved is reported on its own and never searched, instead of
                        # discarding every other intent's retrieval.
                        try:
                            resolution = _resolve_intent_scope(
                                account.user_id,
                                intent,
                                full_library,
                                scoped_ids,
                                library,
                                timezone_name,
                            )
                        except Exception:
                            scope_failures[intent_id] = "scope_resolution_failed"
                            intent_evidence[intent_id] = []
                            continue
                        intent_meeting_ids = resolution.meeting_ids
                        scope_coverage[intent_id] = {
                            "meetings_in_scope": resolution.meetings_in_scope,
                            "scope_truncated": resolution.truncated,
                        }
                        try:
                            semantic_rows = repository.search_chunks(
                                account.user_id,
                                vector,
                                embedding_model,
                                intent_meeting_ids,
                                limit=80,
                            )
                        except Exception:
                            semantic_rows = []
                        semantic_evidence = [
                            {
                                "evidence_id": f"SEM-{intent_id}-{row.get('evidence_id')}",
                                "meeting_id": (
                                    str(row.get("meeting_id")) if row.get("meeting_id") else None
                                ),
                                "title": str(row.get("title") or "Meeting transcript"),
                                "start_seconds": row.get("start_seconds"),
                                "end_seconds": row.get("end_seconds"),
                                "source_type": "semantic_chunk",
                                "source_record_id": str(row.get("evidence_id") or ""),
                                "text": str(row.get("content") or row.get("text") or ""),
                            }
                            for row in semantic_rows
                            if str(row.get("content") or row.get("text") or "").strip()
                            and (
                                intent_meeting_ids is None
                                or (
                                    row.get("meeting_id")
                                    and str(row["meeting_id"]) in set(intent_meeting_ids)
                                )
                            )
                        ]
                        retrieval_counts["semantic"] += len(semantic_evidence)

                        lexical_meeting_ids = (
                            list(intent_meeting_ids or []) if not full_library else []
                        )
                        if full_library and library is not None:
                            try:
                                lexical_matches = library.search(
                                    account.user_id, intent_question, limit=12
                                )
                                permitted_ids = (
                                    set(intent_meeting_ids)
                                    if intent_meeting_ids is not None
                                    else None
                                )
                                lexical_meeting_ids.extend(
                                    str(row["meeting_id"])
                                    for row in lexical_matches
                                    if row.get("meeting_id")
                                    and (
                                        permitted_ids is None
                                        or str(row["meeting_id"]) in permitted_ids
                                    )
                                )
                            except Exception:
                                pass
                        lexical_meeting_ids = list(dict.fromkeys(lexical_meeting_ids))[:20]
                        lexical_evidence: list[dict] = []
                        for index, meeting_id in enumerate(lexical_meeting_ids):
                            try:
                                meeting = durable.get_meeting(account.user_id, meeting_id)
                                if meeting:
                                    segments = build_evidence(
                                        meeting, prefix=f"LEX-{intent_id}-{index + 1}-"
                                    )
                                    for segment in segments:
                                        segment["source_type"] = "transcript_segment"
                                        segment["source_record_id"] = segment["evidence_id"]
                                    lexical_evidence.extend(segments)
                            except Exception:
                                continue
                        retrieval_counts["lexical"] += len(lexical_evidence)

                        memory_evidence: list[dict] = []
                        if memory is not None and commitment_store is not None:
                            try:
                                memory_evidence, _ = _memory_evidence_for_question(
                                    account.user_id,
                                    intent_question,
                                    memory,
                                    commitment_store,
                                )
                                if intent_meeting_ids is not None:
                                    permitted_ids = set(intent_meeting_ids)
                                    memory_evidence = [
                                        item
                                        for item in memory_evidence
                                        if item.get("meeting_id")
                                        and str(item["meeting_id"]) in permitted_ids
                                    ]
                            except Exception:
                                memory_evidence = []
                        retrieval_counts["memory"] += len(memory_evidence)
                        selected_for_intent = _fuse_ask_evidence(
                            intent_question,
                            lexical_evidence,
                            semantic_evidence,
                            memory_evidence,
                            limit=per_intent_limit,
                        )
                        intent_evidence[intent_id] = [
                            str(item["evidence_id"]) for item in selected_for_intent
                        ]
                        for item in selected_for_intent:
                            selected_by_id.setdefault(str(item["evidence_id"]), item)

                    # Collapse passages retrieved for several intents, then bound the union
                    # while preserving a retrieval slice for every intent.
                    union, intent_evidence = _dedupe_union(selected_by_id, intent_evidence)
                    selected = union[:60]
                    merged_deterministic = _merge_scope_outcomes(
                        workflow_state.get("deterministic_result"),
                        scope_failures,
                        semantic_intents,
                        scope_coverage,
                    )
                    allowed_ids = {str(item["evidence_id"]) for item in selected}
                    intent_evidence = {
                        key: [value for value in values if value in allowed_ids]
                        for key, values in intent_evidence.items()
                    }
                    model = str(workflow_state.get("model") or settings.meeting_notes_model)
                    qa = MeetingQAService("http://local/v1", model)
                    has_semantic = retrieval_counts["semantic"] > 0
                    has_other = retrieval_counts["lexical"] > 0 or retrieval_counts["memory"] > 0
                    retrieval_mode = (
                        "hybrid"
                        if has_semantic and has_other
                        else "semantic"
                        if has_semantic
                        else "lexical_memory"
                        if has_other
                        else "none"
                    )
                    if not selected:
                        result = unavailable_semantic_result(
                            workflow_state.get("intent_plan") or [],
                            (
                                "I couldn't find sufficient indexed or recorded meeting "
                                "evidence to verify this part."
                            ),
                        )
                        result.update(
                            {
                                "model": "database",
                                "prompt_version": "retrieval-abstention-v1",
                                "retrieval_mode": retrieval_mode,
                                "retrieval_counts": retrieval_counts,
                            }
                        )
                        result = compose_intent_results(
                            result,
                            merged_deterministic,
                            workflow_state.get("intent_plan") or [],
                        )
                        repository.complete_from_inference(
                            str(job_id), account.user_id, inference_job_id, result
                        )
                    else:
                        semantic_plan = [
                            item
                            for item in semantic_intents
                            if str(item.get("id") or "intent") not in scope_failures
                        ]
                        inference_request, bounded_evidence = qa.build_request(
                            question,
                            selected,
                            model,
                            semantic_plan,
                            intent_evidence,
                        )
                        if inference_request is None:
                            raise RuntimeError("MEETING_EVIDENCE_EMPTY")
                        next_inference_id = inference_repository.enqueue(
                            inference_request,
                            owner_id=account.user_id,
                            operation="chat_completions",
                            idempotency_key=f"meeting-assistant:{job_id}:answer",
                            priority=60,
                        )
                        next_state = {
                            "stage": "answer_generation",
                            "question": question,
                            "intent_plan": intent_plan,
                            "semantic_intent_plan": semantic_plan,
                            "intent_evidence": {
                                key: value
                                for key, value in intent_evidence.items()
                                if key not in scope_failures
                            },
                            "deterministic_result": merged_deterministic,
                            "timezone": timezone_name,
                            "model": model,
                            "embedding_model": embedding_model,
                            "scope": workflow_state.get("scope"),
                            "evidence": bounded_evidence,
                            "retrieval_mode": retrieval_mode,
                            "retrieval_counts": retrieval_counts,
                            "meeting_count": (
                                workflow_state.get("meeting_count")
                                if workflow_state.get("meeting_count") is not None
                                else len(
                                    {
                                        str(item.get("meeting_id"))
                                        for item in selected
                                        if item.get("meeting_id")
                                    }
                                )
                            ),
                        }
                        repository.advance_inference(
                            str(job_id),
                            account.user_id,
                            inference_job_id,
                            next_inference_id,
                            next_state,
                        )
                except TransitionRejected:
                    # Another poll already advanced this job; the caller reloads it.
                    raise
                except Exception:
                    partial = unavailable_semantic_result(
                        workflow_state.get("intent_plan") or [],
                        "I couldn't retrieve evidence for this part just now.",
                    )
                    partial = compose_intent_results(
                        partial,
                        workflow_state.get("deterministic_result")
                        if isinstance(workflow_state.get("deterministic_result"), dict)
                        else {},
                        workflow_state.get("intent_plan") or [],
                    )
                    partial["retrieval_mode"] = "partial_failure"
                    repository.complete_from_inference(
                        str(job_id), account.user_id, inference_job_id, partial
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
                        workflow_state.get("semantic_intent_plan") or [],
                        workflow_state.get("intent_evidence") or {},
                    )
                    result["retrieval_mode"] = workflow_state.get("retrieval_mode", "lexical")
                    result["retrieval_counts"] = workflow_state.get("retrieval_counts", {})
                    result["meeting_count"] = workflow_state.get("meeting_count")
                    deterministic_result = workflow_state.get("deterministic_result")
                    result = compose_intent_results(
                        result,
                        deterministic_result if isinstance(deterministic_result, dict) else {},
                        workflow_state.get("intent_plan") or [],
                    )
                    repository.complete_from_inference(
                        str(job_id), account.user_id, inference_job_id, result
                    )
                except (KeyError, TypeError, ValueError):
                    partial = unavailable_semantic_result(
                        workflow_state.get("intent_plan") or [],
                        "I couldn't validate the generated answer for this part.",
                    )
                    partial = compose_intent_results(
                        partial,
                        workflow_state.get("deterministic_result")
                        if isinstance(workflow_state.get("deterministic_result"), dict)
                        else {},
                        workflow_state.get("intent_plan") or [],
                    )
                    partial["retrieval_mode"] = workflow_state.get(
                        "retrieval_mode", "partial_failure"
                    )
                    repository.complete_from_inference(
                        str(job_id), account.user_id, inference_job_id, partial
                    )
        elif inference_job.get("status") in {"failed", "cancelled"}:
            partial = unavailable_semantic_result(
                workflow_state.get("intent_plan") or [],
                "I couldn't complete this part because the inference service was unavailable.",
            )
            partial = compose_intent_results(
                partial,
                workflow_state.get("deterministic_result")
                if isinstance(workflow_state.get("deterministic_result"), dict)
                else {},
                workflow_state.get("intent_plan") or [],
            )
            partial["retrieval_mode"] = "inference_unavailable"
            repository.complete_from_inference(
                str(job_id), account.user_id, inference_job_id, partial
            )

        job = repository.get(account.user_id, str(job_id)) or job

    return job


def _advance_ask_job(
    account: Any,
    job: dict,
    job_id: UUID,
    repository: MeetingAssistantJobRepository,
    inference_repository: LocalInferenceJobRepository | None,
    job_repository: JobRepository | None,
    library_repository: LibraryRepository | None,
) -> dict:
    """Advance an Ask job, treating a lost race as success.

    Transitions are compare-and-set in SQL. When two polls (or a poll and the worker) race,
    the loser is rejected with ``TransitionRejected``; the job was advanced by the winner,
    so the loser reloads it instead of failing the request or the job.
    """
    try:
        return _advance_ask_job_once(
            account,
            job,
            job_id,
            repository,
            inference_repository,
            job_repository,
            library_repository,
        )
    except TransitionRejected:
        return repository.get(account.user_id, str(job_id)) or job


def advance_waiting_ask_jobs(limit: int = 5) -> dict:
    """Advance Ask jobs parked on a finished inference, without any client polling.

    Called by the authenticated workflow-worker endpoint on a schedule, so an answer is
    produced even when the app was closed after the question was asked.
    """
    repository = get_assistant_job_repository()
    inference_repository = get_local_inference_repository()
    if repository is None or inference_repository is None:
        return {"checked": 0, "results": [], "skipped": "store_unavailable"}
    job_repository = get_job_repository()
    library_repository = get_library_repository()
    rows = repository.list_waiting_ask_jobs(limit)
    results: list[dict] = []
    for row in rows:
        owner_id = str(row.get("owner_id") or "")
        raw_id = str(row.get("id") or "")
        try:
            job_id = UUID(raw_id)
            job = repository.get(owner_id, raw_id)
            if job is None:
                continue
            updated = _advance_ask_job(
                SimpleNamespace(user_id=owner_id),
                job,
                job_id,
                repository,
                inference_repository,
                job_repository,
                library_repository,
            )
            results.append({"job_id": raw_id, "status": updated.get("status")})
        except HTTPException as exc:
            results.append({"job_id": raw_id, "error": exc.detail})
        except Exception:
            results.append({"job_id": raw_id, "error": "ASK_ADVANCE_FAILED"})
    return {"checked": len(rows), "results": results}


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
    job_repository: Annotated[JobRepository | None, Depends(get_job_repository)],
    library_repository: Annotated[LibraryRepository | None, Depends(get_library_repository)],
) -> dict:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "ASSISTANT_JOB_STORE_REQUIRED"})
    job = repository.get(account.user_id, str(job_id))
    if job is None:
        raise HTTPException(status_code=404, detail={"code": "ASSISTANT_JOB_NOT_FOUND"})

    job = _advance_ask_job(
        account,
        job,
        job_id,
        repository,
        inference_repository,
        job_repository,
        library_repository,
    )
    return _public_job(job)
