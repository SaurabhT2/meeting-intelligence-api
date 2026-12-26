-- Preserve the pre-P2-14 eight-argument enqueue RPC during rolling API deployments.
-- Existing production instances may still send all eight legacy parameters while the
-- new API sends the ninth source_transcript_id parameter.
--
-- Remove defaults from the nine-argument overload. Otherwise PostgreSQL/PostgREST
-- cannot distinguish an eight-argument call from the nine-argument overload with
-- its final argument defaulted, making the legacy call ambiguous. PostgreSQL does
-- not allow CREATE OR REPLACE to remove existing parameter defaults, so drop the
-- exact nine-argument signature before recreating it. This migration is transactional.
drop function public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer, jsonb, integer, uuid
);

create function public.enqueue_local_inference_job(
    p_provider text,
    p_operation text,
    p_request jsonb,
    p_idempotency_key text,
    p_owner_id uuid,
    p_max_attempts integer,
    p_required_capabilities jsonb,
    p_priority integer,
    p_source_transcript_id uuid
)
returns setof public.local_inference_jobs
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    if p_provider <> 'ollama'
       or p_operation not in ('chat_completions', 'embeddings')
       or p_request is null
       or jsonb_typeof(p_request) <> 'object'
       or nullif(trim(p_idempotency_key), '') is null
       or p_owner_id is null
       or p_max_attempts not between 1 and 10
       or p_required_capabilities is null
       or jsonb_typeof(p_required_capabilities) <> 'object'
       or p_priority not between 0 and 1000 then
        raise exception 'Invalid local inference request';
    end if;

    return query
    insert into public.local_inference_jobs (
        owner_id, provider, operation, request, idempotency_key,
        max_attempts, required_capabilities, priority, source_transcript_id
    )
    values (
        p_owner_id, p_provider, p_operation, p_request, p_idempotency_key,
        p_max_attempts, p_required_capabilities, p_priority, p_source_transcript_id
    )
    on conflict (idempotency_key)
    do update set idempotency_key = excluded.idempotency_key
    returning *;
end;
$$;

-- Exact eight-argument compatibility overload for older API instances.
create or replace function public.enqueue_local_inference_job(
    p_provider text,
    p_operation text,
    p_request jsonb,
    p_idempotency_key text,
    p_owner_id uuid,
    p_max_attempts integer,
    p_required_capabilities jsonb,
    p_priority integer
)
returns setof public.local_inference_jobs
language sql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
    select *
    from public.enqueue_local_inference_job(
        p_provider, p_operation, p_request, p_idempotency_key, p_owner_id,
        p_max_attempts, p_required_capabilities, p_priority, null::uuid
    );
$$;

revoke all on function public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer, jsonb, integer, uuid
) from public, anon, authenticated;
grant execute on function public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer, jsonb, integer, uuid
) to service_role;

revoke all on function public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer, jsonb, integer
) from public, anon, authenticated;
grant execute on function public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer, jsonb, integer
) to service_role;

-- Keep updated_at meaningful for each translation state transition.
create or replace function public.touch_transcript_translation_updated_at()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $$
begin
    new.updated_at := clock_timestamp();
    return new;
end;
$$;

revoke all on function public.touch_transcript_translation_updated_at()
    from public, anon, authenticated;
grant execute on function public.touch_transcript_translation_updated_at()
    to service_role;

drop trigger if exists transcript_translations_touch_updated_at
    on public.transcript_translations;
create trigger transcript_translations_touch_updated_at
    before update on public.transcript_translations
    for each row execute function public.touch_transcript_translation_updated_at();
