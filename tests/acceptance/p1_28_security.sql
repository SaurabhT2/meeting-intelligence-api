-- P1-28: authenticated owner-isolation and least-privilege acceptance.
-- Run only against an isolated local/non-production Supabase database.
-- Both UUIDs must exist in auth.users. All fixtures are rolled back.
begin;
select set_config('app.p1_28_owner_id', :'owner_id', true);
select set_config('app.p1_28_other_owner_id', :'other_owner_id', true);

do $catalog$
declare
  v_table text;
  v_missing text[] := array[]::text[];
  v_tables text[] := array['meetings','transcripts','meeting_artifacts','transcription_jobs','live_sessions','live_chunks'];
begin
  foreach v_table in array v_tables loop
    if to_regclass('public.' || v_table) is null then
      v_missing := array_append(v_missing, v_table);
    elsif not exists (
      select 1 from pg_class c join pg_namespace n on n.oid=c.relnamespace
      where n.nspname='public' and c.relname=v_table and c.relrowsecurity
    ) then
      raise exception 'P1-28: RLS is not enabled on public.%', v_table;
    end if;
  end loop;
  if cardinality(v_missing)>0 then raise exception 'P1-28: required security tables missing: %',v_missing; end if;
  if has_table_privilege('anon','public.meetings','SELECT')
     or has_table_privilege('anon','public.meetings','INSERT')
     or has_table_privilege('anon','public.transcripts','SELECT')
     or has_table_privilege('anon','public.transcripts','INSERT') then
    raise exception 'P1-28: anon role has direct access to user meeting data';
  end if;
  if has_table_privilege('authenticated','public.meeting_notes_jobs','SELECT')
     or has_table_privilege('authenticated','public.meeting_assistant_jobs','SELECT')
     or has_table_privilege('authenticated','public.meeting_assistant_chunks','SELECT') then
    raise exception 'P1-28: authenticated role can read a server-only queue table';
  end if;
  if not has_table_privilege('service_role','public.meeting_notes_jobs','SELECT')
     or not has_table_privilege('service_role','public.meeting_assistant_jobs','SELECT')
     or not has_table_privilege('service_role','public.meeting_assistant_chunks','SELECT') then
    raise exception 'P1-28: service_role queue access is incomplete';
  end if;
  if not exists (select 1 from storage.buckets where id='meeting-audio' and public=false) then
    raise exception 'P1-28: meeting-audio bucket must exist and remain private';
  end if;
  if exists (
    select 1 from pg_policies where schemaname='storage' and tablename='objects'
      and roles @> array['authenticated']::name[] and cmd in ('SELECT','UPDATE','DELETE','ALL')
  ) then raise exception 'P1-28: authenticated users have a direct read/mutate Storage policy'; end if;
end
$catalog$;

select set_config('request.jwt.claim.sub',current_setting('app.p1_28_owner_id'),true);
select set_config('request.jwt.claims',jsonb_build_object('sub',current_setting('app.p1_28_owner_id'),'role','authenticated')::text,true);
set local role authenticated;
create temporary table p1_28_fixture(meeting_id uuid) on commit drop;
with inserted as (
  insert into public.meetings(owner_id,title,source)
  values(current_setting('app.p1_28_owner_id')::uuid,'P1-28 synthetic isolation fixture','android')
  returning id
) insert into p1_28_fixture select id from inserted;

do $owner_a$
declare v_id uuid := (select meeting_id from p1_28_fixture); v_count integer;
begin
  select count(*) into v_count from public.meetings where id=v_id;
  if v_count<>1 then raise exception 'P1-28: owner cannot read own meeting'; end if;
  begin
    insert into public.meetings(owner_id,title,source)
    values(current_setting('app.p1_28_other_owner_id')::uuid,'forged owner','android');
    raise exception 'P1-28: owner A inserted a meeting for owner B';
  exception when insufficient_privilege then null;
  end;
end
$owner_a$;

reset role;
select set_config('request.jwt.claim.sub',current_setting('app.p1_28_other_owner_id'),true);
select set_config('request.jwt.claims',jsonb_build_object('sub',current_setting('app.p1_28_other_owner_id'),'role','authenticated')::text,true);
set local role authenticated;
do $owner_b$
declare v_id uuid := (select meeting_id from p1_28_fixture); v_count integer; v_changed integer;
begin
  select count(*) into v_count from public.meetings where id=v_id;
  if v_count<>0 then raise exception 'P1-28: owner B can read owner A meeting'; end if;
  update public.meetings set title='cross-owner mutation' where id=v_id;
  get diagnostics v_changed=row_count;
  if v_changed<>0 then raise exception 'P1-28: owner B modified owner A meeting'; end if;
  begin
    insert into storage.objects(bucket_id,name)
    values('meeting-audio','live/'||current_setting('app.p1_28_owner_id')||'/foreign/0.aac');
    raise exception 'P1-28: owner B uploaded to owner A storage namespace';
  exception when insufficient_privilege then null;
  end;
end
$owner_b$;
reset role;
rollback;
