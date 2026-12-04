\set ON_ERROR_STOP on

-- P1-28 owner-isolation acceptance. Synthetic identities only; transaction rolls back.
begin;
select set_config('app.test_owner_id', :'owner_id', true);
select set_config('app.test_other_owner_id', :'other_owner_id', true);

do $p1_fixture$
begin
    if current_setting('app.test_owner_id') = current_setting('app.test_other_owner_id') then
        raise exception 'AT-P1-SEC-001: owner fixtures must be distinct';
    end if;
    if not exists (
        select 1 from storage.buckets
         where id = 'meeting-audio' and public = false
    ) then
        raise exception 'AT-P1-SEC-002: meeting-audio bucket is missing or public';
    end if;
end
$p1_fixture$;

-- Seed Storage objects as the local database owner so RLS can be tested from both JWT identities.
-- The third fixture deliberately has the first owner's metadata but the second owner's path.
insert into storage.objects (bucket_id, name, owner_id, metadata)
values
    (
        'meeting-audio',
        current_setting('app.test_owner_id') || '/p1-28-owner.wav',
        current_setting('app.test_owner_id'),
        '{}'::jsonb
    ),
    (
        'meeting-audio',
        current_setting('app.test_other_owner_id') || '/p1-28-other.wav',
        current_setting('app.test_other_owner_id'),
        '{}'::jsonb
    ),
    (
        'meeting-audio',
        current_setting('app.test_other_owner_id') || '/p1-28-misowned.wav',
        current_setting('app.test_owner_id'),
        '{}'::jsonb
    );

set local role authenticated;
select set_config('request.jwt.claim.sub', current_setting('app.test_owner_id'), true);
select set_config(
    'request.jwt.claims',
    jsonb_build_object('sub', current_setting('app.test_owner_id'), 'role', 'authenticated')::text,
    true
);

do $p1_owner$
declare
    v_meeting_id uuid;
    v_transcript_id uuid;
    v_artifact_id uuid;
    v_job_id uuid;
    v_count integer;
    v_denied boolean := false;
begin
    insert into public.meetings(owner_id, title, source)
    values (auth.uid(), 'P1-28 synthetic isolation fixture', 'web')
    returning id into v_meeting_id;
    perform set_config('app.test_meeting_id', v_meeting_id::text, true);

    insert into public.transcripts(meeting_id, owner_id, content, source, is_final)
    values (v_meeting_id, auth.uid(), 'Synthetic private transcript', 'manual_import', true)
    returning id into v_transcript_id;
    perform set_config('app.test_transcript_id', v_transcript_id::text, true);

    insert into public.meeting_artifacts(meeting_id, owner_id, artifact_type, content)
    values (v_meeting_id, auth.uid(), 'summary', '{"summary":"Synthetic private summary"}'::jsonb)
    returning id into v_artifact_id;
    perform set_config('app.test_artifact_id', v_artifact_id::text, true);

    insert into public.transcription_jobs(owner_id, source, filename, content_type)
    values (auth.uid(), 'web_upload', 'private.wav', 'audio/wav')
    returning id into v_job_id;
    perform set_config('app.test_job_id', v_job_id::text, true);

    select count(*) into v_count from public.meetings where id = v_meeting_id;
    if v_count <> 1 then raise exception 'AT-P1-SEC-003: owner cannot read own meeting'; end if;
    select count(*) into v_count from public.transcripts where id = v_transcript_id;
    if v_count <> 1 then raise exception 'AT-P1-SEC-004: owner cannot read own transcript'; end if;
    select count(*) into v_count from public.meeting_artifacts where id = v_artifact_id;
    if v_count <> 1 then raise exception 'AT-P1-SEC-005: owner cannot read own artifact'; end if;
    select count(*) into v_count from public.transcription_jobs where id = v_job_id;
    if v_count <> 1 then raise exception 'AT-P1-SEC-006: owner cannot read own transcription job'; end if;

    -- Direct authenticated Storage reads are intentionally disabled. Clients obtain
    -- short-lived, owner-scoped signed URLs from the API, which uses service_role.
    select count(*) into v_count from storage.objects
     where bucket_id = 'meeting-audio'
       and name = current_setting('app.test_owner_id') || '/p1-28-owner.wav';
    if v_count <> 0 then
        raise exception 'AT-P1-SEC-017: authenticated can directly read private Storage objects';
    end if;

    select count(*) into v_count from storage.objects
     where bucket_id = 'meeting-audio'
       and name like current_setting('app.test_other_owner_id') || '/%';
    if v_count <> 0 then raise exception 'AT-P1-SEC-018: owner can read a foreign Storage path'; end if;

    v_denied := false;
    begin
        update storage.objects
           set name = current_setting('app.test_other_owner_id') || '/p1-28-moved.wav'
         where bucket_id = 'meeting-audio'
           and name = current_setting('app.test_owner_id') || '/p1-28-owner.wav';
    exception when insufficient_privilege then
        v_denied := true;
    end;
    if not v_denied then
        raise exception 'AT-P1-SEC-019: Storage object was moved outside owner path';
    end if;

    v_denied := false;
    begin
        update public.meetings
           set owner_id = current_setting('app.test_other_owner_id')::uuid
         where id = v_meeting_id;
    exception when insufficient_privilege then
        v_denied := true;
    end;
    if not v_denied then
        raise exception 'AT-P1-SEC-007: owner reassignment was not rejected by RLS';
    end if;
