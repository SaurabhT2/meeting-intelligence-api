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
        ),
    workspace_operation_name text unique
        check (
            workspace_operation_name is null
            or workspace_operation_name ~ '^operations/[A-Za-z0-9_-]+$'
        ),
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
    foreign key (pubsub_endpoint_id, owner_id)
        references public.meeting_capture_pubsub_endpoints(id, owner_id) on delete cascade,
    unique (id, owner_id),
    unique (owner_id, provider_resource_name),
    check (
        (status = 'pending' and workspace_operation_name is not null
            and workspace_subscription_name is null)
        or
        (status <> 'pending' and workspace_subscription_name is not null
            and workspace_operation_name is null)
    )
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
    v_endpoint public.meeting_capture_pubsub_endpoints%rowtype;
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

    select * into v_endpoint
      from public.meeting_capture_pubsub_endpoints e
     where e.pubsub_subscription_name = p_subscription_name
       and e.provider = 'google_meet'
       and e.status = 'active';

    if not found then
        raise exception 'Google Pub/Sub endpoint is not active'
            using errcode = 'P0002';
    end if;

    select * into v_subscription
      from public.meeting_capture_event_subscriptions s
     where s.pubsub_endpoint_id = v_endpoint.id
       and s.owner_id = v_endpoint.owner_id
       and s.provider = 'google_meet'
       and s.status = 'active'
       and s.expires_at > now()
       and p_event_type = any(s.event_types)
       and (
           p_subject = s.provider_resource_name
           or left(p_subject, char_length(s.provider_resource_name) + 1)
                = s.provider_resource_name || '/'
       )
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

-- A short lease lets Pub/Sub redelivery recover work after a Vercel function timeout.
alter table public.meeting_capture_event_deliveries
    add column if not exists lease_expires_at timestamptz;

create or replace function public.claim_google_workspace_event_delivery(
    p_delivery_id uuid
) returns table(
    claimed boolean,
    delivery_status text,
    owner_id uuid,
    connection_id uuid,
    external_account_id text,
    provider_resource_name text,
    event_type text,
    event_subject text,
    event_data jsonb
)
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_delivery public.meeting_capture_event_deliveries%rowtype;
    v_subscription public.meeting_capture_event_subscriptions%rowtype;
    v_connection public.meeting_capture_connections%rowtype;
begin
    select * into v_delivery
      from public.meeting_capture_event_deliveries d
     where d.id = p_delivery_id
     for update;

    if not found then
        return;
    end if;

    if v_delivery.status = 'processed'
       or (v_delivery.status = 'processing' and v_delivery.lease_expires_at > now())
       or v_delivery.status not in ('received', 'retryable_error', 'processing') then
        return query select
            false, v_delivery.status, v_delivery.owner_id, null::uuid,
            null::text, null::text, v_delivery.event_type,
            v_delivery.event_subject, v_delivery.event_data;
        return;
    end if;

    update public.meeting_capture_event_deliveries d
       set status = 'processing',
           attempt_count = attempt_count + 1,
           lease_expires_at = now() + interval '360 seconds',
           last_error_code = null
     where d.id = p_delivery_id
    returning * into v_delivery;

    select * into v_subscription
      from public.meeting_capture_event_subscriptions s
     where s.id = v_delivery.subscription_id
       and s.owner_id = v_delivery.owner_id
       and s.status = 'active'
       and s.expires_at > now();

    if not found then
        update public.meeting_capture_event_deliveries
           set status = 'retryable_error',
               lease_expires_at = null,
               last_error_code = 'SUBSCRIPTION_NOT_ACTIVE'
         where id = p_delivery_id;
        return;
    end if;

    select * into v_connection
      from public.meeting_capture_connections c
     where c.id = v_subscription.connection_id
       and c.owner_id = v_subscription.owner_id
       and c.provider = 'google_meet'
       and c.status = 'connected';

    if not found then
        update public.meeting_capture_event_deliveries
           set status = 'retryable_error',
               lease_expires_at = null,
               last_error_code = 'PROVIDER_CONNECTION_NOT_ACTIVE'
         where id = p_delivery_id;
        return;
    end if;

    return query select
        true, v_delivery.status, v_delivery.owner_id, v_connection.id,
        v_connection.external_account_id, v_subscription.provider_resource_name,
        v_delivery.event_type, v_delivery.event_subject, v_delivery.event_data;
