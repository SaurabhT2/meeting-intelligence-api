-- Preserve the original six-argument local inference enqueue contract.
-- P2-31 account export/deletion acceptance and older callers still use this
-- signature. Keep it as an exact overload so PostgreSQL never has to resolve
-- a shorter call against the eight- or nine-argument signatures.
create or replace function public.enqueue_local_inference_job(
    p_provider text,
    p_operation text,
    p_request jsonb,
    p_idempotency_key text,
    p_owner_id uuid,
    p_max_attempts integer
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
        '{}'::jsonb,
        100,
        null::uuid
    );
$$;

revoke all on function public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer
) from public, anon, authenticated;
grant execute on function public.enqueue_local_inference_job(
    text, text, jsonb, text, uuid, integer
) to service_role;

notify pgrst, 'reload schema';
