-- Phase 4: cover composite foreign keys and pin the immutable trigger search path.
create index if not exists interaction_timeline_entities_entity_owner_idx
    on public.interaction_timeline_entities(entity_id, owner_id);
create index if not exists interaction_timeline_entities_timeline_owner_idx
    on public.interaction_timeline_entities(timeline_id, owner_id);

create index if not exists memory_decision_links_newer_owner_idx
    on public.memory_decision_links(newer_decision_id, owner_id);
create index if not exists memory_decision_links_superseded_owner_idx
    on public.memory_decision_links(superseded_decision_id, owner_id);

create index if not exists memory_decision_revisions_decision_owner_idx
    on public.memory_decision_revisions(decision_id, owner_id);
create index if not exists memory_decision_revisions_source_meeting_owner_idx
    on public.memory_decision_revisions(source_meeting_id, owner_id);
create index if not exists memory_decision_revisions_source_transcript_owner_idx
    on public.memory_decision_revisions(source_transcript_id, owner_id);

create index if not exists memory_decisions_entity_owner_idx
    on public.memory_decisions(entity_id, owner_id);
create index if not exists memory_decisions_source_meeting_owner_idx
    on public.memory_decisions(source_meeting_id, owner_id);
create index if not exists memory_decisions_source_transcript_owner_idx
    on public.memory_decisions(source_transcript_id, owner_id);

create index if not exists memory_entity_aliases_entity_owner_idx
    on public.memory_entity_aliases(entity_id, owner_id);

create index if not exists memory_entity_relationships_source_entity_owner_idx
    on public.memory_entity_relationships(source_entity_id, owner_id);
create index if not exists memory_entity_relationships_source_meeting_owner_idx
    on public.memory_entity_relationships(source_meeting_id, owner_id);
create index if not exists memory_entity_relationships_target_entity_owner_idx
    on public.memory_entity_relationships(target_entity_id, owner_id);

create index if not exists memory_ingestion_runs_artifact_owner_idx
    on public.memory_ingestion_runs(artifact_id, owner_id);
create index if not exists memory_ingestion_runs_meeting_owner_idx
    on public.memory_ingestion_runs(meeting_id, owner_id);
create index if not exists memory_ingestion_runs_transcript_owner_idx
    on public.memory_ingestion_runs(transcript_id, owner_id);

create index if not exists memory_observations_entity_owner_idx
    on public.memory_observations(entity_id, owner_id);
create index if not exists memory_observations_source_meeting_owner_idx
    on public.memory_observations(source_meeting_id, owner_id);
create index if not exists memory_observations_source_transcript_owner_idx
    on public.memory_observations(source_transcript_id, owner_id);

create or replace function public.reject_memory_decision_revision_mutation()
returns trigger
language plpgsql
set search_path = public
as $$
begin
    if tg_op = 'DELETE' and pg_trigger_depth() > 1 then
        return old; -- Permit parent/owner cascade for privacy deletion.
    end if;
    raise exception 'Decision revisions are append-only';
end;
$$;
