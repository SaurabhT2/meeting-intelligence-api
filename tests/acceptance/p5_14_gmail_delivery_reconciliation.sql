-- P5-14 owner isolation and leased Gmail metadata reconciliation acceptance.
-- Run only against isolated local/non-production Supabase. All fixture writes roll back.
begin;

select set_config('app.test_owner_id', :'owner_id', true);
select set_config('app.test_other_owner_id', :'other_owner_id', true);

do $acceptance$
declare
    v_owner uuid := current_setting('app.test_owner_id')::uuid;
    v_other uuid := current_setting('app.test_other_owner_id')::uuid;
    v_claim jsonb;
    v_second jsonb;
    v_released boolean;
begin
    if v_owner = v_other
       or not exists (select 1 from auth.users where id=v_owner)
       or not exists (select 1 from auth.users where id=v_other) then
        raise exception 'AT-P5-14-000: two distinct synthetic auth.users identities are required';
    end if;

    insert into public.integration_connections(
        owner_id,provider,status,granted_scopes,external_account_id,metadata
    ) values
    (
        v_owner,'gmail','connected',
        array[
            'https://www.googleapis.com/auth/gmail.send',
            'https://www.googleapis.com/auth/gmail.metadata'
        ],
        'p5-14-owner@example.test','{}'::jsonb
    ),
    (
        v_other,'gmail','connected',
        array['https://www.googleapis.com/auth/gmail.send'],
        'p5-14-other@example.test','{}'::jsonb
    )
    on conflict(owner_id,provider,external_account_id)
    do update set
        status=excluded.status,
        granted_scopes=excluded.granted_scopes,
        metadata=excluded.metadata;

    insert into public.gmail_delivery_sync_state(owner_id,next_sync_at)
    values(v_owner,now()),(v_other,now())
    on conflict(owner_id) do update
       set next_sync_at=now(),lease_owner=null,lease_until=null;

    v_claim := public.claim_gmail_delivery_sync('at-p5-14-worker-a');
    if v_claim is null or (v_claim->>'owner_id')::uuid <> v_owner then
        raise exception 'AT-P5-14-001: metadata-authorized owner was not claimed';
    end if;

    v_second := public.claim_gmail_delivery_sync('at-p5-14-worker-b');
    if v_second is not null then
        raise exception 'AT-P5-14-002: Gmail send-only owner was incorrectly eligible for metadata polling';
    end if;

    v_released := public.complete_gmail_delivery_sync(
        v_owner,'at-p5-14-worker-a','history-2',null,null
    );
    if not v_released then
        raise exception 'AT-P5-14-003: owner lease was not released';
    end if;

    if not exists (
        select 1 from public.gmail_delivery_sync_state
         where owner_id=v_owner
           and history_id='history-2'
           and lease_owner is null
           and next_sync_at > now()
    ) then
        raise exception 'AT-P5-14-004: cursor or five-minute schedule was not persisted';
    end if;

    if not (
        select relrowsecurity
          from pg_class
         where oid='public.gmail_delivery_tracking'::regclass
    ) then
        raise exception 'AT-P5-14-005: delivery tracking RLS is not enabled';
    end if;
end;
$acceptance$;

rollback;
