\set ON_ERROR_STOP on

-- Phase 0 live-transcription security acceptance.
-- Uses only synthetic identities in an ephemeral local Supabase database.
begin;

select set_config('app.test_owner_id', :'owner_id', true);
select set_config('app.test_other_owner_id', :'other_owner_id', true);

do $phase0_fixture$
begin
    if current_setting('app.test_owner_id') = current_setting('app.test_other_owner_id') then
        raise exception 'AT-P0-SEC-001: owner fixtures must be distinct';
    end if;
end
$phase0_fixture$;

set local role authenticated;
select set_config('request.jwt.claim.sub', current_setting('app.test_owner_id'), true);
select set_config(
    'request.jwt.claims',
    jsonb_build_object('sub', current_setting('app.test_owner_id'), 'role', 'authenticated')::text,
    true
);

do $phase0_owner$
declare
    v_session_id uuid;
    v_count integer;
    v_updated integer;
begin
    insert into public.live_sessions(language)
    values ('en')
    returning id into v_session_id;

    perform set_config('app.test_session_id', v_session_id::text, true);

    insert into public.live_chunks(
        session_id, chunk_index, audio_object_path, start_seconds, duration_seconds
    )
    values (
        v_session_id,
        0,
        'live/' || auth.uid()::text || '/' || v_session_id::text || '/0.aac',
        0,
        30
    );

    select count(*) into v_count
      from public.live_sessions
     where id = v_session_id and owner_id = auth.uid();
    if v_count <> 1 then
        raise exception 'AT-P0-SEC-002: owner cannot read their live session';
    end if;

    select count(*) into v_count
      from public.live_chunks
     where session_id = v_session_id and owner_id = auth.uid();
    if v_count <> 1 then
        raise exception 'AT-P0-SEC-003: owner cannot read their live chunk';
    end if;

    update public.live_sessions
       set status = 'closed', closed_at = now()
     where id = v_session_id and status = 'recording';
    get diagnostics v_updated = row_count;
    if v_updated <> 1 then
        raise exception 'AT-P0-SEC-004: owner cannot close their recording session';
    end if;
end
$phase0_owner$;

select set_config('request.jwt.claim.sub', current_setting('app.test_other_owner_id'), true);
select set_config(
    'request.jwt.claims',
    jsonb_build_object('sub', current_setting('app.test_other_owner_id'), 'role', 'authenticated')::text,
    true
);

do $phase0_other_owner$
declare
    v_session_id uuid := current_setting('app.test_session_id')::uuid;
    v_count integer;
    v_updated integer;
    v_other_session_id uuid;
    v_wrong_path_denied boolean := false;
begin
    select count(*) into v_count
      from public.live_sessions
     where id = v_session_id;
    if v_count <> 0 then
        raise exception 'AT-P0-SEC-005: another owner can read a private live session';
    end if;

    select count(*) into v_count
      from public.live_chunks
     where session_id = v_session_id;
    if v_count <> 0 then
        raise exception 'AT-P0-SEC-006: another owner can read private live chunks';
    end if;

    update public.live_sessions
       set status = 'closed', closed_at = now()
     where id = v_session_id;
    get diagnostics v_updated = row_count;
    if v_updated <> 0 then
        raise exception 'AT-P0-SEC-007: another owner updated a private live session';
    end if;

    insert into public.live_sessions(language)
    values ('en')
    returning id into v_other_session_id;

    begin
        insert into public.live_chunks(
            session_id, chunk_index, audio_object_path, start_seconds, duration_seconds
        )
        values (
            v_other_session_id,
            0,
            'live/' || current_setting('app.test_owner_id') || '/' ||
                v_other_session_id::text || '/0.aac',
            0,
            30
        );
    exception when insufficient_privilege then
        v_wrong_path_denied := true;
    end;

    if not v_wrong_path_denied then
        raise exception 'AT-P0-SEC-008: a chunk upload path for another owner was accepted';
    end if;
end
$phase0_other_owner$;

reset role;
set local role anon;
do $phase0_anon$
declare
    v_count integer;
    v_denied boolean := false;
begin
    begin
        select count(*) into v_count from public.live_sessions;
    exception when insufficient_privilege then
        v_denied := true;
    end;
    if not v_denied then
        raise exception 'AT-P0-SEC-009: anon can access live sessions';
    end if;
end
$phase0_anon$;

