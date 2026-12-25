from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.local_inference_repository import LocalInferenceJobRepository
from app.jobs.transcript_translation_repository import TranscriptTranslationRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.transcript_translation import (
    SUPPORTED_TRANSLATION_LANGUAGES,
    TranscriptTranslationCreate,
    TranscriptTranslationResponse,
)

router = APIRouter(tags=["transcript-translations"])
logger = logging.getLogger(__name__)
account_dependency = Depends(get_current_account)
idempotency_header = Header(alias="Idempotency-Key", max_length=200)

SYSTEM_PROMPT = """You are a professional transcript translator.
Translate every supplied segment into the requested target language.
Return only valid JSON with exactly this shape:
{"translations":[{"index":0,"text":"translated text"}]}
Return exactly one translation for every input index, in the same order.
Do not summarize, omit, combine, reorder, explain, or add content.
Preserve meaning, uncertainty, names, product names, acronyms, numbers and technical terms.
Keep speaker labels and identifiers out of translated text; the application preserves them.
Use natural, fluent language. Preserve the original tone and register.
Do not translate content that is already a proper noun or an established technical token."""


def _runtime() -> tuple[TranscriptTranslationRepository, LocalInferenceJobRepository]:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(status_code=503, detail={"code": "TRANSLATION_STORAGE_NOT_CONFIGURED"})
    return (
        TranscriptTranslationRepository(settings.supabase_url, settings.supabase_service_role_key),
        LocalInferenceJobRepository(settings.supabase_url, settings.supabase_service_role_key),
    )


def _segments(source: dict) -> list[dict]:
    supplied = source.get("segments")
    if isinstance(supplied, list):
        result = []
        for index, item in enumerate(supplied):
            if (
                isinstance(item, dict)
                and isinstance(item.get("text"), str)
                and item["text"].strip()
            ):
                result.append({**item, "translation_index": index})
        if result:
            return result
    content = str(source.get("content") or "").strip()
    if not content:
        raise HTTPException(status_code=422, detail={"code": "TRANSCRIPT_EMPTY"})
    # Fallback for imported transcripts without timed segments. Bound each local prompt.
    chunks = [content[i : i + 5000] for i in range(0, len(content), 5000)]
    return [{"text": chunk, "translation_index": index} for index, chunk in enumerate(chunks)]


def _batches(segments: list[dict], max_chars: int = 8000) -> list[list[dict]]:
    batches: list[list[dict]] = []
    current: list[dict] = []
    current_chars = 0
    for segment in segments:
        text = str(segment.get("text") or "")
        if len(text) > max_chars:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "TRANSCRIPT_SEGMENT_TOO_LARGE",
                    "message": "A transcript segment exceeds the local translation limit.",
                },
            )
        if current and current_chars + len(text) > max_chars:
            batches.append(current)
            current = []
            current_chars = 0
        current.append(segment)
        current_chars += len(text)
    if current:
        batches.append(current)
    if len(batches) > 80:
        raise HTTPException(
            status_code=413,
            detail={
                "code": "TRANSCRIPT_TRANSLATION_TOO_LARGE",
                "message": "Split this transcript into smaller recordings before translating.",
            },
        )
    return batches


def _inference_request(model: str, target_language: str, batch: list[dict]) -> dict:
    payload = [
        {"index": index, "text": str(segment.get("text") or "")}
        for index, segment in enumerate(batch)
    ]
    user_prompt = (
        f"Target language: {SUPPORTED_TRANSLATION_LANGUAGES[target_language]} "
        f"({target_language}).\n"
        "Translate these transcript segments:\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0,
        "stream": False,
        "response_format": {"type": "json_object"},
    }


