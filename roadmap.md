# Meeting Intelligence Roadmap

## 1. Continuous Meeting Intelligence V1 — 30/5/15 orchestration

**Status:** Planned  
**Scope:** Extend the existing API-owned meeting workflow to support continuous intelligence during an active meeting, without introducing another worker, queue, or orchestration engine.

### Objectives

- **30-second capture and transcription:** Ensure supported clients produce and submit audio chunks on the intended cadence; persist transcript segments and advance a durable transcript watermark after successful transcription.
- **5-minute incremental intelligence:** Process only newly available transcript evidence to extract discussion points, decisions, commitments, owners, risks, open questions, opportunities, and stakeholder positions. Persist versioned intelligence updates.
- **15-minute reconciliation:** Reconcile accumulated intelligence against the latest transcript evidence; deduplicate updates, detect contradictions, and track changed or superseded decisions and commitments.
- **Meeting finalisation:** Drain outstanding transcription and intelligence work, run final extraction and reconciliation, and publish the canonical meeting artifact.

### Implementation principles

- The API/Vercel layer owns scheduling, orchestration, workflow state, validation, and persistence.
- The Windows Local Agent performs inference only: Whisper for transcription and Ollama for local LLM inference.
- Supabase holds durable transcript, watermark, job, and workflow state.
- Reuse the existing live-chunk pipeline, inference broker, durable workflow executor, canonical intelligence schema, evidence grounding, and commitment ledger.
- Use idempotent jobs, transcript watermarks, versioned snapshots, leases, retries, and recovery to prevent duplicate or out-of-order processing.
- Keep inference provider-independent; do not introduce silent cloud fallback or require paid GPU infrastructure.

### Acceptance criteria

- A real supported-device recording produces successive transcript chunks at approximately 30-second intervals, with correctly ordered and timestamped persisted text.
- New transcript evidence triggers incremental intelligence at the five-minute cadence without reprocessing already-consumed evidence.
- Reconciliation runs at the fifteen-minute cadence and correctly handles duplicates, contradictions, changed commitments, and superseded decisions.
- Meeting end safely drains pending work and produces a final evidence-grounded artifact.
- End-to-end tests cover delayed or failed inference, Local Agent disconnection/recovery, duplicate scheduler invocations, overlapping jobs, and meetings ending during inference.
- Validate the complete flow on Android, iOS, API, Supabase, and the Local Agent before release sign-off.

**Dependencies / first implementation step:** Define and persist the transcript watermark and successful-transcription event contract. Both incremental extraction and periodic reconciliation depend on this contract.

**Release gate:** This roadmap item is not complete until real-device 30-second capture and the full 30/5/15 end-to-end acceptance criteria pass.