reset role;
do $phase0_service_role$
begin
    if not has_table_privilege('service_role', 'public.live_sessions', 'SELECT')
       or not has_table_privilege('service_role', 'public.live_sessions', 'INSERT')
       or not has_table_privilege('service_role', 'public.live_sessions', 'UPDATE')
       or not has_table_privilege('service_role', 'public.live_sessions', 'DELETE')
       or not has_table_privilege('service_role', 'public.live_chunks', 'SELECT')
       or not has_table_privilege('service_role', 'public.live_chunks', 'INSERT')
       or not has_table_privilege('service_role', 'public.live_chunks', 'UPDATE')
       or not has_table_privilege('service_role', 'public.live_chunks', 'DELETE') then
        raise exception 'AT-P0-SEC-010: service_role queue privileges are incomplete';
    end if;

    if not has_function_privilege('service_role', 'public.claim_live_chunk(text,integer)', 'EXECUTE')
       or not has_function_privilege('service_role', 'public.renew_live_chunk_lease(uuid,integer,text,integer)', 'EXECUTE')
       or not has_function_privilege('service_role', 'public.complete_live_chunk(uuid,integer,text,text,jsonb,text,numeric)', 'EXECUTE')
       or not has_function_privilege('service_role', 'public.fail_live_chunk(uuid,integer,text,text,boolean,integer)', 'EXECUTE') then
        raise exception 'AT-P0-SEC-011: service_role cannot execute all live queue RPCs';
    end if;
end
$phase0_service_role$;


reset role;
set local role service_role;

do $phase0_lease_recovery$
declare
    v_owner_id uuid := current_setting('app.test_owner_id')::uuid;
    v_session_id uuid;
    v_claim record;
    v_count integer;
    v_status text;
    v_detected_language text;
begin
    -- Remove the earlier RLS fixtures from this transaction so the queue claim
    -- is deterministic and can only select the lease-recovery fixture below.
    delete from public.live_chunks where owner_id = v_owner_id;
    delete from public.live_sessions where owner_id = v_owner_id;

    insert into public.live_sessions(owner_id)
    values (v_owner_id)
    returning id into v_session_id;

    insert into public.live_chunks(
        session_id, chunk_index, audio_object_path, start_seconds, duration_seconds
    )
    values (
        v_session_id,
        0,
        'live/' || v_owner_id::text || '/' || v_session_id::text || '/0.aac',
        0,
        30
    );

    select * into v_claim
      from public.claim_live_chunk('worker-before-expiry', 1);
    if not found or v_claim.session_id <> v_session_id or v_claim.attempt_count <> 1 then
        raise exception 'AT-P0-WORKER-001: first worker did not claim the queued chunk';
    end if;

    update public.live_chunks
       set locked_until = now() - interval '1 second'
     where session_id = v_session_id and chunk_index = 0;

    select * into v_claim
      from public.claim_live_chunk('worker-after-expiry', 300);
    if not found
       or v_claim.session_id <> v_session_id
       or v_claim.attempt_count <> 2 then
        raise exception 'AT-P0-WORKER-002: expired lease was not reclaimed with incremented attempt';
    end if;

    select count(*) into v_count
      from public.renew_live_chunk_lease(
          v_session_id, 0, 'worker-before-expiry', 300
      );
    if v_count <> 0 then
        raise exception 'AT-P0-WORKER-003: previous worker renewed a lease after reassignment';
    end if;

    select count(*) into v_count
      from public.renew_live_chunk_lease(
          v_session_id, 0, 'worker-after-expiry', 300
      );
    if v_count <> 1 then
        raise exception 'AT-P0-WORKER-004: replacement worker could not renew its lease';
    end if;

    select count(*) into v_count
      from public.complete_live_chunk(
          v_session_id, 0, 'worker-after-expiry',
          'lease recovery verified', '[]'::jsonb, 'en', 0.99
      );
    if v_count <> 1 then
        raise exception 'AT-P0-WORKER-005: replacement worker could not complete its claimed chunk';
    end if;

    select status into v_status
      from public.live_chunks
     where session_id = v_session_id and chunk_index = 0;
    select detected_language into v_detected_language
      from public.live_sessions
     where id = v_session_id;

    if v_status <> 'succeeded' or v_detected_language <> 'en' then
        raise exception 'AT-P0-WORKER-006: recovered chunk did not reach successful terminal state';
    end if;
end
$phase0_lease_recovery$;


reset role;
set local role service_role;

do $phase0_lease_retry_exhaustion$
declare
    v_owner_id uuid := current_setting('app.test_owner_id')::uuid;
    v_session_id uuid;
    v_claim record;
    v_status text;
    v_error_code text;
    v_attempt_count integer;
    v_completed_at timestamptz;
