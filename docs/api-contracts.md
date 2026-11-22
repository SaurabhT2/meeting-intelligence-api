# API contracts

Base prefix: `/api/v1`

## Design rules

1. Android and web clients use the same versioned backend contract.
2. Android offline transcription remains client-side. A transcript can sync without uploading its original audio.
3. Audio upload is an explicit user action and is separate from job metadata.
4. Inference is provider-neutral; clients do not depend on a model, GPU vendor, or execution location.
5. Long-running transcription is asynchronous and represented by a stable job ID.
6. API errors use stable machine-readable codes.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health/live` | Process liveness |
| GET | `/health/ready` | Application readiness |
| GET | `/api/v1/meta` | API identity and capabilities |
| GET | `/api/v1/providers` | Provider capability discovery |
| GET | `/api/v1/me` | Verified caller identity |
| POST | `/api/v1/transcriptions` | Create an asynchronous transcription job |
| GET | `/api/v1/transcriptions/{job_id}` | Read an owner-scoped job |
| POST | `/api/v1/transcriptions/{job_id}/cancel` | Cancel a queued job |

## Authentication

All transcription job endpoints require `Authorization: Bearer <Supabase access token>`. The API verifies the token signature using the project's asymmetric JWKS, then validates issuer, audience, expiry, and subject. Missing credentials return `AUTHENTICATION_REQUIRED`; invalid tokens return `INVALID_ACCESS_TOKEN`. If Supabase is not configured, a presented token receives `AUTHENTICATION_NOT_CONFIGURED`.

Do not use user-editable metadata claims for authorization. Never expose a Supabase service-role/secret key to Android or browser clients.

## Create job request

```json
{
  "filename": "meeting.wav",
  "content_type": "audio/wav",
  "source": "web_upload",
  "language": "en",
  "model": "large-v3"
}
```

Allowed sources are `android_upload` and `web_upload`. An optional `Idempotency-Key` makes retries by the same owner return the original job. `android_offline` is rejected because phone-side transcripts should sync as transcript data, not be queued for server inference.

A successful request returns HTTP 202. With `JOB_STORE_BACKEND=supabase`, metadata is persisted in `public.transcription_jobs` using a server-only service-role key. API reads and cancellations always include the verified owner ID in their database filters. Audio transfer remains a separate capability.

## Job lifecycle

`queued -> processing -> succeeded | failed | cancelled`

The W0.4 worker claims one ready job atomically using a database lease and `FOR UPDATE SKIP LOCKED`. Claiming increments the attempt counter. Expired leases can be reclaimed by another worker. A worker may complete or fail a job only while it still owns an unexpired lease. Retryable failures are re-queued with a delay until the configured attempt limit; terminal failures are marked failed.

Jobs are scoped to the authenticated owner; another user's job is indistinguishable from a missing job (404).

## Job store and worker configuration

- `JOB_STORE_BACKEND=disabled` (default): job endpoints fail closed with `JOB_STORE_NOT_CONFIGURED`.
- `JOB_STORE_BACKEND=memory`: process-local development/test adapter. Data is lost on restart and must not be used for production or multi-instance deployment.
- `JOB_STORE_BACKEND=supabase`: durable PostgREST-backed repository. Requires `SUPABASE_URL` and server-only `SUPABASE_SERVICE_ROLE_KEY`.
- Worker settings: `WORKER_POLL_INTERVAL_SECONDS`, `WORKER_LEASE_SECONDS`, `WORKER_HEARTBEAT_SECONDS`, and `WORKER_RETRY_DELAY_SECONDS`.

The W0.4 migration adds lease/retry/result metadata, a claim RPC with invoker security, explicit server-role grants, and queue indexes. It is committed for review but has not been applied to any Supabase project.

The worker orchestration and repository operations are implemented and unit-tested. A concrete audio object-storage integration and inference provider are not registered yet. The worker entry point therefore refuses to start without an explicitly supplied processor; no queued jobs will be consumed by a placeholder implementation.

## Provider boundary

The provider interface is independent of the API:

- Android offline: runs inside the Android application; not a server-side provider.
- Local GPU: planned private workstation inference provider.
- Optional remote provider: only if explicitly configured and privacy/cost requirements permit it.

No audio binary is stored in the job table. W0.5 must implement private audio upload/object storage and connect a concrete inference provider before end-to-end server transcription is enabled.