end;
$$;

revoke all on function public.claim_google_workspace_event_delivery(uuid)
    from public, anon, authenticated;
grant execute on function public.claim_google_workspace_event_delivery(uuid)
    to service_role;

create or replace function public.complete_google_workspace_event_delivery(
    p_delivery_id uuid,
    p_success boolean,
    p_error_code text default null
) returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_updated integer;
begin
    update public.meeting_capture_event_deliveries
       set status = case when p_success then 'processed' else 'retryable_error' end,
           processed_at = case when p_success then now() else null end,
           lease_expires_at = null,
           last_error_code = case when p_success then null else left(p_error_code, 100) end
     where id = p_delivery_id
       and status = 'processing';

    get diagnostics v_updated = row_count;
    return v_updated = 1;
end;
$$;

revoke all on function public.complete_google_workspace_event_delivery(uuid, boolean, text)
    from public, anon, authenticated;
grant execute on function public.complete_google_workspace_event_delivery(uuid, boolean, text)
    to service_role;

        ),
    workspace_operation_name text unique
        check (
            workspace_operation_name is null
            or workspace_operation_name ~ '^operations/[A-Za-z0-9_-]+    provider_resource_name text not null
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
    foreign key (pubsub_endpoint_id, owner_id)
        references public.meeting_capture_pubsub_endpoints(id, owner_id) on delete cascade,
    unique (id, owner_id),
    unique (owner_id, provider_resource_name)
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
    v_endpoint public.meeting_capture_pubsub_endpoints%rowtype;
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

    select * into v_endpoint
      from public.meeting_capture_pubsub_endpoints e
     where e.pubsub_subscription_name = p_subscription_name
       and e.provider = 'google_meet'
       and e.status = 'active';

    if not found then
        raise exception 'Google Pub/Sub endpoint is not active'
            using errcode = 'P0002';
    end if;

    select * into v_subscription
      from public.meeting_capture_event_subscriptions s
     where s.pubsub_endpoint_id = v_endpoint.id
       and s.owner_id = v_endpoint.owner_id
       and s.provider = 'google_meet'
       and s.status = 'active'
       and s.expires_at > now()
       and p_event_type = any(s.event_types)
       and (
           p_subject = s.provider_resource_name
           or left(p_subject, char_length(s.provider_resource_name) + 1)
                = s.provider_resource_name || '/'
       )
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

-- A short lease lets Pub/Sub redelivery recover work after a Vercel function timeout.
alter table public.meeting_capture_event_deliveries
    add column if not exists lease_expires_at timestamptz;

create or replace function public.claim_google_workspace_event_delivery(
    p_delivery_id uuid
) returns table(
    claimed boolean,
    delivery_status text,
    owner_id uuid,
    connection_id uuid,
    external_account_id text,
    provider_resource_name text,
    event_type text,
    event_subject text,
    event_data jsonb
)
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_delivery public.meeting_capture_event_deliveries%rowtype;
    v_subscription public.meeting_capture_event_subscriptions%rowtype;
    v_connection public.meeting_capture_connections%rowtype;
begin
    select * into v_delivery
      from public.meeting_capture_event_deliveries d
     where d.id = p_delivery_id
     for update;

    if not found then
        return;
    end if;

    if v_delivery.status = 'processed'
       or (v_delivery.status = 'processing' and v_delivery.lease_expires_at > now())
       or v_delivery.status not in ('received', 'retryable_error', 'processing') then
        return query select
            false, v_delivery.status, v_delivery.owner_id, null::uuid,
            null::text, null::text, v_delivery.event_type,
            v_delivery.event_subject, v_delivery.event_data;
        return;
    end if;

    update public.meeting_capture_event_deliveries d
       set status = 'processing',
           attempt_count = attempt_count + 1,
           lease_expires_at = now() + interval '360 seconds',
           last_error_code = null
     where d.id = p_delivery_id
    returning * into v_delivery;

    select * into v_subscription
      from public.meeting_capture_event_subscriptions s
     where s.id = v_delivery.subscription_id
       and s.owner_id = v_delivery.owner_id
       and s.status = 'active'
       and s.expires_at > now();

    if not found then
        update public.meeting_capture_event_deliveries
           set status = 'retryable_error',
               lease_expires_at = null,
               last_error_code = 'SUBSCRIPTION_NOT_ACTIVE'
         where id = p_delivery_id;
        return;
    end if;

    select * into v_connection
      from public.meeting_capture_connections c
     where c.id = v_subscription.connection_id
       and c.owner_id = v_subscription.owner_id
       and c.provider = 'google_meet'
       and c.status = 'connected';

    if not found then
        update public.meeting_capture_event_deliveries
           set status = 'retryable_error',
               lease_expires_at = null,
               last_error_code = 'PROVIDER_CONNECTION_NOT_ACTIVE'
         where id = p_delivery_id;
        return;
    end if;

    return query select
        true, v_delivery.status, v_delivery.owner_id, v_connection.id,
        v_connection.external_account_id, v_subscription.provider_resource_name,
        v_delivery.event_type, v_delivery.event_subject, v_delivery.event_data;
end;
$$;

revoke all on function public.claim_google_workspace_event_delivery(uuid)
    from public, anon, authenticated;
grant execute on function public.claim_google_workspace_event_delivery(uuid)
    to service_role;

create or replace function public.complete_google_workspace_event_delivery(
    p_delivery_id uuid,
    p_success boolean,
    p_error_code text default null
) returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_updated integer;
begin
    update public.meeting_capture_event_deliveries
       set status = case when p_success then 'processed' else 'retryable_error' end,
           processed_at = case when p_success then now() else null end,
           lease_expires_at = null,
           last_error_code = case when p_success then null else left(p_error_code, 100) end
     where id = p_delivery_id
       and status = 'processing';

    get diagnostics v_updated = row_count;
    return v_updated = 1;
end;
$$;

revoke all on function public.complete_google_workspace_event_delivery(uuid, boolean, text)
    from public, anon, authenticated;
grant execute on function public.complete_google_workspace_event_delivery(uuid, boolean, text)
    to service_role;

        ),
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
    foreign key (pubsub_endpoint_id, owner_id)
        references public.meeting_capture_pubsub_endpoints(id, owner_id) on delete cascade,
    unique (id, owner_id),
    unique (owner_id, provider_resource_name)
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
    v_endpoint public.meeting_capture_pubsub_endpoints%rowtype;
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

    select * into v_endpoint
      from public.meeting_capture_pubsub_endpoints e
     where e.pubsub_subscription_name = p_subscription_name
       and e.provider = 'google_meet'
       and e.status = 'active';

    if not found then
        raise exception 'Google Pub/Sub endpoint is not active'
            using errcode = 'P0002';
    end if;

    select * into v_subscription
      from public.meeting_capture_event_subscriptions s
     where s.pubsub_endpoint_id = v_endpoint.id
       and s.owner_id = v_endpoint.owner_id
       and s.provider = 'google_meet'
       and s.status = 'active'
       and s.expires_at > now()
       and p_event_type = any(s.event_types)
       and (
           p_subject = s.provider_resource_name
           or left(p_subject, char_length(s.provider_resource_name) + 1)
                = s.provider_resource_name || '/'
       )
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

