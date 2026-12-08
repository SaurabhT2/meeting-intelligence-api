from pathlib import Path


MIGRATION = (
    Path(__file__).parents[1]
    / "supabase"
    / "migrations"
    / "20261208100000_p5_google_calendar_persisted_sync.sql"
)


def test_google_calendar_sync_tables_are_owner_scoped_and_rls_enabled():
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    assert "create table if not exists public.google_calendar_sync_state" in sql
    assert "owner_id uuid primary key references auth.users(id) on delete cascade" in sql
    assert "pending_page_token text" in sql
    assert "sync_token text" in sql
    assert "create table if not exists public.google_calendar_events" in sql
    assert "unique (owner_id, provider_event_id)" in sql
    assert "alter table public.google_calendar_sync_state enable row level security" in sql
    assert "alter table public.google_calendar_events enable row level security" in sql


def test_google_calendar_sync_storage_is_not_directly_available_to_clients():
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    assert "from public, anon, authenticated" in sql
    assert "to service_role" in sql
    assert "create policy" not in sql
    assert "attendees" not in sql
