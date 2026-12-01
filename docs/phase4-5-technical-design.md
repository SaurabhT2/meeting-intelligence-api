# Phase 4–5 Technical Design

Branch: `feature/phase4-5-executive-memory-agents`

Source of truth: `Meeting_Intelligence_Combined_Plan_v3.md` (Phase 4 and Phase 5).

## Implementation principles

1. Phase 4 establishes durable, user-correctable, evidence-backed memory. Phase 5 consumes that memory; agents do not create a parallel source of truth.
2. Preserve the existing Supabase Auth identity, owner-scoped data model, FastAPI bearer-token verification, service-role-only worker queues, and local GPU inference architecture.
3. No service-role key, worker credential, model credential, or unrestricted MCP/API token may enter Android, iOS, or browser builds.
4. No external action is executed without the applicable explicit approval. Drafting and proposing are distinct from sending or mutating external systems.
5. No production migration, Supabase project mutation, Vercel deployment, or external integration activation is implied by branch commits.
6. Do not implement persistent speaker voiceprints in the default path. P4-26 remains a separately gated opt-in feature requiring per-person consent, deletion controls, and legal review.

## Existing foundation inspected

- `meetings` and `transcripts` are owner-scoped and linked by composite owner foreign keys.
- `meeting_artifacts` stores meeting-level structured outputs.
- `action_items` already supports owner, meeting, assignee, due date, status, evidence timestamp, and carry-forward reference.
- Phase 3 has owner-scoped assistant answers and a durable service-role-only assistant job queue.
- The local worker processes assistant jobs using the existing local inference setup.
- Existing RLS and source-meeting deletion triggers must be extended so derived memory and queued actions do not outlive their source data.
- Current Phase 3 status explicitly identifies unverified API tests, cross-account adversarial tests, local GPU E2E, and mobile/browser E2E as open release gates. Phase 3 is not declared release-complete.

## Phase 4 — Executive memory and business intelligence

### Domain model

Use normalized, owner-scoped records rather than a single opaque memory blob:

- **Memory entities:** people, accounts/customers, projects, and personal executive topics. Each entity has a type, canonical name, aliases, lifecycle state, and user-editable attributes.
- **Entity relationships:** typed edges between entities, with provenance and validity timestamps. Keep this as an application-level relationship graph backed by relational tables initially; do not add a graph database.
- **Interaction timeline:** source meeting, linked entities, interaction date, participants, and a concise evidence-backed interaction summary.
- **Memory observations:** extracted facts/preferences/context with source meeting, transcript and segment/time provenance where available, extraction model/prompt version, confidence, and review state. AI inference is a suggestion, not a confirmed fact.
- **Decision ledger:** decision statement, rationale, owner, approval state, lifecycle (proposed/confirmed/implemented), source evidence, and supersession/reversal links. Preserve history; never overwrite a prior decision.
- **Commitment ledger:** link to the existing `action_items` foundation where practical. Add recipient, explicit confirmation state, status history, carry-forward lineage, and closure evidence without silently marking work complete.
- **Briefings and priorities:** generated daily/weekly, account, project, and meeting-preparation views should be derived from the ledgers and source records, with source links and generated-at timestamps.
- **Governance:** correction, rejection, export, and deletion APIs; source deletion cascades to dependent derived records; personal memory remains private and separate from any future shared workspace.

### Access and provenance

- Initial Phase 4 scope is personal, owner-private memory. Do not invent tenant or organisation sharing semantics that the current schema does not yet implement.
- Every record has an owner and is checked against the authenticated subject.
- References to meetings/transcripts must validate ownership in the same transaction; use composite foreign keys where supported.
- Every extracted decision, commitment, and memory observation must retain source meeting and evidence location. If speaker attribution or timestamps are unavailable, represent that as unavailable rather than guessing.
- Users can confirm, correct, reject, or delete extracted records. Confirmed user edits take precedence over later model suggestions.
- Build adversarial cross-account tests before enabling cross-meeting executive memory endpoints.

### Phase 4 implementation order

