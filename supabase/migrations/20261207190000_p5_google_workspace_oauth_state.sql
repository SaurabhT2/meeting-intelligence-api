-- Google Workspace OAuth state and least-privilege token retrieval.
-- OAuth credentials remain in Supabase Vault; only state hashes and secret references are stored here.

create table if not exists public.integration_oauth_states (
    state_hash text primary key check (char_length(state_hash) = 64),
    owner_id uuid not null references auth.users(id) on delete cascade,
    provider text not null check (provider in ('gmail','google_calendar')),
    code_verifier text not null check (char_length(code_verifier) between 43 and 128),
    expires_at timestamptz not null,
    used_at timestamptz,
    created_at timestamptz not null default now()
);

create index if not exists integration_oauth_states_expiry_idx
    on public.integration_oauth_states(expires_at);

alter table public.integration_oauth_states enable row level security;
revoke all on public.integration_oauth_states from public, anon, authenticated;
grant select, insert, update, delete on public.integration_oauth_states to service_role;

create or replace function public.get_integration_oauth_credentials(
    p_owner_id uuid,
    p_provider text
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, vault
as $$
declare
    v_connection public.integration_connections%rowtype;
    v_secret text;
begin
    if p_owner_id is null or p_provider not in ('gmail','google_calendar') then
        raise exception 'Invalid integration lookup' using errcode='22023';
    end if;

    select * into v_connection
      from public.integration_connections
     where owner_id=p_owner_id
       and provider=p_provider
       and status='connected'
     order by updated_at desc
     limit 1;

    if not found or v_connection.credential_secret_id is null then
        raise exception 'Google integration is not connected' using errcode='P0002';
    end if;

    select decrypted_secret into v_secret
      from vault.decrypted_secrets
     where id=v_connection.credential_secret_id;

    if v_secret is null then
        raise exception 'Integration credential secret is unavailable' using errcode='P0002';
    end if;

    return jsonb_build_object(
        'connection_id',v_connection.id,
        'provider',v_connection.provider,
        'external_account_id',v_connection.external_account_id,
        'granted_scopes',v_connection.granted_scopes,
        'metadata',v_connection.metadata,
        'credentials',v_secret::jsonb
    );
end;
$$;

revoke all on function public.get_integration_oauth_credentials(uuid,text)
    from public, anon, authenticated;
grant execute on function public.get_integration_oauth_credentials(uuid,text)
    to service_role;

create or replace function public.store_google_workspace_credentials(
    p_owner_id uuid,
    p_external_account_id text,
    p_metadata jsonb,
    p_access_token text,
    p_refresh_token text,
    p_expires_at bigint,
    p_granted_scopes text[]
) returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, vault
as $$
declare
    v_secret_id uuid;
begin
    if p_owner_id is null
       or coalesce(trim(p_external_account_id),'') = ''
       or coalesce(length(p_access_token),0) < 10
       or coalesce(length(p_refresh_token),0) < 10 then
        raise exception 'Incomplete Google OAuth credential payload' using errcode='22023';
    end if;

    v_secret_id := vault.create_secret(
        jsonb_build_object(
            'access_token',p_access_token,
            'refresh_token',p_refresh_token,
            'expires_at',p_expires_at
        )::text,
        'meeting-intelligence-google-workspace-' || p_owner_id::text,
        'Owner-scoped Gmail and Google Calendar OAuth credentials'
    );

    insert into public.integration_connections(
        owner_id,provider,status,granted_scopes,external_account_id,
        credential_secret_id,metadata,connected_at,updated_at
    ) values
    (
        p_owner_id,'gmail','connected',
        array(select unnest(coalesce(p_granted_scopes,'{}'::text[]))
              intersect select 'https://www.googleapis.com/auth/gmail.send'),
        p_external_account_id,v_secret_id,coalesce(p_metadata,'{}'::jsonb),now(),now()
    ),
    (
        p_owner_id,'google_calendar','connected',
        array(select unnest(coalesce(p_granted_scopes,'{}'::text[]))
              intersect select 'https://www.googleapis.com/auth/calendar.events'),
        p_external_account_id,v_secret_id,coalesce(p_metadata,'{}'::jsonb),now(),now()
    )
    on conflict(owner_id,provider,external_account_id)
    do update set
        status='connected',
        granted_scopes=excluded.granted_scopes,
        credential_secret_id=excluded.credential_secret_id,
        metadata=excluded.metadata,
        connected_at=now(),
        updated_at=now();

    return jsonb_build_object(
        'status','connected',
        'providers',jsonb_build_array('gmail','google_calendar'),
        'external_account_id',p_external_account_id
    );
end;
$$;

revoke all on function public.store_google_workspace_credentials(
    uuid,text,jsonb,text,text,bigint,text[]
) from public,anon,authenticated;
grant execute on function public.store_google_workspace_credentials(
    uuid,text,jsonb,text,text,bigint,text[]
) to service_role;


-- Replace the internal-only lease claim with a provider allowlist.
-- An expired external lease is marked outcome-unknown rather than replayed, because
-- Gmail send is not idempotent and a worker may have crashed after the provider accepted it.
create or replace function public.claim_workflow_action(p_worker_id text)
returns jsonb
language plpgsql
security definer
set search_path=pg_catalog,public
as $$
declare
    v_action public.workflow_actions%rowtype;
    v_attempt public.workflow_action_attempts%rowtype;
    v_previous_worker text;
begin
    if p_worker_id is null or length(trim(p_worker_id)) < 3 then
        raise exception 'Worker ID is required' using errcode='22023';
    end if;

    for v_action in
        select * from public.workflow_actions
         where destination in ('email','calendar')
           and status='executing'
           and lease_until < now()
         for update skip locked
    loop
        v_previous_worker := v_action.lease_owner;
        update public.workflow_actions
           set status='failed',
               failure_code='EXTERNAL_ACTION_OUTCOME_UNKNOWN',
               failure_message='External provider outcome is unknown after worker lease expiry; reconcile before retrying.',
               lease_owner=null,lease_until=null,updated_at=now()
         where id=v_action.id;
        update public.workflow_runs
           set status='failed',
               failure_code='EXTERNAL_ACTION_OUTCOME_UNKNOWN',
               failure_message='External provider outcome is unknown after worker lease expiry; reconcile before retrying.',
               completed_at=now(),updated_at=now()
         where id=v_action.workflow_run_id and owner_id=v_action.owner_id;
        update public.workflow_action_attempts
           set status='failed',
               error_code='EXTERNAL_ACTION_OUTCOME_UNKNOWN',
               error_message='Worker lease expired; provider may already have accepted the request.',
               completed_at=now()
         where action_id=v_action.id
           and attempt_number=v_action.attempt_count
           and status='started';
        insert into public.workflow_audit_events(
            owner_id,workflow_run_id,action_id,event_type,actor_type,details,evidence
        ) values (
            v_action.owner_id,v_action.workflow_run_id,v_action.id,
            'action.external_outcome_unknown','system',
            jsonb_build_object('previous_worker',v_previous_worker,
                'attempt',v_action.attempt_count,'manual_reconciliation_required',true),
            v_action.evidence
        );
    end loop;

    select * into v_action
      from public.workflow_actions
     where status='approved'
       and next_attempt_at<=now()
       and (lease_until is null or lease_until<now())
       and (
          (destination='internal' and action_type in (
              'prepare_follow_up_draft','compensate_prepare_follow_up_draft'
          ))
          or (destination='email' and action_type='send_email')
          or (destination='calendar' and action_type='create_calendar_event')
       )
     order by created_at asc
     for update skip locked
     limit 1;

    if not found then
        select * into v_action
          from public.workflow_actions
         where destination='internal'
           and status='executing'
           and lease_until<now()
         order by created_at asc
         for update skip locked
         limit 1;
        if not found then return null; end if;

        v_previous_worker := v_action.lease_owner;
        update public.workflow_action_attempts
           set status='failed',error_code='WORKER_LEASE_EXPIRED',
               error_message='Worker lease expired before completion',completed_at=now()
         where action_id=v_action.id
           and attempt_number=v_action.attempt_count
           and status='started';
        insert into public.workflow_audit_events(
            owner_id,workflow_run_id,action_id,event_type,actor_type,details,evidence
        ) values (
            v_action.owner_id,v_action.workflow_run_id,v_action.id,'action.lease_expired',
            'system',jsonb_build_object('previous_worker',v_previous_worker,
                'attempt',v_action.attempt_count),v_action.evidence
        );
    end if;

    update public.workflow_actions
       set status='executing',attempt_count=attempt_count+1,
           last_attempt_at=now(),lease_owner=p_worker_id,
           lease_until=now()+interval '5 minutes',updated_at=now()
     where id=v_action.id returning * into v_action;

    update public.workflow_runs
       set status='running',started_at=coalesce(started_at,now()),updated_at=now()
     where id=v_action.workflow_run_id and owner_id=v_action.owner_id;

    insert into public.workflow_action_attempts(
        owner_id,action_id,attempt_number,worker_id,status,request
    ) values (
        v_action.owner_id,v_action.id,v_action.attempt_count,p_worker_id,'started',
        jsonb_build_object('action_type',v_action.action_type,'destination',v_action.destination)
    ) returning * into v_attempt;

    insert into public.workflow_audit_events(
        owner_id,workflow_run_id,action_id,event_type,actor_type,details,evidence
    ) values (
        v_action.owner_id,v_action.workflow_run_id,v_action.id,'action.execution_started',
        'system',jsonb_build_object('worker_id',p_worker_id,'attempt',v_action.attempt_count),
        v_action.evidence
    );

    return jsonb_build_object('action',to_jsonb(v_action),'attempt',to_jsonb(v_attempt));
end;
$$;

revoke all on function public.claim_workflow_action(text) from public,anon,authenticated;
grant execute on function public.claim_workflow_action(text) to service_role;
