import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import translations
from app.api.translations import (
    _batches,
    _inference_request,
    _parse_translation_result,
    _segments,
)


def test_translation_segments_preserve_order_timestamps_and_speaker_ids():
    source = {
        "content": "Hello. Namaste.",
        "segments": [
            {"start": 0.0, "end": 1.2, "speaker_id": "speaker_1", "text": "Hello."},
            {"start": 1.2, "end": 2.4, "speaker_id": "speaker_2", "text": "Namaste."},
        ],
    }

    segments = _segments(source)

    assert [item["translation_index"] for item in segments] == [0, 1]
    assert [item["speaker_id"] for item in segments] == ["speaker_1", "speaker_2"]
    assert [item["start"] for item in segments] == [0.0, 1.2]


def test_translation_falls_back_to_text_chunks_when_segments_missing():
    source = {"content": "A" * 5100, "segments": []}

    segments = _segments(source)

    assert [len(item["text"]) for item in segments] == [5000, 100]
    assert "".join(item["text"] for item in segments) == source["content"]


def test_translation_batches_keep_segment_order_and_bound_prompt_size():
    segments = [
        {"text": "a" * 4000, "translation_index": 0},
        {"text": "b" * 4000, "translation_index": 1},
        {"text": "c" * 10, "translation_index": 2},
    ]

    batches = _batches(segments)

    assert [[item["translation_index"] for item in batch] for batch in batches] == [
        [0, 1],
        [2],
    ]
    assert all(sum(len(item["text"]) for item in batch) <= 8000 for batch in batches)


def test_translation_rejects_oversized_segment_and_empty_source():
    with pytest.raises(HTTPException) as oversized:
        _batches([{"text": "x" * 8001}])
    assert oversized.value.detail["code"] == "TRANSCRIPT_SEGMENT_TOO_LARGE"
    with pytest.raises(HTTPException) as empty:
        _segments({"content": "", "segments": []})
    assert empty.value.detail["code"] == "TRANSCRIPT_EMPTY"


def test_local_translation_request_is_ollama_chat_completion_with_json_contract():
    request = _inference_request(
        "qwen2.5:7b",
        "hi",
        [{"text": "Good morning", "translation_index": 0}],
    )

    assert request["model"] == "qwen2.5:7b"
    assert request["temperature"] == 0
    assert request["stream"] is False
    assert request["response_format"] == {"type": "json_object"}
    assert "Hindi (hi)" in request["messages"][1]["content"]
    assert "Good morning" in request["messages"][1]["content"]


def test_translation_result_is_reordered_by_index_and_validated():
    body = {
        "result": {
            "response": {
                "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "translations": [
                                    {"index": 1, "text": "दूसरा"},
                                    {"index": 0, "text": "पहला"},
                                ]
                            }
                        )
                    }
                }
                ]
            }
        }
    }

    assert _parse_translation_result(body, 2) == ["पहला", "दूसरा"]


@pytest.mark.parametrize(
    "items",
    [
        [{"index": 0, "text": "one"}],
        [{"index": 0, "text": "one"}, {"index": 0, "text": "duplicate"}],
        [{"index": 0, "text": ""}, {"index": 1, "text": "two"}],
    ],
)
def test_translation_result_rejects_missing_duplicate_or_empty_segments(items):
    body = {
        "result": {
            "response": {
                "choices": [
                    {"message": {"content": json.dumps({"translations": items})}}
                ]
            }
        }
    }
    with pytest.raises(ValueError):
        _parse_translation_result(body, 2)



def test_create_and_poll_translation_uses_local_queue_and_preserves_source_metadata(monkeypatch):
    owner_id = "11111111-1111-4111-8111-111111111111"
    meeting_id = "22222222-2222-4222-8222-222222222222"
    transcript_id = "33333333-3333-4333-8333-333333333333"
    translation_id = "44444444-4444-4444-8444-444444444444"
    source = {
        "id": transcript_id,
        "meeting_id": meeting_id,
        "owner_id": owner_id,
        "content": "Good morning",
        "language": "en",
        "segments": [
            {
                "start": 0.5,
                "end": 1.5,
                "speaker_id": "speaker_1",
                "text": "Good morning",
            }
        ],
    }

    class FakeTranslationRepository:
        def __init__(self):
            self.row = None

        def get_source_transcript(self, owner, meeting, transcript):
            assert (owner, meeting, transcript) == (owner_id, meeting_id, transcript_id)
            return source

        def get_by_idempotency(self, owner, key):
            return self.row

        def create(self, **kwargs):
            self.row = {
                "id": translation_id,
                "meeting_id": meeting_id,
                "transcript_id": transcript_id,
                "source_language": "en",
                "target_language": "hi",
                "status": "queued",
                "model": "qwen2.5:7b",
                "source_fingerprint": kwargs["source_fingerprint"],
                "local_inference_job_ids": [],
                "translated_segments": [],
                "created_at": "2026-12-25T12:00:00Z",
                "updated_at": "2026-12-25T12:00:00Z",
            }
            return self.row

        def update(self, owner, row_id, values):
            self.row.update(values)
            return self.row

        def get(self, owner, meeting, row_id):
            return self.row

    class FakeInferenceRepository:
        def __init__(self):
            self.jobs = {}

        def enqueue(self, request, owner, **kwargs):
            assert owner == owner_id
            assert kwargs["source_transcript_id"] == transcript_id
            job_id = f"local-{len(self.jobs)}"
            self.jobs[job_id] = {
                "status": "succeeded",
                "result": {
                    "response": {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {"translations": [{"index": 0, "text": "सुप्रभात"}]}
                                    )
                                }
                            }
                        ]
                    }
                },
            }
            return job_id

        def get(self, job_id):
            return self.jobs[job_id]

    fake_repository = FakeTranslationRepository()
    fake_inference = FakeInferenceRepository()
    monkeypatch.setattr(translations, "_runtime", lambda: (fake_repository, fake_inference))
    monkeypatch.setattr(
        translations,
        "get_settings",
        lambda: SimpleNamespace(
            supabase_url="https://db.example.test",
            supabase_service_role_key="service-role",
            meeting_notes_model="qwen2.5:7b",
        ),
    )
    account = SimpleNamespace(user_id=owner_id)

    created = translations.create_transcript_translation(
        meeting_id,
        translations.TranscriptTranslationCreate(
            transcript_id=transcript_id,
            target_language="hi",
        ),
        account,
        "translation-idempotency-1",
    )
    assert created.status == "queued"
    assert fake_repository.row["local_inference_job_ids"] == ["local-0"]

    completed = translations.get_transcript_translation(
        meeting_id,
        translation_id,
        account,
    )
    assert completed.status == "succeeded"
    assert completed.translated_text == "सुप्रभात"
    assert completed.translated_segments == [
        {
            "start": 0.5,
            "end": 1.5,
            "speaker_id": "speaker_1",
            "original_text": "Good morning",
            "translated_text": "सुप्रभात",
        }
    ]
    assert source["content"] == "Good morning"
