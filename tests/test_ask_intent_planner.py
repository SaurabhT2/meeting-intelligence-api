from app.services.ask_intent_planner import (
    is_deterministic_request_fully_covered,
    plan_ask_intents,
)


def test_planner_decomposes_more_than_two_intents_without_pairwise_handlers():
    question = (
        "How many meetings did I have today, what decisions were made, "
        "what are my pending to-dos, which are overdue, and what follow-ups should I send?"
    )
    plan = plan_ask_intents(question)
    assert [item["id"] for item in plan] == [
        "meeting_count",
        "decisions",
        "open_todos",
        "overdue_todos",
        "followups",
    ]
    assert len(plan) == 5
    assert all(item["query"] for item in plan)


def test_planner_recognizes_multiple_semantic_intents():
    plan = plan_ask_intents(
        "Summarise the discussion, identify attendees, risks, and topics discussed"
    )
    assert {item["id"] for item in plan} == {"summaries", "participants", "risks", "topics"}
    assert all(item["execution"] == "grounded_semantic" for item in plan)


def test_planner_falls_back_to_one_general_intent():
    plan = plan_ask_intents("What happened?")
    assert len(plan) == 1
    assert plan[0]["id"] == "general_question"


def test_compose_intent_results_keeps_deterministic_and_semantic_answers_and_citations():
    from app.services.ask_intent_planner import compose_intent_results

    result = compose_intent_results(
        {"answer": "Decisions: launch on Friday.", "citations": [{"evidence_id": "D1"}]},
        {"answer": "There were 2 meetings today.", "citations": [{"evidence_id": "M1"}]},
        [
            {"id": "meeting_count", "execution": "deterministic_metadata"},
            {"id": "decisions", "execution": "grounded_semantic"},
        ],
    )
    assert result["answer"] == "There were 2 meetings today.\n\nDecisions: launch on Friday."
    assert [item["evidence_id"] for item in result["citations"]] == ["M1", "D1"]
    assert result["intent_count"] == 2
    assert result["intent_results"][0]["status"] == "completed"


def test_overdue_todos_are_a_deterministic_commitment_intent():
    plan = plan_ask_intents("Show overdue action items")
    overdue = next(item for item in plan if item["id"] == "overdue_todos")
    assert overdue["execution"] == "deterministic_commitments"


def test_semantic_inference_failure_keeps_other_intents_independently_unavailable():
    from app.services.ask_intent_planner import unavailable_semantic_result

    plan = [
        {"id": "decisions", "execution": "grounded_semantic", "label": "Decisions"},
        {"id": "risks", "execution": "grounded_semantic", "label": "Risks"},
        {"id": "open_todos", "execution": "deterministic_commitments", "label": "Open to-dos"},
    ]
    result = unavailable_semantic_result(plan, "Inference unavailable.")
    assert [item["intent_id"] for item in result["intent_results"]] == ["decisions", "risks"]
    assert all(item["status"] == "unavailable" for item in result["intent_results"])


def test_compose_intent_results_keeps_repeated_deterministic_instances_separate():
    from app.services.ask_intent_planner import compose_intent_results

    plan = [
        {"id": "count_today", "type": "meeting_count", "execution": "deterministic_metadata"},
        {"id": "count_last_week", "type": "meeting_count", "execution": "deterministic_metadata"},
        {"id": "open_tasks", "type": "open_todos", "execution": "deterministic_commitments"},
    ]
    deterministic = {
        "by_intent": {
            "count_today": {
                "answer": "Today: 2 meetings.",
                "citations": [{"evidence_id": "COUNT-TODAY"}],
            },
            "count_last_week": {
                "answer": "Last week: 7 meetings.",
                "citations": [{"evidence_id": "COUNT-LAST-WEEK"}],
            },
            "open_tasks": {
                "answer": "Open tasks: 3.",
                "citations": [{"evidence_id": "OPEN-TASKS"}],
            },
        }
    }
    result = compose_intent_results(
        {"answer": "", "citations": [], "intent_results": []},
        deterministic,
        plan,
    )
    assert result["answer"].split("\n\n") == [
        "Today: 2 meetings.",
        "Last week: 7 meetings.",
        "Open tasks: 3.",
    ]
    assert [item["intent_id"] for item in result["intent_results"]] == [
        "count_today",
        "count_last_week",
        "open_tasks",
    ]
    assert all(item["status"] == "completed" for item in result["intent_results"])
    assert [item["evidence_id"] for item in result["citations"]] == [
        "COUNT-TODAY",
        "COUNT-LAST-WEEK",
        "OPEN-TASKS",
    ]


