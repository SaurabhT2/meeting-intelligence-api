-- Reconstructed from the applied Whisper database catalog on 30 November 2026.
-- Restores the webhook queue trigger and the applied SECURITY DEFINER trigger-function ACLs.
-- This is not claimed to be byte-for-byte identical to the original migration source.

create or replace function public.queue_webhook_deliveries()
returns trigger
language plpgsql
security definer
set search_path to ''
as $function$
begin
    insert into public.webhook_deliveries (owner_id, subscription_id, event_id)
    select new.owner_id, subscription.id, new.id
    from public.webhook_subscriptions as subscription
    where subscription.owner_id = new.owner_id
      and subscription.enabled
      and (
          new.event_type = any(subscription.event_types)
          or '*' = any(subscription.event_types)
      )
    on conflict (subscription_id, event_id) do nothing;
    return new;
end;
$function$;

drop trigger if exists workflow_audit_webhook_delivery on public.workflow_audit_events;
create trigger workflow_audit_webhook_delivery
after insert on public.workflow_audit_events
for each row execute function public.queue_webhook_deliveries();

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
