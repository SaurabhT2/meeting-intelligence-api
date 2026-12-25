-- P1-28: comprehensive source-side security acceptance.
-- Run only against an isolated local/non-production Supabase database.
-- Reuses the existing two-owner adversarial suite, then checks the wider
-- RLS/grant/function/storage catalog. All synthetic data is rolled back.
\set ON_ERROR_STOP on

-- Existing suite covers owner A/B meeting, transcript, artifact and job
-- isolation, private-object read denial, object-move denial and service-role
-- Storage privileges.
\ir phase1_owner_isolation.sql

begin;
select set_config('app.p1_28_owner_id', :'owner_id', true);
select set_config('app.p1_28_other_owner_id', :'other_owner_id', true);

do $catalog$
declare
    v_table text;
    v_missing text[] := array[]::text[];
    v_tables text[] := array[
        'meetings', 'transcripts', 'meeting_artifacts', 'device_sync_events',
        'transcription_jobs', 'live_sessions', 'live_chunks', 'integration_connections',
        'meeting_notes_jobs', 'meeting_assistant_jobs', 'meeting_assistant_chunks',
        'local_inference_jobs'
    ];
    v_queue_tables text[] := array[
        'meeting_notes_jobs', 'meeting_assistant_jobs',
        'meeting_assistant_chunks', 'local_inference_jobs'
    ];
    v_function_names text[] := array[
        'claim_live_chunk', 'renew_live_chunk_lease', 'complete_live_chunk', 'fail_live_chunk',
        'enqueue_meeting_notes_job', 'claim_meeting_notes_job', 'renew_meeting_notes_job_lease',
        'complete_meeting_notes_job', 'fail_meeting_notes_job',
        'enqueue_meeting_assistant_job', 'claim_meeting_assistant_job',
        'renew_meeting_assistant_job_lease', 'complete_meeting_assistant_job',
        'fail_meeting_assistant_job', 'start_meeting_assistant_inference',
        'complete_meeting_assistant_job_from_inference', 'fail_meeting_assistant_job_from_inference',
        'enqueue_local_inference_job', 'claim_local_inference_job',
        'renew_local_inference_job_lease', 'complete_local_inference_job', 'fail_local_inference_job'
    ];
    v_function_count integer;
