-- Phase 4: enforce the fixed 365-day Executive Memory retention policy.
-- Source meetings, transcripts, recordings and Commitment Ledger rows are not deleted.

create schema if not exists private;
revoke all on schema private from public, anon, authenticated;

create extension if not exists pg_cron with schema pg_catalog;
grant usage on schema cron to postgres;
grant all privileges on all tables in schema cron to postgres;

create or replace function private.purge_expired_executive_memory()
returns jsonb
language plpgsql
set search_path = pg_catalog, public, private
as $$
declare
    v_cutoff timestamptz := now() - interval '365 days';
    v_observations bigint := 0;
    v_decisions bigint := 0;
    v_timeline bigint := 0;
    v_ingestion_runs bigint := 0;
    v_aliases bigint := 0;
    v_relationships bigint := 0;
    v_decision_links bigint := 0;
    v_revisions bigint := 0;
    v_entities bigint := 0;
begin
    delete from public.memory_entity_aliases where created_at < v_cutoff;
    get diagnostics v_aliases = row_count;

    delete from public.memory_entity_relationships where created_at < v_cutoff;
    get diagnostics v_relationships = row_count;

    delete from public.memory_decision_links where created_at < v_cutoff;
    get diagnostics v_decision_links = row_count;

    delete from public.memory_decision_revisions where created_at < v_cutoff;
    get diagnostics v_revisions = row_count;

    delete from public.memory_observations where created_at < v_cutoff;
    get diagnostics v_observations = row_count;

    delete from public.memory_decisions where created_at < v_cutoff;
    get diagnostics v_decisions = row_count;

    delete from public.interaction_timeline
      where coalesce(occurred_at, created_at) < v_cutoff;
    get diagnostics v_timeline = row_count;

    delete from public.memory_ingestion_runs
      where coalesce(occurred_at, started_at, created_at) < v_cutoff;
    get diagnostics v_ingestion_runs = row_count;

    delete from public.memory_entities e
      where e.updated_at < v_cutoff
        and not exists (
            select 1 from public.memory_observations o
            where o.owner_id = e.owner_id and o.entity_id = e.id and o.created_at >= v_cutoff
        )
        and not exists (
            select 1 from public.memory_decisions d
            where d.owner_id = e.owner_id and d.entity_id = e.id and d.created_at >= v_cutoff
        )
        and not exists (
            select 1 from public.interaction_timeline_entities te
            join public.interaction_timeline t on t.id = te.timeline_id and t.owner_id = te.owner_id
            where te.owner_id = e.owner_id and te.entity_id = e.id
              and coalesce(t.occurred_at, t.created_at) >= v_cutoff
        )
        and not exists (
            select 1 from public.memory_entity_aliases a
            where a.owner_id = e.owner_id and a.entity_id = e.id and a.created_at >= v_cutoff
        )
        and not exists (
            select 1 from public.memory_entity_relationships r
            where r.owner_id = e.owner_id
              and (r.source_entity_id = e.id or r.target_entity_id = e.id)
              and r.created_at >= v_cutoff
        );
    get diagnostics v_entities = row_count;

    return jsonb_build_object(
        'retention_days', 365,
        'cutoff_at', v_cutoff,
        'deleted', jsonb_build_object(
            'observations', v_observations,
            'decisions', v_decisions,
            'timeline_entries', v_timeline,
            'ingestion_runs', v_ingestion_runs,
            'aliases', v_aliases,
            'relationships', v_relationships,
            'decision_links', v_decision_links,
            'decision_revisions', v_revisions,
            'entities', v_entities
        )
    );
end;
$$;

revoke all on function private.purge_expired_executive_memory() from public, anon, authenticated;
grant usage on schema private to postgres;
grant execute on function private.purge_expired_executive_memory() to postgres;

do $$
begin
    if exists (select 1 from cron.job where jobname = 'executive-memory-retention-daily') then
        perform cron.unschedule('executive-memory-retention-daily');
    end if;
    perform cron.schedule(
        'executive-memory-retention-daily',
        '17 2 * * *',
        $job$select private.purge_expired_executive_memory();$job$
    );
end;
$$;
