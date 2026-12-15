-- Google Workspace Events delivery registry and replay-safe Pub/Sub ingress ledger.
-- Feature-branch only: no hosted database has been migrated.
--
-- Subscription rows are created only after explicit Calendar consent and the
-- provider subscription lifecycle is implemented. Push deliveries are accepted
-- only when their exact Pub/Sub subscription maps to an active owner-scoped row.

create table if not exists public.meeting_capture_pubsub_endpoints (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    provider text not null default 'google_meet'
        check (provider = 'google_meet'),
    pubsub_topic_name text not null
        check (pubsub_topic_name ~ '^projects/[A-Za-z0-9:._-]+/topics/[A-Za-z0-9._~-]+$'),
    pubsub_subscription_name text not null unique
        check (pubsub_subscription_name ~ '^projects/[A-Za-z0-9:._-]+/subscriptions/[A-Za-z0-9._~-]+$'),
    status text not null default 'pending'
        check (status in ('pending', 'active', 'revoked', 'error')),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (id, owner_id),
    unique (owner_id, pubsub_topic_name)
);

alter table public.meeting_capture_pubsub_endpoints enable row level security;
revoke all on public.meeting_capture_pubsub_endpoints from public, anon, authenticated;
grant select, insert, update, delete on public.meeting_capture_pubsub_endpoints to service_role;

create table if not exists public.meeting_capture_event_subscriptions (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    connection_id uuid not null,
    pubsub_endpoint_id uuid not null,
    provider text not null default 'google_meet'
        check (provider = 'google_meet'),
    workspace_subscription_name text unique
        check (
            workspace_subscription_name is null
            or workspace_subscription_name ~ '^subscriptions/[A-Za-z0-9_-]+$'

-- The read-only Calendar consent is a distinct OAuth state flow. Credentials still
-- update the owner's existing Google Meet connection after both read-only scopes
-- have been explicitly granted.
alter table public.meeting_capture_oauth_states
    drop constraint if exists meeting_capture_oauth_states_provider_check;
alter table public.meeting_capture_oauth_states
    add constraint meeting_capture_oauth_states_provider_check
    check (provider in ('google_meet', 'google_meet_calendar', 'microsoft_teams', 'zoom'));