def test_compose_intent_results_isolates_one_deterministic_failure():
    from app.services.ask_intent_planner import compose_intent_results

    plan = [
        {"id": "count_today", "type": "meeting_count", "execution": "deterministic_metadata"},
        {"id": "count_week", "type": "meeting_count", "execution": "deterministic_metadata"},
    ]
    result = compose_intent_results(
        {"answer": "", "citations": [], "intent_results": []},
        {
            "by_intent": {
                "count_today": {"answer": "Today: 2 meetings.", "citations": []},
                "count_week": {
                    "answer": "Last week: unavailable.",
                    "citations": [],
                    "status": "unavailable",
                },
            }
        },
        plan,
    )
    assert "Today: 2 meetings." in result["answer"]
    assert "Last week: unavailable." in result["answer"]
    assert [item["status"] for item in result["intent_results"]] == [
        "completed",
        "unavailable",
    ]


def test_compose_keeps_repeated_semantic_instances_separate_when_labels_match():
    from app.services.ask_intent_planner import compose_intent_results

    plan = [
        {"id": "risk_product", "label": "Risks", "execution": "grounded_semantic"},
        {"id": "risk_engineering", "label": "Risks", "execution": "grounded_semantic"},
    ]
    result = compose_intent_results(
        {
            "answer": "Risks: Product launch dependency.\n\nRisks: Engineering capacity.",
            "citations": [
                {"evidence_id": "RISK-PRODUCT"},
                {"evidence_id": "RISK-ENGINEERING"},
            ],
            "intent_results": [
                {
                    "intent_id": "risk_product",
                    "status": "answered_from_evidence",
                    "answer": "Risks: Product launch dependency.",
                },
                {
                    "intent_id": "risk_engineering",
                    "status": "answered_from_evidence",
                    "answer": "Risks: Engineering capacity.",
                },
            ],
        },
        {},
        plan,
    )

    assert result["answer"].split("\n\n") == [
        "Risks: Product launch dependency.",
        "Risks: Engineering capacity.",
    ]
    assert [item["intent_id"] for item in result["intent_results"]] == [
        "risk_product",
        "risk_engineering",
    ]
    assert [item["evidence_id"] for item in result["citations"]] == [
        "RISK-PRODUCT",
        "RISK-ENGINEERING",
    ]


def test_compose_preserves_legacy_deterministic_result_when_deterministic_intent_is_not_first():
    from app.services.ask_intent_planner import compose_intent_results

    plan = [
        {"id": "decisions", "label": "Decisions", "execution": "grounded_semantic"},
        {"id": "open_todos", "label": "Open to-dos", "execution": "deterministic_commitments"},
    ]
    result = compose_intent_results(
        {
            "answer": "Decisions: unavailable.",
            "citations": [],
            "intent_results": [
                {
                    "intent_id": "decisions",
                    "status": "unavailable",
                    "answer": "Decisions: unavailable.",
                }
            ],
        },
        {
            "answer": "Open to-dos: Share the revised proposal.",
            "citations": [{"evidence_id": "TODO-1"}],
        },
        plan,
    )

    assert result["answer"].split("\n\n") == [
        "Decisions: unavailable.",
        "Open to-dos: Share the revised proposal.",
    ]
    assert result["intent_results"] == [
        {"intent_id": "decisions", "status": "unavailable"},
        {"intent_id": "open_todos", "status": "completed"},
    ]
    assert [item["evidence_id"] for item in result["citations"]] == ["TODO-1"]


