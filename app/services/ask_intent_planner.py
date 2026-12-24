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
        (
            r"\b(to-?dos?|action items?|open tasks?|pending tasks?|commitments?)\b",
            r"\bactions?(?:\s+\w+){0,3}\s+(?:assigned|owned)\s+to\b",
            r"\b(including|with)\b.{0,30}\b(timestamp|timestamps|time)\b",
        ),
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
# Words after a qualifier preposition that only restate a date window, the owner, or the
# whole library. Anything else ("Acme", "pricing", "Priya", "the Acme call") narrows the
# question to an entity or topic that the unfiltered commitment listing cannot honour.
_GENERIC_AFTER_PREPOSITION = (
    r"(?:me|us|you|my|our|your|all|any|each|every|everyone|everything|today|yesterday|"
    r"tomorrow|tonight|this|that|these|those|last|next|past|previous|current|recent|"
    r"the\s+(?:last|next|past|previous|current|this|that)\b|"
    r"the\s+(?:meetings?|calls?|weeks?|months?|days?|year|quarter|library|selected)\b|"
    r"(?:\d{4}-\d{2}-\d{2}))"
)
_QUALIFIER = re.compile(
    r"\b(?:for|about|regarding|concerning|re|with|from|involving|related\s+to|"
    r"assigned\s+to|owned\s+by|belonging\s+to|raised\s+by|mentioned\s+by|on)\b\s+"
    rf"(?!{_GENERIC_AFTER_PREPOSITION}(?:\b|$))[A-Za-z0-9\"'][\w'\"-]*",
    re.IGNORECASE,
)
_TODO_TYPES = frozenset({"open_todos", "overdue_todos"})


def has_scope_qualifier(text: str) -> bool:
    """Return true when a clause narrows by entity, person or topic, not only by date."""
    return bool(_QUALIFIER.search(" ".join(str(text or "").split())))


def execution_for_intent(intent_type: str, query: str = "", scope_kind: str | None = None) -> str:
    """Choose deterministic or grounded execution for an intent instance.

    The deterministic commitment listing is owner- and date-scoped only. A to-do request
    that names an entity or topic ("open action items for Acme") must therefore use
    grounded retrieval, which matches commitments against the query text, instead of
    silently returning every open item.
    """
    if intent_type == "meeting_count":
        return "deterministic_metadata"
    if intent_type in _TODO_TYPES:
        return "grounded_semantic" if has_scope_qualifier(query) else "deterministic_commitments"
    if intent_type == "meeting_list":
        # A plain list of meetings in a known date window is metadata, not retrieval.
        # Qualified lists ("meetings with Priya") need transcript or entity matching.
        if scope_kind in {"relative_day", "date_range"} and not has_scope_qualifier(query):
            return "deterministic_metadata"
    return "grounded_semantic"


_SPLIT = re.compile(r"\s*(?:[,;?!]+|\band\b|\balso\b|\bplus\b)\s*", re.IGNORECASE)


def is_deterministic_request_fully_covered(question: str) -> bool:
    """Return true only when every clause is covered by a deterministic intent pattern."""
    normalized = " ".join(str(question or "").split()).strip(" .?!")
    if not normalized:
        return False
    clauses = [part.strip(" .?!") for part in _SPLIT.split(normalized) if part.strip(" .?!")]
    if not clauses:
        return False
    return all(
        any(
            re.search(pattern, clause, re.IGNORECASE)
            for _, _, patterns in _INTENT_PATTERNS
            for pattern in patterns
        )
        for clause in clauses
    )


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
        execution = execution_for_intent(key, clause)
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
    """Compose results by intent instance, preserving repeated types and isolated failures."""
    by_intent = deterministic_result.get("by_intent")
    if not isinstance(by_intent, dict):
        by_intent = {}
    # Backward compatibility for jobs checkpointed before per-instance dispatch.
    legacy_answer = str(deterministic_result.get("answer") or "").strip()
    legacy_citations = list(deterministic_result.get("citations") or [])
    semantic_by_id = {
        str(item.get("intent_id")): item
        for item in semantic_result.get("intent_results", [])
        if isinstance(item, dict) and item.get("intent_id")
    }
    parts: list[str] = []
    statuses: list[dict[str, str]] = []
    citations: list[dict[str, Any]] = []
    legacy_attached = False
    for intent in intent_plan:
        key = str(intent.get("id") or "")
        fragment = by_intent.get(key)
        semantic_item = semantic_by_id.get(key)
        if isinstance(fragment, dict):
            answer = str(fragment.get("answer") or "").strip()
            if answer:
                parts.append(answer)
            citations.extend(fragment.get("citations") or [])
            status = str(
                fragment.get("status")
                or ("unavailable" if fragment.get("abstained") else "completed")
            )
        elif semantic_item is not None:
            answer = str(semantic_item.get("answer") or "").strip()
            if answer:
                parts.append(answer)
            status = str(semantic_item.get("status") or "unverified")
        elif legacy_answer and intent.get("execution") in {
            "deterministic_metadata",
            "deterministic_commitments",
        }:
            # Older checkpoints contain one aggregate deterministic fragment.
            # Attach it once, but mark each deterministic intent independently.
            if not legacy_attached:
                parts.append(legacy_answer)
                citations.extend(legacy_citations)
                legacy_attached = True
            status = "completed"
        else:
            status = "unverified"
        statuses.append({"intent_id": key, "status": status})

    if semantic_by_id:
        citations.extend(
            citation
            for citation in semantic_result.get("citations", [])
            if isinstance(citation, dict)
        )
    if not by_intent and not semantic_by_id:
        parts = [
            value
            for value in (
                legacy_answer,
                str(semantic_result.get("answer") or "").strip(),
            )
            if value
        ]
        citations = legacy_citations + list(semantic_result.get("citations") or [])

    composed = {
        **semantic_result,
        "answer": "\n\n".join(part for part in parts if part),
        "citations": citations,
        "intent_results": statuses,
        "intent_count": len(intent_plan),
        "abstained": not bool(citations),
    }
    # Carry planner clarifications and scope coverage from the workflow checkpoint into
    # every terminal result, including partial and failure results.
    for passthrough in ("clarifications", "scope_coverage"):
        value = deterministic_result.get(passthrough)
        if value:
            composed[passthrough] = value
    return composed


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
            {
                "intent_id": str(item.get("id") or ""),
                "status": "unavailable",
                "answer": f"{item.get('label') or item.get('id')}: {message}",
            }
            for item in semantic_intents
        ],
        "unanswered_questions": [],
        "contradictions": [],
    }
