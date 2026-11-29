# Phase 3 — Conversational and Cross-Meeting Intelligence (V2)

Source of truth: `Meeting_Intelligence_Combined_Plan_v3.md`.

Target: 5–7 weeks; 75% cumulative planned Otter.ai feature-scope parity.

## Scope and sequencing

1. Per-meeting Q&A first.
2. Cross-meeting Q&A after retrieval permissions and evaluation are in place.
3. Evidence-linked answers with transcript citations and timestamp navigation.
4. Abstention when evidence is insufficient.
5. Saved answers/notes, reports from selected meetings, semantic search, hybrid lexical + vector retrieval, and multilingual retrieval.
6. Unanswered-question and cross-meeting contradiction detection.
7. Mandatory owner/tenant-scoped retrieval, evaluation harness, prompt versioning/output validation.
8. Interactive scheduler priority and optional opt-in cloud model only under the Phase 0 privacy/model-routing decision.

Real-time Q&A and asking while recording (P3-11/P3-12) remain Future and are not Phase 3 exit requirements.

## Release exit criteria

- Natural-language questions work over one meeting and permitted history.
- Answers cite the exact meeting and transcript/audio evidence.
- Retrieval respects owner, tenant and sharing boundaries; automated cross-user tests pass.
- Unsupported questions produce a clear abstention, not an invented answer.
- Evaluation measures correctness, citation precision, retrieval recall and latency.
- Saved answers/reports are private and deletable with their owning data.
- No production database migration, Edge Function, policy change or deployment is implied by branch commits.

## API implementation status

| Feature | Status |
|---|---|
| P3-01 per-meeting Q&A | Initial implementation |
| P3-02 cross-meeting Q&A | Initial lexical-search implementation; vector retrieval pending |
| P3-03 evidence citations | Implemented with exact-quote validation |
| P3-04 audio timestamp navigation | API returns citation timestamps; client integration in progress |
| P3-05 abstention | Implemented when citations are absent or invalid |
| P3-06 saved answers | Implemented: owner-scoped save/list/delete endpoints and additive RLS migration; migration applied to the dedicated Whisper test project only |
| P3-07 selected-meeting reports | Synchronous API endpoint scaffolded; persistence/UI pending |
| P3-08 semantic search | Pending |
| P3-09 hybrid lexical/vector retrieval | Pending |
| P3-10 multilingual semantic retrieval | Pending |
| P3-13 unanswered questions | Initial selected-meeting analysis endpoint implemented; quality evaluation pending |
| P3-14 contradiction detection | Initial selected-meeting analysis endpoint implemented; quality evaluation pending |
| P3-15 owner/tenant retrieval isolation | Owner-scoped API path; automated adversarial tests pending |
| P3-16 evaluation harness | Unit tests for evidence/citation/abstention; golden-set harness pending |
| P3-17 prompt versioning/output validation | Initial versioned prompt and exact-quote/citation validation implemented |
| P3-18 interactive scheduler priority | Pending; depends on P0-18 |
| P3-19 opt-in cloud model | Disabled; Phase 0 decision required |

The synchronous Q&A endpoints remain available for local development. The durable assistant job queue, owner-scoped status endpoint, SQL lease/retry functions, and local-worker processor are committed. Web, Android, and iOS clients now submit and poll `/assistant/jobs`; their final CI runs and client E2E checks remain release gates. The worker shares the existing local Ollama endpoint and round-robins assistant jobs with transcription and meeting-notes jobs. The `20261129070259_p3_assistant_jobs.sql` migration is applied to the dedicated Whisper test project only; its queue table has RLS enabled, no authenticated table grants, and service-role access. A transactional enqueue/claim/lease-renew/complete smoke test passed and was rolled back. The security advisor's RLS-without-policy notice is intentional for this service-role-only table. The vector extension is available but not installed; semantic/vector retrieval remains pending. A Vercel-hosted API cannot reach an Ollama process bound to the user's PC by default; do not expose the PC's Ollama port publicly.

The current cross-meeting retrieval is lexical, not semantic/vector. Phase 0 decisions on benchmark languages/embedding model and optional cloud-model routing remain open; cloud routing stays disabled. Do not call Phase 3 complete until all mandatory exit criteria pass.
