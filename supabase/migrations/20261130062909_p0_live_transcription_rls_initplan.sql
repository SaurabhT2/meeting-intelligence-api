-- Preserve live-transcription ownership and lifecycle predicates while
-- evaluating auth.uid() once per statement rather than once per candidate row.
drop policy if exists live_sessions_select on public.live_sessions;
create policy live_sessions_select
on public.live_sessions for select
using (owner_id = (select auth.uid()));

drop policy if exists live_sessions_insert on public.live_sessions;
create policy live_sessions_insert
on public.live_sessions for insert
with check (
  owner_id = (select auth.uid())
  and status = 'recording'
  and detected_language is null
);

drop policy if exists live_sessions_update on public.live_sessions;
create policy live_sessions_update
on public.live_sessions for update
using (
  owner_id = (select auth.uid())
  and status = 'recording'
)
with check (
  owner_id = (select auth.uid())
  and status = 'closed'
  and closed_at is not null
);

drop policy if exists live_chunks_select on public.live_chunks;
create policy live_chunks_select
on public.live_chunks for select
using (owner_id = (select auth.uid()));

drop policy if exists live_chunks_insert on public.live_chunks;
create policy live_chunks_insert
on public.live_chunks for insert
with check (
  owner_id = (select auth.uid())
  and status = 'queued'
  and attempt_count = 0
  and max_attempts = 3
  and locked_by is null
  and locked_until is null
  and text is null
  and segments = '[]'::jsonb
  and language is null
  and error_code is null
  and audio_object_path = (
    'live/' || (select auth.uid())::text || '/' ||
    session_id::text || '/' || chunk_index::text || '.aac'
  )
  and exists (
    select 1
    from public.live_sessions s
    where s.id = live_chunks.session_id
      and s.owner_id = (select auth.uid())
      and s.status = 'recording'
  )
);
