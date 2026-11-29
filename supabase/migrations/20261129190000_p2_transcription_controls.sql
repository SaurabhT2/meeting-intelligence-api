-- Phase 2: user-supplied vocabulary prompts and word-level timestamp retention.
alter table public.transcription_jobs
    add column if not exists initial_prompt text
        check (initial_prompt is null or char_length(initial_prompt) <= 2000);
