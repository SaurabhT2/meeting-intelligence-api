import hashlib
import json
from typing import Any


class MeetingMemoryIngestionService:
    """Convert structured meeting notes into retry-safe, reviewable memory evidence.

    This deliberately does not infer people, accounts, or relationships. Those
    require a separate entity-resolution step and should not be guessed here.
    """

    PROMPT_VERSION = "structured-notes-v2"
    SUPPORTED_PROMPT_VERSIONS = ("structured-notes-v1", "structured-notes-v2")

    @classmethod
    def prompt_version_metadata(cls) -> dict[str, Any]:
        return {
            "active": cls.PROMPT_VERSION,
            "supported": list(cls.SUPPORTED_PROMPT_VERSIONS),
            "versioned_at": "2026-12-02",
        }

    @staticmethod
    def _source_key(
        meeting_id: str,
        transcript_id: str | None,
        observation_type: str,
        content: str,
        start_seconds: float | None,
    ) -> str:
        material = json.dumps(
            [
                meeting_id,
                transcript_id,
                observation_type,
                content.strip(),
                start_seconds,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def build_observations(
        self,
        meeting_id: str,
        transcript_id: str | None,
        notes: dict[str, Any],
        model_name: str,
    ) -> list[dict[str, Any]]:
        observations: list[dict[str, Any]] = []
        source_groups = (
            ("decision", "decisions"),
            ("commitment_candidate", "action_items"),
            ("key_point", "key_points"),
            ("open_question", "open_questions"),
        )
        for observation_type, field in source_groups:
            for item in notes.get(field) or []:
                if not isinstance(item, dict):
                    continue
                content = str(item.get("text") or "").strip()
                if not content:
                    continue
                start_seconds = item.get("start_seconds")
                if start_seconds is not None:
                    start_seconds = float(start_seconds)
                    if start_seconds < 0:
                        continue
                observations.append(
                    {
                        "source_key": self._source_key(
                            meeting_id,
                            transcript_id,
                            observation_type,
                            content,
                            start_seconds,
                        ),
                        "source_meeting_id": meeting_id,
                        "source_transcript_id": transcript_id,
                        "observation_type": observation_type,
                        "content": content[:8000],
                        "evidence_start_seconds": start_seconds,
                        "extraction_model": model_name[:120] if model_name else None,
                        "prompt_version": self.PROMPT_VERSION,
                        "review_state": "suggested",
                    }
                )
        observations.extend(
            self._build_risk_observations(meeting_id, transcript_id, notes, model_name)
        )
        return observations

    def _build_risk_observations(
        self,
        meeting_id: str,
        transcript_id: str | None,
        notes: dict[str, Any],
        model_name: str,
    ) -> list[dict[str, Any]]:
        """Risk/blocker items from structured note sections, kept as reviewable suggestions."""
        risks: list[dict[str, Any]] = []
        for section in notes.get("sections") or []:
            if not isinstance(section, dict):
                continue
            label = f"{section.get('key') or ''} {section.get('heading') or ''}".casefold()
            if "risk" not in label and "blocker" not in label:
                continue
            for item in section.get("items") or []:
                if not isinstance(item, dict):
                    continue
                content = str(item.get("text") or "").strip()
                if not content:
                    continue
                start_seconds = item.get("start_seconds")
                if start_seconds is not None:
                    start_seconds = float(start_seconds)
                    if start_seconds < 0:
                        continue
                risks.append(
                    {
                        "source_key": self._source_key(
                            meeting_id, transcript_id, "risk", content, start_seconds
                        ),
                        "source_meeting_id": meeting_id,
                        "source_transcript_id": transcript_id,
                        "observation_type": "risk",
                        "content": content[:8000],
                        "evidence_start_seconds": start_seconds,
                        "extraction_model": model_name[:120] if model_name else None,
                        "prompt_version": self.PROMPT_VERSION,
                        "review_state": "suggested",
                    }
                )
        return risks

    def build_decisions(
        self,
        meeting_id: str,
        transcript_id: str | None,
        notes: dict[str, Any],
    ) -> list[dict[str, Any]]:
        decisions: list[dict[str, Any]] = []
        for item in notes.get("decisions") or []:
            if not isinstance(item, dict):
                continue
            content = str(item.get("text") or "").strip()
            if not content:
                continue
            start_seconds = item.get("start_seconds")
            if start_seconds is not None:
                start_seconds = float(start_seconds)
                if start_seconds < 0:
                    continue
            source_material = json.dumps(
                [meeting_id, transcript_id, "decision", content, start_seconds],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            decisions.append(
                {
                    "source_key": hashlib.sha256(source_material.encode("utf-8")).hexdigest(),
                    "title": content[:240],
                    "decision_text": content[:8000],
                    "source_meeting_id": meeting_id,
                    "source_transcript_id": transcript_id,
                    "evidence_start_seconds": start_seconds,
                }
            )
        return decisions

    @staticmethod
    def build_timeline_summary(notes: dict[str, Any]) -> str:
        summary = str(notes.get("executive_summary") or "").strip()
        if summary:
            return summary[:8000]
        title = str(notes.get("title") or "Meeting").strip()
        return f"{title}: structured meeting notes were generated."[:8000]