def _parse_translation_result(job: dict, expected_count: int) -> list[str]:
    result = job.get("result") or {}
    response = result.get("response") or {}
    choices = response.get("choices") or []
    if not choices:
        raise ValueError("LOCAL_TRANSLATION_RESPONSE_MISSING")
    content = (choices[0].get("message") or {}).get("content")
    if not isinstance(content, str):
        raise ValueError("LOCAL_TRANSLATION_CONTENT_INVALID")
    candidate = content.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.IGNORECASE)
    payload = json.loads(candidate)
    items = payload.get("translations") if isinstance(payload, dict) else None
    if not isinstance(items, list) or len(items) != expected_count:
        raise ValueError("LOCAL_TRANSLATION_SEGMENT_COUNT_MISMATCH")
    translated: dict[int, str] = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("index"), int):
            raise ValueError("LOCAL_TRANSLATION_SEGMENT_INVALID")
        index = item["index"]
        text = item.get("text")
        if index in translated or not isinstance(text, str) or not text.strip():
            raise ValueError("LOCAL_TRANSLATION_SEGMENT_INVALID")
        translated[index] = text.strip()
    if set(translated) != set(range(expected_count)):
        raise ValueError("LOCAL_TRANSLATION_SEGMENT_INDEX_MISMATCH")
    return [translated[index] for index in range(expected_count)]


