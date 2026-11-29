from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_current_account
from app.api.meeting_assistant import _executive_memory_evidence, get_qa_service
from app.api.transcriptions import get_job_repository
from app.api.transcriptions import require_repository as require_job_repository
from app.api.workflows import get_workflow_repository
from app.api.workflows import require_repository as require_workflow_repository
from app.core.config import get_settings
from app.jobs.commitment_repository import CommitmentRepository
from app.jobs.executive_memory_repository import ExecutiveMemoryRepository
from app.jobs.repository import JobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.jobs.workflow_repository import WorkflowRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.phase5 import AgentRunRequest
from app.services.meeting_qa import MeetingQAService, build_evidence, rank_evidence

router = APIRouter(tags=["agents"])

AGENTS = {
    "meeting": "Prepare and analyse a specific meeting using its transcript and cited context.",
    "executive": (
        "Create an executive overview of open commitments, decisions, risks and priorities."
    ),
    "account": "Summarise account history, relationship context, decisions and open commitments.",
    "project": "Summarise project history, blockers, decisions, risks and outstanding actions.",
    "decision": "Review decision status, rationale, revisions and unresolved decision points.",
    "commitment": (
        "Review confirmed commitments, ownership, due dates and carry-forward candidates."
    ),
    "follow-up": "Prepare evidence-backed follow-up drafts; never send them.",
    "briefing": "Prepare concise daily, weekly or meeting briefings from recorded evidence.",
    "research": (
        "Research only the user's permitted meeting and memory records; do not invent facts."
    ),
    "workflow": "Turn evidence-backed recommendations into approval-gated workflow proposals.",
    "escalation": (
        "Identify overdue or at-risk commitments and prepare escalation recommendations."
    ),
}

_AGENT_INSTRUCTIONS = {
    "meeting": (
        "Act as the Meeting Agent. Extract outcomes, decisions, open questions, "
        "risks and next steps."
    ),
    "executive": (
        "Act as the Executive Agent. Prioritise material decisions, commitments, "
        "risks and trade-offs."
    ),
    "account": (
        "Act as the Account Agent. Focus on account relationships, customer promises, "
        "risks and next actions."
    ),
    "project": (
        "Act as the Project Agent. Focus on milestones, blockers, owners, "
        "dependencies and decisions."
    ),
    "decision": (
        "Act as the Decision Agent. Separate proposed, confirmed, implemented "
        "and reversed decisions."
    ),
    "commitment": (
        "Act as the Commitment Agent. Identify owner, recipient, due date and whether "
        "carry-forward needs review."
    ),
    "follow-up": (
        "Act as the Follow-up Agent. Prepare a concise draft; do not claim it was sent."
    ),
    "briefing": (
        "Act as the Briefing Agent. Produce a concise, prioritised briefing with source citations."
    ),
    "research": (
        "Act as the Research Agent. Use only supplied user-owned records; "
        "explicitly state evidence gaps."
    ),
    "workflow": (
        "Act as the Workflow Agent. Recommend deterministic steps and approval gates; "
        "do not execute external actions."
    ),
    "escalation": (
        "Act as the Escalation Agent. Identify overdue commitments and suggest proportionate "
        "escalation, not automatic closure."
    ),
}


def _repositories() -> tuple[ExecutiveMemoryRepository, CommitmentRepository]:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(
            status_code=503, detail={"code": "EXECUTIVE_MEMORY_STORE_REQUIRED"}
        )
    return (
        ExecutiveMemoryRepository(settings.supabase_url, settings.supabase_service_role_key),
        CommitmentRepository(settings.supabase_url, settings.supabase_service_role_key),
    )


@router.get("")
def list_agents() -> list[dict[str, str]]:
    return [
        {
            "name": name,
            "description": description,
            "autonomy": "evidence-backed proposals; approval required",
        }
        for name, description in AGENTS.items()
    ]


