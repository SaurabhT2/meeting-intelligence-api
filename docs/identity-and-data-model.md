# W0.2 identity and persistence foundation

## Authentication

- Supabase Auth is the identity provider for Android and web.
- Clients send the Supabase access token as `Authorization: Bearer <JWT>`.
- The API verifies asymmetric JWTs against the project's JWKS endpoint and validates issuer, audience, expiry, and subject.
- The API does not trust user-editable `user_metadata` for authorization.
- Configure `SUPABASE_URL` and `SUPABASE_JWT_AUDIENCE`; never put a service-role/secret key in a client build.
- HS256/shared-secret JWT verification is deliberately not enabled in this API.

## Persistence

The migration creates user-owned records for meetings, transcripts, meeting artifacts, and idempotent device sync events. Each child record is constrained to the same owner as its parent meeting. Row Level Security is enabled on every table with owner-scoped policies.

Audio binaries are not stored. Android offline transcription remains available and can sync transcript text and meeting metadata later. Audio upload, object storage, retention controls, and server-side job execution are separate future work.

## Environment

- `SUPABASE_URL`: project URL; leave unset in local tests that do not exercise authenticated routes.
- `SUPABASE_JWT_AUDIENCE`: defaults to `authenticated`.

No Supabase project has been provisioned or modified by this milestone. Apply the migration only to a dedicated Whisper/Transcribe project after its project selection and cost are confirmed.
