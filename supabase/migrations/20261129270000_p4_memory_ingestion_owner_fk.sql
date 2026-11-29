-- Phase 4: enforce same-owner source references for ingestion recovery rows.
alter table public.meeting_artifacts
    add constraint meeting_artifacts_id_owner_id_key unique (id, owner_id);

alter table public.memory_ingestion_runs
    drop constraint if exists memory_ingestion_runs_artifact_id_fkey;

alter table public.memory_ingestion_runs
    add constraint memory_ingestion_runs_artifact_owner_fk
    foreign key (artifact_id, owner_id)
    references public.meeting_artifacts(id, owner_id) on delete cascade;

alter table public.memory_ingestion_runs
    add constraint memory_ingestion_runs_transcript_owner_fk
    foreign key (transcript_id, owner_id)
    references public.transcripts(id, owner_id) on delete cascade;
