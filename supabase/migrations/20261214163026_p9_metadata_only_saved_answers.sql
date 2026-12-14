-- Permit saved deterministic library answers that are grounded in metadata
-- rather than a specific meeting. Transcript-derived answers still retain source IDs.

do $$
declare
    constraint_row record;
begin
    for constraint_row in
        select conname
        from pg_constraint
        where conrelid = 'public.meeting_assistant_answers'::regclass
          and contype = 'c'
          and pg_get_constraintdef(oid) ilike '%cardinality(source_meeting_ids)%'
    loop
        execute format(
            'alter table public.meeting_assistant_answers drop constraint %I',
            constraint_row.conname
        );
    end loop;
end;
$$;

alter table public.meeting_assistant_answers
    add constraint meeting_assistant_answers_source_meeting_ids_check
    check (cardinality(source_meeting_ids) between 0 and 20);
