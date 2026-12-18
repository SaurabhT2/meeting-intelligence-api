import pathlib

MIGRATION = (
    pathlib.Path(__file__).resolve().parents[1]
    / "supabase"
    / "migrations"
    / "20261218130000_meeting_capture_vault_secret_per_account.sql"
)


def test_vault_secret_name_is_scoped_to_provider_account() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "encode(digest(p_external_account_id, 'sha256'), 'hex')" in sql
    assert "from vault.secrets" in sql
    assert "where name = v_secret_name" in sql
    assert "for update" in sql


def test_existing_connection_secret_is_preserved_on_reconnect() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "select credential_secret_id" in sql
    assert "from public.meeting_capture_connections" in sql
    assert "perform vault.update_secret(" in sql
    assert "credential_secret_id = excluded.credential_secret_id" in sql


def test_secret_creation_is_idempotent_and_service_role_only() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")

    assert "if v_secret_id is null then" in sql
    assert "vault.create_secret(" in sql
    assert "grant execute on function public.store_meeting_capture_credentials" in sql
    assert "from public, anon, authenticated" in sql
