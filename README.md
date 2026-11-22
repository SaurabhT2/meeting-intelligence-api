# Whisper Platform API

Shared backend for Transcribe AI web and Android clients, private audio storage, local GPU inference, meeting notes, and optional speaker diarization.

## Milestones implemented in this branch

- W0.1–W0.4: API foundation, identity, durable transcription jobs and leased worker.
- W0.5: private audio upload and local faster-whisper inference.
- W0.6: persistent transcripts and idempotent Android offline sync.
- W0.7: structured meeting notes via a private OpenAI-compatible LLM endpoint.
- W0.8: optional pyannote speaker diarization and timestamp-to-speaker alignment.
- W0.9: bounded chunked meeting-notes generation for long recordings, preserving segment timestamps and speaker attribution.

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

## Checks

```bash
pytest
ruff check .
ruff format --check .
```

See [docs/api-contracts.md](docs/api-contracts.md) for API contracts, local model configuration, diarization, and notes generation.

## Infrastructure safety

The SQL migration is committed for review only. It has not been applied to a Supabase project. No bucket, database, credentials, model server, or deployment has been provisioned or modified.
