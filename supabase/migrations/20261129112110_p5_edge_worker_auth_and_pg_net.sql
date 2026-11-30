create extension if not exists pg_net with schema extensions;

create schema if not exists private;
revoke all on schema private from public, anon, authenticated;

create table if not exists private.workflow_worker_config (
    id smallint primary key check (id = 1),
    secret_ref uuid not null,
    created_at timestamptz not null default now()
);
revoke all on private.workflow_worker_config
    from public, anon, authenticated, service_role;

create or replace function public.validate_workflow_worker_token(p_token text)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public, private, vault
as $$
declare
    v_secret text;
begin
    select decrypted_secret into v_secret
    from vault.decrypted_secrets
    where id = (
        select secret_ref
        from private.workflow_worker_config
        where id = 1
    );
    return v_secret is not null and p_token = v_secret;
end $$;

revoke all on function public.validate_workflow_worker_token(text)
    from public, anon, authenticated;
grant execute on function public.validate_workflow_worker_token(text)
    to service_role;

do $$
declare
    v_token text;
    v_secret_id uuid;
begin
    if not exists(select 1 from private.workflow_worker_config where id = 1) then
        v_token := replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', '');
        v_secret_id := vault.create_secret(
            v_token,
            'phase5-workflow-worker-invocation-token',
            'Private shared token used only by pg_cron to invoke the Phase 5 Edge Function'
        );
        insert into private.workflow_worker_config(id, secret_ref)
        values (1, v_secret_id);
    end if;
end $$;
