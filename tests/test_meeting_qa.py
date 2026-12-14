import json

import httpx

from app.services.meeting_qa import MeetingQAService, build_evidence, rank_evidence


def test_build_evidence_preserves_segment_timestamps_and_meeting_identity():
    evidence = build_evidence(
        {
            "meeting_id": "meeting-1",
            "title": "Pilot planning",
            "segments": [{"start": 12.5, "end": 18.0, "text": "We agreed to ship the pilot."}],
            "transcript": "ignored when timestamped segments exist",
        }
    )
    assert evidence == [
        {
            "evidence_id": "E1",
            "meeting_id": "meeting-1",
            "title": "Pilot planning",
            "start_seconds": 12.5,
            "end_seconds": 18.0,
            "text": "We agreed to ship the pilot.",
        }
    ]


def test_build_evidence_falls_back_to_bounded_transcript_chunks():
    evidence = build_evidence(
        {
            "meeting_id": "meeting-2",
            "title": "Discovery",
            "segments": [],
            "transcript": "A" * 2500,
        }
    )
    assert len(evidence) == 3
    assert [len(item["text"]) for item in evidence] == [1200, 1200, 100]


def test_answer_accepts_only_exact_quotes_from_supplied_evidence():
    evidence = [
        {
            "evidence_id": "E1",
            "meeting_id": "meeting-1",
            "title": "Pilot planning",
            "start_seconds": 12.5,
            "end_seconds": 18.0,
            "text": "We agreed to ship the pilot by Friday.",
        }
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["model"] == "qwen2.5:7b"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "answer": "The team agreed to ship by Friday.",
                                    "citations": [
                                        {
                                            "evidence_id": "E1",
                                            "quote": "ship the pilot by Friday",
                                        },
                                        {
                                            "evidence_id": "E99",
                                            "quote": "invented evidence",
                                        },
                                    ],
                                    "confidence": "high",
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
    service = MeetingQAService("http://local/v1", "qwen2.5:7b", client=client)
    result = service.answer("When is the pilot shipping?", evidence)

    assert result["abstained"] is False
    assert result["confidence"] == "high"
    assert len(result["citations"]) == 1
    assert result["citations"][0]["start_seconds"] == 12.5


def test_answer_abstains_when_model_returns_no_valid_citations():
    evidence = [
        {
            "evidence_id": "E1",
            "meeting_id": "meeting-1",
            "title": "Pilot planning",
            "start_seconds": None,
            "end_seconds": None,
            "text": "The team discussed launch readiness.",
        }
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "answer": "The launch is next month.",
                                    "citations": [],
                                    "confidence": "high",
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
    service = MeetingQAService("http://local/v1", "qwen2.5:7b", client=client)
    result = service.answer("When is launch?", evidence)

    assert result["abstained"] is True
    assert result["citations"] == []
    assert "couldn't verify" in result["answer"]


def test_rank_evidence_prioritizes_relevant_late_transcript_segments():
    evidence = [
        {
            "evidence_id": f"E{index}",
            "meeting_id": "meeting-1",
            "title": "Planning",
            "start_seconds": float(index),
            "end_seconds": float(index + 1),
            "text": f"Unrelated discussion item {index}.",
        }
        for index in range(1, 200)
    ]
    evidence.append(
        {
            "evidence_id": "E200",
            "meeting_id": "meeting-1",
            "title": "Planning",
            "start_seconds": 200.0,
            "end_seconds": 204.0,
            "text": "The launch date is Friday, 12 December.",
        }
    )

    selected = rank_evidence("What is the launch date?", evidence, limit=5)

    assert selected[0]["evidence_id"] == "E200"
    assert len(selected) == 1


def test_rank_evidence_returns_no_evidence_when_no_terms_match():
    evidence = [
        {"evidence_id": "E1", "text": "First segment"},
        {"evidence_id": "E2", "text": "Second segment"},
    ]

    assert rank_evidence("What is the launch date?", evidence) == []
    assert rank_evidence("and or to", evidence) == []


def test_qa_prompt_caps_evidence_to_sixty_chunks():
    import json

    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        user_prompt = payload["messages"][1]["content"]
        assert "[E59]" in user_prompt
        assert "[E60]" not in user_prompt
        response_content = json.dumps(
            {
                "answer": "Fact 0 is recorded.",
                "citations": [{"evidence_id": "E0", "quote": "Fact 0"}],
                "confidence": "high",
            }
        )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": response_content}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    service = MeetingQAService(
        "http://ollama.local:11434/v1",
        "qwen2.5:7b",
        client=client,
    )
    evidence = [
        {
            "evidence_id": f"E{index}",
            "meeting_id": "meeting-1",
            "title": "Planning",
            "start_seconds": float(index),
            "end_seconds": float(index + 1),
            "text": f"Fact {index}",
        }
        for index in range(70)
    ]

    result = service.answer("What is recorded?", evidence)

    assert result["answer"] == "Fact 0 is recorded."
    assert len(result["citations"]) == 1


def test_qa_prompt_version_is_returned_with_verified_response():
    from app.services.meeting_qa import PROMPT_VERSION

    evidence = [
        {
            "evidence_id": "E1",
            "meeting_id": "meeting-1",
            "title": "Planning",
            "start_seconds": 1.0,
            "end_seconds": 2.0,
            "text": "The pilot starts Friday.",
        }
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        payload = {
            "answer": "The pilot starts Friday.",
            "citations": [{"evidence_id": "E1", "quote": "pilot starts Friday"}],
            "confidence": "high",
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload)}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = MeetingQAService("http://local/v1", "qwen2.5:7b", client=client).answer(
        "When does the pilot start?", evidence
    )
    assert result["prompt_version"] == PROMPT_VERSION
    assert result["prompt_version"] == "phase3-grounded-qa-v3"


def test_qa_prompt_rejects_unknown_or_mismatched_citations_and_abstains():
    evidence = [
        {
            "evidence_id": "E1",
            "meeting_id": "meeting-1",
            "title": "Planning",
            "start_seconds": None,
            "end_seconds": None,
            "text": "The pilot starts Friday.",
        }
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        payload = {
            "answer": "The pilot launches Monday.",
            "citations": [
                {"evidence_id": "E1", "quote": "The pilot launches Monday."},
                {"evidence_id": "E404", "quote": "The pilot starts Friday."},
            ],
            "confidence": "high",
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload)}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = MeetingQAService("http://local/v1", "qwen2.5:7b", client=client).answer(
        "When does the pilot launch?", evidence
    )
    assert result["abstained"] is True
    assert result["citations"] == []


def test_executive_memory_evidence_keeps_source_and_evidence_identifiers() -> None:
    from app.api.meeting_assistant import _executive_memory_evidence

    results = {
        "entities": [{"id": "entity-1", "entity_type": "account", "canonical_name": "Acme"}],
        "aliases": [
            {
                "id": "alias-1",
                "alias": "ACME",
                "entity": {"canonical_name": "Acme", "entity_type": "account"},
            }
        ],
        "observations": [
            {
                "id": "observation-1",
                "source_meeting_id": "meeting-1",
                "observation_type": "key_point",
                "content": "Acme approved the pilot.",
                "evidence_start_seconds": 12.5,
            }
        ],
        "decisions": [
            {
                "id": "decision-1",
                "source_meeting_id": "meeting-1",
                "title": "Pilot",
                "status": "accepted",
                "decision_text": "Proceed with the pilot.",
                "evidence_start_seconds": 20.0,
            }
        ],
        "timeline": [
            {
                "id": "timeline-1",
                "meeting_id": "meeting-1",
                "summary": "Discussed the pilot.",
            }
        ],
    }
    commitments = [
        {
            "id": "commitment-1",
            "meeting_id": "meeting-1",
            "text": "Send the pilot plan.",
            "due_date": "2026-12-05",
            "evidence_start_seconds": 30.0,
        }
    ]

    evidence = _executive_memory_evidence(results, commitments)

    assert [item["evidence_id"] for item in evidence] == [
        "P4-entity-entity-1",
        "P4-alias-alias-1",
        "P4-observation-observation-1",
        "P4-decision-decision-1",
        "P4-timeline-timeline-1",
        "P4-commitment-commitment-1",
    ]
    assert evidence[2]["meeting_id"] == "meeting-1"
    assert evidence[2]["start_seconds"] == 12.5
    assert evidence[2]["source_type"] == "memory_observation"
    assert evidence[3]["title"].endswith("accepted")
    assert evidence[5]["title"].endswith("2026-12-05")


def test_per_meeting_qa_never_retrieves_a_foreign_owners_meeting():
    import pytest
    from fastapi import HTTPException

    from app.api.meeting_assistant import ask_about_meeting
    from app.jobs.supabase_repository import SupabaseJobRepository
    from app.schemas.account import AuthenticatedAccount
    from app.schemas.meeting_qa import MeetingQuestionRequest

    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/rest/v1/meetings":
            assert request.url.params["id"] == "eq.00000000-0000-0000-0000-000000000001"
            owner = request.url.params["owner_id"]
            if owner == "eq.owner-1":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": "00000000-0000-0000-0000-000000000001",
                            "title": "Private planning",
                            "source": "android",
                            "created_at": "2026-12-02T00:00:00Z",
                        }
                    ],
                )
            return httpx.Response(200, json=[])
        if request.url.path == "/rest/v1/transcripts":
            assert request.url.params["owner_id"] == "eq.owner-1"
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "transcript-1",
                        "content": "Owner one confidential launch plan.",
                        "segments": [
                            {
                                "start": 10.0,
                                "end": 14.0,
                                "text": "Owner one confidential launch plan.",
                            }
                        ],
                        "speakers": [],
                    }
                ],
            )
        if request.url.path == "/rest/v1/meeting_speaker_labels":
            assert request.url.params["owner_id"] == "eq.owner-1"
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    client = httpx.Client(
        base_url="https://supabase.local/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    repository = SupabaseJobRepository(
        "https://supabase.local",
        "service-role-test-key",
        client=client,
    )

    class QAService:
        def __init__(self):
            self.evidence = None

        def answer(self, question, evidence, model_override=None):
            self.evidence = evidence
            return {"answer": "Private answer", "citations": [], "confidence": "high"}

    service = QAService()
    payload = MeetingQuestionRequest(question="What is the launch plan?")
    meeting_id = "00000000-0000-0000-0000-000000000001"

    result = ask_about_meeting(
        meeting_id=meeting_id,
        payload=payload,
        account=AuthenticatedAccount(user_id="owner-1", role="authenticated"),
        repository=repository,
        service=service,
    )

    assert result["answer"] == "Private answer"
    assert service.evidence[0]["text"] == "Owner one confidential launch plan."
    assert all(request.url.params.get("owner_id") == "eq.owner-1" for request in requests)

    service.evidence = None
    with pytest.raises(HTTPException) as error:
        ask_about_meeting(
            meeting_id=meeting_id,
            payload=payload,
            account=AuthenticatedAccount(user_id="owner-2", role="authenticated"),
            repository=repository,
            service=service,
        )

    assert error.value.status_code == 404
    assert service.evidence is None


