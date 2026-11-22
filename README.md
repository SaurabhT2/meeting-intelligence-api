# Whisper Platform API

Shared backend for the Transcribe AI web application, Android client, and future local GPU inference provider.

## Status

W0.4 — durable Supabase job repository and leased worker orchestration.

## Principles

- One versioned API shared by Android and web clients.
- Phone-side offline transcription remains independent and supported.
- Audio is not uploaded unless the user explicitly initiates an upload.
- Inference providers are replaceable behind a stable interface.
- GPU inference is a future provider, not a dependency of the initial backend.
- No secrets or credentials are committed to source control.

## Local development

Requires Python 3.11 or newer.

```bash
python -m venv .venv
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
$env:JOB_STORE_BACKEND="memory"
uvicorn app.main:app --reload
```

The memory adapter is only for local development and is not durable across restarts. For the Supabase adapter, configure `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `JOB_STORE_BACKEND=supabase`. Keep the service-role key on the server only. The default is fail-closed (`JOB_STORE_BACKEND=disabled`).

Run a separate worker process with `python -m app.worker.runner`. The worker uses atomic database leases and retry backoff. A concrete audio-storage integration and inference provider are not included yet; the default processor fails jobs safely with a stable error code until those are configured.

API docs: http://127.0.0.1:8000/docs

## Checks

```bash
pytest
ruff check .
ruff format --check .
```

## API

- `GET /health/live` — process liveness.
- `GET /health/ready` — application readiness.
- `GET /api/v1/meta` — API version and supported capabilities.
- `GET /api/v1/providers` — configured inference provider capabilities.
- `POST /api/v1/transcriptions` — create an authenticated transcription job.
- `GET /api/v1/transcriptions/{job_id}` — retrieve an owned job.
- `POST /api/v1/transcriptions/{job_id}/cancel` — cancel a queued job.

See `docs/api-contracts.md` for the contract and environment details.
