from pathlib import Path

MIGRATION = (
    Path(__file__).parents[1]
    / "supabase"
    / "migrations"
    / "20261208110000_p5_google_calendar_background_sync.sql"
)


def test_calendar_background_sync_uses_due_owner_scoped_leases():
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    assert "add column if not exists next_sync_at timestamptz" in sql
    assert "add column if not exists lease_owner text" in sql
    assert "add column if not exists lease_until timestamptz" in sql
    assert "create or replace function public.claim_due_google_calendar_syncs" in sql
    assert "for update of state skip locked" in sql
    assert "connection.provider = 'google_calendar'" in sql
    assert "connection.status = 'connected'" in sql
    assert "calendar.events" in sql
    assert "grant execute on function public.claim_due_google_calendar_syncs(text, integer)" in sql


def test_calendar_background_sync_has_bounded_batch_and_lease():
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    assert "p_limit > 20" in sql
    assert "interval '2 minutes'" in sql
    assert "revoke all on function public.claim_due_google_calendar_syncs(text, integer)" in sql
    assert "from public, anon, authenticated" in sql


def test_manual_sync_and_scheduled_worker_share_owner_lease():
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    assert "create or replace function public.acquire_google_calendar_sync_lease" in sql
    assert "create or replace function public.release_google_calendar_sync_lease" in sql
    assert "interval '5 minutes'" in sql
    assert "grant execute on function public.acquire_google_calendar_sync_lease(uuid, text)" in sql
    assert "grant execute on function public.release_google_calendar_sync_lease(uuid, text)" in sql
