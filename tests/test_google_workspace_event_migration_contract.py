import pathlib

MIGRATION = (
    pathlib.Path(__file__).resolve().parents[1]
    / "supabase"
    / "migrations"
    / "20261215170000_google_workspace_event_ingress.sql"
)


def test_workspace_event_tables_are_owner_scoped_and_service_role_only() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    for table in (
        "meeting_capture_pubsub_endpoints",
        "meeting_capture_event_subscriptions",
        "meeting_capture_event_deliveries",
    ):
        assert f"create table if not exists public.{table}" in sql
        assert f"alter table public.{table} enable row level security" in sql
        assert f"grant select, insert, update, delete on public.{table} to service_role" in sql

    assert "foreign key (connection_id, owner_id)" in sql
    assert "foreign key (pubsub_endpoint_id, owner_id)" in sql
    assert "workspace_subscription_name text unique" in sql
    assert "workspace_operation_name text unique" in sql
    assert "status = 'pending' and workspace_operation_name is not null" in sql
    assert "provider_resource_name ~ '^//meet\\.googleapis\\.com/spaces/" in sql
    assert "pubsub_subscription_name text not null unique" in sql
    assert "foreign key (subscription_id, owner_id)" in sql
    assert "unique (subscription_id, provider_event_id)" in sql


def test_workspace_event_rpc_checks_active_subscription_owner_resource_and_event_type() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "e.status = 'active'" in sql
    assert "s.pubsub_endpoint_id = v_endpoint.id" in sql
    assert "s.status = 'active'" in sql
    assert "s.expires_at > now()" in sql
    assert "p_event_type = any(s.event_types)" in sql
    assert "p_subject = s.provider_resource_name" in sql
    assert "s.provider_resource_name || '/'" in sql
    assert "on conflict (subscription_id, provider_event_id) do nothing" in sql
    assert "grant execute on function public.accept_google_workspace_event" in sql
    assert "from public, anon, authenticated" in sql


def test_workspace_event_delivery_lease_and_completion_are_service_role_only() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "lease_expires_at = now() + interval '360 seconds'" in sql
    assert "status = 'processing'" in sql
    assert "grant execute on function public.claim_google_workspace_event_delivery" in sql
    assert "grant execute on function public.complete_google_workspace_event_delivery" in sql
    assert "status = 'retryable_error'" in sql


def test_separate_calendar_oauth_state_is_allowed_without_expanding_connection_providers() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    expected = "check (provider in ('google_meet', 'google_meet_calendar', "
    expected += "'microsoft_teams', 'zoom'))"
    assert expected in sql


def test_workspace_event_migration_defines_each_table_and_rpc_once() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert sql.count("create table if not exists public.meeting_capture_event_subscriptions") == 1
    assert sql.count("create table if not exists public.meeting_capture_event_deliveries") == 1
    assert sql.count("create or replace function public.accept_google_workspace_event(") == 1
    assert (
        sql.count("create or replace function public.claim_google_workspace_event_delivery(")
        == 1
    )
    assert (
        sql.count("create or replace function public.complete_google_workspace_event_delivery(")
        == 1
    )
