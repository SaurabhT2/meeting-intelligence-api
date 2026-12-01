revoke all on function public.delete_assistant_jobs_for_meeting()
    from public, anon, authenticated;
revoke all on function public.delete_assistant_chunks_for_transcript()
    from public, anon, authenticated;
grant execute on function public.delete_assistant_jobs_for_meeting() to service_role;
grant execute on function public.delete_assistant_chunks_for_transcript() to service_role;
