"""LLM-assisted semantic planning for natural-language Ask requests.

The planner identifies intent and query scope only. It never answers factual questions
or retrieves data; execution remains owner-scoped and deterministic/grounded downstream.
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from app.services.ask_intent_planner import execution_for_intent

# A plan larger than this is truncated rather than allowed to starve later intents of the
# shared evidence budget; the user is told which parts were not attempted.
MAX_ASK_INTENTS = 8

INTENT_CATALOG: dict[str, str] = {
    "meeting_count": "Count meetings or recordings in a requested time scope.",
    "meeting_list": "List meetings or identify meetings matching a description.",
    "decisions": "Find decisions, agreements, or conclusions.",
    "open_todos": "Find outstanding tasks, action items, or commitments.",
    "overdue_todos": "Find outstanding tasks past their due date.",
    "followups": "Find promised follow-ups or communications.",
    "summaries": "Summarize meetings or provide recaps and key points.",
    "participants": "Identify attendees, speakers, or participants.",
    "risks": "Identify risks, blockers, issues, or dependencies.",
    "insights": "Identify patterns, trends, or cross-meeting insights.",
    "duration": "Calculate meeting duration or time spent.",
    "topics": "Identify topics or subjects discussed.",
    "general_question": "A meeting-intelligence question not covered by another intent.",
}

PLANNER_SYSTEM_PROMPT = """You are the intent and scope planner for a
meeting-intelligence assistant.
Interpret the user's complete natural-language request, including paraphrases, implied intent,
multiple clauses, and requests containing three or more distinct intents.

Return JSON only:
{
  "intents": [
    {
      "id": "unique instance ID such as intent_1",
      "type": "one catalog ID",
      "query": "a standalone, precise question for this intent",
      "scope": {
        "kind": "all_time|relative_day|date_range|selected_meetings|unspecified",
        "relative_day": "today|yesterday|this_week|last_week|this_month|last_month|null",
        "start_date": "YYYY-MM-DD or null",
        "end_date": "YYYY-MM-DD or null"
      }
    }
  ],
  "overall_scope": "all_time|relative_day|date_range|selected_meetings|unspecified",
  "clarifications": []
}
Catalog:
{catalog}

Rules:
- Give every intent a unique instance id (intent_1, intent_2, ...), even when types repeat.
- Use type for the catalog category. Include every requested instance;
  do not impose a two-intent limit.
