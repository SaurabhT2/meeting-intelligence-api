import json

import httpx
import pytest

from app.schemas.meeting_notes import MeetingNotes
from app.services.meeting_notes import (
    MeetingNotesService,
    _ground_notes_to_source,
    _normalise_notes_payload,
)
from app.schemas.meeting_notes import MeetingNotes


def _response(title: str, summary: str, point: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": (
                            '{"title":"' + title + '","executive_summary":"' + summary + '",'
                            '"key_points":[{"text":"' + point + '","start_seconds":12}],'
                            '"decisions":[],"action_items":[],"open_questions":[],'
                            '"participants":["Speaker 1"]}'
                        )
                    }
                }
            ]
        },
    )


def test_meeting_notes_client_parses_structured_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer local-key"
        payload = json.loads(request.content)
        assert payload["model"] == "qwen2.5:7b-instruct"
        assert "transcript" in payload["messages"][1]["content"].lower()
        assert "Use [] for every empty collection" in payload["messages"][1]["content"]
        return _response("Planning", "Agreed plan", "Ship pilot")

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService(
        "http://local/v1",
        "qwen2.5:7b-instruct",
        api_key="local-key",
        client=client,
    )

    notes, model = service.generate(
        "We agreed to ship the pilot.",
        speakers=[{"label": "Speaker 1"}],
    )

    assert isinstance(notes, MeetingNotes)
    assert notes.title == "Planning"
    assert notes.key_points[0].start_seconds == 12
    assert model == "qwen2.5:7b-instruct"


def test_meeting_notes_normalises_qwen_null_and_wrapped_collections() -> None:
    content = {
        "title": "Pilot planning",
        "summary": "The team reviewed the pilot.",
        "key_points": "Reviewed readiness",
        "decisions": None,
        "action_items": {
            "items": [
                {
                    "action": "Share the test report",
                    "owner": "Speaker 1",
                    "due_date": "next Friday",
                    "status": "open",
                }
            ]
        },
        "open_questions": "none",
        "participants": "Speaker 1",
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(content)}}]},
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "qwen2.5:7b", client=client)

    notes, _ = service.generate("We reviewed readiness and agreed to share a report.")

    assert notes.executive_summary == "The team reviewed the pilot."
    assert [point.text for point in notes.key_points] == ["Reviewed readiness"]
    assert notes.decisions == []
    assert len(notes.action_items) == 1
    assert notes.action_items[0].text == "Share the test report"
    assert notes.action_items[0].owner == "Speaker 1"
    assert notes.action_items[0].due_date is None
    assert notes.open_questions == []
    assert notes.participants == ["Speaker 1"]


def test_meeting_notes_normalises_string_entries_and_explicit_dates() -> None:
    content = {
        "title": "Planning",
        "executive_summary": "A plan was discussed.",
        "key_points": ["The pilot has two phases."],
        "decisions": [{"decision": "Proceed with discovery", "rationale": "Scope is clear"}],
        "action_items": [
            {
                "task": "Send the proposal",
                "due_date": "2026-12-01",
                "status": "open",
            }
        ],
        "open_questions": [{"question": "Who owns rollout?"}],
        "participants": ["Speaker 1"],
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(content)}}]},
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "qwen2.5:7b", client=client)

    notes, _ = service.generate("Discussed phases and ownership.")

    assert notes.key_points[0].text == "The pilot has two phases."
    assert notes.decisions[0].text == "Proceed with discovery"
    assert notes.decisions[0].rationale == "Scope is clear"
    assert notes.action_items[0].text == "Send the proposal"
    assert notes.action_items[0].due_date.isoformat() == "2026-12-01"
    assert notes.open_questions[0].text == "Who owns rollout?"


def test_meeting_notes_builds_summary_from_extracted_evidence() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        payload = {
            "title": "Planning",
            "executive_summary": "",
            "key_points": [
                {"text": "Build capability for high-tech clients"},
                {"text": "Focus on selected strategic accounts"},
            ],
            "decisions": [],
            "action_items": [],
            "open_questions": [],
            "participants": [],
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload)}}]},
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "qwen2.5:7b", client=client)

    notes, _ = service.generate("Build capability and focus on strategic accounts.")

    assert notes.executive_summary == (
        "The discussion covered Build capability for high-tech clients; "
        "Focus on selected strategic accounts."
    )


