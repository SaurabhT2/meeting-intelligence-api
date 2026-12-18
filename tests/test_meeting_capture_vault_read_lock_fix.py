from pathlib import Path

MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "supabase"
    / "migrations"
    / "20261218170000_meeting_capture_vault_read_lock_fix.sql"
)


def test_vault_secret_lookup_uses_advisory_lock_without_row_lock() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    vault_lookup = sql.split("from vault.secrets", maxsplit=1)[1].split(
        "if v_secret_id is null then", maxsplit=1
    )[0]

    assert "pg_advisory_xact_lock" in sql
    assert "where name = v_secret_name" in vault_lookup
    assert "for update" not in vault_lookup.lower()


def test_rpc_remains_service_role_only() -> None:
    sql = MIGRATION.read_text(encoding="utf-8").lower()

    assert "security definer" in sql
    assert "set search_path to 'pg_catalog', 'public', 'vault'" in sql
    assert "from public, anon, authenticated" in sql
    assert "to service_role" in sql
