import pytest

from app.services.ask_semantic_planner import (
    build_intent_planning_request,
    parse_intent_plan_response,
)


def _intent(intent_type, query, kind="unspecified", instance_id=None):
    return {
        "id": instance_id or intent_type,
        "type": intent_type,
        "query": query,
        "scope": {
            "kind": kind,
            "relative_day": None,
            "start_date": None,
            "end_date": None,
        },
    }


def test_planner_request_is_json_only_and_catalog_driven():
    request = build_intent_planning_request("How many meetings do I have?", "qwen2.5:7b")
    assert request["temperature"] == 0
    assert request["response_format"] == {"type": "json_object"}
    assert "meeting_count" in request["messages"][0]["content"]
    assert "three or more" in request["messages"][0]["content"]


def test_semantic_plan_preserves_four_or_more_independent_intents_and_all_time_scope():
    response = {
        "intents": [
            _intent("meeting_count", "How many meetings are in my library?", "all_time"),
            _intent("decisions", "What decisions were made?"),
            _intent("open_todos", "What tasks remain open?"),
            _intent("risks", "What risks were raised?"),
            _intent("participants", "Who participated?"),
        ],
        "overall_scope": "all_time",
        "clarifications": [],
    }
    result = parse_intent_plan_response(
        response, "Give me count, decisions, tasks, risks and participants"
    )
    assert len(result["intents"]) == 5
    count = result["intents"][0]
    assert count["scope"]["kind"] == "all_time"
    assert count["execution"] == "deterministic_metadata"
    assert result["planner"] == "llm"


def test_semantic_plan_parses_openai_chat_completion_and_date_range():
    payload = {
        "intents": [
            {
                **_intent(
                    "meeting_count",
                    "How many meetings happened in this period?",
                    "date_range",
                ),
                "scope": {
                    "kind": "date_range",
                    "relative_day": None,
                    "start_date": "2026-12-01",
                    "end_date": "2026-12-14",
                },
            }
        ],
        "overall_scope": "date_range",
        "clarifications": [],
    }
    response = {"choices": [{"message": {"content": __import__("json").dumps(payload)}}]}
    result = parse_intent_plan_response(response, "Count meetings between Dec 1 and Dec 14")
    assert result["intents"][0]["scope"]["start_date"] == "2026-12-01"
    assert result["intents"][0]["scope"]["end_date"] == "2026-12-14"


def test_semantic_plan_flags_invalid_date_per_intent_and_rejects_empty_plan():
    invalid = {
        "intents": [
            {
                **_intent("meeting_count", "Count meetings", "date_range"),
                "scope": {"kind": "date_range", "start_date": "Dec 1", "end_date": "2026-12-14"},
            }
        ]
    }
    planned = parse_intent_plan_response(invalid, "Count meetings")["intents"][0]
    # The intent survives so the user is told which part failed, but the bad scope never
    # widens into an all-time query and the count is not computed from a guessed window.
    assert planned["scope_error"] == "invalid_date"
    assert planned["scope"]["kind"] == "unspecified"
    assert planned["scope"]["start_date"] is None
    assert planned["execution"] == "grounded_semantic"
    with pytest.raises(ValueError, match="empty intent plan"):
        parse_intent_plan_response({"intents": []}, "Anything")


def test_semantic_plan_preserves_repeated_types_as_distinct_instances():
    response = {
        "intents": [
            _intent(
                "meeting_count",
                "How many meetings happened today?",
                "relative_day",
                "intent_1",
            ),
            _intent(
                "meeting_count",
                "How many meetings happened last week?",
                "relative_day",
                "intent_2",
            ),
            _intent("open_todos", "Which tasks remain open?", instance_id="intent_3"),
        ],
        "overall_scope": "unspecified",
        "clarifications": [],
    }
    response["intents"][0]["scope"]["relative_day"] = "today"
    response["intents"][1]["scope"]["relative_day"] = "last_week"
    result = parse_intent_plan_response(
        response, "Count today and last week's meetings and open todos"
    )
    intents = result["intents"]
    assert [item["id"] for item in intents] == ["intent_1", "intent_2", "intent_3"]
    assert [item["type"] for item in intents] == [
        "meeting_count",
        "meeting_count",
        "open_todos",
    ]
    assert [item["scope"]["relative_day"] for item in intents] == [
        "today",
        "last_week",
        None,
    ]