def test_template_notes_build_summary_from_section_evidence() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        payload = {
            "title": "Review",
            "executive_summary": "",
            "participants": [],
            "sections": [
                {
                    "key": "key_points",
                    "heading": "Key points",
                    "items": [{"text": "The team will prioritize the pilot."}],
                }
            ],
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload)}}]},
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "qwen2.5:7b", client=client)

    notes, _ = service.generate(
        "The team will prioritize the pilot.",
        template={
            "name": "Review",
            "prompt": "Capture key points.",
            "sections": [{"key": "key_points", "heading": "Key points"}],
        },
    )

    assert notes.executive_summary == "The discussion covered The team will prioritize the pilot."


def test_meeting_notes_rejects_empty_model_output() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "title": "Meeting notes",
                                    "executive_summary": "",
                                    "key_points": [],
                                    "decisions": [],
                                    "action_items": [],
                                    "open_questions": [],
                                    "participants": [],
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "qwen2.5:7b", client=client)

    with pytest.raises(ValueError, match="MEETING_NOTES_EMPTY_MODEL_OUTPUT"):
        service.generate("The team reviewed the launch plan and agreed next steps.")


def test_template_generation_rejects_empty_sections_and_summary() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "title": "Meeting notes",
                                    "executive_summary": "",
                                    "participants": [],
                                    "sections": [{"key": "risks", "heading": "Risks", "items": []}],
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "qwen2.5:7b", client=client)

    with pytest.raises(ValueError, match="MEETING_NOTES_EMPTY_MODEL_OUTPUT"):
        service.generate(
            "The team reviewed the launch plan.",
            template={
                "name": "Review",
                "prompt": "Capture risks.",
                "sections": [{"key": "risks", "heading": "Risks"}],
            },
        )


def test_meeting_notes_rejects_empty_transcript() -> None:
    service = MeetingNotesService("http://local/v1", "model")
    with pytest.raises(ValueError, match="non-empty transcript"):
        service.generate("   ")


def test_long_meeting_is_chunked_and_merged_without_duplicate_evidence() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _response(
            "Planning",
            f"Summary {calls}",
            "Shared key point" if calls == 1 else f"Point {calls}",
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "test-model", client=client)
    transcript = "First section " * 100 + " Second section " * 100

    notes, model = service.generate_chunked(
        transcript,
        chunk_chars=1000,
        max_chunks=10,
    )

    assert calls > 2  # Chunk extraction calls plus one global synthesis call.
    assert model == "test-model"
    assert notes.title == "Planning"
    assert len(notes.key_points) == calls - 1  # Synthesis never replaces source evidence.
    assert notes.participants == ["Speaker 1"]


def test_long_meeting_preserves_timestamps_and_speaker_segments() -> None:
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured.append(payload["messages"][1]["content"])
        return _response("Meeting", "Summary", f"Point {len(captured)}")

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "test-model", client=client)
    segments = [
        {
            "start": float(index * 10),
            "end": float(index * 10 + 5),
            "text": "Discussion " * 30,
            "speaker_id": "speaker_1",
        }
        for index in range(8)
    ]

    service.generate_chunked(
        "Discussion " * 240,
        segments=segments,
        speakers=[{"speaker_id": "speaker_1", "label": "Speaker 1"}],
        chunk_chars=1000,
        max_chunks=10,
    )

    assert len(captured) > 2  # Chunk extraction plus global synthesis.
    assert all("speaker_1" in prompt for prompt in captured[:-1])
    assert all("Timestamped segments" in prompt for prompt in captured[:-1])
    assert "Structured chunk extractions JSON" in captured[-1]


def test_chunk_limit_fails_closed() -> None:
    service = MeetingNotesService("http://local/v1", "model")
    with pytest.raises(ValueError, match="chunk limit"):
        service.generate_chunked("word " * 10000, chunk_chars=1000, max_chunks=1)


