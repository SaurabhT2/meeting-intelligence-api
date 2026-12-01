\set ON_ERROR_STOP off
create table public.zz_results(name text, pass boolean, detail text);
grant all on public.zz_results to public;
create function public.zz_expect(n text, stmt text, expect text default 'OK') returns void language plpgsql as $$
declare st text := 'OK'; begin
  begin execute stmt; exception when others then st := sqlstate; end;
  insert into public.zz_results values (n, st = expect, 'expected '||expect||' got '||st); end $$;
create function public.zz_count(n text, stmt text, expect bigint) returns void language plpgsql as $$
declare c bigint; begin execute stmt into c;
  insert into public.zz_results values (n, c = expect, 'expected '||expect||' got '||c); end $$;

-- fixtures (as superuser)
insert into auth.users(id,email) values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','a@x'),('bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb','b@x');
insert into public.memory_decisions(id,owner_id,title,decision_text) values
 ('00000000-0000-0000-0000-0000000000a1','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','Launch','Approve the launch'),
 ('00000000-0000-0000-0000-0000000000a2','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','Launch','Reject the launch'),
 ('00000000-0000-0000-0000-0000000000b1','bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb','Other','Something');

-- service role: legitimate writes
set role service_role;
select zz_expect('service: insert conflict', $$insert into memory_decision_conflicts(owner_id,decision_a_id,decision_b_id,conflict_type,similarity) values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','00000000-0000-0000-0000-0000000000a1','00000000-0000-0000-0000-0000000000a2','opposite_action',0.8)$$);
select zz_expect('service: conflict pair must be ordered (a<b)', $$insert into memory_decision_conflicts(owner_id,decision_a_id,decision_b_id,conflict_type,similarity) values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','00000000-0000-0000-0000-0000000000a2','00000000-0000-0000-0000-0000000000a1','antonym',0.5)$$, '23514');
select zz_expect('service: duplicate pair rejected', $$insert into memory_decision_conflicts(owner_id,decision_a_id,decision_b_id,conflict_type,similarity) values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','00000000-0000-0000-0000-0000000000a1','00000000-0000-0000-0000-0000000000a2','antonym',0.5)$$, '23505');
select zz_expect('service: cross-tenant conflict blocked by composite FK', $$insert into memory_decision_conflicts(owner_id,decision_a_id,decision_b_id,conflict_type,similarity) values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','00000000-0000-0000-0000-0000000000a1','00000000-0000-0000-0000-0000000000b1','antonym',0.5)$$, '23503');
select zz_expect('service: invalid conflict_type rejected', $$insert into memory_decision_conflicts(owner_id,decision_a_id,decision_b_id,conflict_type,similarity) values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','00000000-0000-0000-0000-0000000000a1','00000000-0000-0000-0000-0000000000a2','bogus',0.5)$$, '23514');
select zz_expect('service: create priority A', $$select create_memory_priority('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','Ship v2')$$);
select zz_expect('service: create priority B', $$select create_memory_priority('bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb','B secret')$$);
select zz_expect('service: blank title rejected', $$select create_memory_priority('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','   ')$$, '22023');
select zz_expect('service: escalation insert', $$insert into memory_escalations(owner_id,source_key,trigger_type,severity,subject_type,subject_id,title,rationale) values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','k1','stale_decision','medium','decision','00000000-0000-0000-0000-0000000000a1','t','r')$$);
select zz_expect('service: escalation source_key unique per owner', $$insert into memory_escalations(owner_id,source_key,trigger_type,severity,subject_type,subject_id,title,rationale) values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','k1','stale_decision','medium','decision','00000000-0000-0000-0000-0000000000a1','t','r')$$, '23505');
select zz_expect('service: same source_key allowed for another owner', $$insert into memory_escalations(owner_id,source_key,trigger_type,severity,subject_type,subject_id,title,rationale) values ('bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb','k1','stale_decision','medium','decision','00000000-0000-0000-0000-0000000000b1','t','r')$$);

-- lifecycle (as service role, via the RPCs)
do $$ declare pid uuid; begin
  select id into pid from memory_priorities where owner_id='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
  perform zz_expect('lifecycle: proposed->active', format('select transition_memory_priority(%L,%L,%L,%L)','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',pid,'proposed','active'));
  perform zz_expect('lifecycle: stale expected_status -> PT409', format('select transition_memory_priority(%L,%L,%L,%L)','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',pid,'proposed','at_risk'),'PT409');
  perform zz_expect('lifecycle: active->proposed invalid', format('select transition_memory_priority(%L,%L,%L,%L)','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',pid,'active','proposed'),'22023');
  perform zz_expect('lifecycle: active->achieved', format('select transition_memory_priority(%L,%L,%L,%L)','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',pid,'active','achieved'));
  perform zz_expect('lifecycle: achieved is terminal', format('select transition_memory_priority(%L,%L,%L,%L)','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',pid,'achieved','active'),'22023');
  perform zz_count('lifecycle: closed_at set on terminal', format('select count(*) from memory_priorities where id=%L and closed_at is not null',pid), 1);
  perform zz_count('lifecycle: append-only history has 3 events (create, active, achieved)', format('select count(*) from memory_priority_events where priority_id=%L',pid), 3);
  perform zz_count('lifecycle: other owner cannot transition (returns null, no change)', format('select count(*) from (select transition_memory_priority(%L,%L,%L,%L) r) s where r is null','bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',pid,'achieved','dropped'), 1);
end $$;
reset role;

-- authenticated user A: reads own rows only, cannot write, cannot call RPCs
set role authenticated; select set_config('request.jwt.claim.sub','aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',false);
select zz_count('A reads own conflicts', 'select count(*) from memory_decision_conflicts', 1);
select zz_count('A reads only own priorities', 'select count(*) from memory_priorities', 1);
select zz_count('A cannot see B priority by title', $$select count(*) from memory_priorities where title='B secret'$$, 0);
select zz_count('A reads own priority events', 'select count(*) from memory_priority_events', 3);
select zz_count('A reads only own escalations', 'select count(*) from memory_escalations', 1);
select zz_expect('A cannot insert priority', $$insert into memory_priorities(owner_id,title) values ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','x')$$, '42501');
select zz_expect('A cannot update escalation', $$update memory_escalations set state='resolved'$$, '42501');
select zz_expect('A cannot delete conflicts', $$delete from memory_decision_conflicts$$, '42501');
select zz_expect('A cannot call create_memory_priority', $$select create_memory_priority('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','x')$$, '42501');
select zz_expect('A cannot call transition_memory_priority', $$select transition_memory_priority('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','00000000-0000-0000-0000-000000000000','a','b')$$, '42501');
reset role;

-- authenticated user B sees none of A's rows
set role authenticated; select set_config('request.jwt.claim.sub','bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',false);
select zz_count('B sees no conflicts of A', 'select count(*) from memory_decision_conflicts', 0);
select zz_count('B sees only own priority', 'select count(*) from memory_priorities', 1);
select zz_count('B sees only own escalation', 'select count(*) from memory_escalations', 1);
reset role;

-- anon has no access at all
set role anon;
select zz_expect('anon cannot read priorities', 'select count(*) from memory_priorities', '42501');
select zz_expect('anon cannot read escalations', 'select count(*) from memory_escalations', '42501');
select zz_expect('anon cannot read conflicts', 'select count(*) from memory_decision_conflicts', '42501');
reset role;

-- cascades
delete from memory_decisions where id='00000000-0000-0000-0000-0000000000a1';
select zz_count('deleting a decision cascades its conflict', 'select count(*) from memory_decision_conflicts', 0);
delete from auth.users where id='bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
select zz_count('deleting a user cascades priorities, events, escalations', $$select (select count(*) from memory_priorities where owner_id='bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb') + (select count(*) from memory_priority_events where owner_id='bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb') + (select count(*) from memory_escalations where owner_id='bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb')$$, 0);
\echo ===== RESULTS
select case when pass then 'PASS' else 'FAIL' end || '  ' || name || case when pass then '' else '  -> '||detail end from public.zz_results order by pass, name;
select 'TOTAL ' || count(*) || ', failed ' || count(*) filter (where not pass) from public.zz_results;
