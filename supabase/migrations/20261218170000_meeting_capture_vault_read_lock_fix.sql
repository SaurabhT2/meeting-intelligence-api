-- The advisory transaction lock serializes access to the account-specific Vault name.
-- vault.secrets grants SELECT but intentionally does not grant UPDATE; SELECT FOR UPDATE
-- therefore fails with 42501. A plain SELECT is safe under the advisory lock.
CREATE OR REPLACE FUNCTION public.store_meeting_capture_credentials(
    p_owner_id uuid,
    p_provider text,
    p_external_account_id text,
    p_granted_scopes text[],
    p_metadata jsonb,
    p_access_token text,
    p_refresh_token text,
    p_expires_at bigint
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public', 'vault'
AS $function$
declare
    v_secret_id uuid;
    v_secret_name text;
    v_connection public.meeting_capture_connections%rowtype;
begin
    if p_provider not in ('google_meet', 'microsoft_teams', 'zoom')
       or p_owner_id is null
       or coalesce(trim(p_external_account_id), '') = ''
       or coalesce(length(p_access_token), 0) < 10
       or coalesce(length(p_refresh_token), 0) < 10 then
        raise exception 'Invalid meeting capture OAuth credential payload'
            using errcode = '22023';
    end if;

    perform pg_advisory_xact_lock(
        hashtextextended(
            p_owner_id::text || ':' || p_provider || ':' || p_external_account_id,
            0
        )
    );

    select credential_secret_id
      into v_secret_id
      from public.meeting_capture_connections
     where owner_id = p_owner_id
       and provider = p_provider
       and external_account_id = p_external_account_id
     for update;

    if v_secret_id is null then
        v_secret_name := 'mi-capture-' || p_provider || '-' || p_owner_id::text
            || '-' || encode(extensions.digest(p_external_account_id, 'sha256'), 'hex');

        -- Do not use FOR UPDATE here: Vault intentionally grants read-only access
        -- to vault.secrets. The advisory lock above provides serialization.
        select id
          into v_secret_id
          from vault.secrets
         where name = v_secret_name;

        if v_secret_id is null then
            v_secret_id := vault.create_secret(
                jsonb_build_object(
                    'access_token', p_access_token,
                    'refresh_token', p_refresh_token,
                    'expires_at', p_expires_at
                )::text,
                v_secret_name,
                'Meeting capture OAuth credentials; service-role access only'
            );
        else
            perform vault.update_secret(
                v_secret_id,
                jsonb_build_object(
                    'access_token', p_access_token,
                    'refresh_token', p_refresh_token,
                    'expires_at', p_expires_at
                )::text,
                null,
                'Meeting capture OAuth credentials; service-role access only'
            );
        end if;
    else
        perform vault.update_secret(
            v_secret_id,
            jsonb_build_object(
                'access_token', p_access_token,
                'refresh_token', p_refresh_token,
                'expires_at', p_expires_at
            )::text,
            null,
            'Meeting capture OAuth credentials; service-role access only'
        );
    end if;

    insert into public.meeting_capture_connections (
        owner_id, provider, external_account_id, status, granted_scopes,
        credential_secret_id, metadata, connected_at, last_error_code, updated_at
    ) values (
        p_owner_id, p_provider, p_external_account_id, 'connected',
        coalesce(p_granted_scopes, array[]::text[]), v_secret_id,
        coalesce(p_metadata, '{}'::jsonb), now(), null, now()
    )
    on conflict (owner_id, provider, external_account_id)
    do update set
        status = 'connected',
        granted_scopes = excluded.granted_scopes,
        credential_secret_id = excluded.credential_secret_id,
        metadata = excluded.metadata,
        connected_at = now(),
        last_error_code = null,
        updated_at = now()
    returning * into v_connection;

    return jsonb_build_object(
        'connection_id', v_connection.id,
        'provider', v_connection.provider,
        'status', v_connection.status,
        'external_account_id', v_connection.external_account_id
    );
end;
$function$;

REVOKE ALL ON FUNCTION public.store_meeting_capture_credentials(uuid,text,text,text[],jsonb,text,text,bigint) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.store_meeting_capture_credentials(uuid,text,text,text[],jsonb,text,text,bigint) TO service_role;
