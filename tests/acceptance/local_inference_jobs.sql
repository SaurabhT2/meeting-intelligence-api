-- Exercise the Local Agent inference queue against real Postgres RPCs.
-- The transaction is rolled back so this acceptance test leaves no queue rows behind.
begin;
insert into auth.users (id)
values ('11111111-1111-4111-8111-111111111111')
on conflict (id) do nothing;
set local role service_role;

do $$
declare
  first_id uuid;
  duplicate_id uuid;
  claimed public.local_inference_jobs;
  completed public.local_inference_jobs;
  failed public.local_inference_jobs;
begin
  select id into first_id
    from public.enqueue_local_inference_job(
      'ollama', 'chat_completions',
      '{"model":"acceptance-model","messages":[{"role":"user","content":"ping"}]}'::jsonb,
      'local-inference-acceptance-idempotency', '11111111-1111-4111-8111-111111111111', 3
    );

  select id into duplicate_id
    from public.enqueue_local_inference_job(
      'ollama', 'chat_completions',
      '{"model":"acceptance-model","messages":[{"role":"user","content":"ping"}]}'::jsonb,
      'local-inference-acceptance-idempotency', '11111111-1111-4111-8111-111111111111', 3
    );

  if first_id is null or duplicate_id <> first_id then
    raise exception 'Inference enqueue is not idempotent';
  end if;

  select * into claimed
    from public.claim_local_inference_job('acceptance-agent', 60);
  if claimed.id <> first_id or claimed.status <> 'processing' or claimed.attempt_count <> 1 then
    raise exception 'Inference claim did not return the queued job';
  end if;

  if not exists (
    select 1 from public.renew_local_inference_job_lease(first_id, 'acceptance-agent', 60)
  ) then
    raise exception 'Inference lease renewal failed';
  end if;

  select * into completed
    from public.complete_local_inference_job(
      first_id, 'acceptance-agent',
      '{"provider":"ollama","response":{"choices":[]}}'::jsonb
    );
  if completed.status <> 'succeeded' or completed.result->'response' is null then
    raise exception 'Inference completion did not persist the raw response';
  end if;

  -- A separate job verifies retryable failure and reclaim with an incremented attempt.
  select id into first_id
    from public.enqueue_local_inference_job(
      'ollama', 'embeddings', '{"model":"acceptance-embed","input":["ping"]}'::jsonb,
      'local-inference-acceptance-retry', '11111111-1111-4111-8111-111111111111', 3
    );
  select * into claimed
    from public.claim_local_inference_job('acceptance-agent', 60);
  if claimed.id <> first_id then
    raise exception 'Retry acceptance job was not claimed';
  end if;

  select * into failed
    from public.fail_local_inference_job(
      first_id, 'acceptance-agent', 'TEST_RETRY', true, 0
    );
  if failed.status <> 'queued' then
    raise exception 'Retryable inference failure was not re-queued';
  end if;

  select * into claimed
    from public.claim_local_inference_job('acceptance-agent', 60);
  if claimed.id <> first_id or claimed.attempt_count <> 2 then
    raise exception 'Retried inference job was not reclaimed with incremented attempt';
  end if;

  select * into failed
    from public.fail_local_inference_job(
      first_id, 'acceptance-agent', 'TEST_FINAL', false, 0
    );
  if failed.status <> 'failed' then
    raise exception 'Non-retryable inference failure was not terminal';
  end if;
end $$;

rollback;
