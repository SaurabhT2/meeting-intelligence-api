-- P2-14 local transcript translation: owner isolation and source-retention cascade.
begin;

insert into public.meetings (id, owner_id, title, source)
values (
    '33333333-3333-4333-8333-333333333331',
    :'owner_id'::uuid,
    'P2-14 synthetic translation acceptance',
    'web'
);

insert into public.transcripts (
    id, meeting_id, owner_id, content, language, source, is_final, segments
)
values (
    '33333333-3333-4333-8333-333333333332',
    '33333333-3333-4333-8333-333333333331',
    :'owner_id'::uuid,
    'Good morning',
    'en',
    'manual_import',
    true,
    '[{"start":0.5,"end":1.5,"speaker_id":"speaker_1","text":"Good morning"}]'::jsonb
);

insert into public.transcript_translations (
    id, owner_id, meeting_id, transcript_id, source_language, target_language,
    model, status, idempotency_key, source_fingerprint, local_inference_job_ids
)
select
    '33333333-3333-4333-8333-333333333333',
    :'owner_id'::uuid,
    '33333333-3333-4333-8333-333333333331',
    '33333333-3333-4333-8333-333333333332',
    'en',
    'hi',
    'qwen2.5:7b',
    'queued',
    'p2-14-acceptance-translation',
    repeat('a', 64),
    array[j.id]
from public.enqueue_local_inference_job(
    'ollama',
    'chat_completions',
    '{"model":"qwen2.5:7b","messages":[{"role":"user","content":"Translate Good morning to Hindi"}]}'::jsonb,
    'p2-14-acceptance-inference',
    :'owner_id'::uuid,
    3,
    '{"operations":["chat_completions"],"models":["qwen2.5:7b"]}'::jsonb,
    80,
    '33333333-3333-4333-8333-333333333332'::uuid
) as j;

-- The legacy eight-argument RPC remains callable during the API rollout.
select id
from public.enqueue_local_inference_job(
    'ollama',
    'chat_completions',
    '{"model":"qwen2.5:7b","messages":[{"role":"user","content":"legacy compatibility"}]}'::jsonb,
    'p2-14-legacy-rpc-compatibility',
    :'owner_id'::uuid,
    3,
    '{"operations":["chat_completions"],"models":["qwen2.5:7b"]}'::jsonb,
    80
);

update public.transcript_translations
   set status = 'processing'
 where id = '33333333-3333-4333-8333-333333333333';

do $$
begin
    if not exists (
        select 1 from public.local_inference_jobs
         where idempotency_key = 'p2-14-legacy-rpc-compatibility'
    ) then
        raise exception 'P2-14 rolling deploy failed: legacy eight-argument inference RPC unavailable';
    end if;
    if not exists (
        select 1 from public.transcript_translations
         where id = '33333333-3333-4333-8333-333333333333'
           and updated_at > created_at
    ) then
        raise exception 'P2-14 updated_at trigger failed to advance the translation timestamp';
    end if;
end;
$$;

-- A different authenticated owner must not be able to read the translation.
set local role authenticated;
select set_config('request.jwt.claim.sub', :'other_owner_id', true);
do $$
declare
    visible_rows integer;
begin
    select count(*) into visible_rows
      from public.transcript_translations
     where id = '33333333-3333-4333-8333-333333333333';
    if visible_rows <> 0 then
        raise exception 'P2-14 owner isolation failed: another owner can read translation';
    end if;
end;
$$;
reset role;

-- Deleting the source transcript must remove both the translation and its queued prompt.
delete from public.transcripts
where id = '33333333-3333-4333-8333-333333333332'
  and owner_id = :'owner_id'::uuid;

do $$
begin
    if exists (
        select 1 from public.transcript_translations
         where id = '33333333-3333-4333-8333-333333333333'
    ) then
        raise exception 'P2-14 retention failed: translation survived source transcript deletion';
    end if;
    if exists (
        select 1 from public.local_inference_jobs
         where idempotency_key = 'p2-14-acceptance-inference'
    ) then
        raise exception 'P2-14 retention failed: local inference prompt survived source transcript deletion';
    end if;
end;
$$;

rollback;