1. Migration and repository layer for memory entities, aliases, relationships, observations, and interaction timeline.
2. Provenance/evidence model and extraction pipeline from completed meeting artifacts/transcripts.
3. Decision ledger with append-only lifecycle events, revision and reversal history.
4. Commitment ledger integration with existing `action_items`, confirmation and closure verification.
5. Historical context retrieval with owner filters and evidence citations.
6. User review/correction and privacy controls.
7. Pending decision dashboard, daily/weekly and account/project briefings, meeting preparation, priority and risk views.
8. Automated retention/deletion, export, security and quality evaluation.

## Phase 5 — Agents and workflow execution

### Runtime

Use one bounded agent/workflow runtime over the Phase 4 domain services, not independent agents with direct database or unrestricted network access.

- Agent roles: Meeting, Executive, Account, Project, Decision, Commitment, Follow-up, Briefing, Research, Workflow, and Escalation.
- Each agent has a typed input/output contract, allowed tools, owner context, evidence requirements, timeout/retry budget, and audit identity.
- Deterministic workflows are the first implementation. LLM-based planning is added only where it improves a bounded task.
- Agent outputs are proposals or drafts by default. Tool execution is mediated by a policy/approval service.
- Approval records bind the exact action payload, target, scope, and expiry; changing the payload invalidates approval.
- Consequential actions require explicit user approval. No silent email sending, calendar changes, CRM writes, or task mutations.
- Every run records trigger, inputs, evidence references, model/prompt version, tool calls, approvals, result, errors, and rollback/compensation status.
- Idempotency keys and bounded retries prevent duplicate external side effects.
- Use a durable queue pattern aligned with the existing assistant job queue, but keep agent jobs and external action execution separately permissioned.
- External connector credentials remain server-side and least-privilege. Start with user-initiated export/share and a webhook before broad integrations.
- MCP exposure is permission-scoped and read-only by default; write tools require the same approval gateway.

### Phase 5 implementation order

1. Agent/workflow contracts, run state machine, policy engine, audit trail, idempotency and approval records.
2. Deterministic cross-meeting action aggregation and commitment carry-forward with user review.
3. Reminder and notification scheduling; preserve existing local reminders and add push only after platform permission design.
4. Calendar integration with read-only availability/context first.
5. Email integration with draft creation first; sending requires explicit approval.
6. Task/project integration, then one CRM integration with explicit field mapping.
7. Approved follow-up execution, webhook/API and permission-scoped MCP server.
8. Failure recovery, retries, compensation/rollback, audit UI and end-to-end security tests.

## Cross-platform responsibility

- **API:** source of truth for domain rules, persistence, retrieval, approvals, agent runtime, audit and integrations.
- **Web:** richest initial review surface for memory entities, relationship views, decision/commitment ledgers, briefings, agent runs and approvals.
- **Android/iOS:** compact memory/ledger views, meeting preparation, action review, reminders, and approval/rejection flows. Do not duplicate business logic in clients.
- All clients use versioned API contracts and the same authenticated owner context.

## Release gates

### Phase 4
- Provenance on every decision and commitment.
- Correction/rejection supported and preserved through later extraction runs.
- Decision revision/supersession preserves history.
- Commitment carry-forward is reviewable; closure requires evidence or explicit user confirmation.
- Meeting preparation can retrieve prior context and open commitments with citations.
- Personal memory cannot leak into another user or future shared workspace.
- Export and deletion tests prove derived records are handled correctly.

### Phase 5
- Agents only access tools granted to their role and user.
- Approval binds the exact external action payload.
- No external side effect occurs before approval where required.
- Every action is auditable and has idempotent retry/failure handling.
- Users can inspect what happened, why, and the supporting evidence.
- Automated cross-account, permission, replay, and failure-recovery tests pass.

## Explicit non-goals for this branch

- Persistent voiceprints or speaker identity recognition.
- Unconsented ambient recording or location intelligence.
- Automatic email sending or external record mutation without approval.
- Production Supabase changes or production deployment.
- Cloud LLM routing by default; retain the local-first processing decision and existing BYOK/privacy controls.
