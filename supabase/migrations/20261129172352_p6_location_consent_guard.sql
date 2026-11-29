-- Enforce global consent before per-meeting consent, including direct authenticated DB writes.
create or replace function public.enforce_meeting_location_consent()
returns trigger
language plpgsql
security invoker
set search_path = public
as $$
declare
  global_enabled boolean;
  global_exact boolean;
begin
  select enabled, allow_exact into global_enabled, global_exact
  from public.meeting_location_preferences
  where owner_id = new.owner_id;

  if new.enabled and coalesce(global_enabled, false) is not true then
    raise exception 'Global location tagging must be enabled before meeting consent'
      using errcode = '42501';
  end if;
  if new.allow_exact and coalesce(global_exact, false) is not true then
    raise exception 'Global exact-location consent is required before per-meeting exact consent'
      using errcode = '42501';
  end if;
  return new;
end;
$$;

create trigger meeting_location_consent_global_guard
  before insert or update on public.meeting_location_consents
  for each row execute function public.enforce_meeting_location_consent();

revoke all on function public.enforce_meeting_location_consent() from public, anon, authenticated;
