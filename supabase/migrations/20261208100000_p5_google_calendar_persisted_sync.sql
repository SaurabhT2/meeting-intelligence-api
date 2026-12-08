-- Persist owner-scoped Google Calendar event snapshots and incremental sync cursors.
-- OAuth tokens remain in Vault; provider sync tokens are server-side cursor state.

create table if not exists public.google_calendar_sync_state (
    owner_id uuid primary key references auth.users(id) on delete cascade,
    sync_token text,
    pending_page_token text,
    pending_time_min text,
    pending_time_max text,
    last_sync_status text not null default 'idle'
        check (last_sync_status in ('idle', 'syncing', 'synced', 'reset_required')),
    last_synced_at timestamptz,
    updated_at timestamptz not null default now()
);

create table if not exists public.google_calendar_events (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    provider_event_id text not null check (char_length(provider_event_id) > 0),
    status text not null default 'confirmed',
    summary text,
    description text,
    location text,
    start_value text,
    start_timezone text,
    end_value text,
    end_timezone text,
    html_link text,
    provider_updated_at timestamptz,
    etag text,
    updated_at timestamptz not null default now(),
    constraint google_calendar_events_owner_provider_id_key
        unique (owner_id, provider_event_id)
);

create index if not exists google_calendar_events_owner_start_idx
    on public.google_calendar_events(owner_id, start_value);

alter table public.google_calendar_sync_state enable row level security;
alter table public.google_calendar_events enable row level security;

-- These tables are accessed only through the authenticated API's service-role repository.
-- No direct client grants or policies are created.
revoke all on table public.google_calendar_sync_state
    from public, anon, authenticated;
revoke all on table public.google_calendar_events
    from public, anon, authenticated;

grant select, insert, update, delete on table public.google_calendar_sync_state to service_role;
grant select, insert, update, delete on table public.google_calendar_events to service_role;
