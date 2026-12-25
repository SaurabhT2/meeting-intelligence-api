"""One-transition-at-a-time API executor for durable meeting-intelligence workflows."""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any
from uuid import uuid4

from app.core.config import get_settings
from app.jobs.commitment_repository import CommitmentRepository
from app.jobs.executive_memory_repository import ExecutiveMemoryRepository
from app.jobs.local_inference_repository import LocalInferenceJobRepository
from app.jobs.meeting_intelligence_workflow_repository import MeetingIntelligenceWorkflowRepository
from app.jobs.meeting_notes_repository import MeetingNotesJobRepository
from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.meeting_notes import MeetingNotes
from app.services.meeting_notes import (
    SYSTEM_PROMPT,
    MeetingNotesService,
    _ground_notes_to_source,
    _normalise_notes_payload,
)

logger = logging.getLogger(__name__)
WORKFLOW_WORKER_ID_PREFIX = "meeting-intelligence-api"
WORKFLOW_PROMPT_VERSION = "5"
WORKFLOW_SCHEMA_VERSION = "5"


def _meeting_notes_json_schema() -> dict[str, Any]:
    schema = MeetingNotes.model_json_schema()
    for field in ("sections", "generation_tone", "generation_language"):
        schema["properties"].pop(field, None)
    schema["required"] = list(schema["properties"])
    for definition in schema.get("$defs", {}).values():
        if isinstance(definition, dict) and isinstance(definition.get("properties"), dict):
            definition["required"] = list(definition["properties"])
    return schema


def _tone_language(tone: str, language: str) -> str:
    tones = {
        "professional": "Use a clear, neutral, professional business tone.",
        "concise": "Use concise, high-signal wording without dropping evidence.",
        "warm": "Use a warm, approachable business tone.",
        "executive": "Focus on outcomes, decisions, risks and accountable actions.",
    }
    languages = {"en": "English", "hi": "Hindi", "zh": "Chinese", "ja": "Japanese", "ko": "Korean"}
    language_instruction = (
        "Write in the same language as the source."
        if language == "auto"
        else f"Write all natural-language fields in {languages.get(language, 'English')}."
    )
    return f"{tones.get(tone, tones['professional'])} {language_instruction}"


