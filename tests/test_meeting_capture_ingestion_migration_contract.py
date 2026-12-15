import pathlib

MIGRATION = (
    pathlib.Path(__file__).resolve().parents[1]
    / "supabase"
    / "migrations"
    / "20261215143000_meeting_capture_transcript_ingestion.sql"
)


def test_external_meeting_link_can_be_created_before_mi_meeting() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "alter column meeting_id drop not null" in sql


def test_external_provider_source_is_allowed_without_changing_existing_sources() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "('android', 'web', 'external_device', 'external_provider')" in sql
    assert "('android_offline', 'server_inference', 'manual_import', 'external_provider')" in sql


def test_transcript_ingestion_is_owner_scoped_and_idempotent() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "public.ingest_meeting_capture_transcript" in sql
    assert "where id = p_artifact_id" in sql
    assert "and owner_id = p_owner_id" in sql
    assert "for update" in sql
    assert "v_artifact.status = 'ingested' and v_artifact.transcript_id is not null" in sql
    assert "grant execute on function public.ingest_meeting_capture_transcript" in sql
    assert "from public, anon, authenticated" in sql
    assert "length(p_transcript) > 2000000" in sql
