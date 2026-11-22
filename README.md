# Whisper Platform API

Shared backend for the Transcribe AI web application, Android client, private audio storage, and local GPU inference.

## Current milestone

W0.5 audio upload + local faster-whisper worker, and W0.6 transcript persistence + Android offline sync are implemented in this branch for review.

## Architecture

- One authenticated, versioned API shared by Android and web.
- Android phone-side offline transcription remains independent and supported.
- Explicit server transcription uses a short-lived signed upload URL to a private Supabase Storage bucket.
- A durable Supabase job queue feeds a leased worker.
- The worker runs faster-whisper locally on a private CUDA workstation.
- Final transcripts are persisted in owner-scoped meeting/transcript tables.
- Android offline transcripts sync as text with an idempotency key; the audio need not leave the phone.
- The GPU worker is not exposed as a public endpoint.

## Local API development

Requires Python 3.11 or newer.

```bash
python -m venv .venv
pip install -e ".[dev]"
$env:JOB_STORE_BACKEND="memory"
uvicorn app.main:app --reload
```

Provision the private audio bucket once with `python -m app.storage.setup` after setting the server environment. For a GPU worker, install `pip install -e ".[gpu]"` on the private CUDA machine. Configure the server-side Supabase URL and service-role key only in the API/worker environment. Never put that key in Android, browser code, or a `NEXT_PUBLIC_` variable.

## Checks

```bash
pytest
ruff check .
ruff format --check .
```

See [docs/api-contracts.md](docs/api-contracts.md) for endpoint details, upload flow, GPU configuration, and sync semantics.

## Infrastructure safety

The SQL migration is committed for review only. It has not been applied to a Supabase project. No bucket, database, credentials, or deployment has been provisioned or modified. Keep the bucket private and define retention/deletion before production use.
