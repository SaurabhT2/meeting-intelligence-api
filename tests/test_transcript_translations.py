import json

import pytest
from fastapi import HTTPException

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
    body = {"result": {"response": {"choices": [{"message": {"content": json.dumps({"translations": items})}}]}}}
    with pytest.raises(ValueError):
        _parse_translation_result(body, 2)
