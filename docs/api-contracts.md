# API contracts

Base prefix: `/api/v1`

## Design rules

1. Android and web clients use the same versioned backend contract.
2. Android offline transcription remains a client-side capability. A transcript can later be synced without requiring the original audio to be uploaded.
3. Audio upload must be an explicit user action and is separate from metadata/job contracts.
4. Inference is provider-neutral. API consumers must not depend on a specific model, GPU vendor, or execution location.
5. Long-running transcription will be asynchronous and represented by a stable job ID.
6. API errors use stable machine-readable codes; human-readable messages may evolve.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health/live` | Process liveness |
| GET | `/health/ready` | Application readiness |
| GET | `/api/v1/meta` | API identity and capabilities |
| GET | `/api/v1/providers` | Provider capability discovery |
| GET | `/api/v1/me` | Return the verified caller identity |
| POST | `/api/v1/transcriptions` | Request contract validation; processing is deferred to W0.3 |

## Authentication

Protected endpoints require `Authorization: Bearer <Supabase access token>`. The API verifies the token signature using the project's asymmetric JWKS, then validates issuer, audience, expiry, and subject. Missing credentials return `AUTHENTICATION_REQUIRED`; invalid tokens return `INVALID_ACCESS_TOKEN`. If Supabase is not configured, a presented token receives `AUTHENTICATION_NOT_CONFIGURED`.

Do not use user-editable metadata claims for authorization. Do not expose a Supabase secret/service-role key to Android or web clients.

## Transcription request

```json
{
  "filename": "meeting.wav",
  "content_type": "audio/wav",
  "source": "web_upload",
  "language": "en",
  "model": "large-v3"
}
```

Allowed sources: `android_upload`, `web_upload`, `android_offline`.

## Job lifecycle

Future asynchronous jobs use these states:

`queued -> processing -> succeeded | failed | cancelled`

The job resource will include a stable `job_id`, timestamps, source, provider identity, and a machine-readable error code when applicable.

## Provider boundary

The provider interface exposes capability metadata independently of the API. Planned implementations:

- Android offline: runs inside the Android application; not a server-side provider.
- Local GPU: private workstation inference, introduced in a later milestone.
- Optional remote provider: only if explicitly configured and cost/privacy requirements permit it.

No concrete inference provider is registered yet.
