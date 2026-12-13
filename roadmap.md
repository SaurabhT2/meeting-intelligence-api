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

## 2. Platform-independent Meeting Capture Adapters

**Status:** Planned  
**Scope:** Build MI-owned, replaceable adapters for acquiring meeting media and metadata from native device capture and supported meeting platforms. Vexa is an optional reference/benchmark, not a required runtime dependency.

### Objectives

- **Canonical Capture Contract:** Define a versioned provider-neutral contract for meeting/session identity, participant identity and role (when available), media tracks, audio/video payload references, chat/events, timestamps, consent state, source/provider metadata, capture health, and evidence/provenance.
- **Adapter interface:** Define a common lifecycle and capability interface for provider discovery, availability/permission checks, session creation and joining, capture start/stop, event/media delivery, health reporting, interruption/reconnection, and graceful teardown.
- **Native adapters:** Bring existing Web, Android, and iOS capture paths under the canonical contract. Preserve their native recording strengths; do not regress current full-recording capture while adding chunked/live paths where supported.
- **Meeting-platform adapters:** Assess and implement Google Meet, Microsoft Teams, and Zoom as independent providers. Validate the officially supported acquisition path, permissions/consent requirements, media availability, participant attribution, rate limits, operational constraints, and cost separately for each platform. Add other providers only through the same adapter contract.
- **Capture control plane:** Keep session lifecycle, authorization/consent records, provider configuration, durable state, signed upload issuance, event validation, retries, and orchestration in the MI API/Vercel layer. Clients or capture workers may upload media directly to signed storage URLs where appropriate, but must not own workflow state.
- **Capture runtime:** Where a provider requires a meeting bot or isolated media process, run it as a separately managed capture workload behind the adapter. It must not become an intelligence orchestrator or move business workflow onto the user's Windows Local Agent.
- **Capture quality and observability:** Record media completeness, gaps/dropouts, timestamp continuity, capture latency, reconnects, participant-attribution confidence, duplicate/overlapping speech indicators, and final-recording integrity. Support deterministic replay of retained test fixtures where licensing and privacy allow.
- **Provider independence:** Normalize provider-specific events into the canonical contract while retaining raw provider metadata for audit/debugging. Expose adapter capabilities explicitly; never imply that a provider supplies per-participant audio, speaker identity, or live media when it does not.

### Implementation sequence

1. Specify and review the canonical Capture Contract, adapter interface, capability model, and provider error model.
2. Map current Web, Android, and iOS implementations to the contract; document gaps and preserve existing full-file capture.
3. Move live-session creation, chunk registration, status, and closure behind MI API endpoints. Retain signed direct-to-storage uploads when they are the most efficient secure path.
4. Establish a provider feasibility matrix for Meet, Teams, and Zoom based on official APIs/SDKs, permissions, media fidelity, participant identity, operational burden, and cost. Do not base a production dependency on undocumented endpoints or preview APIs.
5. Implement and validate one platform adapter at a time, starting with the platform whose supported media path and permission model are most viable.
6. Add cross-provider contract tests, simulated failure/reconnect tests, and real-meeting acceptance tests before enabling each adapter in production.

### Acceptance criteria

- Every adapter passes the same contract conformance suite for lifecycle, timestamps, event ordering, error handling, consent metadata, and teardown.
- Existing Web, Android, and iOS recording/upload flows continue to work; no regression in recording integrity or meeting finalisation.
- API owns durable session and capture workflow state; client-side direct database writes for live-session lifecycle are removed or explicitly justified as a temporary migration step.
- Each platform integration has documented and tested permission/consent behavior and clearly declared media/identity capabilities and limitations.
- Capture quality metrics and diagnostic evidence are available per session, with no unsupported claims of speaker attribution or media completeness.
- Provider outages, revoked permissions, bot disconnects, device interruptions, duplicate events, and partial uploads recover or fail visibly without corrupting canonical meeting state.
- Vexa is not required for MI operation; any reused code is individually reviewed for license, security, maintenance, and architectural fit.

**Dependencies / first implementation step:** Approve the canonical Capture Contract and adapter interface before adding another platform integration.

**Release gate:** A platform is supported only after contract conformance, permission/consent review, and end-to-end real-meeting acceptance pass. Roadmap inclusion does not imply that a platform's raw media API is available or approved.