- Preserve the user's requested time scope. Do not invent dates.
- A meeting count without a time constraint is all_time, not unspecified.
- If the request refers to the current library without a date, use all_time.
- Keep each query standalone and retain entities/names mentioned by the user.
- Do not answer the question, estimate counts, or invent evidence.
- Use only catalog IDs. If none fit, use general_question.
- Do not turn a vague reference into a narrower scope.
"""


def build_intent_planning_request(question: str, model: str) -> dict[str, Any]:
    """Build a low-temperature JSON-only chat completion request."""
    catalog = "\n".join(f"- {key}: {description}" for key, description in INTENT_CATALOG.items())
    return {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": PLANNER_SYSTEM_PROMPT.replace("{catalog}", catalog),
            },
            {
                "role": "user",
                "content": json.dumps({"question": question}, ensure_ascii=False),
            },
        ],
    }


def _parse_payload(response: dict[str, Any]) -> dict[str, Any]:
    """Accept either a decoded local-agent response or an OpenAI chat response."""
    if isinstance(response.get("intents"), list):
        return response
    choices = response.get("choices")
    if isinstance(choices, list) and choices:
        message = (choices[0] or {}).get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            candidate = content.strip()
            candidate = re.sub(r"^\`\`\`(?:json)?\s*|\s*\`\`\`$", "", candidate, flags=re.I)
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
    raise ValueError("Intent planner returned no valid JSON object.")


def parse_intent_plan_response(response: dict[str, Any], original_question: str) -> dict[str, Any]:
    """Validate planner output, preserve N intents, and safely fall back on malformed items."""
    payload = _parse_payload(response)
    raw_intents = payload.get("intents")
    if not isinstance(raw_intents, list) or not raw_intents:
        raise ValueError("Intent planner returned an empty intent plan.")

    intents: list[dict[str, Any]] = []
    seen: set[str] = set()
    skipped_for_limit = 0
    for index, raw in enumerate(raw_intents, start=1):
        if not isinstance(raw, dict):
            continue
        intent_id = str(raw.get("id") or f"intent_{index}").strip()
        intent_type = str(raw.get("type") or "").strip()
        if not intent_type and intent_id in INTENT_CATALOG:
            intent_type = intent_id
        if intent_type not in INTENT_CATALOG or not intent_id or intent_id in seen:
            continue
        query = str(raw.get("query") or "").strip()
        if not query:
            continue
        if len(intents) >= MAX_ASK_INTENTS:
            skipped_for_limit += 1
            continue
        raw_scope = raw.get("scope") if isinstance(raw.get("scope"), dict) else {}
        kind = str(raw_scope.get("kind") or "unspecified")
        scope_error: str | None = None
        if kind not in {
            "all_time",
            "relative_day",
            "date_range",
            "selected_meetings",
            "unspecified",
        }:
            scope_error = "unsupported_scope_kind"
            kind = "unspecified"
        relative_day = raw_scope.get("relative_day")
        if relative_day not in {
            None,
            "today",
            "yesterday",
            "this_week",
            "last_week",
            "this_month",
            "last_month",
        }:
            relative_day = None
            scope_error = "unsupported_relative_period"
        if kind == "relative_day" and relative_day is None:
            scope_error = scope_error or "missing_relative_period"
        start_date = raw_scope.get("start_date")
        end_date = raw_scope.get("end_date")
        parsed_dates: dict[str, date] = {}
        for field, value in (("start_date", start_date), ("end_date", end_date)):
            if value is None:
                continue
            if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                scope_error = scope_error or "invalid_date"
                continue
            try:
                parsed_dates[field] = date.fromisoformat(value)
            except ValueError:
                scope_error = scope_error or "invalid_calendar_date"
        if kind == "date_range" and scope_error is None:
            if "start_date" not in parsed_dates or "end_date" not in parsed_dates:
                scope_error = "incomplete_date_range"
            elif parsed_dates["start_date"] > parsed_dates["end_date"]:
                scope_error = "reversed_date_range"
        # A scope the planner could not express must never widen into "all time".
        # The intent is kept so the user sees which part could not be answered.
        if scope_error is not None:
            kind = "unspecified"
            relative_day = None
            start_date = None
            end_date = None
        seen.add(intent_id)
        intent: dict[str, Any] = {
            "id": intent_id,
            "type": intent_type,
            "label": intent_type.replace("_", " ").title(),
            "query": query,
            "execution": (
                "grounded_semantic"
                if scope_error is not None
                else execution_for_intent(intent_type, query, kind)
            ),
            "scope": {
                "kind": kind,
                "relative_day": relative_day,
                "start_date": start_date,
                "end_date": end_date,
            },
        }
        if scope_error is not None:
            intent["scope_error"] = scope_error
        intents.append(intent)
    if not intents:
        raise ValueError("Intent planner returned no supported intents.")
    overall_scope = str(payload.get("overall_scope") or "unspecified")
    if overall_scope not in {
        "all_time",
        "relative_day",
        "date_range",
        "selected_meetings",
        "unspecified",
    }:
        overall_scope = "unspecified"
    clarifications = payload.get("clarifications")
    clarification_items = (
        [str(item).strip() for item in clarifications if str(item).strip()]
        if isinstance(clarifications, list)
        else []
    )
    if skipped_for_limit:
        clarification_items.append(
            f"Only the first {MAX_ASK_INTENTS} parts of your question were answered; "
            f"{skipped_for_limit} more were not attempted. Ask them separately."
        )
    return {
        "intents": intents,
        "overall_scope": overall_scope,
        "clarifications": clarification_items,
        "planner": "llm",
        "original_question": original_question,
    }