def test_template_generation_preserves_requested_sections_and_prompt() -> None:
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured["system"] = payload["messages"][0]["content"]
        captured["user"] = payload["messages"][1]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "title": "Project review",
                                    "executive_summary": "The release is on track.",
                                    "participants": ["Speaker 1"],
                                    "sections": [
                                        {
                                            "key": "risks",
                                            "heading": "Risks",
                                            "items": [
                                                {
                                                    "text": "Test lab capacity is constrained.",
                                                    "start_seconds": 31,
                                                    "owner": "Speaker 1",
                                                }
                                            ],
                                        }
                                    ],
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "test-model", client=client)
    notes, _ = service.generate(
        "The release is on track but test lab capacity is constrained.",
        template={
            "name": "Project review",
            "prompt": "Focus on delivery risks and owners.",
            "sections": [
                {"key": "risks", "heading": "Risks"},
                {"key": "actions", "heading": "Actions"},
            ],
        },
    )

    assert "Project review" in captured["system"]
    assert "delivery risks and owners" in captured["system"]
    assert '"key": "risks"' in captured["user"]
    for field in (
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
    ):
        assert field in captured["user"]
    assert notes.sections[0].key == "risks"
    assert notes.sections[0].items[0].text == "Test lab capacity is constrained."
    assert notes.sections[0].items[0].owner == "Speaker 1"


def test_template_sections_merge_across_long_meeting_chunks() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        payload = {
            "title": "Review",
            "executive_summary": f"Part {calls}",
            "participants": [],
            "sections": [
                {
                    "key": "risks",
                    "heading": "Risks",
                    "items": [{"text": "Shared risk"} if calls == 1 else {"text": f"Risk {calls}"}],
                }
            ],
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload)}}]},
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "test-model", client=client)
    notes, _ = service.generate_chunked(
        "Some discussion " * 200,
        template={
            "name": "Review",
            "prompt": "Group risks.",
            "sections": [{"key": "risks", "heading": "Risks"}],
        },
        chunk_chars=1000,
        max_chunks=10,
    )

    assert calls > 1
    assert notes.sections[0].key == "risks"
    assert len(notes.sections[0].items) == calls


def test_generation_preferences_are_added_to_the_model_instructions() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured["system"] = payload["messages"][0]["content"]
        return _response("समीक्षा", "पायलट स्वीकृत हुआ।", "अगले सप्ताह लॉन्च करें।")

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "test-model", client=client)
    notes, _ = service.generate(
        "The pilot was approved. Launch next week.",
        tone="executive",
        output_language="hi",
    )

    assert "executive tone" in captured["system"].lower()
    assert "in Hindi" in captured["system"]
    assert notes.executive_summary == "पायलट स्वीकृत हुआ।"


def test_template_transform_uses_canonical_intelligence_and_preserves_evidence() -> None:
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured["user"] = payload["messages"][1]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "title": "Executive review",
                                    "executive_summary": "The pilot is approved.",
                                    "participants": ["Speaker 1"],
                                    "sections": [
                                        {
                                            "key": "decisions",
                                            "heading": "Decisions",
                                            "items": [
                                                {
                                                    "text": "Pilot approved",
                                                    "start_seconds": 12,
                                                }
                                            ],
                                        }
                                    ],
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "test-model", client=client)
    canonical = MeetingNotes(
        title="Canonical",
        executive_summary="Approval discussion.",
        key_points=[{"text": "Pilot approved", "start_seconds": 12}],
    )

    rendered, model = service.transform_intelligence(
        canonical,
        {
            "name": "Executive review",
            "prompt": "Highlight decisions.",
            "sections": [{"key": "decisions", "heading": "Decisions"}],
        },
    )

    assert model == "test-model"
    assert "Canonical intelligence JSON" in captured["user"]
    assert "Pilot approved" in captured["user"]
    assert rendered.title == "Executive review"
    assert rendered.key_points[0].text == "Pilot approved"
    assert rendered.sections[0].key == "decisions"