-- A short lease lets Pub/Sub redelivery recover work after a Vercel function timeout.
alter table public.meeting_capture_event_deliveries
    add column if not exists lease_expires_at timestamptz;

create or replace function public.claim_google_workspace_event_delivery(
    p_delivery_id uuid
) returns table(
    claimed boolean,
    delivery_status text,
    owner_id uuid,
    connection_id uuid,
    external_account_id text,
    provider_resource_name text,
    event_type text,
    event_subject text,
    event_data jsonb
)
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_delivery public.meeting_capture_event_deliveries%rowtype;
    v_subscription public.meeting_capture_event_subscriptions%rowtype;
    v_connection public.meeting_capture_connections%rowtype;
begin
    select * into v_delivery
      from public.meeting_capture_event_deliveries d
     where d.id = p_delivery_id
     for update;

    if not found then
        return;
    end if;

    if v_delivery.status = 'processed'
       or (v_delivery.status = 'processing' and v_delivery.lease_expires_at > now())
       or v_delivery.status not in ('received', 'retryable_error', 'processing') then
        return query select
            false, v_delivery.status, v_delivery.owner_id, null::uuid,
            null::text, null::text, v_delivery.event_type,
            v_delivery.event_subject, v_delivery.event_data;
        return;
    end if;

    update public.meeting_capture_event_deliveries d
       set status = 'processing',
           attempt_count = attempt_count + 1,
           lease_expires_at = now() + interval '360 seconds',
           last_error_code = null
     where d.id = p_delivery_id
    returning * into v_delivery;

    select * into v_subscription
      from public.meeting_capture_event_subscriptions s
     where s.id = v_delivery.subscription_id
       and s.owner_id = v_delivery.owner_id
       and s.status = 'active'
       and s.expires_at > now();

    if not found then
        update public.meeting_capture_event_deliveries
           set status = 'retryable_error',
               lease_expires_at = null,
               last_error_code = 'SUBSCRIPTION_NOT_ACTIVE'
         where id = p_delivery_id;
        return;
    end if;

    select * into v_connection
      from public.meeting_capture_connections c
     where c.id = v_subscription.connection_id
       and c.owner_id = v_subscription.owner_id
       and c.provider = 'google_meet'
       and c.status = 'connected';

    if not found then
        update public.meeting_capture_event_deliveries
           set status = 'retryable_error',
               lease_expires_at = null,
               last_error_code = 'PROVIDER_CONNECTION_NOT_ACTIVE'
         where id = p_delivery_id;
        return;
    end if;

    return query select
        true, v_delivery.status, v_delivery.owner_id, v_connection.id,
        v_connection.external_account_id, v_subscription.provider_resource_name,
        v_delivery.event_type, v_delivery.event_subject, v_delivery.event_data;
