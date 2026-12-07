"""Contract checks for P2-27 terminal job notification triggers."""

from pathlib import Path

MIGRATION = (
    Path(__file__).parents[1]
    / "supabase"
    / "migrations"
    / "20261207133000_p2_terminal_job_notifications.sql"
)


def test_terminal_job_notification_migration_covers_notes_and_assistant_jobs():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "after update of status on public.meeting_notes_jobs" in sql.lower()
    assert "after update of status on public.meeting_assistant_jobs" in sql.lower()
    assert "after update of status on public.transcription_jobs" in sql.lower()
    assert "transcription.completed" in sql.lower()
    assert "transcription.failed" in sql.lower()
    assert "new.status not in ('succeeded', 'failed')" in sql.lower()


def test_terminal_job_notifications_are_transactional_and_idempotent():
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    assert "security definer" in sql
    assert "on conflict (owner_id, dedupe_key) do nothing" in sql
    assert "processing -> queued" in sql


def test_notification_payload_uses_job_references_not_meeting_content():
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    assert "'job_id', new.id" in sql
    assert "'meeting_id', new.meeting_id" in sql
    assert "'meeting_ids', new.meeting_ids" in sql
    assert "'source', new.source" in sql
    assert "new.question" not in sql
    assert "new.audio_object_path" not in sql



def test_terminal_notification_acceptance_exercises_all_job_families():
    acceptance = (
        Path(__file__).parents[1]
        / "tests"
        / "acceptance"
        / "p2_terminal_job_notifications.sql"
    ).read_text(encoding="utf-8").lower()
    for case_id in (
        "at-p2-27-001",
        "at-p2-27-002",
        "at-p2-27-003",
        "at-p2-27-004",
        "at-p2-27-005",
        "at-p2-27-006",
        "at-p2-27-007",
    ):
        assert case_id in acceptance
    assert "rollback;" in acceptance
