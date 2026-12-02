from app.services.meeting_memory_ingestion import MeetingMemoryIngestionService


def test_build_observations_preserves_evidence_and_marks_as_suggested() -> None:
    service = MeetingMemoryIngestionService()
    notes = {
        "decisions": [{"text": "Approve the pilot", "start_seconds": 12.5}],
        "action_items": [{"text": "Send the revised plan", "start_seconds": 48}],
        "key_points": [{"text": "Launch depends on security review"}],
        "open_questions": [{"text": "Who owns the final sign-off?"}],
    }

    rows = service.build_observations("meeting-1", "transcript-1", notes, "qwen2.5:7b")

    assert [row["observation_type"] for row in rows] == [
        "decision",
        "commitment_candidate",
        "key_point",
        "open_question",
    ]
    assert rows[0]["evidence_start_seconds"] == 12.5
    assert rows[0]["source_meeting_id"] == "meeting-1"
    assert rows[0]["source_transcript_id"] == "transcript-1"
    assert rows[0]["review_state"] == "suggested"
    assert rows[0]["extraction_model"] == "qwen2.5:7b"
    assert rows[0]["prompt_version"] == "structured-notes-v1"


def test_source_keys_are_stable_and_change_with_evidence() -> None:
    service = MeetingMemoryIngestionService()
    item = {"decisions": [{"text": "Approve the pilot", "start_seconds": 12.5}]}

    first = service.build_observations("m1", "t1", item, "model")
    retry = service.build_observations("m1", "t1", item, "model")
    changed = service.build_observations(
        "m1",
        "t1",
        {"decisions": [{"text": "Approve the revised pilot", "start_seconds": 12.5}]},
        "model",
    )

    assert first[0]["source_key"] == retry[0]["source_key"]
    assert first[0]["source_key"] != changed[0]["source_key"]


def test_memory_ingestion_does_not_guess_entities_or_relationships() -> None:
    service = MeetingMemoryIngestionService()
    rows = service.build_observations(
        "m1",
        "t1",
        {"decisions": [{"text": "Acme will work with Jordan on launch"}]},
        "model",
    )

    assert len(rows) == 1
    assert "entity_id" not in rows[0]
    assert "relationship" not in rows[0]


def test_decision_candidates_are_idempotent_and_keep_source_evidence() -> None:
    service = MeetingMemoryIngestionService()
    notes = {"decisions": [{"text": "Approve the controlled pilot", "start_seconds": 32.5}]}
    first = service.build_decisions("meeting-1", "transcript-1", notes)
    retry = service.build_decisions("meeting-1", "transcript-1", notes)

    assert first == retry
    assert len(first) == 1
    assert first[0]["title"] == "Approve the controlled pilot"
    assert first[0]["source_meeting_id"] == "meeting-1"
    assert first[0]["source_transcript_id"] == "transcript-1"
    assert first[0]["evidence_start_seconds"] == 32.5
    assert len(first[0]["source_key"]) == 64


def test_timeline_summary_uses_executive_summary() -> None:
    service = MeetingMemoryIngestionService()
    assert (
        service.build_timeline_summary(
            {"title": "Pilot review", "executive_summary": "The pilot is approved."}
        )
        == "The pilot is approved."
    )


def test_prompt_version_metadata_exposes_active_and_legacy_versions():
    metadata = MeetingMemoryIngestionService.prompt_version_metadata()
    assert metadata["active"] == "structured-notes-v2"
    assert "structured-notes-v1" in metadata["supported"]
    assert metadata["versioned_at"] == "2026-12-02"


def test_new_observations_carry_active_prompt_version():
    service = MeetingMemoryIngestionService()
    rows = service.build_observations(
        "m1", "t1", {"decisions": [{"text": "Approve the launch"}]}, "model"
    )
    assert rows[0]["prompt_version"] == "structured-notes-v2"
