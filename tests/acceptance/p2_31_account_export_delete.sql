\set ON_ERROR_STOP on
begin;

set local app.p2_31_owner_id = :'owner_id';
set local app.p2_31_other_owner_id = :'other_owner_id';

-- Transcript expiry must preserve Executive Memory rows and clear only source links.
do $p2_31$
declare
    v_check record;
    v_attnum smallint;
begin
    for v_check in
        select *
          from (values
              ('memory_observations', 'memory_observations_source_transcript_id_owner_id_fkey', 'source_transcript_id'),
              ('memory_decisions', 'memory_decisions_source_transcript_id_owner_id_fkey', 'source_transcript_id'),
              ('memory_decision_revisions', 'memory_decision_revisions_source_transcript_id_owner_id_fkey', 'source_transcript_id'),
              ('memory_ingestion_runs', 'memory_ingestion_runs_transcript_owner_fk', 'transcript_id')
          ) as expected(table_name, constraint_name, nullable_source_column)
    loop
        select attnum
          into v_attnum
          from pg_attribute
         where attrelid = format('public.%I', v_check.table_name)::regclass
           and attname = v_check.nullable_source_column
           and not attisdropped;

        if not exists (
            select 1
              from pg_constraint constraint_row
             where constraint_row.conrelid = format('public.%I', v_check.table_name)::regclass
               and constraint_row.conname = v_check.constraint_name
               and constraint_row.confdeltype = 'n'
               and constraint_row.confdelsetcols = array[v_attnum]::smallint[]
        ) then
            raise exception 'Transcript expiry would not preserve % records', v_check.table_name;
        end if;
    end loop;

    if not exists (
        select 1
          from information_schema.columns
         where table_schema = 'public'
           and table_name = 'live_chunks'
           and column_name = 'audio_object_deleted_at'
    ) then
        raise exception 'Live-capture audio retention marker is missing';
    end if;
end;
$p2_31$;

do $p2_31_account$
declare
    v_owner uuid := current_setting('app.p2_31_owner_id')::uuid;
    v_other uuid := current_setting('app.p2_31_other_owner_id')::uuid;
    v_export jsonb;
    v_secret_id uuid;
    v_remaining integer;
    v_table record;
    v_count bigint;
begin
    insert into auth.users (id) values (v_owner), (v_other)
    on conflict (id) do nothing;

    perform public.enqueue_local_inference_job(
        'ollama',
        'chat_completions',
        '{"model":"p2-31-export-probe","messages":[]}'::jsonb,
        'p2-31-owner-export-' || v_owner::text,
        v_owner,
        3
    );

    insert into public.meetings (owner_id, title, source)
    values (v_owner, 'P2-31 export probe', 'web'),
           (v_other, 'P2-31 export probe', 'web');

    v_export := public.export_owner_data(v_owner);
    if v_export->>'owner_id' <> v_owner::text then
        raise exception 'Export owner id does not match authenticated owner';
    end if;
    if (select count(*) from jsonb_array_elements(v_export->'tables'->'meetings') as rows(item)
        where item->>'title' = 'P2-31 export probe') <> 1 then
        raise exception 'Export did not return exactly the owner meeting';
    end if;

    if (select count(*) from jsonb_array_elements(v_export->'tables'->'local_inference_jobs') as rows(item)
        where item->>'idempotency_key' = 'p2-31-owner-export-' || v_owner::text) <> 1 then
        raise exception 'Owner-scoped local inference job is missing from export';
    end if;
        v_secret_id := vault.create_secret('p2-31-synthetic-secret', 'p2-31-' || v_owner::text);
    insert into public.integration_connections (
        owner_id, provider, status, credential_secret_id
    ) values (v_owner, 'google_calendar', 'connected', v_secret_id);
    perform public.prepare_owner_account_deletion(v_owner);
    v_remaining := public.delete_owner_vault_secrets(v_owner);
    if exists (select 1 from vault.secrets where id = v_secret_id) then
        raise exception 'Owner Vault credential was not deleted';
    end if;

    delete from auth.users where id = v_owner;
    for v_table in
        select distinct c.table_name
          from information_schema.columns c
          join information_schema.tables t
            on t.table_schema = c.table_schema and t.table_name = c.table_name
         where c.table_schema = 'public' and c.column_name = 'owner_id'
           and t.table_type = 'BASE TABLE'
    loop
        execute format(
            'select count(*) from public.%I where owner_id::text = $1',
            v_table.table_name
        ) into v_count using v_owner::text;
        if v_count <> 0 then
            raise exception 'Owner rows remain in table % after auth deletion', v_table.table_name;
        end if;
    end loop;
end;
$p2_31_account$;

rollback;