end
$p1_owner$;

select set_config('request.jwt.claim.sub', current_setting('app.test_other_owner_id'), true);
select set_config(
    'request.jwt.claims',
    jsonb_build_object('sub', current_setting('app.test_other_owner_id'), 'role', 'authenticated')::text,
    true
);

do $p1_other_owner$
declare
    v_count integer;
    v_updated integer;
begin
    select count(*) into v_count from public.meetings
     where id = current_setting('app.test_meeting_id')::uuid;
    if v_count <> 0 then raise exception 'AT-P1-SEC-008: foreign meeting is visible'; end if;

    select count(*) into v_count from public.transcripts
     where id = current_setting('app.test_transcript_id')::uuid;
    if v_count <> 0 then raise exception 'AT-P1-SEC-009: foreign transcript is visible'; end if;

    select count(*) into v_count from public.meeting_artifacts
     where id = current_setting('app.test_artifact_id')::uuid;
    if v_count <> 0 then raise exception 'AT-P1-SEC-010: foreign artifact is visible'; end if;

    select count(*) into v_count from public.transcription_jobs
     where id = current_setting('app.test_job_id')::uuid;
    if v_count <> 0 then raise exception 'AT-P1-SEC-011: foreign transcription job is visible'; end if;

    select count(*) into v_count from storage.objects
     where bucket_id = 'meeting-audio'
       and name = current_setting('app.test_owner_id') || '/p1-28-owner.wav';
    if v_count <> 0 then raise exception 'AT-P1-SEC-020: foreign Storage object is visible'; end if;

    select count(*) into v_count from storage.objects
     where bucket_id = 'meeting-audio'
       and name = current_setting('app.test_other_owner_id') || '/p1-28-other.wav';
    if v_count <> 0 then
        raise exception 'AT-P1-SEC-021: authenticated can directly read private Storage objects';
    end if;

    update public.meetings set title = 'unauthorized change'
     where id = current_setting('app.test_meeting_id')::uuid;
    get diagnostics v_updated = row_count;
    if v_updated <> 0 then raise exception 'AT-P1-SEC-012: foreign meeting was updated'; end if;

    update public.transcripts set content = 'unauthorized change'
     where id = current_setting('app.test_transcript_id')::uuid;
    get diagnostics v_updated = row_count;
    if v_updated <> 0 then raise exception 'AT-P1-SEC-013: foreign transcript was updated'; end if;

    update public.meeting_artifacts set content = '{"changed":true}'::jsonb
     where id = current_setting('app.test_artifact_id')::uuid;
    get diagnostics v_updated = row_count;
    if v_updated <> 0 then raise exception 'AT-P1-SEC-014: foreign artifact was updated'; end if;

    update public.transcription_jobs set filename = 'changed.wav'
     where id = current_setting('app.test_job_id')::uuid;
    get diagnostics v_updated = row_count;
    if v_updated <> 0 then raise exception 'AT-P1-SEC-015: foreign transcription job was updated'; end if;
end
$p1_other_owner$;

reset role;
do $p1_service_role$
begin
    if not has_table_privilege('service_role', 'storage.objects', 'SELECT')
       or not has_table_privilege('service_role', 'storage.objects', 'INSERT')
       or not has_table_privilege('service_role', 'storage.objects', 'UPDATE')
       or not has_table_privilege('service_role', 'storage.objects', 'DELETE') then
        raise exception 'AT-P1-SEC-022: service_role Storage privileges are incomplete';
    end if;
end
$p1_service_role$;

set local role anon;
do $p1_anon$
declare
    v_denied boolean := false;
    v_count integer;
begin
    begin
        select count(*) into v_count from public.meetings;
    exception when insufficient_privilege then
        v_denied := true;
    end;
    if not v_denied then raise exception 'AT-P1-SEC-016: anon can query private meetings'; end if;
end
$p1_anon$;

rollback;
