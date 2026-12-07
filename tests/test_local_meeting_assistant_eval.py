import json

import httpx

from scripts.run_local_meeting_assistant_eval import run_dataset


def test_local_runner_uses_openai_compatible_endpoint_and_records_latency():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["model"] == "local-test-model"
        assert payload["temperature"] == 0
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "decisions": ["Ship Friday"],
                                    "open_questions": [],
                                    "unanswered_questions": [],
                                    "contradictions": [
                                            {
                                            "text": "Date conflict",
                                            "evidence_segment_ids": ["S1", "S2"],
                                        }
                                    ],
                                    "actions": [],
                                    "citations": [{"segment_id": "S1", "quote": "Ship Friday"}],
                                    "abstained": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    with httpx.Client(
        base_url="http://127.0.0.1:11434/v1",
        transport=httpx.MockTransport(handler),
    ) as client:
        result = run_dataset(
            {
                "dataset": "test",
                "version": 1,
                "meetings": [
                    {
                        "id": "M1",
                        "title": "Release",
                        "segments": [{"id": "S1", "text": "Ship Friday"}],
                    }
                ],
            },
            client,
            "local-test-model",
        )

    meeting = result["meetings"]["M1"]
    assert result["inference"] == "local-openai-compatible"
    assert meeting["decisions"] == ["Ship Friday"]
    assert meeting["contradictions"][0]["evidence_segment_ids"] == ["S1", "S2"]
    assert meeting["latency_ms"] >= 0
