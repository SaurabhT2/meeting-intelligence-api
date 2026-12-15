from pathlib import Path


MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "supabase"
    / "migrations"
    / "20261215120000_unified_meeting_capture_persistence.sql"
)


def test_capture_persistence_tables_are_owner_scoped_and_rls_enabled() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    for table in (
        "meeting_capture_connections",
        "external_meeting_links",
        "meeting_capture_artifacts",
        "meeting_capture_oauth_states",
    ):
        assert f"create table if not exists public.{table}" in sql
        assert f"alter table public.{table} enable row level security" in sql

    assert "foreign key (meeting_id, owner_id)" in sql
    assert "references public.meetings(id, owner_id)" in sql
    assert "unique (owner_id, canonical_key)" in sql
    assert "unique (owner_id, provider, artifact_type, provider_artifact_id)" in sql


def test_capture_credentials_are_vault_backed_and_refresh_in_place() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "vault.create_secret(" in sql
    assert "vault.update_secret(" in sql
    assert "vault.decrypted_secrets" in sql
    assert "grant execute on function public.get_meeting_capture_credentials" in sql
    assert "grant execute on function public.store_meeting_capture_credentials" in sql
    assert "from public, anon, authenticated" in sql


def test_oauth_state_is_atomically_consumed_once() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "update public.meeting_capture_oauth_states s" in sql
    assert "s.used_at is null" in sql
    assert "s.expires_at > now()" in sql
    assert "grant execute on function public.consume_meeting_capture_oauth_state" in sql