def test_structured_unanswered_questions_and_contradictions_require_valid_evidence_ids():
    evidence = [
        {
            "evidence_id": "E1",
            "meeting_id": "meeting-1",
            "title": "Planning",
            "start_seconds": 1.0,
            "end_seconds": 2.0,
            "text": "Who owns the launch checklist? No owner was assigned.",
        },
        {
            "evidence_id": "E2",
            "meeting_id": "meeting-2",
            "title": "Follow-up",
            "start_seconds": 3.0,
            "end_seconds": 4.0,
            "text": "The launch is planned for Friday.",
        },
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        payload = {
            "answer": "The launch is planned for Friday.",
            "citations": [{"evidence_id": "E2", "quote": "planned for Friday"}],
            "confidence": "medium",
            "unanswered_questions": ["Who owns the launch checklist?"],
            "unanswered_question_evidence": [
                {"text": "Who owns the launch checklist?", "evidence_ids": ["E1", "E404"]}
            ],
            "contradictions": ["The launch date conflicts across meetings."],
            "contradiction_evidence": [
                {
                    "text": "The launch date conflicts across meetings.",
                    "evidence_ids": ["E1", "E2"],
                },
                {
                    "text": "Unverifiable contradiction.",
                    "evidence_ids": ["E404", "E405"],
                },
                {"text": "Only one side supplied.", "evidence_ids": ["E1"]},
            ],
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload)}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = MeetingQAService("http://local/v1", "qwen2.5:7b", client=client).answer(
        "What is unresolved and inconsistent?", evidence
    )
    assert result["unanswered_questions"] == ["Who owns the launch checklist?"]
    assert result["unanswered_question_evidence"] == [
        {"text": "Who owns the launch checklist?", "evidence_ids": ["E1"]}
    ]
    assert result["contradiction_evidence"] == [
        {"text": "The launch date conflicts across meetings.", "evidence_ids": ["E1", "E2"]}
    ]


