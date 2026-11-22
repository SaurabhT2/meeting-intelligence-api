# API contracts

Base prefix: `/api/v1`

## Design rules

1. Android and web clients use the same versioned backend contract.
2. Android offline transcription remains a client-side capability. A transcript can later be synced without requiring the original audio to be uploaded.
3. Audio upload must be an explicit user action and is separate from metadata/job contracts.
4. Inference is provider-neutral. API consumers must not depend on a specific model, GPU vendor, or execution location.
5. Long-running transcription is asynchronous and represented by a stable job ID.
6. API errors use stable machine-readable codes; human-readable messages may evolve.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health/live` | Process liveness |
| GET | `/health/ready` | Application readiness |
| GET | `/api/v1/meta` | API identity and capabilities |
| GET | `/api/v1/providers` | Provider capability discovery |
| GET | `/api/v1/me` | Return the verified caller identity |
| POST | `/api/v1/transcriptions` | Create an asynchronous transcription job |
| GET | `/api/v1/transcriptions/{job_id}` | Read an owner-scoped job |
| POST | `/api/v1/transcriptions/{job_id}/cancel` | Cancel a queued job |

## Authentication

All transcription job endpoints require `Authorization: Bearer <Supabase access token>`. The API verifies the token signature using the project's asymmetric JWKS, then validates issuer, audience, expiry, and subject. Missing credentials return `AUTHENTICATION_REQUIRED`; invalid tokens return `INVALID_ACCESS_TOKEN`. If Supabase is not configured, a presented token receives `AUTHENTICATION_NOT_CONFIGURED`.

Do not use user-editable metadata claims for authorization. Do not expose a Supabase secret/service-role key to Android or web clients.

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

Allowed job sources: `android_upload` and `web_upload`. An optional `Idempotency-Key` header makes retries by the same owner return the original job. `android_offline` is rejected because phone-side transcripts should sync as transcript data, not be queued for server inference.

A successful request returns HTTP 202 with a job resource. With JOB_STORE_BACKEND=supabase, job metadata is persisted in public.transcription_jobs using a server-only service-role key. The API always scopes reads and cancellation by the verified owner ID. Audio transfer remains a separate capability.

## Job lifecycle

`queued -> processing -> succeeded | failed | cancelled`

W0.3 supports creation in `queued`, retrieval, and cancellation while queued. Processing and terminal inference outcomes require the worker/provider integration planned for a later milestone. Jobs are scoped to the authenticated owner; another user's job is indistinguishable from a missing job (404).

## Job store configuration

- `JOB_STORE_BACKEND=disabled` (default): job endpoints fail closed with `JOB_STORE_NOT_CONFIGURED`.
- `JOB_STORE_BACKEND=memory`: process-local development/test adapter. Data is lost on restart and must not be used for production or multi-instance deployment.
- A durable Supabase-backed repository will be connected after the dedicated Whisper Supabase project is selected and provisioned. The W0.3 migration is committed but not applied.

## Provider boundary

The provider interface exposes capability metadata independently of the API. Planned implementations:

- Android offline: runs inside the Android application; not a server-side provider.
- Local GPU: private workstation inference, introduced in a later milestone.
- Optional remote provider: only if explicitly configured and cost/privacy requirements permit it.

The worker orchestration is implemented, but no concrete inference provider or audio object-storage integration is registered yet. Until both are configured, the default processor fails the claimed job with AUDIO_SOURCE_NOT_CONFIGURED or TRANSCRIPTION_PROVIDER_NOT_CONFIGURED; it does not pretend to transcribe audio.
