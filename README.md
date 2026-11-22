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

## Local development

```bash
python -m venv .venv
pip install -e ".[dev]"
$env:JOB_STORE_BACKEND="memory"
uvicorn app.main:app --reload
```

For GPU ASR, install `pip install -e ".[gpu]"`. For optional speaker diarization, install `pip install -e ".[diarization]"` and configure a Hugging Face token with access to the selected pyannote model.

Configure a private OpenAI-compatible LLM endpoint for meeting notes. A local Ollama endpoint can be configured with `MEETING_NOTES_BASE_URL=http://127.0.0.1:11434/v1` and `MEETING_NOTES_MODEL=qwen2.5:7b-instruct`. The model must be installed in the local model server. The API does not install or download model weights automatically.

Never expose Supabase service-role keys, Hugging Face tokens, or LLM API keys to Android/browser clients. Keep the GPU and LLM endpoints on a private network.

## CORS

The current browser client sends Supabase access tokens explicitly in the `Authorization` header and does not rely on cross-site cookies. Preview may therefore use `CORS_ALLOWED_ORIGINS=*` with `allow_credentials=False`; the API still authenticates and authorizes every protected request using the Supabase bearer token. If cookie-based authentication is introduced, switch to exact allowed origins and enable credentials only for those origins.

## Worker

The GPU worker is a persistent process and must run separately from the Vercel API. It reuses the supplied local transcription utility under `src/`: `TranscriptionEngine`, `DeviceInfo`, CUDA/environment checks, supported-file validation, version reporting and persistent local logging. The queue adapter downloads audio from the private bucket, invokes that engine and persists the transcript/segments to Supabase. The local `output_writer` remains available for standalone local runs; cloud queue results are stored in Supabase rather than duplicated as workstation files. For a Windows PC, download and extract the Git-free `whisper-gpu-worker.zip` from the successful CI run and run the root-level launcher:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\start-worker.ps1
```

The launcher selects an installed Ubuntu WSL distribution, checks that the Windows NVIDIA driver exposes the GPU to WSL2, creates an isolated Linux virtual environment, installs the `[gpu]` extra (including CUDA 12 cuBLAS and cuDNN 9 runtime libraries), and runs a Supabase/CUDA preflight before starting the worker. The server-side Supabase key is requested once and stored with owner-only permissions under the WSL user's `~/.config/whisper-worker/worker.env`; it is never written to this repository or printed. Use a Supabase secret/service-role key, never a publishable/anon key.

On an RTX 3070, the launcher starts with `WHISPER_MODEL_SIZE=medium`, `WHISPER_DEVICE=cuda`, and `WHISPER_COMPUTE_TYPE=int8_float16`. The first run downloads the model. Keep the WSL terminal open while the worker is processing jobs; press Ctrl+C to stop it. The worker continuously polls the Supabase queue and renews its job lease while inference runs.

## Free-plan audio storage

The current Whisper Supabase organization is on the Free plan. Supabase Free projects have a 50 MB global upload-size ceiling; bucket limits cannot exceed that global ceiling. The backend default `AUDIO_MAX_SIZE_BYTES` is therefore 52,428,800 bytes (50 MiB). Increase it only after changing the project's plan and global Storage file-size limit.

The private `meeting-audio` bucket is provisioned through the Storage API by running `python -m app.storage.setup` with the server-side Supabase credentials configured. Do not insert or update rows directly in the `storage` schema.

## Checks

```bash
pytest
ruff check .
ruff format --check .
```

See [docs/api-contracts.md](docs/api-contracts.md) for API contracts, local model configuration, diarization, and notes generation.

## Infrastructure status

- Dedicated Supabase project `Whisper` is active in Mumbai.
- W0.2–W0.8 schema migrations and W1.0 least-privilege/index migrations are applied to Whisper.
- Private `meeting-audio` bucket is provisioned and verified.
- Backend API, CORS origins, service credentials, persistent GPU worker, local notes model, Vercel custom domain, and DNS still require configuration.
