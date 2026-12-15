
def test_extract_assignee_filter_requires_an_explicit_person_reference():
    from app.services.meeting_query_intents import extract_assignee_filter

    assert (
        extract_assignee_filter(
            "List the actions assigned to Sorab in the High-Tech Client Strategy Discussion meeting"
        )
        == "Sorab"
    )
    assert extract_assignee_filter("Show open actions for me") is None
    assert extract_assignee_filter("What are my open action items?") is None


def test_append_open_todos_labels_review_state_and_formats_transcript_timestamps():
    from app.services.meeting_query_intents import append_open_todos

    result = append_open_todos(
        {"answer": "", "citations": []},
        [
            {
                "id": "suggested-1",
                "meeting_id": "meeting-1",
                "text": "Research physical AI with Gartner",
                "assignee": "Sorab",
                "status": "open",
                "review_state": "suggested",
                "evidence_start_seconds": 512.98,
            },
            {
                "id": "confirmed-1",
                "meeting_id": "meeting-1",
                "text": "Send the proposal",
                "assignee": "Sorab",
                "status": "open",
                "review_state": "confirmed",
                "evidence_start_seconds": 339.14,
            },
        ],
    )

    assert "Suggested · pending review" in result["answer"]
    assert "Confirmed" in result["answer"]
    assert "Timestamp: 08:33" in result["answer"]
    assert "Timestamp: 05:39" in result["answer"]
    assert result["todo_count"] == 2
    assert [item["start_seconds"] for item in result["citations"]] == [512.98, 339.14]