@router.post("/{agent_name}/run")
def run_agent(
    agent_name: str,
    payload: AgentRunRequest,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    job_repository: Annotated[JobRepository | None, Depends(get_job_repository)],
    workflow_repository: Annotated[WorkflowRepository | None, Depends(get_workflow_repository)],
    service: Annotated[MeetingQAService, Depends(get_qa_service)],
) -> dict:
    if agent_name not in AGENTS:
        raise HTTPException(status_code=404, detail={"code": "AGENT_NOT_FOUND"})
    memory_repository, commitment_repository = _repositories()
    commitments = commitment_repository.list_commitments(
        account.user_id, status="open", review_state="confirmed", limit=100
    )
    memory_results = memory_repository.search_memory(
        account.user_id, payload.question, limit=30
    )

    if payload.entity_id:
        entity_context = memory_repository.get_entity_context(
            account.user_id, str(payload.entity_id), limit=50
        )
        if entity_context is None:
            raise HTTPException(status_code=404, detail={"code": "MEMORY_ENTITY_NOT_FOUND"})
        memory_results = {
            "entities": [entity_context["entity"]],
            "aliases": [
                {**alias, "entity": entity_context["entity"]}
                for alias in entity_context["aliases"]
            ],
            "observations": entity_context["observations"],
            "decisions": entity_context["decisions"],
            "timeline": entity_context["recent_interactions"],
        }

    evidence = _executive_memory_evidence(memory_results, commitments)
    if payload.meeting_ids:
        durable = require_job_repository(job_repository)
        if not isinstance(durable, SupabaseJobRepository):
            raise HTTPException(
                status_code=503, detail={"code": "DURABLE_SYNC_STORE_REQUIRED"}
            )
        for index, meeting_id in enumerate(payload.meeting_ids):
            meeting = durable.get_meeting(account.user_id, str(meeting_id))
            if meeting is None:
                raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})
            evidence.extend(build_evidence(meeting, prefix=f"M{index + 1}-"))

    if agent_name in {"decision", "executive", "briefing", "workflow"}:
        for item in memory_repository.list_decisions(account.user_id, limit=50):
            evidence.append(
                {
                    "evidence_id": f"decision-{item['id']}",
                    "meeting_id": item.get("source_meeting_id"),
                    "source_type": "memory_decision",
                    "source_record_id": item["id"],
                    "title": (
                        f"Decision · {item.get('title') or 'Untitled'} · {item.get('status')}"
                    ),
                    "start_seconds": item.get("evidence_start_seconds"),
                    "text": str(item.get("decision_text") or ""),
                }
            )

    if agent_name in {"commitment", "escalation", "executive", "briefing"}:
        for item in commitments:
            due = item.get("due_date") or "no due date"
            evidence.append(
                {
                    "evidence_id": f"commitment-{item['id']}",
                    "meeting_id": item.get("meeting_id"),
                    "source_type": "commitment",
                    "source_record_id": item["id"],
                    "title": f"Open commitment · due {due}",
                    "start_seconds": item.get("evidence_start_seconds"),
                    "text": str(item.get("text") or ""),
                }
            )

    selected = rank_evidence(payload.question, evidence)
    if not selected:
        return {
            "agent": agent_name,
            "status": "insufficient_evidence",
            "answer": (
                "I couldn't find evidence relevant to that request in the selected records."
            ),
            "citations": [],
            "proposed_action": None,
        }

    instruction = (
        f"{_AGENT_INSTRUCTIONS[agent_name]} "
        "Answer only from the supplied source evidence. Do not assume an action was completed. "
        "Distinguish suggestions from confirmed records. User request: "
        + payload.question
    )
    result = service.answer(instruction, selected)
    proposed_action = None
    if payload.create_proposal:
        if agent_name not in {"follow-up", "workflow", "escalation", "commitment"}:
            raise HTTPException(
                status_code=422, detail={"code": "AGENT_CANNOT_CREATE_PROPOSAL"}
            )
        if not payload.idempotency_key:
            raise HTTPException(
                status_code=422, detail={"code": "IDEMPOTENCY_KEY_REQUIRED"}
            )
        if result.get("abstained") or not result.get("citations"):
            raise HTTPException(
                status_code=422,
                detail={"code": "PROPOSAL_REQUIRES_GROUNDED_EVIDENCE"},
            )
        workflow_repo = require_workflow_repository(workflow_repository)
        proposal_payload = {
            "workflow_type": f"agent_{agent_name.replace('-', '_')}",
            "trigger_type": "agent",
            "action_type": "prepare_follow_up_draft",
            "destination": "internal",
            "payload": {
                "draft": result["answer"],
                "agent": agent_name,
                "question": payload.question,
            },
            "evidence": result["citations"],
            "source_meeting_id": (
                str(payload.meeting_ids[0]) if payload.meeting_ids else None
            ),
            "idempotency_key": payload.idempotency_key,
        }
        created = workflow_repo.create_action(account.user_id, proposal_payload)
        proposed_action = {
            "workflow_action_id": created["action"]["id"],
            "approval_id": created["approval"]["id"],
            "status": "pending_approval",
            "requires_approval": True,
            "replayed": created.get("replayed", False),
            "draft": result["answer"],
        }

    return {
        "agent": agent_name,
        "status": "completed" if not result.get("abstained") else "insufficient_evidence",
        **result,
        "evidence_count": len(selected),
        "proposed_action": proposed_action,
    }