end;
$$;

revoke all on function public.claim_google_workspace_event_delivery(uuid)
    from public, anon, authenticated;
grant execute on function public.claim_google_workspace_event_delivery(uuid)
    to service_role;

create or replace function public.complete_google_workspace_event_delivery(
    p_delivery_id uuid,
    p_success boolean,
    p_error_code text default null
) returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_updated integer;
begin
    update public.meeting_capture_event_deliveries
       set status = case when p_success then 'processed' else 'retryable_error' end,
           processed_at = case when p_success then now() else null end,
           lease_expires_at = null,
           last_error_code = case when p_success then null else left(p_error_code, 100) end
     where id = p_delivery_id
       and status = 'processing';

    get diagnostics v_updated = row_count;
    return v_updated = 1;
end;
$$;

revoke all on function public.complete_google_workspace_event_delivery(uuid, boolean, text)
    from public, anon, authenticated;
grant execute on function public.complete_google_workspace_event_delivery(uuid, boolean, text)
    to service_role;

-- The read-only Calendar consent is a distinct OAuth state flow. Credentials still
-- update the owner's existing Google Meet connection after both read-only scopes
-- have been explicitly granted.
alter table public.meeting_capture_oauth_states
    drop constraint if exists meeting_capture_oauth_states_provider_check;
alter table public.meeting_capture_oauth_states
    add constraint meeting_capture_oauth_states_provider_check
    check (provider in ('google_meet', 'google_meet_calendar', 'microsoft_teams', 'zoom'));

