-- Google Workspace Events delivery registry and replay-safe Pub/Sub ingress ledger.
-- Feature-branch only: no hosted database has been migrated.
--
-- Subscription rows are created only after explicit Calendar consent and the
-- provider subscription lifecycle is implemented. Push deliveries are accepted
-- only when their exact Pub/Sub subscription maps to an active owner-scoped row.

create table if not exists public.meeting_capture_event_subscriptions (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    connection_id uuid not null,
    provider text not null default 'google_meet'
        check (provider = 'google_meet'),
    provider_subscription_name text not null unique
        check (provider_subscription_name ~ '^projects/[A-Za-z0-9:._-]+/subscriptions/[A-Za-z0-9._~-]+$'),
    provider_resource_name text not null
        check (provider_resource_name ~ '^//meet\.googleapis\.com/spaces/[A-Za-z0-9_-]+$'),
    event_types text[] not null
        check (
            cardinality(event_types) between 1 and 2
            and event_types <@ array[
                'google.workspace.meet.conference.v2.started',
                'google.workspace.meet.transcript.v2.fileGenerated'
            ]::text[]
        ),
    status text not null default 'pending'
        check (status in ('pending', 'active', 'expired', 'revoked', 'error')),
    expires_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    foreign key (connection_id, owner_id)
        references public.meeting_capture_connections(id, owner_id) on delete cascade,
    unique (id, owner_id)
);

create index if not exists meeting_capture_event_subscriptions_owner_status_idx
    on public.meeting_capture_event_subscriptions(owner_id, status, expires_at);

alter table public.meeting_capture_event_subscriptions enable row level security;
revoke all on public.meeting_capture_event_subscriptions from public, anon, authenticated;
grant select, insert, update, delete on public.meeting_capture_event_subscriptions to service_role;

create table if not exists public.meeting_capture_event_deliveries (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    subscription_id uuid not null,
    provider text not null default 'google_meet'
        check (provider = 'google_meet'),
    provider_event_id text not null check (char_length(provider_event_id) between 1 and 256),
    pubsub_message_id text not null check (char_length(pubsub_message_id) between 1 and 256),
    event_type text not null check (event_type in (
        'google.workspace.meet.conference.v2.started',
        'google.workspace.meet.transcript.v2.fileGenerated'
    )),
    event_subject text not null check (char_length(event_subject) between 1 and 1024),
    event_data jsonb not null default '{}'::jsonb,
    status text not null default 'received'
        check (status in ('received', 'processing', 'processed', 'retryable_error', 'permanent_error')),
    attempt_count integer not null default 0 check (attempt_count >= 0),
    received_at timestamptz not null default now(),
    processed_at timestamptz,
    last_error_code text,
    foreign key (subscription_id, owner_id)
        references public.meeting_capture_event_subscriptions(id, owner_id) on delete cascade,
    unique (subscription_id, provider_event_id)
);

create index if not exists meeting_capture_event_deliveries_work_idx
    on public.meeting_capture_event_deliveries(status, received_at)
    where status in ('received', 'retryable_error');

alter table public.meeting_capture_event_deliveries enable row level security;
revoke all on public.meeting_capture_event_deliveries from public, anon, authenticated;
grant select, insert, update, delete on public.meeting_capture_event_deliveries to service_role;

create or replace function public.accept_google_workspace_event(
    p_subscription_name text,
    p_event_id text,
    p_event_type text,
    p_subject text,
    p_event_data jsonb,
    p_pubsub_message_id text
) returns table(owner_id uuid, delivery_id uuid, duplicate boolean)
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_subscription public.meeting_capture_event_subscriptions%rowtype;
    v_delivery_id uuid;
    v_duplicate boolean := false;
begin
    if coalesce(p_subscription_name, '') = ''
       or coalesce(p_event_id, '') = ''
       or p_event_type not in (
           'google.workspace.meet.conference.v2.started',
           'google.workspace.meet.transcript.v2.fileGenerated'
       )
       or coalesce(p_subject, '') = ''
       or coalesce(jsonb_typeof(p_event_data), '') <> 'object'
       or coalesce(p_pubsub_message_id, '') = '' then
        raise exception 'Invalid Google Workspace event payload' using errcode = '22023';
    end if;

    select * into v_subscription
      from public.meeting_capture_event_subscriptions s
     where s.provider_subscription_name = p_subscription_name
       and s.provider = 'google_meet'
       and s.status = 'active'
       and s.expires_at > now()
       and p_event_type = any(s.event_types)
       and p_subject like s.provider_resource_name || '%'
     for update;

    if not found then
        raise exception 'Google Workspace event subscription is not active or does not own resource'
            using errcode = 'P0002';
    end if;

    insert into public.meeting_capture_event_deliveries (
        owner_id, subscription_id, provider, provider_event_id, pubsub_message_id,
        event_type, event_subject, event_data
    ) values (
        v_subscription.owner_id, v_subscription.id, 'google_meet',
        p_event_id, p_pubsub_message_id, p_event_type, p_subject, p_event_data
    )
    on conflict (subscription_id, provider_event_id) do nothing
    returning id into v_delivery_id;

    if v_delivery_id is null then
        v_duplicate := true;
        select d.id into v_delivery_id
          from public.meeting_capture_event_deliveries d
         where d.subscription_id = v_subscription.id
           and d.provider_event_id = p_event_id;
    end if;

    return query select v_subscription.owner_id, v_delivery_id, v_duplicate;
end;
$$;

revoke all on function public.accept_google_workspace_event(text, text, text, text, jsonb, text)
    from public, anon, authenticated;
grant execute on function public.accept_google_workspace_event(text, text, text, text, jsonb, text)
    to service_role;
