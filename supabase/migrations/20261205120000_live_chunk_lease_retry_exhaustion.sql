-- Bound live-chunk lease recovery by max_attempts.
-- Safe to apply after the reconstructed 20261127143152 migration.
create or replace function public.claim_live_chunk(
    p_worker_id text,
    p_lease_seconds integer
)
returns table (
    session_id uuid,
    chunk_index integer,
    owner_id uuid,
    audio_object_path text,
    start_seconds numeric,
    duration_seconds numeric,
    attempt_count integer,
    max_attempts integer,
    language text,
    requested_model text,
    previous_text text
)
language plpgsql
set search_path to 'public', 'pg_temp'
as $function$
declare
    c public.live_chunks%rowtype;
begin
    -- An expired final attempt is terminal. Preserve an explicit error marker
    -- so operators can distinguish lease exhaustion from a processing failure.
    update public.live_chunks as lc
       set status = 'failed',
           error_code = coalesce(lc.error_code, 'LEASE_EXPIRED_MAX_ATTEMPTS'),
           locked_by = null,
           locked_until = null,
           completed_at = coalesce(lc.completed_at, now()),
           updated_at = now()
     where lc.status = 'processing'
       and lc.locked_until < now()
       and lc.attempt_count >= lc.max_attempts;

    -- Only chunks with attempts remaining may return to the claim queue.
    update public.live_chunks as lc
       set status = 'queued',
           locked_by = null,
           locked_until = null,
           updated_at = now()
     where lc.status = 'processing'
       and lc.locked_until < now()
       and lc.attempt_count < lc.max_attempts;

    select lc.* into c
      from public.live_chunks lc
     where lc.status = 'queued'
       and lc.available_at <= now()
       and (
            lc.chunk_index = 0
            or exists (
                select 1 from public.live_chunks p
                 where p.session_id = lc.session_id
                   and p.chunk_index = lc.chunk_index - 1
                   and p.status in ('succeeded', 'failed')
            )
       )
     order by lc.created_at, lc.chunk_index
     for update of lc skip locked
     limit 1;

    if not found then
        return;
    end if;

    update public.live_chunks lc
       set status = 'processing',
           locked_by = p_worker_id,
           locked_until = now() + make_interval(secs => p_lease_seconds),
           attempt_count = lc.attempt_count + 1,
           updated_at = now()
     where lc.session_id = c.session_id and lc.chunk_index = c.chunk_index;

    return query
    select c.session_id,
           c.chunk_index,
           c.owner_id,
           c.audio_object_path,
           c.start_seconds,
           c.duration_seconds,
           c.attempt_count + 1,
           c.max_attempts,
           coalesce(s.language, s.detected_language),
           s.requested_model,
           (select p.text from public.live_chunks p
             where p.session_id = c.session_id
               and p.chunk_index = c.chunk_index - 1
               and p.status = 'succeeded')
      from public.live_sessions s
     where s.id = c.session_id;
end;
$function$;
