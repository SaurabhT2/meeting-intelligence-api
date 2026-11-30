-- Reconstructed from the applied Whisper database function ACLs on 30 November 2026.
-- Restricts direct invocation of SECURITY DEFINER trigger functions to service_role.
-- Trigger execution itself is unaffected by callers' EXECUTE privileges.

revoke all on function public.delete_assistant_jobs_for_meeting()
    from public, anon, authenticated;
grant execute on function public.delete_assistant_jobs_for_meeting()
    to service_role;

revoke all on function public.delete_assistant_chunks_for_transcript()
    from public, anon, authenticated;
grant execute on function public.delete_assistant_chunks_for_transcript()
    to service_role;

revoke all on function public.queue_webhook_deliveries()
    from public, anon, authenticated;
grant execute on function public.queue_webhook_deliveries()
    to service_role;

revoke all on function public.tag_agent_workflow_proposals()
    from public, anon, authenticated;
grant execute on function public.tag_agent_workflow_proposals()
    to service_role;