def test_meeting_notes_extracts_distinct_insights_and_suggested_actions() -> None:
    content = {
        "title": "Product review",
        "executive_summary": "The team reviewed launch readiness.",
        "key_points": [{"text": "Launch depends on payment reliability.", "start_seconds": 18}],
        "decisions": [{"text": "Keep the pilot limited to two markets.", "start_seconds": 42}],
        "action_items": [
            {"text": "Asha will publish the test report.", "owner": "Asha", "start_seconds": 55}
        ],
        "open_questions": [],
        "themes": [{"theme": "Reliability is the dominant concern.", "start_seconds": 18}],
        "risks": [{"risk": "Payment failures could delay launch.", "start_seconds": 24}],
        "opportunities": [
            {"opportunity": "Expand after two successful weeks.", "start_seconds": 70}
        ],
        "stakeholder_positions": [
            {"position": "Operations supports a limited pilot.", "start_seconds": 33}
        ],
        "sentiment_observations": [
            {
                "sentiment": "Asha said she is concerned about payment reliability.",
                "start_seconds": 26,
            }
        ],
        "recommendations": [
            {"recommendation": "Add a daily payment-health review.", "start_seconds": 80}
        ],
        "suggested_actions": [{"action": "Consider a rollback rehearsal.", "start_seconds": 90}],
        "participants": ["Asha", "Speaker 2"],
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(content)}}]},
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "qwen2.5:7b", client=client)
    notes, _ = service.generate("The team reviewed launch readiness.")

    assert notes.risks[0].text == "Payment failures could delay launch."
    assert notes.themes[0].start_seconds == 18
    assert notes.opportunities[0].text.startswith("Expand")
    assert notes.stakeholder_positions[0].text.startswith("Operations")
    assert notes.sentiment_observations[0].text.startswith("Asha said")
    assert notes.recommendations[0].text.startswith("Add")
    assert notes.action_items[0].owner == "Asha"
    assert notes.suggested_actions[0].text == "Consider a rollback rehearsal."
    assert len(notes.action_items) == 1
    assert len(notes.suggested_actions) == 1


def test_chunk_merge_preserves_new_intelligence_collections() -> None:
    first = MeetingNotes(
        title="Review",
        executive_summary="First half.",
        risks=[{"text": "Payment risk", "start_seconds": 10}],
        suggested_actions=[{"text": "Run a rollback rehearsal", "start_seconds": 20}],
    )
    second = MeetingNotes(
        title="Review",
        executive_summary="Second half.",
        risks=[{"text": "Payment risk", "start_seconds": 10}, {"text": "Staffing risk"}],
        suggested_actions=[{"text": "Confirm support coverage"}],
    )

    merged = MeetingNotesService._merge_partials([first, second])

    assert [item.text for item in merged.risks] == ["Payment risk", "Staffing risk"]
    assert [item.text for item in merged.suggested_actions] == [
        "Run a rollback rehearsal",
        "Confirm support coverage",
    ]


def test_long_meeting_synthesis_failure_falls_back_to_chunk_evidence() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        payload = json.loads(request.content)
        if "Structured chunk extractions JSON" in payload["messages"][1]["content"]:
            return httpx.Response(503, json={"error": "local model temporarily unavailable"})
        return _response("Planning", "Chunk summary", f"Launch pilot {calls}")

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "test-model", client=client)
    notes, model = service.generate_chunked(
        "First section " * 100 + " Second section " * 100,
        chunk_chars=1000,
        max_chunks=10,
    )

    assert calls > 1
    assert model == "test-model"
    assert notes.executive_summary.startswith("Chunk summary")
    assert any(point.text.startswith("Launch pilot") for point in notes.key_points)


def test_numbered_model_output_is_split_into_atomic_points_and_actions() -> None:
    content = {
        "title": "Leadership discussion",
        "executive_summary": "The discussion focused on high-tech growth priorities.",
        "key_points": [
            {
                "text": (
                    "1. Build demonstrable high-tech assets. 2. Select 4-5 strategic customers. "
                    "3. Align capacity with sales priorities."
                )
            }
        ],
        "action_items": [
            {
                "text": (
                    "1. Saurabh will identify 4-5 customers. "
                    "2. Saurabh will report progress to leadership."
                ),
                "owner": "Saurabh",
            }
        ],
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(content)}}]},
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "qwen2.5:7b", client=client)

    notes, _ = service.generate("Build demonstrable assets and select strategic customers.")

    assert [item.text for item in notes.key_points] == [
        "Build demonstrable high-tech assets.",
        "Select 4-5 strategic customers.",
        "Align capacity with sales priorities.",
    ]
    assert [item.text for item in notes.action_items] == [
        "Saurabh will identify 4-5 customers.",
        "Saurabh will report progress to leadership.",
    ]
    assert all(item.owner == "Saurabh" for item in notes.action_items)


def test_auto_language_prompt_requires_one_dominant_output_language() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured["system"] = payload["messages"][0]["content"]
        return _response("Planning", "The team reviewed the plan.", "Select customers.")

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "qwen2.5:7b", client=client)
    service.generate("The team reviewed the plan and selected customers.")

    assert "identify the dominant language of the transcript" in captured["system"]
    assert "do not mix languages" in captured["system"]
    assert "exactly one atomic point" in " ".join(captured["system"].split())


