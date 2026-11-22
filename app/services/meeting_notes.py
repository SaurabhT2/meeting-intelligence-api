import json
from typing import Any

import httpx

from app.schemas.meeting_notes import MeetingNotes


SYSTEM_PROMPT = """You create accurate, useful meeting notes from a transcript.
Return only JSON matching the requested schema. Do not invent facts, attendees,
owners, dates, decisions, or commitments. Use null when an owner, due date, or
timestamp is not explicit. Distinguish a proposal from an agreed decision.
Preserve technical names and numbers. Keep the executive summary concise.
When transcript segments with timestamps are supplied, attach the closest
supporting start timestamp to each key point, decision, action, or question.
If speakers are labelled, use those labels when identifying participants or
action owners; never infer a person's real name from a speaker label."""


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
        segments: list[dict[str, Any]] | None = None,
        speakers: list[dict[str, Any]] | None = None,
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
                        "Return JSON with fields: title, executive_summary, key_points "
                        "(text,start_seconds), decisions (text,rationale,start_seconds), "
                        "action_items (text,owner,due_date,status,start_seconds), "
                        "open_questions (text,start_seconds), participants. "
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
        return MeetingNotes.model_validate_json(content), selected_model
