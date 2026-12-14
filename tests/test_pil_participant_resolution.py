from app.jobs.executive_memory_repository import ExecutiveMemoryRepository


def test_grounded_participant_names_require_exact_transcript_evidence():
    names = ExecutiveMemoryRepository._grounded_participant_names(
        "Maya reviewed the launch with Jordan Lee. Speaker 1 introduced the topic.",
        ["Maya", "Jordan Lee", "Speaker 1", "Unknown", "Alex", "maya"],
    )

    assert names == ["Maya", "Jordan Lee"]


def test_grounded_participant_names_reject_unmentioned_and_generic_labels():
    names = ExecutiveMemoryRepository._grounded_participant_names(
        "The team reviewed the launch plan.",
        ["Maya", "Speaker 2", "Participant 3", "Unknown"],
    )

    assert names == []
