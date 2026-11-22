# API contracts

Base prefix: `/api/v1`

## Design rules

1. Android and web clients use the same versioned backend contract.
2. Android offline transcription remains client-side and can sync without uploading audio.
3. Audio upload is an explicit user action and uses a short-lived signed URL to a private bucket.
4. Inference is provider-neutral; the first local server provider is faster-whisper on a CUDA workstation.
5. Long-running transcription is asynchronous and represented by a stable job ID.
6. Transcripts are persisted independently from job execution state.
7. API errors use stable machine-readable codes.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health/live` | Process liveness |
| GET | `/health/ready` | Application readiness |
| GET | `/api/v1/meta` | API identity and capabilities |
| GET | `/api/v1/providers` | Provider capability discovery |
| GET | `/api/v1/me` | Verified caller identity |
| POST | `/api/v1/transcriptions/upload` | Create job and signed audio-upload URL |
| POST | `/api/v1/transcriptions/{job_id}/complete-upload` | Verify object exists and enqueue job |
| GET | `/api/v1/transcriptions/{job_id}` | Read an owner-scoped job |
| POST | `/api/v1/transcriptions/{job_id}/cancel` | Cancel upload-pending or queued job |
| POST | `/api/v1/meetings/sync` | Idempotently sync an Android offline transcript |
| GET | `/api/v1/meetings/{meeting_id}` | Read an owner-scoped meeting and latest transcript |

## Authentication

All transcription and meeting endpoints require `Authorization: Bearer <Supabase access token>`. The API verifies the token signature using the project's asymmetric JWKS, then validates issuer, audience, expiry, and subject. Never expose the Supabase service-role key to Android or browser clients.

## Server transcription upload flow

1. Client calls `POST /api/v1/transcriptions/upload` with filename, content type, source (`android_upload` or `web_upload`), optional language/model, and optional `Idempotency-Key`.
2. API creates an `upload_pending` job and returns `job`, `upload_url`, `upload_token`, and `object_path`.
3. Client uploads the binary directly to the returned signed URL using HTTP PUT. Audio does not transit the API process.
4. Client calls `POST /api/v1/transcriptions/{job_id}/complete-upload`. The API verifies that the private Storage object exists and changes the job to `queued`.
5. Worker claims the job using the database lease, downloads the private object, and runs faster-whisper.
6. The worker atomically creates the meeting and final transcript, then marks the job succeeded. Job completion is lease-checked inside a database function.

Provision the private bucket through the Storage API with `python -m app.storage.setup` after setting the server environment. The setup command enforces a 500 MB per-object cap and the supported audio MIME types without writing directly to the Storage schema. Signed upload URLs are valid for two hours. Configure bucket retention/deletion policy before production use. Do not make the bucket public.

## GPU worker

Install the optional dependency set on the private GPU worker:

```bash
pip install -e ".[gpu]"
```

Default model settings are `WHISPER_MODEL_SIZE=medium`, `WHISPER_DEVICE=cuda`, and `WHISPER_COMPUTE_TYPE=int8_float16`. This is a conservative starting point for an RTX 3070-class 8 GB GPU; validate memory and throughput with representative recordings. A future RTX 5090 can use a larger model by configuration. Keep the worker private; it needs outbound access to Supabase Storage and the database REST API. The API does not expose the GPU endpoint publicly.

The worker is a separate process:

```bash
python -m app.worker.runner
```

It requires `SUPABASE_URL`, server-only `SUPABASE_SERVICE_ROLE_KEY`, and the migration applied to the dedicated Whisper Supabase project. It does not start with a placeholder inference implementation.

## Android offline transcript sync

The Android app can continue transcribing locally. It sends the final transcript (not the audio) to `POST /api/v1/meetings/sync` with:

- `client_event_id`: stable UUID generated once per local sync event and reused for retries.
- `device_id`: app-generated device identifier.
- `title`, `started_at`, `ended_at`.
- `transcript`, optional `language` and `model`.

The server uses a database RPC and unique `(owner_id, client_event_id)` ledger to make retries idempotent. A repeated event returns the original meeting and transcript IDs with `replayed=true`. The offline audio remains on the phone unless the user separately chooses to upload it.

## Persistence and ownership

Meetings, transcripts, and sync events are stored in the existing owner-scoped tables. The service-role key is server-side only; all API reads filter by the verified owner ID. The migration adds an atomic worker completion RPC and an idempotent offline sync RPC. RLS remains enabled. The migration is committed for review and has not been applied to any Supabase project.

## Configuration

- `JOB_STORE_BACKEND=disabled` (default): fail closed.
- `JOB_STORE_BACKEND=memory`: process-local development/test adapter only.
- `JOB_STORE_BACKEND=supabase`: durable PostgREST repository.
- `AUDIO_STORAGE_BUCKET=meeting-audio`
- `AUDIO_MAX_SIZE_BYTES=524288000`
- `WHISPER_MODEL_SIZE=medium`
- `WHISPER_DEVICE=cuda`
- `WHISPER_COMPUTE_TYPE=int8_float16`

The migration adds the upload-pending lifecycle and worker/sync RPCs. The private bucket is provisioned separately through the Storage API. The migration is committed for review only and has not been applied. No Supabase project, credentials, or deployment have been provisioned or changed.