begin
    if current_setting('app.p1_28_owner_id') = current_setting('app.p1_28_other_owner_id') then
        raise exception 'P1-28: owner fixtures must be distinct';
    end if;

    if not exists (select 1 from auth.users where id = current_setting('app.p1_28_owner_id')::uuid)
       or not exists (select 1 from auth.users where id = current_setting('app.p1_28_other_owner_id')::uuid) then
        raise exception 'P1-28: both synthetic identities must exist in auth.users';
    end if;

    foreach v_table in array v_tables loop
        if to_regclass('public.' || v_table) is null then
            v_missing := array_append(v_missing, v_table);
        elsif not exists (
            select 1 from pg_class c join pg_namespace n on n.oid = c.relnamespace
             where n.nspname = 'public' and c.relname = v_table and c.relrowsecurity
        ) then
            raise exception 'P1-28: RLS is not enabled on public.%', v_table;
        end if;

        if to_regclass('public.' || v_table) is not null and
           (has_table_privilege('anon', 'public.' || v_table, 'SELECT')
            or has_table_privilege('anon', 'public.' || v_table, 'INSERT')
            or has_table_privilege('anon', 'public.' || v_table, 'UPDATE')
            or has_table_privilege('anon', 'public.' || v_table, 'DELETE')) then
            raise exception 'P1-28: anon role has direct privileges on public.%', v_table;
        end if;
    end loop;

    if cardinality(v_missing) > 0 then
        raise exception 'P1-28: required security tables are missing: %', v_missing;
    end if;

    foreach v_table in array v_queue_tables loop
        if has_table_privilege('authenticated', 'public.' || v_table, 'SELECT')
           or has_table_privilege('authenticated', 'public.' || v_table, 'INSERT')
           or has_table_privilege('authenticated', 'public.' || v_table, 'UPDATE')
           or has_table_privilege('authenticated', 'public.' || v_table, 'DELETE') then
            raise exception 'P1-28: authenticated role has direct privileges on server-only queue public.%', v_table;
        end if;

        if not has_table_privilege('service_role', 'public.' || v_table, 'SELECT')
           or not has_table_privilege('service_role', 'public.' || v_table, 'INSERT')
           or not has_table_privilege('service_role', 'public.' || v_table, 'UPDATE') then
            raise exception 'P1-28: service_role queue privileges are incomplete on public.%', v_table;
        end if;
    end loop;

    if has_table_privilege('service_role', 'public.local_inference_jobs', 'DELETE') then
        raise exception 'P1-28: local_inference_jobs unexpectedly grants DELETE to service_role';
    end if;

    select count(*) into v_function_count
      from pg_proc p join pg_namespace n on n.oid = p.pronamespace
     where n.nspname = 'public' and p.proname = any(v_function_names);

    if v_function_count < cardinality(v_function_names) then
        raise exception 'P1-28: expected server-only queue functions are missing (found %, expected at least %)',
            v_function_count, cardinality(v_function_names);
    end if;

    if exists (
        select 1 from pg_proc p join pg_namespace n on n.oid = p.pronamespace
         where n.nspname = 'public' and p.proname = any(v_function_names)
           and (has_function_privilege('anon', p.oid, 'EXECUTE')
                or has_function_privilege('authenticated', p.oid, 'EXECUTE')
                or not has_function_privilege('service_role', p.oid, 'EXECUTE'))
    ) then
        raise exception 'P1-28: server-only queue function grants are too broad or missing service_role';
    end if;

    if not exists (select 1 from storage.buckets where id = 'meeting-audio' and public = false) then
        raise exception 'P1-28: meeting-audio bucket must exist and remain private';
    end if;

    if exists (
        select 1 from pg_policies
         where schemaname = 'storage' and tablename = 'objects'
           and roles && array['public', 'authenticated']::name[]
           and cmd in ('SELECT', 'UPDATE', 'DELETE', 'ALL')
    ) then
        raise exception 'P1-28: public/authenticated direct Storage read or mutation policy exists';
    end if;

    if not exists (
        select 1 from pg_policies
         where schemaname = 'storage' and tablename = 'objects'
           and policyname = 'live_chunk_audio_upload'
           and cmd = 'INSERT'
           and roles @> array['authenticated']::name[]
    ) then
        raise exception 'P1-28: owner-scoped live audio upload policy is missing';
    end if;
end
$catalog$;

-- Positive and negative live-audio upload checks against Storage RLS.
select set_config('request.jwt.claim.sub', current_setting('app.p1_28_owner_id'), true);
select set_config('request.jwt.claims',
    jsonb_build_object('sub', current_setting('app.p1_28_owner_id'), 'role', 'authenticated')::text, true);
set local role authenticated;

insert into storage.objects (bucket_id, name, owner_id, metadata)
values ('meeting-audio',
    'live/' || current_setting('app.p1_28_owner_id') || '/p1-28-acceptance/owner.aac',
    current_setting('app.p1_28_owner_id'), '{}'::jsonb);

reset role;
select set_config('request.jwt.claim.sub', current_setting('app.p1_28_other_owner_id'), true);
select set_config('request.jwt.claims',
    jsonb_build_object('sub', current_setting('app.p1_28_other_owner_id'), 'role', 'authenticated')::text, true);
set local role authenticated;

do $foreign_upload$
begin
    begin
        insert into storage.objects (bucket_id, name, owner_id, metadata)
        values ('meeting-audio',
            'live/' || current_setting('app.p1_28_owner_id') || '/p1-28-acceptance/foreign.aac',
            current_setting('app.p1_28_other_owner_id'), '{}'::jsonb);
        raise exception 'P1-28: owner B uploaded into owner A live-audio namespace';
    exception when insufficient_privilege then
        null;
    end;
end
$foreign_upload$;

reset role;
rollback;
