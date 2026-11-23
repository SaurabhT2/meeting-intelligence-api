import json
from datetime import date, datetime

import httpx

from app.schemas.meeting_notes import MeetingNotes

SYSTEM_PROMPT = """You create accurate, useful meeting notes from a transcript.
Return only one JSON object matching the requested schema. Every collection
field must always be a JSON array, including empty arrays when there is no
content; never use null or an object for key_points, decisions, action_items,
open_questions, or participants. Do not invent facts, attendees, owners, dates,
decisions, or commitments. Use null when an owner, due date, or timestamp is
not explicit. Distinguish a proposal from an agreed decision. Preserve
technical names and numbers. Keep the executive summary concise. When
transcript segments with timestamps are supplied, attach the closest
supporting start timestamp to each key point, decision, action, or question.
If speakers are labelled, use those labels when identifying participants or
action owners; never infer a person's real name from a speaker label."""


_LIST_FIELDS = ("key_points", "decisions", "action_items", "open_questions")
_EMPTY_VALUES = {"", "none", "null", "n/a", "na", "[]", "no items", "not applicable"}
_TEXT_ALIASES = {
    "key_points": ("point", "key_point", "insight", "summary"),
    "decisions": ("decision", "text"),
    "action_items": ("action", "task", "item", "text"),
    "open_questions": ("question", "text"),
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
        result["owner"] = _optional_text(point.get("owner"))
        result["due_date"] = _normalise_due_date(point.get("due_date"))
        result["status"] = _optional_text(point.get("status")) or "open"

    return result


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
        values = _collection_items(payload.get(field), field)
        normalised[field] = [
            point for item in values if (point := _normalise_point(item, field)) is not None
        ]

    participants = _collection_items(payload.get("participants"), "participants")
    normalised["participants"] = [
        person.strip() for person in participants if isinstance(person, str) and person.strip()
    ]

    return MeetingNotes.model_validate(normalised)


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
    ) -> tuple[MeetingNotes, str]:
        if not transcript.strip():
            raise ValueError("A non-empty transcript is required.")
        selected_model = model_override or self.model
        payload = {
            "model": selected_model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "Create structured meeting notes from this source data. "
                        "Return exactly one JSON object with fields: title, executive_summary, "
                        "key_points (array of text,start_seconds objects), decisions (array of "
                        "text,rationale,start_seconds objects), action_items (array of "
                        "text,owner,due_date,status,start_seconds objects), open_questions "
                        "(array of text,start_seconds objects), participants (array of strings). "
                        "Use [] for every empty collection, never null. "
                        "Do not add markdown fences.\n\n"
                        f"Speakers: {json.dumps(speakers or [], ensure_ascii=False)}\n"
                        f"Timestamped segments: {json.dumps(segments or [], ensure_ascii=False)}\n"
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
        return _normalise_notes_payload(content), selected_model

    def generate_chunked(
        self,
        transcript: str,
        segments: list[dict[str, object]] | None = None,
        speakers: list[dict[str, object]] | None = None,
        model_override: str | None = None,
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
            )
            partials.append(partial)

        if len(partials) == 1:
            return partials[0], selected_model

        return self._merge_partials(partials), selected_model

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
        return MeetingNotes(
            title=partials[0].title,
            executive_summary=" ".join(summaries),
            key_points=unique([point for item in partials for point in item.key_points]),
            decisions=unique([point for item in partials for point in item.decisions]),
            action_items=unique([point for item in partials for point in item.action_items]),
            open_questions=unique([point for item in partials for point in item.open_questions]),
            participants=participants,
        )
