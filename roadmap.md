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

## 3. Product-wide Governance, Data Lifecycle and Integration Completion

**Status:** Planned  
**Scope:** Close product-level capability gaps that affect Web, Android, iOS, and the API. These are shared product limitations, not Android-only parity defects. The API remains the source of truth for policy, authorization, persistence, audit history, and execution state; every client must expose the same supported capabilities and accurately disclose unavailable controls.

### Objectives

- **Account-wide data portability and deletion:** Provide an authenticated, owner-scoped export of all user-controlled Meeting Intelligence data, with a documented inventory of included and excluded data. Implement account-wide deletion with explicit confirmation, clear treatment of recordings, transcripts, derived intelligence, embeddings, integrations, and audit/legal-retention records, plus a durable deletion status and completion evidence. Do not silently delete records that must be retained for legal or security reasons; make exclusions and retention basis explicit.
- **Configurable retention policy:** Define owner-approved retention controls for audio, transcripts, embeddings, derived meeting intelligence, and Executive Memory. Support policy validation, effective dates, scheduled cleanup, deletion retries, and auditable completion. Preserve required legal/security records under separately documented retention rules. The existing Executive Memory retention policy is not a substitute for independent audio, transcript, and embedding controls.
- **Participant consent kit:** Deliver an in-product consent workflow covering participant notice, recording purpose, applicable capture modes, consent state and timestamp, withdrawal, meeting-level enforcement, and evidence/audit records. Define behavior when consent is absent, declined, or withdrawn, including stop/pause handling and treatment of already captured media. Complete legal and privacy review before production enablement.
- **External provider execution:** Complete provider-specific OAuth, credential lifecycle, permission minimization, connection health, approval-bound execution, retries, idempotency, audit history, and end-to-end acceptance for supported calendar, email, task, and CRM workflows. Provider directory presence or OAuth connection alone must never be represented as proof that an action can be executed. Clearly declare each provider's supported capabilities and limitations.
- **Push notification delivery:** Complete provider-backed push registration and delivery for supported platforms, including Android FCM and iOS APNs, with permission handling, token refresh/revocation, delivery status, retry/backoff, deep-link routing, and user preferences. Keep in-app notifications functional independently; never show push as enabled when platform credentials or delivery infrastructure are absent.
- **Cross-client policy and capability consistency:** Expose canonical API capability and policy state so Web, Android, and iOS render consistent settings, warnings, and unavailable states. Do not implement independent client-side retention, deletion, consent, or provider-execution policy.

### Implementation sequence

1. Define the shared data inventory, retention classes, deletion semantics, legal/security exclusions, and participant-consent requirements with explicit product and legal owners.
2. Design API contracts and durable state machines for account export/deletion, retention policies and cleanup, consent lifecycle, provider execution, and push delivery.
3. Implement backend controls and automated authorization, isolation, audit, retry, idempotency, and failure-recovery tests before wiring client interfaces.
4. Implement Web, Android, and iOS experiences against the same API contracts, preserving explicit unavailable states until the relevant backend and provider acceptance gates pass.
5. Validate each capability across all clients using the same account and test data; verify that policy changes and lifecycle outcomes remain consistent.
6. Publish operational runbooks, user-facing explanations, support diagnostics, and production rollback/recovery procedures.

### Acceptance criteria

- A user can export an authenticated, complete inventory of their eligible MI data, verify the export manifest, and understand any excluded records and why they are excluded.
- Account-wide deletion is owner-isolated, explicitly confirmed, idempotent, observable to completion, and evidenced across every eligible data store and derived-data class; required retained records are disclosed and handled according to approved policy.
- Audio, transcript, embedding, and derived-data retention can be configured according to the approved policy and is enforced by scheduled, retryable, auditable cleanup.
- Participant consent is captured and enforced before applicable recording/capture; withdrawal and non-consent produce the defined safe behavior and auditable state transitions.
- Every enabled external provider workflow completes an end-to-end test covering authorization, approval, execution, failure/retry, idempotency, and audit evidence. Unsupported actions remain unavailable and accurately described.
- Push registration, permission changes, token lifecycle, delivery, retries, deep links, and revocation pass platform-specific acceptance for Android and iOS; in-app notification behavior does not depend on push.
- Web, Android, and iOS expose the same backend-owned policy and capability state, including unavailable and partially configured states.
- Automated tests verify cross-user isolation, deletion/retention boundaries, consent enforcement, provider authorization boundaries, and notification ownership.
- No capability is marked production-complete solely because its UI or API endpoint exists; release requires end-to-end acceptance and operational readiness.

**Dependencies / first implementation step:** Approve the cross-product data inventory and lifecycle policy (including legal/security retention exceptions), then define the API contracts and acceptance fixtures. This decision is foundational to export, deletion, retention, and consent implementation.

**Release gate:** Treat each objective as independently releasable only after its backend contract, security/privacy review, cross-client behavior, and end-to-end acceptance pass. Until then, all clients must disclose the limitation consistently.