def test_structured_evidence_is_empty_when_model_omits_or_malforms_fields():
    evidence = [
        {
            "evidence_id": "E1",
            "meeting_id": "meeting-1",
            "title": "Planning",
            "start_seconds": None,
            "end_seconds": None,
            "text": "The team discussed readiness.",
        }
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        payload = {
            "answer": "The team discussed readiness.",
            "citations": [{"evidence_id": "E1", "quote": "discussed readiness"}],
            "confidence": "low",
            "unanswered_question_evidence": "not-a-list",
            "contradiction_evidence": [{"text": "One evidence item only", "evidence_ids": ["E1"]}],
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload)}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = MeetingQAService("http://local/v1", "qwen2.5:7b", client=client).answer(
        "What was discussed?", evidence
    )
    assert result["unanswered_question_evidence"] == []
    assert result["contradiction_evidence"] == []


def test_answer_never_returns_citations_without_meeting_provenance():
    evidence = [
        {
            "evidence_id": "P4-entity-1",
            "meeting_id": None,
            "title": "Executive memory entity",
            "start_seconds": None,
            "text": "account: Acme",
        },
        {
            "evidence_id": "E1",
            "meeting_id": "meeting-1",
            "title": "Planning",
            "start_seconds": 10.0,
            "end_seconds": 12.0,
            "text": "Acme approved the pilot.",
        },
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        payload = {
            "answer": "Acme approved the pilot.",
            "citations": [
                {"evidence_id": "P4-entity-1", "quote": "account: Acme"},
                {"evidence_id": "E1", "quote": "Acme approved the pilot."},
            ],
            "confidence": "high",
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload)}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = MeetingQAService("http://local/v1", "qwen2.5:7b", client=client).answer(
        "What did Acme approve?", evidence
    )

    assert len(result["citations"]) == 1
    assert result["citations"][0]["meeting_id"] == "meeting-1"


def test_saved_metadata_answer_can_have_no_source_meeting_ids():
    from app.schemas.meeting_qa import SaveMeetingAnswerRequest

    payload = SaveMeetingAnswerRequest(
        question="How many meetings were recorded today?",
        answer="There were 2 meetings recorded today.",
        citations=[
            {
                "evidence_id": "META-COUNT-1",
                "meeting_id": None,
                "title": "Meeting library metadata",
                "start_seconds": None,
                "quote": "There were 2 meetings recorded today.",
                "source_type": "meeting_metadata",
            }
        ],
        meeting_ids=[],
    )

    assert payload.meeting_ids == []
