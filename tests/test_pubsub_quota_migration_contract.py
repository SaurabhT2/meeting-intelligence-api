import pathlib

MIGRATION = (
    pathlib.Path(__file__).resolve().parents[1]
    / "supabase"
    / "migrations"
    / "20261219100000_pubsub_quota_guard.sql"
)


def test_pubsub_quota_state_is_private_and_seeded_fail_closed() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "create table if not exists public.pubsub_quota_control" in sql
    assert "alter table public.pubsub_quota_control enable row level security" in sql
    assert "revoke all on public.pubsub_quota_control from anon, authenticated" in sql
    assert "'unverified-billing-scope'" in sql
    assert "'billing_account_meter_not_configured'" in sql
    assert "default 'UNKNOWN'" in sql


def test_quota_gate_requires_fresh_complete_reconciled_month_snapshot() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "create or replace function public.get_pubsub_quota_gate()" in sql
    assert "q.month_key = to_char(now() at time zone 'UTC', 'YYYY-MM')" in sql
    assert "q.state in ('NORMAL','WARNING')" in sql
    assert "q.scope_complete" in sql
    assert "q.reconciled" in sql
    assert "q.observed_at >= now() - interval '15 minutes'" in sql
    assert "q.scope_key <> 'unverified-billing-scope'" in sql
    assert "where s.total = 1" in sql
    assert "grant execute on function public.get_pubsub_quota_gate() to service_role" in sql


def test_snapshot_writer_rejects_unverified_inputs_and_trips_atomically() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "create or replace function public.record_pubsub_quota_snapshot(" in sql
    assert "p_month_key <> to_char(now() at time zone 'UTC', 'YYYY-MM')" in sql
    assert "p_observed_at < now() - interval '15 minutes'" in sql
    assert "not coalesce(p_scope_complete, false)" in sql
    assert "not coalesce(p_reconciled, false)" in sql
    assert "when v_effective >= 9126805504 then 'TRIPPED'" in sql
    assert "when v_effective >= 7516192768 then 'WARNING'" in sql
    assert "public.pubsub_quota_control.state = 'TRIPPED' then 'TRIPPED'" in sql
    assert "grant execute on function public.record_pubsub_quota_snapshot" in sql
