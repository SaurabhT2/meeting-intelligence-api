create extension if not exists vector with schema extensions;

create table if not exists public.meeting_assistant_chunks (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    meeting_id uuid not null references public.meetings(id) on delete cascade,
    chunk_index integer not null check (chunk_index >= 0),
    title text not null default '',
    content text not null,
    content_hash text not null,
    start_seconds double precision,
    end_seconds double precision,
    embedding_model text not null,
    embedding extensions.vector not null,
    updated_at timestamptz not null default now(),
    unique (owner_id, meeting_id, chunk_index, embedding_model),
    check (extensions.vector_dims(embedding) = 768)
);

create index if not exists meeting_assistant_chunks_owner_meeting_idx
    on public.meeting_assistant_chunks (owner_id, meeting_id, embedding_model);
create index if not exists meeting_assistant_chunks_embedding_hnsw_idx
    on public.meeting_assistant_chunks
    using hnsw (embedding extensions.vector_cosine_ops);

alter table public.meeting_assistant_chunks enable row level security;
revoke all privileges on public.meeting_assistant_chunks from public, anon, authenticated;
grant select, insert, update, delete on public.meeting_assistant_chunks to service_role;

create or replace function public.upsert_meeting_assistant_chunks(
    p_owner_id uuid,
    p_meeting_id uuid,
    p_embedding_model text,
    p_chunks jsonb,
    p_chunk_count integer
)
returns integer
language plpgsql
security invoker
set search_path = pg_catalog, public, extensions, pg_temp
as $$
declare
    v_chunk jsonb;
    v_upserted integer := 0;
begin
    if p_owner_id is null or p_meeting_id is null
       or nullif(btrim(p_embedding_model), '') is null
       or p_chunks is null or jsonb_typeof(p_chunks) <> 'array'
       or p_chunk_count is null or p_chunk_count < 0 or p_chunk_count > 10000 then
        raise exception 'Invalid meeting assistant chunk payload';
    end if;

    if not exists (
        select 1 from public.meetings
        where id = p_meeting_id and owner_id = p_owner_id
    ) then
        raise exception 'Meeting is not owned by this user' using errcode = '42501';
    end if;

    for v_chunk in select value from jsonb_array_elements(p_chunks)
    loop
        insert into public.meeting_assistant_chunks (
            owner_id, meeting_id, chunk_index, title, content, content_hash,
            start_seconds, end_seconds, embedding_model, embedding
        ) values (
            p_owner_id,
            p_meeting_id,
            (v_chunk->>'chunk_index')::integer,
            coalesce(v_chunk->>'title', ''),
            v_chunk->>'content',
            v_chunk->>'content_hash',
            nullif(v_chunk->>'start_seconds', '')::double precision,
            nullif(v_chunk->>'end_seconds', '')::double precision,
            p_embedding_model,
            (v_chunk->'embedding')::text::extensions.vector
        )
        on conflict (owner_id, meeting_id, chunk_index, embedding_model)
        do update set
            title = excluded.title,
            content = excluded.content,
            content_hash = excluded.content_hash,
            start_seconds = excluded.start_seconds,
            end_seconds = excluded.end_seconds,
            embedding = excluded.embedding,
            updated_at = now();
        v_upserted := v_upserted + 1;
    end loop;

    delete from public.meeting_assistant_chunks
    where owner_id = p_owner_id
      and meeting_id = p_meeting_id
      and embedding_model = p_embedding_model
      and chunk_index >= p_chunk_count;

    return v_upserted;
end;
$$;

create or replace function public.search_meeting_assistant_chunks(
    p_owner_id uuid,
    p_embedding extensions.vector,
    p_embedding_model text,
    p_meeting_ids uuid[] default null,
    p_limit integer default 80
)
returns table (
    evidence_id text,
    meeting_id uuid,
    title text,
    start_seconds double precision,
    end_seconds double precision,
    content text,
    similarity double precision
)
language sql
security invoker
set search_path = pg_catalog, public, extensions, pg_temp
as $$
    select
        c.meeting_id::text || ':' || c.chunk_index::text,
        c.meeting_id,
        c.title,
        c.start_seconds,
        c.end_seconds,
        c.content,
        1 - (c.embedding <=> p_embedding) as similarity
    from public.meeting_assistant_chunks c
    where c.owner_id = p_owner_id
      and c.embedding_model = p_embedding_model
      and (p_meeting_ids is null or c.meeting_id = any(p_meeting_ids))
    order by c.embedding <=> p_embedding
    limit least(greatest(coalesce(p_limit, 80), 1), 120);
$$;

revoke all on function public.upsert_meeting_assistant_chunks(uuid, uuid, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.search_meeting_assistant_chunks(uuid, extensions.vector, text, uuid[], integer)
    from public, anon, authenticated;
grant execute on function public.upsert_meeting_assistant_chunks(uuid, uuid, text, jsonb, integer)
    to service_role;
grant execute on function public.search_meeting_assistant_chunks(uuid, extensions.vector, text, uuid[], integer)
    to service_role;