class MeetingIntelligenceWorkflowExecutor:
    """Advances one durable workflow transition; never waits for local inference."""

    def __init__(
        self,
        workflows: MeetingIntelligenceWorkflowRepository,
        notes: MeetingNotesJobRepository,
        meetings: SupabaseJobRepository,
        inference: LocalInferenceJobRepository,
        model: str,
        chunk_chars: int = 16000,
        max_chunks: int = 40,
        memory_repository: ExecutiveMemoryRepository | None = None,
        commitment_repository: CommitmentRepository | None = None,
    ) -> None:
        self.workflows = workflows
        self.notes = notes
        self.meetings = meetings
        self.inference = inference
        self.model = model
        self.chunk_chars = chunk_chars
        self.max_chunks = max_chunks
        self.memory_repository = memory_repository
        self.commitment_repository = commitment_repository
        # Each API invocation gets a distinct lease identity so overlapping Vercel
        # requests cannot accidentally act as the same worker after lease expiry.
        self.worker_id = f"{WORKFLOW_WORKER_ID_PREFIX}:{uuid4()}"

    def _ingest_secondary_intelligence(
        self,
        owner_id: str,
        meeting_id: str,
        notes_payload: dict[str, Any],
        generated_by: str,
        artifact_id: str | None,
    ) -> None:
        if self.memory_repository is None and self.commitment_repository is None:
            return
        meeting = self.meetings.get_meeting(owner_id, meeting_id)
        if meeting is None:
            logger.warning(
                "Cannot ingest meeting intelligence without meeting provenance: %s",
                meeting_id,
            )
            return
        if self.memory_repository is not None:
            try:
                self.memory_repository.ingest_meeting_notes(
                    owner_id=owner_id,
                    meeting_id=meeting_id,
                    transcript_id=meeting.get("transcript_id"),
                    occurred_at=meeting.get("started_at") or meeting.get("created_at"),
                    notes=notes_payload,
                    generated_by=generated_by,
                    artifact_id=artifact_id,
                )
            except Exception:
                logger.exception("Meeting memory ingestion failed for meeting %s", meeting_id)
        if self.commitment_repository is not None:
            try:
                self.commitment_repository.ingest_action_items(
                    owner_id=owner_id,
                    meeting_id=meeting_id,
                    transcript_id=meeting.get("transcript_id"),
                    artifact_id=artifact_id,
                    notes=notes_payload,
                )
            except Exception:
                logger.exception("Commitment ingestion failed for meeting %s", meeting_id)

    @staticmethod
    def _extract_payload(
        transcript: str,
        segments: list[dict[str, Any]],
        speakers: list[dict[str, Any]],
        human_notes: list[dict[str, Any]],
        model: str,
        tone: str,
        language: str,
    ) -> dict[str, Any]:
        contract = (
            "Return exactly one JSON object with title, executive_summary, key_points, "
            "decisions, action_items, open_questions, themes, risks, opportunities, "
            "stakeholder_positions, sentiment_observations, recommendations, "
            "suggested_actions and participants. Evidence collections must be arrays "
            "of objects with text and optional start_seconds. action_items may also "
            "contain owner, due_date and status. Review each collection independently; "
            "do not leave a collection empty when transcript evidence supports it. "
            "Capture major discussion points in key_points, explicit agreements in decisions, "
            "unresolved matters in open_questions, recurring topics in themes, material "
            "obstacles in risks, potential upside in opportunities, explicit stakeholder "
            "positions in stakeholder_positions, explicitly stated sentiment in "
            "sentiment_observations, evidence-backed advice in recommendations, and useful "
            "but unagreed follow-ups in suggested_actions. Include only evidence-supported "
            "facts; never invent commitments. Use [] only when a category is genuinely "
            "unsupported."
        )
        return {
            "model": model,
            "temperature": 0.0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "meeting_intelligence",
                    "schema": _meeting_notes_json_schema(),
                    "strict": True,
                },
            },
            "messages": [
                {
                    "role": "system",
                    "content": SYSTEM_PROMPT + "\n\n" + _tone_language(tone, language),
                },
                {
                    "role": "user",
                    "content": (
                        "Create accurate meeting intelligence from this source. "
                        + contract
                        + "\nSpeakers: "
                        + json.dumps(speakers, ensure_ascii=False)
                        + "\nTimestamped segments: "
                        + json.dumps(segments, ensure_ascii=False)
                        + "\nUser notes (context only): "
                        + json.dumps(human_notes, ensure_ascii=False)
                        + "\nTranscript:\n"
                        + transcript
                    ),
                },
            ],
        }

    @staticmethod
    def _synthesis_payload(
        canonical: MeetingNotes, model: str, tone: str, language: str
    ) -> dict[str, Any]:
        return {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        SYSTEM_PROMPT
                        + "\n\nSynthesize chunk-level extractions into a coherent summary "
                        "and cross-chunk themes, risks, opportunities, stakeholder positions, "
                        "sentiment, "
                        "recommendations and suggested actions. Do not create decisions "
                        "or commitments, "
                        "owners, dates or facts. Preserve evidence and timestamps. "
                        + _tone_language(tone, language)
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        "Return one JSON object with title, executive_summary, themes, risks, "
                        "opportunities, "
                        "stakeholder_positions, sentiment_observations, recommendations "
                        "and suggested_actions. "
                        "Return text and optional start_seconds; use [] when unsupported.\n\n"
                        + json.dumps(canonical.model_dump(mode="json"), ensure_ascii=False)
                    ),
                },
            ],
        }

    @staticmethod
    def _template_payload(
        canonical: MeetingNotes, template: dict[str, Any], model: str, tone: str, language: str
    ) -> dict[str, Any]:
        sections = template.get("sections") or []
        system = (
            SYSTEM_PROMPT
            + "\n\nRender canonical meeting intelligence into template "
            + str(template.get("name") or "Meeting notes")
            + ". "
            + str(template.get("prompt") or "")
            + " Do not invent facts, owners, dates, decisions or commitments. "
            + "Preserve evidence and timestamps. Use only the supplied sections: "
            + json.dumps(sections, ensure_ascii=False)
            + ". Return one JSON object with title, executive_summary, participants, "
            + "and sections (key, heading, items)."
            + "\n\n"
            + _tone_language(tone, language)
        )
        return {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": "Canonical intelligence JSON:\n"
                    + json.dumps(canonical.model_dump(mode="json"), ensure_ascii=False),
                },
            ],
        }

    def _enqueue(
        self,
        owner_id: str,
        workflow_id: str,
        notes_job_id: str,
        stage: str,
        request: dict[str, Any],
        state: dict[str, Any],
    ) -> dict[str, Any]:
        job_id = self.inference.enqueue(
            request,
            owner_id=owner_id,
            operation="chat_completions",
            idempotency_key=f"{workflow_id}:{stage}:{state.get('chunk_index', 0)}",
            priority=80,
        )
        # Release the notes lease while the workflow is still processing. The
        # workflow cannot be reclaimed until the subsequent checkpoint commits.
        self.notes.release_workflow_lease(notes_job_id, self.worker_id)
        self.workflows.wait_for_inference(
            workflow_id,
            self.worker_id,
            job_id,
            stage,
            {**state, "awaiting_inference": True, "inference_job_id": job_id},
        )
        return {"advanced": True, "status": "waiting_inference", "inference_job_id": job_id}

    def run_once(self) -> dict[str, Any]:
        workflow = self.workflows.claim_next(self.worker_id, lease_seconds=240)
        if workflow is None:
            return {"advanced": False, "status": "idle"}

        try:
            state = dict(workflow.state or {})
            job_rows = self.notes._request(
                "GET",
                "/meeting_notes_jobs",
                params={
                    "select": (
                        "id,requested_model,template_id,tone,output_language,status,"
                        "artifact_id,generated_by"
                    ),
                    "id": f"eq.{workflow.notes_job_id}",
                    "owner_id": f"eq.{workflow.owner_id}",
                    "limit": "1",
                },
            )
            if not job_rows:
                raise ValueError("MEETING_NOTES_JOB_NOT_FOUND")
            notes_job = job_rows[0]
            if notes_job.get("status") == "succeeded":
                saved_notes = self.meetings.get_meeting_notes(
                    workflow.owner_id, workflow.meeting_id, notes_job.get("template_id")
                )
                if saved_notes:
                    self._ingest_secondary_intelligence(
                        workflow.owner_id,
                        workflow.meeting_id,
                        saved_notes.get("notes") or {},
                        str(notes_job.get("generated_by") or self.model),
                        notes_job.get("artifact_id"),
                    )
                self.workflows.complete(
                    workflow.workflow_id,
                    self.worker_id,
                    {**state, "artifact_id": notes_job.get("artifact_id"), "stage": "completed"},
                )
                return {
                    "advanced": True,
                    "status": "succeeded",
                    "artifact_id": notes_job.get("artifact_id"),
                }
            if notes_job.get("status") in {"failed", "cancelled"}:
                raise ValueError("MEETING_NOTES_JOB_TERMINAL")
            claimed_job = self.notes._request(
                "POST",
                "/rpc/claim_meeting_notes_job_for_workflow",
                json={
                    "p_job_id": workflow.notes_job_id,
                    "p_worker_id": self.worker_id,
                    "p_lease_seconds": 240,
                },
            )
            if not claimed_job:
                self.workflows.fail(
                    workflow.workflow_id,
                    self.worker_id,
                    "MEETING_NOTES_JOB_NOT_CLAIMABLE",
                    True,
                    120,
                )
                return {"advanced": True, "status": "retry_scheduled"}

            meeting = self.meetings.get_meeting(workflow.owner_id, workflow.meeting_id)
            if meeting is None or not (meeting.get("transcript") or "").strip():
                raise ValueError("MEETING_TRANSCRIPT_EMPTY")
            human_notes = self.notes.get_human_notes(workflow.owner_id, workflow.meeting_id)
            template = (
                self.notes.get_template(workflow.owner_id, notes_job["template_id"])
                if notes_job.get("template_id")
                else None
            )
            if notes_job.get("template_id") and template is None:
                raise ValueError("MEETING_NOTES_TEMPLATE_NOT_FOUND")

            effective_model = notes_job.get("requested_model") or self.model
            fingerprint_source = json.dumps(
                {
                    "transcript": meeting.get("transcript") or "",
                    "segments": meeting.get("segments") or [],
                    "speakers": meeting.get("speakers") or [],
                    "human_notes": human_notes,
                    "output_language": notes_job.get("output_language") or "auto",
                    "tone": notes_job.get("tone") or "professional",
                    "requested_model": notes_job.get("requested_model"),
                    "effective_model": effective_model,
                    "prompt_version": WORKFLOW_PROMPT_VERSION,
                    "schema_version": WORKFLOW_SCHEMA_VERSION,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            fingerprint = hashlib.sha256(fingerprint_source.encode("utf-8")).hexdigest()
            if state.get("fingerprint") and state["fingerprint"] != fingerprint:
                raise ValueError("MEETING_SOURCE_CHANGED_DURING_GENERATION")
            template_fingerprint = hashlib.sha256(
                json.dumps(template or {}, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            if (
                state.get("template_fingerprint")
                and state["template_fingerprint"] != template_fingerprint
            ):
                raise ValueError("MEETING_NOTES_TEMPLATE_CHANGED_DURING_GENERATION")
            state["template_fingerprint"] = template_fingerprint

            # A resumed invocation first consumes the terminal Local Agent result.
            if state.get("awaiting_inference"):
                inference_job = self.inference.get(str(state["inference_job_id"]))
                if inference_job is None:
                    raise ValueError("LOCAL_INFERENCE_JOB_NOT_FOUND")
                if inference_job.get("status") not in {"succeeded", "failed", "cancelled"}:
                    self.notes.release_workflow_lease(workflow.notes_job_id, self.worker_id)
                    self.workflows.wait_for_inference(
                        workflow.workflow_id,
                        self.worker_id,
                        str(state["inference_job_id"]),
                        str(state["stage"]),
                        state,
                    )
                    return {"advanced": True, "status": "waiting_inference"}
                if inference_job["status"] != "succeeded":
                    raise ValueError(
                        str(inference_job.get("error_code") or "LOCAL_INFERENCE_TERMINAL_FAILURE")
                    )
                result = inference_job.get("result") or {}
                body = result.get("response", result)
                content = body.get("choices", [{}])[0].get("message", {}).get("content")
                parsed = _ground_notes_to_source(
                    _normalise_notes_payload(content),
                    meeting.get("transcript") or "",
                    meeting.get("segments") or [],
                )
                if state["stage"] == "extract_chunk":
                    partials = list(state.get("partials") or [])
                    partials.append(parsed.model_dump(mode="json"))
                    state["partials"] = partials
                    state["chunk_index"] = int(state.get("chunk_index", 0)) + 1
                    state["awaiting_inference"] = False
                    state.pop("inference_job_id", None)
                elif state["stage"] == "synthesize":
                    canonical = MeetingNotes.model_validate(state["canonical"])

                    def merge_unique(existing, additions):
                        seen = {item.text.strip().casefold() for item in existing}
                        merged = list(existing)
                        for item in additions:
                            key = item.text.strip().casefold()
                            if key and key not in seen:
                                seen.add(key)
                                merged.append(item)
                        return merged

                    canonical = canonical.model_copy(
                        update={
                            "executive_summary": (
                                parsed.executive_summary or canonical.executive_summary
                            ),
                            "themes": merge_unique(canonical.themes, parsed.themes),
                            "risks": merge_unique(canonical.risks, parsed.risks),
                            "opportunities": merge_unique(
                                canonical.opportunities, parsed.opportunities
                            ),
                            "stakeholder_positions": merge_unique(
                                canonical.stakeholder_positions, parsed.stakeholder_positions
                            ),
                            "sentiment_observations": merge_unique(
                                canonical.sentiment_observations, parsed.sentiment_observations
                            ),
                            "recommendations": merge_unique(
                                canonical.recommendations, parsed.recommendations
                            ),
                            "suggested_actions": merge_unique(
                                canonical.suggested_actions, parsed.suggested_actions
                            ),
                        }
                    )
                    state["canonical"] = canonical.model_dump(mode="json")
                    state["awaiting_inference"] = False
                    state.pop("inference_job_id", None)
                elif state["stage"] == "render_template":
                    canonical = MeetingNotes.model_validate(state["canonical"])
                    rendered = parsed
                    final_notes = canonical.model_copy(
                        update={
                            "title": rendered.title or canonical.title,
                            "executive_summary": (
                                rendered.executive_summary or canonical.executive_summary
                            ),
                            "participants": rendered.participants or canonical.participants,
                            "sections": rendered.sections,
                        }
                    )
                    state["final_notes"] = final_notes.model_dump(mode="json")
                    state["awaiting_inference"] = False
                    state.pop("inference_job_id", None)

            if not state.get("fingerprint"):
                state["fingerprint"] = fingerprint
                state["chunk_index"] = 0
                cached = self.notes.get_latest_intelligence(
                    workflow.owner_id, workflow.meeting_id, fingerprint
                )
                if cached:
                    state["canonical"] = cached["content"]
                    state["canonical_model"] = cached["generated_by"]
                    state["partials"] = []
                else:
                    chunks = MeetingNotesService._build_chunks(
                        meeting.get("transcript") or "",
                        meeting.get("segments") or [],
                        self.chunk_chars,
                    )
                    if len(chunks) > self.max_chunks:
                        raise ValueError("TRANSCRIPT_EXCEEDS_MEETING_NOTES_CHUNK_LIMIT")
                    state["chunk_count"] = len(chunks)

            if "canonical" not in state:
                chunks = MeetingNotesService._build_chunks(
                    meeting.get("transcript") or "", meeting.get("segments") or [], self.chunk_chars
                )
                index = int(state.get("chunk_index", 0))
                if index < len(chunks):
                    chunk_text, chunk_segments = chunks[index]
                    request = self._extract_payload(
                        chunk_text,
                        chunk_segments,
                        meeting.get("speakers") or [],
                        human_notes,
                        effective_model,
                        notes_job.get("tone") or "professional",
                        notes_job.get("output_language") or "auto",
                    )
                    state["stage"] = "extract_chunk"
                    return self._enqueue(
                                                workflow.owner_id,
                        workflow.workflow_id,
                        workflow.notes_job_id,
                        "extract_chunk",
                        request,
                        state,
                    )
                partials = [MeetingNotes.model_validate(item) for item in state.get("partials", [])]
                if not partials:
                    raise ValueError("MEETING_NOTES_EMPTY_EXTRACTION")
                canonical = (
                    partials[0]
                    if len(partials) == 1
                    else MeetingNotesService._merge_partials(partials)
                )
                state["canonical"] = canonical.model_dump(mode="json")
                state["canonical_model"] = effective_model
                if len(partials) > 1:
                    request = self._synthesis_payload(
                        canonical,
                        effective_model,
                        notes_job.get("tone") or "professional",
                        notes_job.get("output_language") or "auto",
                    )
                    state["stage"] = "synthesize"
                    return self._enqueue(
                                                workflow.owner_id,
                        workflow.workflow_id,
                        workflow.notes_job_id,
                        "synthesize",
                        request,
                        state,
                    )
            canonical = _ground_notes_to_source(
                MeetingNotes.model_validate(state["canonical"]),
                meeting.get("transcript") or "",
                meeting.get("segments") or [],
            )
            state["canonical"] = canonical.model_dump(mode="json")
            if not state.get("canonical_saved"):
                existing_canonical = self.notes.get_latest_intelligence(
                    workflow.owner_id, workflow.meeting_id, fingerprint
                )
                if existing_canonical is None:
                    self.notes.save_intelligence(
                        owner_id=workflow.owner_id,
                        meeting_id=workflow.meeting_id,
                        transcript_id=meeting.get("transcript_id"),
                        source_fingerprint=fingerprint,
                        intelligence=canonical.model_dump(mode="json"),
                        generated_by=str(state.get("canonical_model") or effective_model),
                    )
                state["canonical_saved"] = True

            if template is not None and "final_notes" not in state:
                request = self._template_payload(
                    canonical,
                    template,
                    str(state.get("canonical_model") or effective_model),
                    notes_job.get("tone") or "professional",
                    notes_job.get("output_language") or "auto",
                )
                state["stage"] = "render_template"
                return self._enqueue(
                                            workflow.owner_id,
                        workflow.workflow_id,
                        workflow.notes_job_id,
                        "render_template",
                        request,
                        state,
                )

            final_notes = MeetingNotes.model_validate(
                state.get("final_notes") or canonical.model_dump(mode="json")
            )
            final_notes = _ground_notes_to_source(
                final_notes,
                meeting.get("transcript") or "",
                meeting.get("segments") or [],
            )
            final_notes = final_notes.model_copy(
                update={
                    "generation_tone": notes_job.get("tone") or "professional",
                    "generation_language": notes_job.get("output_language") or "auto",
                }
            )
            completed = self.notes.complete(
                workflow.notes_job_id,
                self.worker_id,
                final_notes.model_dump(mode="json"),
                str(state.get("canonical_model") or effective_model),
            )
            self._ingest_secondary_intelligence(
                workflow.owner_id,
                workflow.meeting_id,
                final_notes.model_dump(mode="json"),
                str(state.get("canonical_model") or effective_model),
                completed.get("artifact_id"),
            )
            self.workflows.complete(
                workflow.workflow_id,
                self.worker_id,
                {**state, "artifact_id": completed.get("artifact_id"), "stage": "completed"},
            )
            return {
                "advanced": True,
                "status": "succeeded",
                "artifact_id": completed.get("artifact_id"),
            }
        except Exception as exc:
            logger.exception("Meeting-intelligence workflow %s failed", workflow.workflow_id)
            notes_job_updated = False
            try:
                self.notes.fail(
                    workflow.notes_job_id,
                    self.worker_id,
                    str(exc)[:100],
                    not isinstance(exc, ValueError),
                    30,
                )
                notes_job_updated = True
            except Exception:
                logger.exception("Unable to update notes job after workflow failure")
            terminal_job_errors = {
                "MEETING_NOTES_JOB_NOT_FOUND",
                "MEETING_NOTES_JOB_TERMINAL",
            }
            retryable = not isinstance(exc, ValueError) or (
                not notes_job_updated and str(exc) not in terminal_job_errors
            )
            retry_delay = 30 if notes_job_updated else 120
            try:
                self.workflows.fail(
                    workflow.workflow_id,
                    self.worker_id,
                    str(exc)[:100] or "MEETING_INTELLIGENCE_FAILED",
                    retryable,
                    retry_delay,
                )
            except Exception:
                logger.exception("Unable to release failed meeting-intelligence workflow")
            return {
                "advanced": True,
                "status": "retry_scheduled" if retryable else "failed",
                "error_code": str(exc)[:100],
            }


def run_meeting_intelligence_workflow_once() -> dict[str, Any]:
    """Create API-owned adapters and advance one workflow transition."""
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        return {"advanced": False, "status": "storage_unavailable"}
    workflows = MeetingIntelligenceWorkflowRepository(
        settings.supabase_url, settings.supabase_service_role_key
    )
    notes = MeetingNotesJobRepository(settings.supabase_url, settings.supabase_service_role_key)
    meetings = SupabaseJobRepository(settings.supabase_url, settings.supabase_service_role_key)
    inference = LocalInferenceJobRepository(
        settings.supabase_url, settings.supabase_service_role_key
    )
    memory_repository = ExecutiveMemoryRepository(
        settings.supabase_url, settings.supabase_service_role_key
    )
    commitment_repository = CommitmentRepository(
        settings.supabase_url, settings.supabase_service_role_key
    )
    executor = MeetingIntelligenceWorkflowExecutor(
        workflows,
        notes,
        meetings,
        inference,
        settings.meeting_notes_model,
        settings.meeting_notes_chunk_chars,
        settings.meeting_notes_max_chunks,
        memory_repository,
        commitment_repository,
    )
    return executor.run_once()
