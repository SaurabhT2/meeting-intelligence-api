-- Queue webhook deliveries only after both subscription and delivery tables exist.

create or replace function public.queue_webhook_deliveries()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog
as $function$
begin
    insert into public.webhook_deliveries(owner_id, subscription_id, event_id)
    select new.owner_id, s.id, new.id
      from public.webhook_subscriptions s
     where s.owner_id = new.owner_id
       and s.enabled
       and (
            new.event_type = any(s.event_types)
            or '*' = any(s.event_types)
       )
    on conflict (subscription_id, event_id) do nothing;

    return new;
end
$function$;

revoke all on function public.queue_webhook_deliveries() from public, anon, authenticated;

drop trigger if exists workflow_audit_webhook_delivery on public.workflow_audit_events;
create trigger workflow_audit_webhook_delivery
after insert on public.workflow_audit_events
for each row execute function public.queue_webhook_deliveries();
