# Whisper Platform API

Shared backend for Transcribe AI web and Android clients, private audio storage, local GPU inference, meeting notes, and optional speaker diarization.

## Milestones implemented in this branch

- W0.1–W0.4: API foundation, identity, durable transcription jobs and leased worker.
- W0.5: private audio upload and local faster-whisper inference.
- W0.6: persistent transcripts and idempotent Android offline sync.
- W0.7: structured meeting notes via a private OpenAI-compatible LLM endpoint.
- W0.8: optional pyannote speaker diarization and timestamp-to-speaker alignment.
- W0.9: bounded chunked meeting-notes generation for long recordings, preserving segment timestamps and speaker attribution.
- W1.2: explicit CORS allow-list for the browser client.
- P3: evidence-grounded per-meeting and cross-meeting Q&A, saved answers, and a durable local-inference assistant queue with owner-scoped polling.\n- P5: evidence-grounded specialist agents, cross-meeting My Actions, timezone-aware reminders, ICS export, signed webhooks, permission-scoped MCP, approval-gated workflow proposals, a leased internal-action worker and an automatically scheduled Supabase Edge worker. Provider-specific OAuth adapters and push delivery remain outstanding.

## Phase 6 — contextual and location intelligence (V2.3)

The API now exposes owner-scoped location preferences, per-meeting consent, start/end snapshots, venue labels, location search, explicit account/project association, location-aware briefings, a travel timeline, and independent export/deletion. Location is off by default; exact precision requires separate global and per-meeting consent. Approximate coordinates are rounded to three decimal places. Disabling global location revokes meeting consents. Location metadata remains separate from meeting audio, transcripts, notes and ledgers. See [docs/api-contracts.md](docs/api-contracts.md) for endpoints and the privacy contract.

## Local development

```bash
python -m venv .venv
pip install -e ".[dev]"
$env:JOB_STORE_BACKEND="memory"
uvicorn app.main:app --reload
```

For GPU ASR, install `pip install -e ".[gpu]"`. For optional speaker diarization, install `pip install -e ".[diarization]"` and configure a Hugging Face token with access to the selected pyannote model.

Meeting notes and Phase 3 assistant Q&A are generated asynchronously by the local PC worker. The API writes durable owner-scoped jobs to Supabase; the PC uses its local Ollama instance and saves results to the same shared database. Web, Android and iOS submit assistant jobs and poll the authenticated status endpoint. The hosted API does not call back into the PC and there is no silent cloud-model fallback.

The worker uses `MEETING_NOTES_BASE_URL`, `MEETING_NOTES_MODEL`, `MEETING_EMBEDDING_MODEL`, and `MEETING_ASSISTANT_OWNER_ID` from its private local configuration. Set the owner ID to the intended development/test account; the assistant worker claims only that account's jobs. The Windows launcher configures the local WSL-to-Windows Ollama relay automatically. The default generation model is `qwen2.5:7b`; the default embedding model is `nomic-embed-text`. Both must be installed in Ollama. No Cloudflare tunnel or public Ollama endpoint is required.

Never expose Supabase service-role keys or Hugging Face tokens to Android/browser clients. The worker keeps the Supabase server-side key in its private local configuration.

## CORS

The current browser client sends Supabase access tokens explicitly in the `Authorization` header and does not rely on cross-site cookies. Preview may therefore use `CORS_ALLOWED_ORIGINS=*` with `allow_credentials=False`; the API still authenticates and authorizes every protected request using the Supabase bearer token. If cookie-based authentication is introduced, switch to exact allowed origins and enable credentials only for those origins.

## Local Agent task broker

The Windows Local Agent no longer receives a Supabase service-role key. It authenticates to `/api/v1/local-worker` with `X-Local-Agent-Token`. The API owns task claiming, leases, retries, signed audio-download URLs, result persistence and worker status. The agent performs only local Faster-Whisper and optional pyannote inference. Configure the same high-entropy `LOCAL_AGENT_TOKEN` in the API environment and the agent private `worker.env`; do not commit or share it. The API must be deployed before switching the PC agent to this broker. No cloud inference is used as a fallback.