def test_meeting_qa_returns_rendered_answer_for_each_semantic_intent_id():
    from app.services.meeting_qa import MeetingQAService

    plan = [
        {"id": "risk_product", "label": "Risks"},
        {"id": "risk_engineering", "label": "Risks"},
    ]
    evidence = {
        "PRODUCT-RISK": {
            "meeting_id": "meeting-1",
            "title": "Product review",
            "start_seconds": 10,
            "end_seconds": 15,
            "text": "The product launch depends on vendor approval.",
        },
        "ENGINEERING-RISK": {
            "meeting_id": "meeting-2",
            "title": "Engineering review",
            "start_seconds": 20,
            "end_seconds": 25,
            "text": "Engineering capacity is the primary delivery risk.",
        },
    }
    result = MeetingQAService._parse_intent_response(
        {
            "intent_results": [
                {
                    "intent_id": "risk_product",
                    "answer": "Vendor approval may delay launch.",
                    "citations": [
                        {
                            "evidence_id": "PRODUCT-RISK",
                            "quote": "The product launch depends on vendor approval.",
                        }
                    ],
                },
                {
                    "intent_id": "risk_engineering",
                    "answer": "Engineering capacity may delay delivery.",
                    "citations": [
                        {
                            "evidence_id": "ENGINEERING-RISK",
                            "quote": "Engineering capacity is the primary delivery risk.",
                        }
                    ],
                },
            ],
            "confidence": "high",
        },
        evidence,
        plan,
        {
            "risk_product": ["PRODUCT-RISK"],
            "risk_engineering": ["ENGINEERING-RISK"],
        },
        "qwen2.5:7b",
    )

    assert result["intent_results"] == [
        {
            "intent_id": "risk_product",
            "status": "answered_from_evidence",
            "answer": "Risks: Vendor approval may delay launch.",
        },
        {
            "intent_id": "risk_engineering",
            "status": "answered_from_evidence",
            "answer": "Risks: Engineering capacity may delay delivery.",
        },
    ]


def test_compose_keeps_successful_semantic_intent_when_another_is_unavailable():
    from app.services.ask_intent_planner import compose_intent_results

    plan = [
        {"id": "decisions", "label": "Decisions", "execution": "grounded_semantic"},
        {"id": "risks", "label": "Risks", "execution": "grounded_semantic"},
    ]
    result = compose_intent_results(
        {
            "answer": (
                "Decisions: Launch moved to Friday.\\n\\n"
                "Risks: I couldn't retrieve evidence for this part just now."
            ),
            "citations": [{"evidence_id": "DECISION-1"}],
            "intent_results": [
                {
                    "intent_id": "decisions",
                    "status": "answered_from_evidence",
                    "answer": "Decisions: Launch moved to Friday.",
                },
                {
                    "intent_id": "risks",
                    "status": "unavailable",
                    "answer": "Risks: I couldn't retrieve evidence for this part just now.",
                },
            ],
        },
        {},
        plan,
    )

    assert "Decisions: Launch moved to Friday." in result["answer"]
    assert "Risks: I couldn't retrieve evidence" in result["answer"]
    assert [item["status"] for item in result["intent_results"]] == [
        "answered_from_evidence",
        "unavailable",
    ]
    assert [item["evidence_id"] for item in result["citations"]] == ["DECISION-1"]


def test_deterministic_coverage_requires_every_clause_to_be_classified():
    assert is_deterministic_request_fully_covered("How many meetings today?")
    assert is_deterministic_request_fully_covered(
        "How many meetings today and what are my open to-dos?"
    )
    assert not is_deterministic_request_fully_covered(
        "How many meetings today and what did we agree?"
    )
    assert not is_deterministic_request_fully_covered(
        "How many meetings today? Also, what did we agree and what risks remain?"
    )


def test_semantic_clause_is_not_lost_when_another_clause_is_deterministic():
    question = "How many meetings today and what did we agree?"
    plan = plan_ask_intents(question)
    assert [item["id"] for item in plan] == ["meeting_count"]
    assert not is_deterministic_request_fully_covered(question)


def test_planner_recognizes_actions_assigned_to_a_named_person_as_open_todos():
    question = (
        "List the two actions assigned to Sorab in the High-Tech Client Strategy "
        "Discussion meeting, including their timestamps"
    )
    plan = plan_ask_intents(question)
    open_todos = next(item for item in plan if item["id"] == "open_todos")
    # Without an explicit selected-meeting boundary, a named-person query remains
    # grounded retrieval rather than an owner-wide deterministic commitment listing.
    assert open_todos["execution"] == "grounded_semantic"
    assert is_deterministic_request_fully_covered(question)
