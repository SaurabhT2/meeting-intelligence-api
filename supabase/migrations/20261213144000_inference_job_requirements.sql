-- Extend enqueue with explicit worker requirements and scheduling priority.
drop function if exists public.enqueue_local_inference_job(text,text,jsonb,text,integer);
create or replace function public.enqueue_local_inference_job(
  p_provider text,
  p_operation text,
  p_request jsonb,
  p_idempotency_key text,
  p_max_attempts integer default 3,
  p_required_capabilities jsonb default '{}'::jsonb,
  p_priority integer default 100
) returns setof public.local_inference_jobs
language plpgsql security invoker set search_path=pg_catalog,public,pg_temp as $$
begin
  if p_provider <> 'ollama' or p_operation not in ('chat_completions','embeddings')
     or p_request is null or jsonb_typeof(p_request) <> 'object'
     or nullif(trim(p_idempotency_key), '') is null
     or p_max_attempts not between 1 and 10
     or p_required_capabilities is null or jsonb_typeof(p_required_capabilities) <> 'object'
     or p_priority not between 0 and 1000 then
    raise exception 'Invalid local inference request';
  end if;

  return query insert into public.local_inference_jobs(
    provider,operation,request,idempotency_key,max_attempts,required_capabilities,priority
  ) values(
    p_provider,p_operation,p_request,p_idempotency_key,p_max_attempts,p_required_capabilities,p_priority
  )
  on conflict (idempotency_key) do update
    set idempotency_key=excluded.idempotency_key
  returning *;
end;
$$;

revoke all on function public.enqueue_local_inference_job(text,text,jsonb,text,integer,jsonb,integer)
  from public, anon, authenticated;
grant execute on function public.enqueue_local_inference_job(text,text,jsonb,text,integer,jsonb,integer)
  to service_role;
