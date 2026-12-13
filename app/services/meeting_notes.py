import json
import logging
import re
from datetime import date, datetime

import httpx

from app.schemas.meeting_notes import MeetingNotes

logger = logging.getLogger(__name__)

_NUMBERED_ITEM = re.compile(r"(?<!\S)(?:\d{1,2}[.)]|[-•])\s+")

SYSTEM_PROMPT = """You create accurate, useful meeting notes from a transcript.
Return only one JSON object matching the requested schema. Every collection
field must always be a JSON array, including empty arrays when there is no
content; never use null or an object for a requested collection, including
template-defined sections and participants. Do not invent facts, attendees, owners, dates,
decisions, or commitments. Use null when an owner, due date, or timestamp is
not explicit. Distinguish a proposal from an agreed decision. Only put actions
explicitly agreed or assigned in action_items; put useful but unagreed next steps
in suggested_actions. Extract recurring themes, material risks, opportunities,
stakeholder positions and evidence-grounded recommendations into their own
collections. Capture sentiment only when a participant explicitly expresses it
in words; do not infer sentiment from voice tone, speaking volume or model
intuition. Preserve technical names and numbers. Keep the executive summary concise. When
transcript segments with timestamps are supplied, attach the closest
supporting start timestamp to each extracted evidence item, including key points,
decisions, actions, questions, themes, risks, opportunities, stakeholder positions,
sentiment observations and recommendations. Each collection entry must contain exactly
one atomic point, decision, question, theme, risk, opportunity, recommendation or action.
Never combine multiple points into a numbered or bulleted list inside one text field.
Split separate commitments into separate action_items, with one action per item. Keep
key_points concise and independently understandable. Do not duplicate the same statement
across categories. If no explicit decision or commitment exists, return an empty array.
If output language is auto, identify the dominant language of the transcript and write
ALL natural-language output fields consistently in that language; do not mix languages.
Preserve proper nouns, product names, acronyms and short quoted terms in their original form.
If speakers are labelled, use those labels when identifying participants or
action owners; never infer a person's real name from a speaker label."""


_LIST_FIELDS = (
    "key_points",
    "decisions",
    "action_items",
    "open_questions",
    "themes",
    "risks",
    "opportunities",
    "stakeholder_positions",
    "sentiment_observations",
    "recommendations",
    "suggested_actions",
)
_EMPTY_VALUES = {"", "none", "null", "n/a", "na", "[]", "no items", "not applicable"}
_TEXT_ALIASES = {
    "key_points": ("point", "key_point", "insight", "summary"),
    "decisions": ("decision", "text"),
    "action_items": ("action", "task", "item", "text"),
    "open_questions": ("question", "text"),
    "themes": ("theme", "text"),
    "risks": ("risk", "blocker", "text"),
    "opportunities": ("opportunity", "text"),
    "stakeholder_positions": ("position", "viewpoint", "text"),
    "sentiment_observations": ("sentiment", "concern", "reaction", "text"),
    "recommendations": ("recommendation", "text"),
    "suggested_actions": ("action", "suggestion", "text"),
}


