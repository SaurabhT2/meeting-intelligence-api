
create or replace function public.invoke_phase5_workflow_worker()
returns bigint
language plpgsql
security definer
set search_path = pg_catalog, public, private, vault, net
as $$
declare
    v_token text;
    v_request_id bigint;
begin
    select decrypted_secret into v_token
    from vault.decrypted_secrets
    where id = (select secret_ref from private.workflow_worker_config where id = 1);
    if v_token is null then
        raise exception 'Phase 5 worker invocation token is not configured';
    end if;
    select net.http_post(
        url := 'https://nxkooahxizfbqgrsnvjd.supabase.co/functions/v1/phase5-workflow-worker',
        body := jsonb_build_object('token',v_token),
        headers := jsonb_build_object('Content-Type','application/json'),
        timeout_milliseconds := 15000
    ) into v_request_id;
    return v_request_id;
end $$;

revoke all on function public.invoke_phase5_workflow_worker() from public,anon,authenticated;
grant execute on function public.invoke_phase5_workflow_worker() to service_role;

do $$
begin
    perform cron.unschedule(jobid)
    from cron.job
    where jobname='p5-workflow-worker';
    perform cron.schedule(
        'p5-workflow-worker',
        '* * * * *',
        'select public.invoke_phase5_workflow_worker()'
    );
end $$;
