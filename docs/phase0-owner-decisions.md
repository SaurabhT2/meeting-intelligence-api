# Phase 0 owner decisions — approved baseline

**Status:** Approved by product owner on 30 November 2026  
**Applies to:** Meeting Intelligence Phases 0–6; implementation remains subject to feature acceptance gates.

| Decision | Approved direction | Implementation guardrail |
|---|---|---|
| Target user and product direction | Self-hosted / small-team first; keep architecture portable for hosted commercialization later | Avoid paid hosted inference or provider lock-in during foundation closure |
| Live transcription release status | Ship as a clearly labelled beta only after capture-to-final-transcript acceptance passes | Do not call it release-ready before device, retention and E2E gates pass |
| Templates | Curated built-in templates first; user-created templates after the foundation is stable | Defer custom-template complexity |
| Cloud model / hard Q&A | Disabled by default; enable only through explicit user opt-in and clear transcript-data disclosure; no silent fallback | No external transcript processing without explicit opt-in |
| Benchmark languages | English, Hindi, Marathi and Hinglish for the first golden set | Add languages only through a deliberate scope decision |
| iOS parity | Required for every Phase 0 capability that is technically applicable; document Android-only capabilities explicitly | No silent cross-platform gaps |
| API hosting | Use the existing Supabase test-data project for database integration; use a local/non-Vercel API for Phase 0 testing; select a production host later | Vercel Git integration, deployments and previews remain disabled; no production endpoint is approved |
| Recording consent / biometrics | Explicit recording consent in each capture mode; do not create voiceprints or persistent speaker identity profiles before legal review | No voiceprint implementation before legal review |
| Crash telemetry | Local-only crash/recovery markers and sanitized diagnostics in Phase 0; no third-party crash SDK or audio/transcript payloads until a provider and disclosure are explicitly approved | Preserve zero-cost operation and meeting-content privacy |
| Live chunk retention | Require a durable final-transcript marker, closed session and all chunks terminal; then retain chunk audio for 24 hours. Orphan objects: 24 hours | Cleanup remains disabled until the final-transcript marker is implemented and acceptance passes |
| Scorecard | Use the provisional weights in `phase0-parity-scorecard.md` | Treat it as a capability baseline, not a release-quality score |

## Approval record

All 11 decisions above were explicitly approved by the product owner on 30 November 2026. Approval establishes product direction; it does not waive implementation, security, privacy, test or release acceptance criteria.

## Operational constraints

- No Vercel deployments or preview deployments.
- No paid infrastructure or provider activation without separate explicit approval.
- Cloud inference remains disabled by default.
- Live-audio deletion remains disabled until the final-transcript marker and retention acceptance gate are satisfied.
- No production API endpoint is selected.
- Do not describe the product as release-ready until the mandatory completion rule in the master tracker is met.