## Worker

The Windows PC runs one persistent local agent for transcription, meeting-notes generation, and assistant Q&A. It reuses the transcription engine under `src/`, downloads audio from the private bucket, and persists transcripts to Supabase. It polls the durable `meeting_notes_jobs` and `meeting_assistant_jobs` queues, calls Ollama locally, and writes completed results to Supabase. A round-robin scheduler processes one inference job at a time to avoid competing for the RTX 3070.

For a Windows PC, download the `meeting-workspace-local-agent` artifact from the successful GitHub Actions run, extract the ZIP, and run one command from the extracted folder:

```powershell
.\Start-MeetingWorkspace.ps1
```

The launcher checks that Ollama and `qwen2.5:7b` are available, selects an installed Ubuntu WSL distribution, checks that the Windows NVIDIA driver exposes the GPU to WSL2, and starts a private Windows-to-WSL relay bound only to the WSL host-gateway interface. Ollama itself remains on Windows localhost; no public tunnel or Cloudflare account is used. The launcher then creates an isolated Linux virtual environment, installs the `[gpu]` extra (including CUDA 12 cuBLAS and cuDNN 9 runtime libraries), and runs CUDA, Supabase and Ollama preflight checks.

The Supabase server-side key is requested once and stored with owner-only permissions under the WSL user's `~/.config/whisper-worker/worker.env`; it is never written to this repository or printed. Use a Supabase secret/service-role key, never a publishable/anon key.

On an RTX 3070, the worker starts with `WHISPER_MODEL_SIZE=medium`, `WHISPER_DEVICE=cuda`, and `WHISPER_COMPUTE_TYPE=int8_float16`. The first run downloads the Whisper model. Keep the single PowerShell window open while your PC processes jobs; press Ctrl+C to stop the local agent. If the PC is off, server jobs remain queued until the agent starts again.

## Free-plan audio storage

The current Whisper Supabase organization is on the Free plan. Supabase Free projects have a 50 MB global upload-size ceiling; bucket limits cannot exceed that global ceiling. The backend default `AUDIO_MAX_SIZE_BYTES` is therefore 52,428,800 bytes (50 MiB). Increase it only after changing the project's plan and global Storage file-size limit.

The private `meeting-audio` bucket is provisioned through the Storage API by running `python -m app.storage.setup` with the server-side Supabase credentials configured. Do not insert or update rows directly in the `storage` schema.

## Checks

```bash
pytest
ruff check .
ruff format --check .
```

See [docs/api-contracts.md](docs/api-contracts.md) for API contracts, local model configuration, diarization, and notes generation.\nSee [docs/phase5-workflow-control-plane.md](docs/phase5-workflow-control-plane.md) for the initial workflow control-plane contract and [docs/phase5-implementation.md](docs/phase5-implementation.md) for current Phase 5 scope and release gates.

## Infrastructure status

- Dedicated Supabase project `Whisper` is active in Mumbai.
- W0.2–W0.8 schema migrations and W1.0 least-privilege/index migrations are applied to Whisper.
- Private `meeting-audio` bucket is provisioned and verified.
- Phase 3 assistant queue migration is applied to the Whisper test project only; production migration remains unapproved and unapplied.
- The Git-free Windows GPU worker artifact is packaged by successful pushes to `main` (and the supported feature branches) as the `meeting-workspace-local-agent` Actions artifact. Use the artifact from the latest successful main CI run so the local worker matches the current API code.


**Security boundary:** the Phase 3 local GPU worker is currently a controlled development/test component. It requires a trusted Supabase service-role credential and is pinned to one configured `MEETING_ASSISTANT_OWNER_ID` to prevent accidental cross-account job processing. Never embed or distribute the service-role key in Android, iOS, Web clients, or to end users. Production requires a hosted worker or per-user worker authentication before customer-operated local GPU workers can be supported.