def test_meeting_notes_promotes_named_section_items_into_canonical_fields() -> None:
    content = {
        "title": "High-tech strategy",
        "executive_summary": "The team aligned on the physical AI focus.",
        "participants": ["Speaker 1", "Speaker 2"],
        "sections": [
            {
                "key": "key_points",
                "heading": "Key points",
                "items": [
                    {"text": "Build demo solutions for priority accounts.", "start_seconds": 18}
                ],
            },
            {
                "key": "decisions",
                "heading": "Decisions",
                "items": [
                    {"text": "Prioritise physical AI for high-tech accounts.", "start_seconds": 42}
                ],
            },
            {
                "key": "action_items",
                "heading": "Action items",
                "items": [
                    {
                        "text": "Arrange a working session with Gartner experts.",
                        "owner": "Speaker 2",
                        "status": "open",
                        "start_seconds": 63,
                    }
                ],
            },
        ],
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(content)}}]},
        )

    client = httpx.Client(
        base_url="http://local/v1",
        transport=httpx.MockTransport(handler),
    )
    service = MeetingNotesService("http://local/v1", "qwen2.5:7b", client=client)

    notes, _ = service.generate(
        "We agreed to prioritise physical AI and arrange a Gartner session."
    )

    assert [item.text for item in notes.key_points] == [
        "Build demo solutions for priority accounts."
    ]
    assert notes.key_points[0].start_seconds == 18
    assert [item.text for item in notes.decisions] == [
        "Prioritise physical AI for high-tech accounts."
    ]
    assert [item.text for item in notes.action_items] == [
        "Arrange a working session with Gartner experts."
    ]
    assert notes.action_items[0].owner == "Speaker 2"
    assert notes.action_items[0].status == "open"


def test_normalise_legacy_highlights_and_action_owner_aliases() -> None:
    notes = _normalise_notes_payload(
        json.dumps(
            {
                "summary": "The team aligned on a physical AI focus.",
                "highlights": [
                    "Focus on physical AI for high-tech clients",
                    "Showcase experience through demo solutions",
                ],
                "action_items": [
                    {
                        "party": "Sarab and team",
                        "task": "Research physical AI with Gartner experts",
                    }
                ],
            }
        )
    )

    assert [item.text for item in notes.key_points] == [
        "Focus on physical AI for high-tech clients",
        "Showcase experience through demo solutions",
    ]
    assert notes.action_items[0].text == "Research physical AI with Gartner experts"
    assert notes.action_items[0].owner == "Sarab and team"
    assert notes.executive_summary == "The team aligned on a physical AI focus."


def test_ground_notes_removes_unsupported_dates_owners_and_timestamps() -> None:
    notes = MeetingNotes.model_validate(
        {
            "title": "Strategy discussion",
            "executive_summary": "The team discussed target accounts and physical AI.",
            "participants": ["Sarap", "Boss"],
            "action_items": [
                {
                    "text": "Define target customers",
                    "owner": "Sarap",
                    "due_date": "2023-10-01",
                    "status": "Not Started",
                    "start_seconds": 670.3,
                },
                {
                    "text": "Develop the use case",
                    "owner": "Team",
                    "status": "In Progress",
                    "start_seconds": 10.0,
                },
            ],
            "stakeholder_positions": [
                {"text": "Sarap is committed to the physical AI initiative."},
                {"text": "Boss supports the focus on high-tech clients."},
            ],
            "suggested_actions": [
                {
                    "text": "Schedule a follow-up meeting to review progress",
                    "start_seconds": 670.3,
                }
            ],
        }
    )
    source = (
        "Saurabh asked the team to develop the use case. "
        "The boss agreed to set up meetings for next week."
    )
    segments = [
        {"start": 10.0, "end": 15.0, "text": "team will develop the use case"},
        {"start": 669.54, "end": 670.3, "text": "perfect perfect perfect"},
    ]

    grounded = _ground_notes_to_source(notes, source, segments)

    assert grounded.participants == ["Boss"]
    assert grounded.action_items[0].owner is None
    assert grounded.action_items[0].due_date is None
    assert grounded.action_items[0].status == "open"
    assert grounded.action_items[0].start_seconds is None
    assert grounded.action_items[1].owner == "Team"
    assert grounded.action_items[1].status == "in_progress"
    assert grounded.action_items[1].start_seconds == 10.0
    assert [item.text for item in grounded.stakeholder_positions] == [
        "Boss supports the focus on high-tech clients."
    ]
    assert grounded.suggested_actions[0].start_seconds is None