def _response(row: dict) -> TranscriptTranslationResponse:
    return TranscriptTranslationResponse(
        translation_id=row["id"],
        meeting_id=row["meeting_id"],
        transcript_id=row["transcript_id"],
        source_language=row.get("source_language") or "auto",
        target_language=row["target_language"],
        status=row["status"],
        model=row["model"],
        translated_text=row.get("translated_text"),
        translated_segments=row.get("translated_segments") or [],
        error_code=row.get("error_code"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


@router.post(
    "/{meeting_id}/transcript-translations",
    response_model=TranscriptTranslationResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_transcript_translation(
    meeting_id: UUID,
    payload: TranscriptTranslationCreate,
    account: AuthenticatedAccount = account_dependency,
    idempotency_key: Annotated[str | None, idempotency_header] = None,
) -> TranscriptTranslationResponse:
    target = payload.target_language.lower()
    if target not in SUPPORTED_TRANSLATION_LANGUAGES:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "UNSUPPORTED_TRANSLATION_LANGUAGE",
                "supported": sorted(SUPPORTED_TRANSLATION_LANGUAGES),
            },
        )
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(status_code=503, detail={"code": "TRANSLATION_STORAGE_NOT_CONFIGURED"})
    repository, inference = _runtime()
    source = repository.get_source_transcript(
        account.user_id, str(meeting_id), str(payload.transcript_id)
    )
    if source is None:
        raise HTTPException(status_code=404, detail={"code": "TRANSCRIPT_NOT_FOUND"})
    source_language = str(source.get("language") or "auto").lower()
    if source_language != "auto":
        source_language = source_language.split("-", maxsplit=1)[0]
    if source_language == target:
        raise HTTPException(status_code=422, detail={"code": "SOURCE_AND_TARGET_LANGUAGE_MATCH"})
    if idempotency_key is not None and not idempotency_key.strip():
        raise HTTPException(status_code=422, detail={"code": "INVALID_IDEMPOTENCY_KEY"})
    key = idempotency_key or str(uuid4())
    model = settings.meeting_notes_model
    source_fingerprint = hashlib.sha256(
        json.dumps(
            {"content": source.get("content") or "", "segments": source.get("segments") or []},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    existing = repository.get_by_idempotency(account.user_id, key)
    if existing:
        if (
            existing["transcript_id"] != str(payload.transcript_id)
            or existing["target_language"] != target
        ):
            raise HTTPException(status_code=409, detail={"code": "IDEMPOTENCY_KEY_REUSED"})
        return _response(existing)

    segments = _segments(source)
    batches = _batches(segments)
    try:
        row = repository.create(
            owner_id=account.user_id,
            meeting_id=str(meeting_id),
            transcript_id=str(payload.transcript_id),
            source_language=source_language,
            target_language=target,
            model=model,
            idempotency_key=key,
            source_fingerprint=source_fingerprint,
        )
    except ValueError as exc:
        if str(exc) == "IDEMPOTENCY_KEY_REUSED":
            raise HTTPException(
                status_code=409, detail={"code": "IDEMPOTENCY_KEY_REUSED"}
            ) from None
        raise
    if row.get("local_inference_job_ids"):
        return _response(row)
    try:
        job_ids = []
        for batch_index, batch in enumerate(batches):
            job_ids.append(
                inference.enqueue(
                    _inference_request(model, target, batch),
                    account.user_id,
                    operation="chat_completions",
                    idempotency_key=f"transcript-translation:{row['id']}:{batch_index}",
                    priority=80,
                    source_transcript_id=str(payload.transcript_id),
                )
            )
        updated = repository.update(
            account.user_id,
            row["id"],
            {"local_inference_job_ids": job_ids, "status": "queued"},
        )
        return _response(updated or row)
    except Exception:
        logger.exception("Unable to enqueue local transcript translation %s", row["id"])
        repository.update(
            account.user_id,
            row["id"],
            {"status": "failed", "error_code": "LOCAL_TRANSLATION_ENQUEUE_FAILED"},
        )
        raise HTTPException(
            status_code=503, detail={"code": "LOCAL_TRANSLATION_QUEUE_UNAVAILABLE"}
        ) from None


@router.get(
    "/{meeting_id}/transcript-translations/{translation_id}",
    response_model=TranscriptTranslationResponse,
)
def get_transcript_translation(
    meeting_id: UUID,
    translation_id: UUID,
    account: AuthenticatedAccount = account_dependency,
) -> TranscriptTranslationResponse:
    repository, inference = _runtime()
    row = repository.get(account.user_id, str(meeting_id), str(translation_id))
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "TRANSCRIPT_TRANSLATION_NOT_FOUND"})
    if row["status"] in {"succeeded", "failed"}:
        return _response(row)

    job_ids = row.get("local_inference_job_ids") or []
    if not job_ids:
        return _response(row)
    jobs = [inference.get(job_id) for job_id in job_ids]
    if any(job is None for job in jobs):
        updated = repository.update(
            account.user_id,
            row["id"],
            {"status": "failed", "error_code": "LOCAL_TRANSLATION_JOB_NOT_FOUND"},
        )
        return _response(updated or row)
    if any(job["status"] in {"failed", "cancelled"} for job in jobs):
        updated = repository.update(
            account.user_id,
            row["id"],
            {"status": "failed", "error_code": "LOCAL_TRANSLATION_INFERENCE_FAILED"},
        )
        return _response(updated or row)
    if any(job["status"] != "succeeded" for job in jobs):
        status_value = (
            "processing"
            if any(job["status"] == "processing" for job in jobs)
            else "queued"
        )
        updated = repository.update(account.user_id, row["id"], {"status": status_value})
        return _response(updated or row)

    source = repository.get_source_transcript(
        account.user_id, str(meeting_id), row["transcript_id"]
    )
    if source is None:
        updated = repository.update(
            account.user_id,
            row["id"],
            {"status": "failed", "error_code": "SOURCE_TRANSCRIPT_EXPIRED"},
        )
        return _response(updated or row)
    source_segments = _segments(source)
    batches = _batches(source_segments)
    current_fingerprint = hashlib.sha256(
        json.dumps(
            {"content": source.get("content") or "", "segments": source.get("segments") or []},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    if current_fingerprint != row["source_fingerprint"] or len(batches) != len(jobs):
        updated = repository.update(
            account.user_id,
            row["id"],
            {"status": "failed", "error_code": "SOURCE_TRANSCRIPT_CHANGED"},
        )
        return _response(updated or row)
    translated_segments = []
    try:
        for batch, job in zip(batches, jobs, strict=True):
            translations = _parse_translation_result(job, len(batch))
            for source_segment, translated_text in zip(batch, translations, strict=True):
                metadata = {
                    key: value
                    for key, value in source_segment.items()
                    if key not in {"text", "translation_index"}
                }
                translated_segments.append(
                    {
                        **metadata,
                        "original_text": source_segment.get("text"),
                        "translated_text": translated_text,
                    }
                )
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        json.JSONDecodeError,
    ) as exc:
        logger.warning("Local transcript translation output invalid: %s", exc)
        updated = repository.update(
            account.user_id,
            row["id"],
            {"status": "failed", "error_code": "LOCAL_TRANSLATION_OUTPUT_INVALID"},
        )
        return _response(updated or row)
    translated_text = "\n".join(item["translated_text"] for item in translated_segments)
    updated = repository.update(
        account.user_id,
        row["id"],
        {
            "status": "succeeded",
            "translated_text": translated_text,
            "translated_segments": translated_segments,
            "error_code": None,
        },
    )
    return _response(updated or row)
