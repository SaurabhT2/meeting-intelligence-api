-- P2-31: transcript expiry must not cascade into separately retained Executive Memory.
-- Preserve memory content and ingestion history while releasing only the source transcript link.

alter table public.memory_observations
    drop constraint memory_observations_source_transcript_id_owner_id_fkey,
    add constraint memory_observations_source_transcript_id_owner_id_fkey
        foreign key (source_transcript_id, owner_id)
        references public.transcripts (id, owner_id)
        on delete set null (source_transcript_id);

alter table public.memory_decisions
    drop constraint memory_decisions_source_transcript_id_owner_id_fkey,
    add constraint memory_decisions_source_transcript_id_owner_id_fkey
        foreign key (source_transcript_id, owner_id)
        references public.transcripts (id, owner_id)
        on delete set null (source_transcript_id);

alter table public.memory_decision_revisions
    drop constraint memory_decision_revisions_source_transcript_id_owner_id_fkey,
    add constraint memory_decision_revisions_source_transcript_id_owner_id_fkey
        foreign key (source_transcript_id, owner_id)
        references public.transcripts (id, owner_id)
        on delete set null (source_transcript_id);

alter table public.memory_ingestion_runs
    drop constraint memory_ingestion_runs_transcript_owner_fk,
    add constraint memory_ingestion_runs_transcript_owner_fk
        foreign key (transcript_id, owner_id)
        references public.transcripts (id, owner_id)
        on delete set null (transcript_id);
