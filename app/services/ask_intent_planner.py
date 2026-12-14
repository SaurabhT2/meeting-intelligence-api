"""Deterministic, extensible decomposition of natural-language Ask questions into N intents."""
from __future__ import annotations

import re
from typing import Any

_INTENT_PATTERNS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("meeting_count", "Meeting count", (r"\bhow many\b.{0,50}\bmeetings?\b", r"\b(count|number of)\b.{0,50}\bmeetings?\b")),
    ("meeting_list", "Meeting list", (r"\b(list|show|which)\b.{0,40}\bmeetings?\b", r"\bmeeting titles?\b")),
    ("decisions", "Decisions", (r"\b(decisions?|what was decided|what did we decide)\b",)),
    ("open_todos", "Open to-dos", (r"\b(to-?dos?|action items?|open tasks?|pending tasks?|commitments?)\b",)),
    ("overdue_todos", "Overdue to-dos", (r"\b(overdue|past due|late)\b.{0,35}\b(tasks?|to-?dos?|action items?|commitments?)\b", r"\b(overdue|past due)\b")),
    ("followups", "Follow-ups", (r"\b(follow[- ]?ups?|follow up|send.{0,20}(email|message|note))\b",)),
    ("summaries", "Meeting summaries", (r"\b(summar(y|ise|ize)|recap|key points?)\b",)),
    ("participants", "Participants", (r"\b(attendees?|participants?|who attended|who was there)\b",)),
    ("risks", "Risks and blockers", (r"\b(risks?|blockers?|issues|dependencies)\b",)),
    ("insights", "Insights and trends", (r"\b(insights?|trends?|patterns?)\b",)),
    ("duration", "Meeting duration", (r"\b(duration|how long|time spent)\b",)),
    ("topics", "Topics discussed", (r"\b(topics?|subjects?)\b.{0,30}\b(discussed|covered|raised)\b",)),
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
            (part for part in clauses if any(re.search(p, part, re.IGNORECASE) for p in patterns)),
            None,
        )
        if clause is None and any(re.search(p, normalized, re.IGNORECASE) for p in patterns):
            clause = normalized
        if clause is None or key in seen:
            continue
        seen.add(key)
        intents.append({
            "id": key,
            "label": label,
            "query": clause,
            "execution": (
                "deterministic_metadata" if key in {"meeting_count", "meeting_list"}
                else "deterministic_commitments" if key in {"open_todos", "overdue_todos"}
                else "grounded_semantic"
            ),
        })
    if not intents:
        intents.append({
            "id": "general_question",
            "label": "General meeting intelligence question",
            "query": normalized,
            "execution": "grounded_semantic",
        })
    return intents