def _collection_items(value: object, field: str) -> list[object]:
    """Coerce common LLM collection shapes into a list without inventing content."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in (field, "items", "entries", "values", "results"):
            nested = value.get(key)
            if isinstance(nested, list):
                return nested
        return [value]
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.casefold() in _EMPTY_VALUES or stripped.casefold().startswith("no "):
            return []
        return [stripped]
    return []


def _optional_text(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _normalise_due_date(value: object) -> str | None:
    """Accept only explicit calendar dates; discard relative or ambiguous dates."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str) or not value.strip():
        return None
    candidate = value.strip()
    try:
        return date.fromisoformat(candidate[:10]).isoformat()
    except ValueError:
        pass
    for pattern in ("%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(candidate, pattern).date().isoformat()
        except ValueError:
            continue
    return None


def _split_compound_text(value: str) -> list[str]:
    """Split model-returned numbered/bulleted lists into atomic evidence entries."""
    text = value.strip()
    if not text:
        return []
    matches = list(_NUMBERED_ITEM.finditer(text))
    if len(matches) < 2:
        return [text]
    parts: list[str] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        item = text[match.end() : end].strip()
        if item:
            parts.append(item)
    return parts or [text]


def _normalise_point(value: object, field: str) -> dict[str, object] | None:
    if isinstance(value, str):
        point: dict[str, object] = {"text": value.strip()}
    elif isinstance(value, dict):
        point = dict(value)
        if not isinstance(point.get("text"), str):
            for alias in _TEXT_ALIASES.get(field, ("text",)):
                candidate = point.get(alias)
                if isinstance(candidate, str) and candidate.strip():
                    point["text"] = candidate.strip()
                    break
    else:
        return None

    text = _optional_text(point.get("text"))
    if text is None:
        return None
    result: dict[str, object] = {"text": text}

    start_seconds = point.get("start_seconds")
    if start_seconds is not None:
        try:
            numeric_start = float(start_seconds)
        except (TypeError, ValueError):
            numeric_start = -1
        if numeric_start >= 0 and numeric_start < float("inf"):
            result["start_seconds"] = numeric_start

    if field == "decisions":
        result["rationale"] = _optional_text(point.get("rationale"))
    elif field == "action_items":
        result["owner"] = (
            _optional_text(point.get("owner"))
            or _optional_text(point.get("party"))
            or _optional_text(point.get("assignee"))
            or _optional_text(point.get("responsible_party"))
        )
        result["due_date"] = _normalise_due_date(point.get("due_date") or point.get("deadline"))
        result["status"] = _optional_text(point.get("status")) or "open"

    return result


def _ensure_executive_summary(notes: MeetingNotes) -> MeetingNotes:
    """Fill a missing summary from extracted evidence without inventing facts."""
    if notes.executive_summary.strip():
        return notes

    evidence: list[str] = []
    for field in (
        "key_points",
        "decisions",
        "themes",
        "risks",
        "opportunities",
        "stakeholder_positions",
        "recommendations",
        "open_questions",
        "action_items",
        "suggested_actions",
        "sentiment_observations",
    ):
        evidence.extend(item.text.strip() for item in getattr(notes, field) if item.text.strip())
    if not evidence:
        evidence = [
            item.text.strip()
            for section in notes.sections
            for item in section.items
            if item.text.strip()
        ]
    if not evidence:
        return notes

    summary = "The discussion covered " + "; ".join(evidence[:3]).rstrip()
    if not summary.endswith((".", "!", "?")):
        summary += "."
    return notes.model_copy(update={"executive_summary": summary})


def _normalise_notes_payload(content: str) -> MeetingNotes:
    """Normalise frequent local-model JSON variations, then enforce the API schema."""
    candidate = content.strip()
    if candidate.startswith("```"):
        lines = candidate.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        candidate = "\n".join(lines).strip()

    payload = json.loads(candidate)
    if not isinstance(payload, dict):
        raise ValueError("Meeting-notes model response must be a JSON object.")

    for wrapper in ("meeting_notes", "notes", "result"):
        nested = payload.get(wrapper)
        if isinstance(nested, dict) and not any(
            key in payload for key in ("title", "executive_summary", "summary")
        ):
            payload = nested
            break

    executive_summary = payload.get("executive_summary")
    if not isinstance(executive_summary, str):
        executive_summary = _optional_text(payload.get("summary")) or ""

    normalised: dict[str, object] = {
        "title": _optional_text(payload.get("title")) or "Meeting notes",
        "executive_summary": executive_summary,
    }

    for field in _LIST_FIELDS:
        source_value = payload.get(field)
        if field == "key_points" and not source_value:
            source_value = payload.get("highlights") or payload.get("key_highlights")
        elif field == "decisions" and not source_value:
            source_value = payload.get("decision_points") or payload.get("agreed_decisions")
        elif field == "open_questions" and not source_value:
            source_value = payload.get("unresolved_questions")
        values = _collection_items(source_value, field)
        expanded_values: list[object] = []
        for item in values:
            if isinstance(item, str):
                expanded_values.extend(_split_compound_text(item))
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                split_texts = _split_compound_text(item["text"])
                if len(split_texts) > 1:
                    expanded_values.extend({**item, "text": part} for part in split_texts)
                else:
                    expanded_values.append(item)
            else:
                expanded_values.append(item)
        normalised[field] = [
            point
            for item in expanded_values
            if (point := _normalise_point(item, field)) is not None
        ]

    participants = _collection_items(payload.get("participants"), "participants")
    normalised["participants"] = [
        person.strip() for person in participants if isinstance(person, str) and person.strip()
    ]

    sections: list[dict[str, object]] = []
    for index, section_value in enumerate(_collection_items(payload.get("sections"), "sections")):
        if not isinstance(section_value, dict):
            continue
        key = _optional_text(section_value.get("key")) or f"section_{index + 1}"
        heading = _optional_text(section_value.get("heading")) or key.replace("_", " ").title()
        section_items: list[dict[str, object]] = []
        for item_value in _collection_items(section_value.get("items"), "items"):
            point = _normalise_point(item_value, "section")
            if point is None:
                continue
            if isinstance(item_value, dict):
                for field in ("owner", "rationale", "status"):
                    optional_value = _optional_text(item_value.get(field))
                    if optional_value is not None:
                        point[field] = optional_value
                due_date = _normalise_due_date(item_value.get("due_date"))
                if due_date is not None:
                    point["due_date"] = due_date
            section_items.append(point)
        sections.append({"key": key, "heading": heading, "items": section_items})
    normalised["sections"] = sections

    # Some local models return the requested taxonomy as named sections even when
    # the canonical top-level collections were requested. Promote those section
    # items into the canonical fields so downstream consumers see one consistent
    # intelligence shape; never synthesize evidence that the model did not return.
    section_aliases = {
        "key_points": {"key_points", "key points", "highlights", "discussion points"},
        "decisions": {"decisions", "decision"},
        "action_items": {"action_items", "action items", "actions", "commitments", "next steps"},
        "open_questions": {"open_questions", "open questions", "questions"},
        "themes": {"themes", "theme"},
        "risks": {"risks", "risk", "blockers"},
        "opportunities": {"opportunities", "opportunity"},
        "stakeholder_positions": {"stakeholder_positions", "stakeholder positions", "positions"},
        "sentiment_observations": {"sentiment_observations", "sentiment observations", "sentiment"},
        "recommendations": {"recommendations", "recommendation"},
        "suggested_actions": {"suggested_actions", "suggested actions", "follow-ups", "follow ups"},
    }
    for field, aliases in section_aliases.items():
        if normalised[field]:
            continue
        matching_items = []
        for section in sections:
            section_key = str(section["key"]).strip().casefold().replace("-", "_")
            section_heading = str(section["heading"]).strip().casefold()
            normalized_aliases = {alias.replace(" ", "_").replace("-", "_") for alias in aliases}
            if section_key in normalized_aliases or section_heading in aliases:
                matching_items.extend(section["items"])
        normalised[field] = [
            point for item in matching_items if (point := _normalise_point(item, field)) is not None
        ]

    notes = MeetingNotes.model_validate(normalised)
    has_evidence = any(getattr(notes, field) for field in _LIST_FIELDS) or any(
        section.items for section in notes.sections
    )
    if not notes.executive_summary.strip() and not has_evidence:
        raise ValueError(
            "MEETING_NOTES_EMPTY_MODEL_OUTPUT: model returned no summary or evidence items."
        )
    notes = _ensure_executive_summary(notes)
    if not notes.executive_summary.strip():
        raise ValueError(
            "MEETING_NOTES_SUMMARY_MISSING: generated notes have evidence but no usable summary."
        )
    return notes


def _ground_notes_to_source(
    notes: MeetingNotes,
    source_text: str,
    segments: list[dict] | None = None,
) -> MeetingNotes:
    source = source_text.casefold()
    stopwords = {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "the",
        "to",
        "was",
        "were",
        "with",
    }

    def tokens(value: str) -> set[str]:
        return {
            token
            for token in re.findall(r"[a-z0-9]+", value.casefold())
            if len(token) > 2 and token not in stopwords
        }

    def timestamp_is_supported(start_seconds: float | None, text: str) -> bool:
        if start_seconds is None or not segments:
            return True
        nearest = None
        nearest_distance = float("inf")
        for segment in segments:
            try:
                segment_start = float(segment.get("start", segment.get("start_seconds", 0)))
                segment_end = float(segment.get("end", segment.get("end_seconds", segment_start)))
            except (TypeError, ValueError):
                continue
            if segment_start <= float(start_seconds) <= segment_end:
                distance = 0.0
            else:
                distance = min(
                    abs(float(start_seconds) - segment_start),
                    abs(float(start_seconds) - segment_end),
                )
            if distance < nearest_distance:
                nearest = segment
                nearest_distance = distance
        if nearest is None or nearest_distance > 15:
            return False
        segment_text = str(nearest.get("text") or "")
        return bool(tokens(text) & tokens(segment_text))

    def grounded_due_date(value: date | None) -> date | None:
        if value is None:
            return None
        candidates = {
            value.isoformat(),
            value.strftime("%B %d, %Y"),
            value.strftime("%b %d, %Y"),
            value.strftime("%d %B %Y"),
            value.strftime("%d %b %Y"),
        }
        return value if any(candidate.casefold() in source for candidate in candidates) else None

    def grounded_owner(value: str | None) -> str | None:
        return value if value and value.casefold() in source else None

    def grounded_status(value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().casefold().replace("-", "_").replace(" ", "_")
        if normalized in {"not_started", "pending", "todo", "to_do", "open"}:
            return "open"
        if normalized in {"in_progress", "started", "active"}:
            return "in_progress"
        if normalized in {"done", "complete", "completed", "closed"}:
            return "completed"
        return normalized

    def ground_point(point):
        if point.start_seconds is None or timestamp_is_supported(point.start_seconds, point.text):
            return point
        return point.model_copy(update={"start_seconds": None})

    def ground_action(item):
        updates = {}
        if item.owner and not grounded_owner(item.owner):
            updates["owner"] = None
        due_date = grounded_due_date(item.due_date)
        if item.due_date is not None and due_date is None:
            updates["due_date"] = None
        status = grounded_status(item.status)
        if status != item.status:
            updates["status"] = status
        if item.start_seconds is not None and not timestamp_is_supported(
            item.start_seconds, item.text
        ):
            updates["start_seconds"] = None
        return item.model_copy(update=updates) if updates else item

    def grounded_stakeholder_position(point) -> bool:
        names = re.findall(r"\b[A-Z][a-z]{2,}\b", point.text)
        return all(name.casefold() in source for name in names)

    participants = [
        participant for participant in notes.participants if participant.casefold() in source
    ]
    stakeholder_positions = [
        point for point in notes.stakeholder_positions if grounded_stakeholder_position(point)
    ]
    sections = [
        section.model_copy(
            update={
                "items": [
                    item.model_copy(
                        update={
                            "owner": grounded_owner(item.owner),
                            "due_date": grounded_due_date(item.due_date),
                            "status": grounded_status(item.status),
                            "start_seconds": (
                                item.start_seconds
                                if timestamp_is_supported(item.start_seconds, item.text)
                                else None
                            ),
                        }
                    )
                    for item in section.items
                ]
            }
        )
        for section in notes.sections
    ]

    return notes.model_copy(
        update={
            "participants": participants,
            "key_points": [ground_point(item) for item in notes.key_points],
            "decisions": [ground_point(item) for item in notes.decisions],
            "action_items": [ground_action(item) for item in notes.action_items],
            "open_questions": [ground_point(item) for item in notes.open_questions],
            "themes": [ground_point(item) for item in notes.themes],
            "risks": [ground_point(item) for item in notes.risks],
            "opportunities": [ground_point(item) for item in notes.opportunities],
            "stakeholder_positions": [ground_point(item) for item in stakeholder_positions],
            "sentiment_observations": [ground_point(item) for item in notes.sentiment_observations],
            "recommendations": [ground_point(item) for item in notes.recommendations],
            "suggested_actions": [ground_point(item) for item in notes.suggested_actions],
            "sections": sections,
        }
    )


class MeetingNotesService:
    """OpenAI-compatible local LLM client (Ollama, LM Studio, or llama.cpp)."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout_seconds: float = 240.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._headers = {"Content-Type": "application/json"}
        if api_key:
            self._headers["Authorization"] = f"Bearer {api_key}"

    def generate(
        self,
        transcript: str,
        segments: list[dict[str, object]] | None = None,
        speakers: list[dict[str, object]] | None = None,
        model_override: str | None = None,
        template: dict[str, object] | None = None,
        human_notes: list[dict[str, object]] | None = None,
        tone: str = "professional",
        output_language: str = "auto",
    ) -> tuple[MeetingNotes, str]:
        if not transcript.strip():
            raise ValueError("A non-empty transcript is required.")
        selected_model = model_override or self.model
        if template:
            template_name = str(template.get("name") or "Custom template")
            template_prompt = str(template.get("prompt") or "")
            template_sections = template.get("sections") or []
            system_prompt = (
                SYSTEM_PROMPT
                + f"\n\nUse the following meeting-notes template: {template_name}. "
                + template_prompt
            )
            output_contract = (
                "Return exactly one JSON object with fields title, executive_summary, "
                "participants, key_points, decisions, action_items, open_questions, themes, "
                "risks, opportunities, stakeholder_positions, sentiment_observations, "
                "recommendations, suggested_actions, and sections. Every canonical collection "
                "must be an array and must be populated independently from transcript evidence; "
                "use [] only when that category is genuinely unsupported. The template sections "
                "are an additional presentation of relevant evidence, not a replacement for the "
                "canonical collections. Sections are arrays of objects with key, heading and "
                "items; each item has text and optional start_seconds, owner, due_date, rationale "
                "and status. Use the exact section keys and headings from this template. Populate "
                "every canonical collection and each template section supported by the transcript. "
                "Do not return an entirely empty notes object when discussion is present. Never "
                "invent facts. "
                f"Template sections: {json.dumps(template_sections, ensure_ascii=False)}."
            )
        else:
            system_prompt = SYSTEM_PROMPT
            output_contract = (
                "Return exactly one JSON object with fields: title, executive_summary, "
                "key_points, decisions, open_questions, themes, risks, opportunities, "
                "stakeholder_positions, sentiment_observations, recommendations, "
                "and suggested_actions (arrays of "
                "text,start_seconds objects); decisions may also include rationale. "
                "action_items must contain only explicitly agreed or assigned actions "
                "(array of text,owner,due_date,status,start_seconds objects). Keep "
                "unagreed next steps in suggested_actions, not action_items. "
                "participants is an array of strings. Include only evidence-supported "
                "insights. Use [] for every empty collection, never null."
            )

        tone_instructions = {
            "professional": ("Use a clear, neutral, professional business tone."),
            "concise": (
                "Use concise, high-signal wording. Remove repetition without dropping evidence."
            ),
            "warm": (
                "Use a warm, approachable tone while remaining accurate and business-appropriate."
            ),
            "executive": (
                "Use an executive tone focused on outcomes, decisions, risks and "
                "accountable actions."
            ),
        }
        language_names = {
            "en": "English",
            "hi": "Hindi",
            "zh": "Chinese",
            "ja": "Japanese",
            "ko": "Korean",
        }
        language_instruction = (
            "Write all natural-language fields in the same language as the transcript."
            if output_language == "auto"
            else (
                f"Write all natural-language fields in "
                f"{language_names.get(output_language, 'English')}. "
                "Preserve proper nouns, product names, acronyms and quoted source text."
            )
        )
        system_prompt += (
            "\n\nOutput preferences: "
            + tone_instructions.get(tone, tone_instructions["professional"])
            + " "
            + language_instruction
        )
        payload = {
            "model": selected_model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": (
                        "Create accurate meeting notes from this source data. "
                        + output_contract
                        + " Do not add markdown fences.\n\n"
                        f"Speakers: {json.dumps(speakers or [], ensure_ascii=False)}\n"
                        f"Timestamped segments: {json.dumps(segments or [], ensure_ascii=False)}\n"
                        "User notes (context only; not transcript evidence): "
                        f"{json.dumps(human_notes or [], ensure_ascii=False)}\n"
                        f"Transcript:\n{transcript}"
                    ),
                },
            ],
        }
        response = self._client.post(
            f"{self.base_url}/chat/completions",
            headers=self._headers,
            json=payload,
        )
        response.raise_for_status()
        body = response.json()
        content = body["choices"][0]["message"]["content"]
        return _ground_notes_to_source(
            _normalise_notes_payload(content), transcript, segments or []
        ), selected_model

    def generate_chunked(
        self,
        transcript: str,
        segments: list[dict[str, object]] | None = None,
        speakers: list[dict[str, object]] | None = None,
        model_override: str | None = None,
        template: dict[str, object] | None = None,
        human_notes: list[dict[str, object]] | None = None,
        tone: str = "professional",
        output_language: str = "auto",
        chunk_chars: int = 16000,
        max_chunks: int = 40,
    ) -> tuple[MeetingNotes, str]:
        """Summarize long meetings in bounded windows and merge without losing evidence."""
        if not transcript.strip():
            raise ValueError("A non-empty transcript is required.")
        if chunk_chars < 1000 or max_chunks < 1:
            raise ValueError("Chunk configuration is invalid.")

        chunks = self._build_chunks(transcript, segments or [], chunk_chars)
        if len(chunks) > max_chunks:
            raise ValueError("Transcript exceeds the configured meeting-notes chunk limit.")

        partials: list[MeetingNotes] = []
        selected_model = model_override or self.model
        for chunk_text, chunk_segments in chunks:
            partial, selected_model = self.generate(
                transcript=chunk_text,
                segments=chunk_segments,
                speakers=speakers,
                model_override=selected_model,
                template=template,
                human_notes=human_notes,
                tone=tone,
                output_language=output_language,
            )
            partials.append(partial)

        if len(partials) == 1:
            return partials[0], selected_model

        merged = self._merge_partials(partials)
        if template is not None:
            return merged, selected_model
        try:
            synthesized = self._synthesize_merged(
                merged,
                model_override=selected_model,
                tone=tone,
                output_language=output_language,
            )
            return synthesized, selected_model
        except Exception:
            # The synthesis pass is an enhancement, not a dependency for meeting
            # completion. Preserve valid chunk-level evidence if it is unavailable.
            logger.exception("Global meeting synthesis failed; using merged chunk evidence.")
            return merged, selected_model

    @staticmethod
    def _build_chunks(
        transcript: str,
        segments: list[dict[str, object]],
        chunk_chars: int,
    ) -> list[tuple[str, list[dict[str, object]]]]:
        if not segments:
            remaining = transcript.strip()
            chunks: list[tuple[str, list[dict[str, object]]]] = []
            while remaining:
                if len(remaining) <= chunk_chars:
                    piece, remaining = remaining, ""
                else:
                    split_at = remaining.rfind(" ", 0, chunk_chars + 1)
                    if split_at < chunk_chars // 2:
                        split_at = chunk_chars
                    piece, remaining = remaining[:split_at], remaining[split_at:].strip()
                chunks.append((piece, []))
            return chunks

        chunks = []
        current: list[dict[str, object]] = []
        current_text: list[str] = []
        current_size = 0
        for segment in segments:
            text = str(segment.get("text", "")).strip()
            if not text:
                continue
            speaker = str(segment.get("speaker_id") or "")
            start = segment.get("start")
            prefix = f"[{start}s]" if start is not None else ""
            if speaker:
                prefix = f"{prefix} [{speaker}]".strip()
            line = f"{prefix} {text}".strip()
            if current and current_size + len(line) > chunk_chars:
                chunks.append(("\n".join(current_text), current))
                current, current_text, current_size = [], [], 0
            current.append(segment)
            current_text.append(line)
            current_size += len(line) + 1
        if current:
            chunks.append(("\n".join(current_text), current))
        if not chunks:
            return MeetingNotesService._build_chunks(transcript, [], chunk_chars)
        return chunks

    @staticmethod
    def _merge_partials(partials: list[MeetingNotes]) -> MeetingNotes:
        def unique(items):
            seen = set()
            merged = []
            for item in items:
                key = item.text.strip().casefold()
                if key and key not in seen:
                    seen.add(key)
                    merged.append(item)
            return merged

        summaries = []
        for item in partials:
            summary = item.executive_summary.strip()
            if summary and summary not in summaries:
                summaries.append(summary)
        participants = list(
            dict.fromkeys(person for item in partials for person in item.participants)
        )
        section_map: dict[str, dict[str, object]] = {}
        for partial in partials:
            for section in partial.sections:
                target = section_map.setdefault(
                    section.key,
                    {"key": section.key, "heading": section.heading, "items": []},
                )
                existing = {str(item.get("text", "")).casefold() for item in target["items"]}
                for item in section.items:
                    if item.text.casefold() not in existing:
                        target["items"].append(item.model_dump(mode="json"))
                        existing.add(item.text.casefold())
        return MeetingNotes(
            title=partials[0].title,
            executive_summary=" ".join(summaries),
            key_points=unique([point for item in partials for point in item.key_points]),
            decisions=unique([point for item in partials for point in item.decisions]),
            action_items=unique([point for item in partials for point in item.action_items]),
            open_questions=unique([point for item in partials for point in item.open_questions]),
            themes=unique([point for item in partials for point in item.themes]),
            risks=unique([point for item in partials for point in item.risks]),
            opportunities=unique([point for item in partials for point in item.opportunities]),
            stakeholder_positions=unique(
                [point for item in partials for point in item.stakeholder_positions]
            ),
            sentiment_observations=unique(
                [point for item in partials for point in item.sentiment_observations]
            ),
            recommendations=unique([point for item in partials for point in item.recommendations]),
            suggested_actions=unique(
                [point for item in partials for point in item.suggested_actions]
            ),
            participants=participants,
            sections=list(section_map.values()),
        )

    def _synthesize_merged(
        self,
        intelligence: MeetingNotes,
        model_override: str | None = None,
        tone: str = "professional",
        output_language: str = "auto",
    ) -> MeetingNotes:
        """Create a coherent meeting-level synthesis from chunk extractions.

        Source evidence collections remain authoritative and are never replaced by
        the synthesis pass. The model may improve the summary and add cross-chunk
        insights, but it cannot create commitments or overwrite evidence records.
        """
        selected_model = model_override or self.model
        prompt = (
            SYSTEM_PROMPT + "\n\nYou are synthesizing structured, chunk-level meeting extractions, "
            "not a raw transcript. Produce one coherent meeting-level executive summary "
            "and identify only cross-chunk themes, risks, opportunities, stakeholder "
            "positions, explicit sentiment observations, recommendations and "
            "suggested actions supported by the supplied "
            "evidence. Do not create new decisions, commitments, owners, dates or facts. "
            "Do not repeat the chunk summaries verbatim. Preserve source timestamps for "
            "insights when available. An empty collection is correct when evidence is absent."
        )
        contract = (
            "Return one JSON object with title, executive_summary, themes, risks, "
            "opportunities, stakeholder_positions, sentiment_observations, "
            "recommendations and suggested_actions. "
            "Each insight collection is an array of objects with text and optional "
            "start_seconds. Return [] for unsupported collections."
        )
        language_names = {
            "en": "English",
            "hi": "Hindi",
            "zh": "Chinese",
            "ja": "Japanese",
            "ko": "Korean",
        }
        language = (
            "Write in the same language as the source extractions."
            if output_language == "auto"
            else (
                "Write all natural-language fields in "
                f"{language_names.get(output_language, 'English')}."
            )
        )
        tone_text = {
            "professional": "Use a clear, neutral business tone.",
            "concise": "Use concise, high-signal wording.",
            "warm": "Use a warm, approachable business tone.",
            "executive": "Use an executive tone focused on outcomes and implications.",
        }.get(tone, "Use a clear, neutral business tone.")
        payload = {
            "model": selected_model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": prompt + "\n\n" + tone_text + " " + language},
                {
                    "role": "user",
                    "content": (
                        contract
                        + "\n\nStructured chunk extractions JSON:\n"
                        + json.dumps(intelligence.model_dump(mode="json"), ensure_ascii=False)
                    ),
                },
            ],
        }
        response = self._client.post(
            f"{self.base_url}/chat/completions",
            headers=self._headers,
            json=payload,
        )
        response.raise_for_status()
        body = response.json()
        synthesized = _normalise_notes_payload(body["choices"][0]["message"]["content"])

        def unique(items):
            seen: set[str] = set()
            result = []
            for item in items:
                key = item.text.strip().casefold()
                if key and key not in seen:
                    seen.add(key)
                    result.append(item)
            return result

        return intelligence.model_copy(
            update={
                "executive_summary": (
                    synthesized.executive_summary or intelligence.executive_summary
                ),
                "themes": unique(intelligence.themes + synthesized.themes),
                "risks": unique(intelligence.risks + synthesized.risks),
                "opportunities": unique(intelligence.opportunities + synthesized.opportunities),
                "stakeholder_positions": unique(
                    intelligence.stakeholder_positions + synthesized.stakeholder_positions
                ),
                "sentiment_observations": unique(
                    intelligence.sentiment_observations + synthesized.sentiment_observations
                ),
                "recommendations": unique(
                    intelligence.recommendations + synthesized.recommendations
                ),
                "suggested_actions": unique(
                    intelligence.suggested_actions + synthesized.suggested_actions
                ),
            }
        )

    def transform_intelligence(
        self,
        intelligence: MeetingNotes,
        template: dict[str, object],
        model_override: str | None = None,
        tone: str = "professional",
        output_language: str = "auto",
    ) -> tuple[MeetingNotes, str]:
        """Render canonical intelligence into a template without re-reading the transcript."""
        source = intelligence.model_dump(mode="json")
        prompt = (
            "Transform the canonical meeting intelligence below into the requested "
            "template. Treat it as the only source of truth. Do not invent, infer, "
            "or add facts, owners, dates, decisions, or commitments. Preserve all "
            "evidence text and timestamps. Map existing evidence into the requested "
            "sections; omit unsupported items. Return only the template sections, "
            "title, executive_summary, and participants.\n\n"
            "Canonical intelligence JSON:\n" + json.dumps(source, ensure_ascii=False)
        )
        rendered, model_name = self.generate(
            transcript=prompt,
            template=template,
            model_override=model_override,
            tone=tone,
            output_language=output_language,
        )
        # Keep canonical evidence fields intact; the template is a presentation layer.
        result = intelligence.model_copy(
            update={
                "title": rendered.title or intelligence.title,
                "executive_summary": rendered.executive_summary or intelligence.executive_summary,
                "participants": rendered.participants or intelligence.participants,
                "sections": rendered.sections,
            }
        )
        return result, model_name
