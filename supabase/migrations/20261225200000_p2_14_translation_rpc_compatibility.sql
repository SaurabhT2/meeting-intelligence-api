-- Preserve the pre-P2-14 eight-argument enqueue RPC during rolling API deployments.
-- Existing production instances may still send all eight legacy parameters while the
-- new API sends the ninth source_transcript_id parameter.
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
        p_provider,
        p_operation,
        p_request,
        p_idempotency_key,
        p_owner_id,
        p_max_attempts,
        p_required_capabilities,
        p_priority,
        null::uuid
    );
$$;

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
