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


def test_semantic_plan_rejects_invalid_date_and_empty_plan():
    invalid = {
        "intents": [
            {
                **_intent("meeting_count", "Count meetings", "date_range"),
                "scope": {"kind": "date_range", "start_date": "Dec 1", "end_date": "2026-12-14"},
            }
        ]
    }
    with pytest.raises(ValueError, match="invalid date"):
        parse_intent_plan_response(invalid, "Count meetings")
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



def test_semantic_plan_rejects_invalid_calendar_date():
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
    with pytest.raises(ValueError, match="invalid calendar date"):
        parse_intent_plan_response(invalid, "Count meetings in February")


def test_semantic_plan_rejects_reversed_date_range():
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
    with pytest.raises(ValueError, match="must not follow"):
        parse_intent_plan_response(reversed_range, "Count meetings in December")