def test_semantic_plan_flags_invalid_calendar_date():
    invalid = {
        "intents": [
            {
                **_intent("meeting_count", "Count meetings", "date_range"),
                "scope": {
                    "kind": "date_range",
                    "start_date": "2026-02-30",
                    "end_date": "2026-03-01",
                },
            }
        ]
    }
    planned = parse_intent_plan_response(invalid, "Count meetings in February")["intents"][0]
    assert planned["scope_error"] == "invalid_calendar_date"
    assert planned["scope"]["kind"] == "unspecified"


def test_semantic_plan_flags_reversed_date_range():
    reversed_range = {
        "intents": [
            {
                **_intent("meeting_count", "Count meetings", "date_range"),
                "scope": {
                    "kind": "date_range",
                    "start_date": "2026-12-15",
                    "end_date": "2026-12-01",
                },
            }
        ]
    }
    planned = parse_intent_plan_response(reversed_range, "Count meetings in December")["intents"][0]
    assert planned["scope_error"] == "reversed_date_range"
    assert planned["scope"]["kind"] == "unspecified"


def test_one_bad_scope_does_not_reject_the_other_intents():
    plan = {
        "intents": [
            _intent("decisions", "What did we decide?", "all_time"),
            {
                **_intent("risks", "Any risks last quarter?", "relative_day"),
                "scope": {"kind": "relative_day", "relative_day": "last_quarter"},
            },
        ]
    }
    intents = parse_intent_plan_response(plan, "decisions and risks last quarter")["intents"]
    assert [item["id"] for item in intents] == ["decisions", "risks"]
    assert "scope_error" not in intents[0]
    assert intents[1]["scope_error"] == "unsupported_relative_period"
    assert intents[1]["scope"]["kind"] == "unspecified"


def test_semantic_plan_caps_intent_count_and_says_so():
    from app.services.ask_semantic_planner import MAX_ASK_INTENTS

    plan = {
        "intents": [
            {**_intent("topics", f"Topic {index}", "all_time"), "id": f"intent_{index}"}
            for index in range(1, MAX_ASK_INTENTS + 4)
        ]
    }
    result = parse_intent_plan_response(plan, "many parts")
    assert len(result["intents"]) == MAX_ASK_INTENTS
    assert any("were not attempted" in item for item in result["clarifications"])


def test_qualified_todo_intent_uses_grounded_retrieval_not_the_unfiltered_listing():
    plan = {
        "intents": [
            {**_intent("open_todos", "Open action items for Acme", "all_time"), "id": "a"},
            {**_intent("open_todos", "My open action items", "all_time"), "id": "b"},
        ]
    }
    intents = {item["id"]: item for item in parse_intent_plan_response(plan, "q")["intents"]}
    assert intents["a"]["execution"] == "grounded_semantic"
    assert intents["b"]["execution"] == "deterministic_commitments"


def test_plain_meeting_list_in_a_date_window_is_deterministic():
    plan = {
        "intents": [
            {
                **_intent("meeting_list", "List my meetings last week", "relative_day"),
                "id": "plain",
                "scope": {"kind": "relative_day", "relative_day": "last_week"},
            },
            {
                **_intent("meeting_list", "List meetings with Priya last week", "relative_day"),
                "id": "qualified",
                "scope": {"kind": "relative_day", "relative_day": "last_week"},
            },
            {**_intent("meeting_list", "List all my meetings", "all_time"), "id": "unbounded"},
        ]
    }
    intents = {item["id"]: item for item in parse_intent_plan_response(plan, "q")["intents"]}
    assert intents["plain"]["execution"] == "deterministic_metadata"
    assert intents["qualified"]["execution"] == "grounded_semantic"
    assert intents["unbounded"]["execution"] == "grounded_semantic"


def test_unknown_scope_kind_is_rejected_instead_of_widening():
    result = parse_intent_plan_response(
        {
            "intents": [
                {
                    **_intent("decisions", "What decisions happened?"),
                    "scope": {"kind": "rolling_90_days"},
                }
            ]
        },
        "What decisions happened?",
    )
    intent = result["intents"][0]
    assert intent["scope_error"] == "unsupported_scope_kind"
    assert intent["execution"] == "grounded_semantic"
    assert intent["scope"]["kind"] == "unspecified"
