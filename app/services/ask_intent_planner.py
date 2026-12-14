"""Deterministic, extensible decomposition of natural-language Ask questions into N intents."""

from __future__ import annotations

import re
from typing import Any

_INTENT_PATTERNS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "meeting_count",
        "Meeting count",
        (
            r"\bhow many\b.{0,50}\bmeetings?\b",
            r"\b(count|number of)\b.{0,50}\bmeetings?\b",
        ),
    ),
    (
        "meeting_list",
        "Meeting list",
        (
            r"\b(list|show|which)\b.{0,40}\bmeetings?\b",
            r"\bmeeting titles?\b",
        ),
    ),
    ("decisions", "Decisions", (r"\b(decisions?|what was decided|what did we decide)\b",)),
    (
        "open_todos",
        "Open to-dos",
        (r"\b(to-?dos?|action items?|open tasks?|pending tasks?|commitments?)\b",),
    ),
    (
        "overdue_todos",
        "Overdue to-dos",
        (
            r"\b(overdue|past due|late)\b.{0,35}\b(tasks?|to-?dos?|action items?|commitments?)\b",
            r"\b(overdue|past due)\b",
        ),
    ),
    (
        "followups",
        "Follow-ups",
        (r"\b(follow[- ]?ups?|follow up|send.{0,20}(email|message|note))\b",),
    ),
    ("summaries", "Meeting summaries", (r"\b(summar(y|ise|ize)|recap|key points?)\b",)),
    (
        "participants",
        "Participants",
        (r"\b(attendees?|participants?|who attended|who was there)\b",),
    ),
    ("risks", "Risks and blockers", (r"\b(risks?|blockers?|issues|dependencies)\b",)),
    ("insights", "Insights and trends", (r"\b(insights?|trends?|patterns?)\b",)),
    ("duration", "Meeting duration", (r"\b(duration|how long|time spent)\b",)),
    (
        "topics",
        "Topics discussed",
        (r"\b(topics?|subjects?)\b.{0,30}\b(discussed|covered|raised)\b",),
    ),
)
_SPLIT = re.compile(r"\s*(?:,|;|\band\b|\balso\b|\bplus\b)\s*", re.IGNORECASE)


def plan_ask_intents(question: str) -> list[dict[str, Any]]:
    """Return every distinct recognized intent without a fixed pairwise-combination ceiling."""
    normalized = " ".join(str(question or "").split())
    if not normalized:
        return []
    clauses = [part.strip(" .?!") for part in _SPLIT.split(normalized) if part.strip(" .?!")]
    intents: list[dict[str, Any]] = []
    seen: set[str] = set()
    for key, label, patterns in _INTENT_PATTERNS:
        clause = next(
            (
                part
                for part in clauses
                if any(re.search(pattern, part, re.IGNORECASE) for pattern in patterns)
            ),
            None,
        )
        if clause is None and any(
            re.search(pattern, normalized, re.IGNORECASE) for pattern in patterns
        ):
            clause = normalized
        if clause is None or key in seen:
            continue
        seen.add(key)
        if key == "meeting_count":
            execution = "deterministic_metadata"
        elif key == "meeting_list":
            execution = "grounded_semantic"
        elif key in {"open_todos", "overdue_todos"}:
            execution = "deterministic_commitments"
        else:
            execution = "grounded_semantic"
        intents.append(
            {
                "id": key,
                "label": label,
                "query": clause,
                "execution": execution,
            }
        )
    if not intents:
        intents.append(
            {
                "id": "general_question",
                "label": "General meeting intelligence question",
                "query": normalized,
                "execution": "grounded_semantic",
            }
        )
    return intents


def compose_intent_results(
    semantic_result: dict[str, Any],
    deterministic_result: dict[str, Any],
    intent_plan: list[dict[str, Any]],
) -> dict[str, Any]:
    """Fuse deterministic results with independently validated semantic intent results."""
    deterministic_answer = str(deterministic_result.get("answer") or "").strip()
    semantic_answer = str(semantic_result.get("answer") or "").strip()
    parts = [part for part in (deterministic_answer, semantic_answer) if part]
    semantic_statuses = {
        str(item.get("intent_id")): str(item.get("status") or "unverified")
        for item in semantic_result.get("intent_results", [])
        if isinstance(item, dict) and item.get("intent_id")
    }
    statuses = []
    for intent in intent_plan:
        key = str(intent.get("id") or "")
        execution = intent.get("execution")\n        intent_type = str(intent.get("type") or key)
        if execution == "deterministic_metadata" or intent_type == "meeting_count":
            status = "completed"
        elif intent_type == "open_todos":
            status = (
                "unavailable"
                if deterministic_result.get("todo_retrieval_status") == "unavailable"
                else "completed"
            )
        elif intent_type == "overdue_todos":
            status = (
                "unavailable"
                if deterministic_result.get("overdue_todo_retrieval_status") == "unavailable"
                else "completed"
            )
        else:
            status = semantic_statuses.get(key, "unverified")
        statuses.append({"intent_id": key, "status": status})
    citations = list(deterministic_result.get("citations") or [])
    citations.extend(semantic_result.get("citations") or [])
    return {
        **semantic_result,
        "answer": "\n\n".join(parts),
        "citations": citations,
        "intent_results": statuses,
        "intent_count": len(intent_plan),
        "abstained": not bool(citations),
    }


def unavailable_semantic_result(
    intent_plan: list[dict[str, Any]],
    message: str,
) -> dict[str, Any]:
    """Create isolated unavailable statuses when semantic retrieval or inference fails."""
    semantic_intents = [
        item for item in intent_plan if item.get("execution") == "grounded_semantic"
    ]
    return {
        "answer": "\n\n".join(
            f"{item.get('label') or item.get('id')}: {message}" for item in semantic_intents
        ),
        "citations": [],
        "confidence": "low",
        "abstained": True,
        "intent_results": [
            {"intent_id": str(item.get("id") or ""), "status": "unavailable"}
            for item in semantic_intents
        ],
        "unanswered_questions": [],
        "contradictions": [],
    }
