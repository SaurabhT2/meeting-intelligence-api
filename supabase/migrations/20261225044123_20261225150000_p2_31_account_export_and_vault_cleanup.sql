-- P2-31: account export inventory and Vault credential cleanup.
-- Export returns every public base table that has an owner_id column. Binary
-- Storage objects are enumerated by the API through the Storage API.
-- Credential values are never included; only their non-secret references are.

create or replace function public.export_owner_data(p_owner_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, information_schema
as $$
declare
    v_table record;
    v_rows jsonb;
    v_tables jsonb := '{}'::jsonb;
begin
    if p_owner_id is null then
        raise exception 'Owner id is required';
    end if;

    for v_table in
        select distinct c.table_name
          from information_schema.columns c
          join information_schema.tables t
            on t.table_schema = c.table_schema
           and t.table_name = c.table_name
         where c.table_schema = 'public'
           and c.column_name = 'owner_id'
           and t.table_type = 'BASE TABLE'
         order by c.table_name
    loop
        execute format(
            'select coalesce(jsonb_agg(to_jsonb(row_data)), ''[]''::jsonb) '
            'from public.%I row_data where row_data.owner_id::text = $1',
            v_table.table_name
        )
        into v_rows
        using p_owner_id::text;

        v_tables := v_tables || jsonb_build_object(v_table.table_name, coalesce(v_rows, '[]'::jsonb));
    end loop;

    return jsonb_build_object(
        'owner_id', p_owner_id,
        'exported_at', now(),
        'tables', v_tables
    );
end;
$$;

create or replace function public.delete_owner_vault_secrets(p_owner_id uuid)
returns integer
language plpgsql
security definer
set search_path = pg_catalog, public, vault
as $$
declare
    v_secret_id uuid;
    v_deleted integer := 0;
    v_count integer := 0;
begin
    if p_owner_id is null then
        raise exception 'Owner id is required';
    end if;

    for v_secret_id in
        select distinct secret_id
          from (
              select credential_secret_id as secret_id
                from public.integration_connections
               where owner_id = p_owner_id
              union all
              select credential_secret_id as secret_id
                from public.meeting_capture_connections
               where owner_id = p_owner_id
              union all
              select secret_ref as secret_id
                from public.webhook_subscriptions
               where owner_id = p_owner_id
          ) owner_secrets
         where secret_id is not null
    loop
        delete from vault.secrets where id = v_secret_id;
        get diagnostics v_count = row_count;
        v_deleted := v_deleted + v_count;
    end loop;

    return v_deleted;
end;
$$;

revoke all on function public.export_owner_data(uuid) from public, anon, authenticated;
revoke all on function public.delete_owner_vault_secrets(uuid) from public, anon, authenticated;
grant execute on function public.export_owner_data(uuid) to service_role;
grant execute on function public.delete_owner_vault_secrets(uuid) to service_role;

-- Cross-owner approval history must survive an actor account deletion. Store
-- a neutral label and release the FK before deleting auth.users.
alter table public.workflow_approvals
    alter column requested_by drop not null,
    add column if not exists requested_by_label text not null default 'Account owner',
    add column if not exists decided_by_label text;

create or replace function public.prepare_owner_account_deletion(p_owner_id uuid)
returns integer
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    v_updated integer := 0;
    v_count integer := 0;
begin
    if p_owner_id is null then
        raise exception 'Owner id is required';
    end if;

    update public.workflow_approvals
       set requested_by = null, requested_by_label = 'Deleted account'
     where requested_by = p_owner_id and owner_id <> p_owner_id;
    get diagnostics v_count = row_count;
    v_updated := v_updated + v_count;

    update public.workflow_approvals
       set decided_by = null, decided_by_label = 'Deleted account'
     where decided_by = p_owner_id and owner_id <> p_owner_id;
    get diagnostics v_count = row_count;
    v_updated := v_updated + v_count;

    return v_updated;
end;
$$;

revoke all on function public.prepare_owner_account_deletion(uuid) from public, anon, authenticated;
grant execute on function public.prepare_owner_account_deletion(uuid) to service_role;