begin
    insert into public.live_sessions(owner_id)
    values (v_owner_id)
    returning id into v_session_id;

    insert into public.live_chunks(
        session_id, chunk_index, owner_id, audio_object_path,
        start_seconds, duration_seconds, max_attempts
    )
    values (
        v_session_id, 0, v_owner_id,
        'live/' || v_owner_id::text || '/' || v_session_id::text || '/0.aac',
        0, 30, 2
    );

    select * into v_claim
      from public.claim_live_chunk('retry-exhaustion-worker-1', 1);
    if not found or v_claim.attempt_count <> 1 then
        raise exception 'AT-P0-WORKER-007: first bounded-retry attempt was not claimed';
    end if;

    update public.live_chunks
       set locked_until = now() - interval '1 second'
     where session_id = v_session_id and chunk_index = 0;

    select * into v_claim
      from public.claim_live_chunk('retry-exhaustion-worker-2', 1);
    if not found or v_claim.attempt_count <> 2 then
        raise exception 'AT-P0-WORKER-008: final permitted attempt was not reclaimed';
    end if;

    update public.live_chunks
       set locked_until = now() - interval '1 second'
     where session_id = v_session_id and chunk_index = 0;

    -- Claiming any work runs lease recovery first. The exhausted chunk must
    -- become terminally failed and must never be returned for a third attempt.
    select * into v_claim
      from public.claim_live_chunk('retry-exhaustion-worker-3', 1);
    if found then
        raise exception 'AT-P0-WORKER-009: an exhausted chunk was claimed beyond max_attempts';
    end if;

    select status, error_code, attempt_count, completed_at
      into v_status, v_error_code, v_attempt_count, v_completed_at
      from public.live_chunks
     where session_id = v_session_id and chunk_index = 0;

    if v_status <> 'failed'
       or v_error_code <> 'LEASE_EXPIRED_MAX_ATTEMPTS'
       or v_attempt_count <> 2
       or v_completed_at is null then
        raise exception 'AT-P0-WORKER-010: expired final attempt was not recorded as terminal failure';
    end if;
end
$phase0_lease_retry_exhaustion$;


reset role;
set local role service_role;

do $phase0_retention_marker$
declare
    v_owner_id uuid := current_setting('app.test_owner_id')::uuid;
    v_session_id uuid;
    v_meeting_id uuid;
    v_transcript_id uuid;
    v_marked_session_id uuid;
    v_persisted_transcript_id uuid;
    v_marker_timestamp timestamptz;
begin
    if has_column_privilege(
        'authenticated', 'public.live_sessions', 'final_transcript_id', 'UPDATE'
    ) then
        raise exception 'AT-P0-RETENTION-001: authenticated can write the final transcript marker';
    end if;

    if has_function_privilege(
        'authenticated',
        'public.mark_live_session_final_transcript(uuid,uuid)',
        'EXECUTE'
    ) then
        raise exception 'AT-P0-RETENTION-002: authenticated can invoke the final transcript marker RPC';
    end if;

    insert into public.live_sessions(owner_id, status, closed_at)
    values (v_owner_id, 'closed', now())
    returning id into v_session_id;

    insert into public.meetings(owner_id, title, source)
    values (v_owner_id, 'Synthetic retention acceptance', 'android')
    returning id into v_meeting_id;

    insert into public.transcripts(
        meeting_id, owner_id, content, source, is_final
    )
    values (
        v_meeting_id, v_owner_id, 'Synthetic final transcript',
        'server_inference', true
    )
    returning id into v_transcript_id;

    select session_id into v_marked_session_id
      from public.mark_live_session_final_transcript(v_session_id, v_transcript_id);

    select final_transcript_id into v_persisted_transcript_id
      from public.live_sessions
     where id = v_session_id;

    if v_marked_session_id <> v_session_id
       or v_persisted_transcript_id <> v_transcript_id then
        raise exception 'AT-P0-RETENTION-003: durable final transcript marker was not persisted';
    end if;

    -- Repeating the same marker is idempotent and must not replace its evidence.
    select session_id into v_marked_session_id
      from public.mark_live_session_final_transcript(v_session_id, v_transcript_id);
    if v_marked_session_id <> v_session_id then
        raise exception 'AT-P0-RETENTION-004: repeated final transcript marker was not idempotent';
    end if;

    -- A user may later delete the final transcript. The FK clears the reference,
    -- while the timestamp remains as evidence; retention must then fail closed.
    delete from public.transcripts where id = v_transcript_id;

    select final_transcript_id, final_transcript_marked_at
      into v_persisted_transcript_id, v_marker_timestamp
      from public.live_sessions
     where id = v_session_id;

    if v_persisted_transcript_id is not null or v_marker_timestamp is null then
        raise exception 'AT-P0-RETENTION-005: transcript deletion did not invalidate the retention marker safely';
    end if;
end
$phase0_retention_marker$;

rollback;
