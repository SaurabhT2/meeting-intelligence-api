# Phase 0 owner decisions — proposed defaults

**Status:** Awaiting owner approval. These are proposals, not recorded product decisions.

| Decision | Recommended default | Why / implementation consequence |
|---|---|---|
| Target user and product direction | Self-hosted / small-team first; keep the architecture portable for hosted commercialization later | Matches the current owner-controlled GPU worker and avoids committing to paid hosted inference or a hosting provider |
| Live transcription release status | Ship as a clearly labelled beta after capture-to-final-transcript acceptance passes | Live chunk processing exists, but retention and device coverage are not yet release-validated |
| Templates | Curated built-in templates first; user-created templates after the foundation is stable | Reduces schema/versioning and support complexity during Phase 0 |
| Cloud model / hard Q&A | Disabled by default; enable only through explicit user opt-in and clear transcript-data disclosure; no silent fallback | Keeps local-first behavior and avoids unexpected external transcript processing |
| Benchmark languages | English, Hindi, Marathi and Hinglish for the first golden set | Covers the initial multilingual product intent; add further languages only after owner confirmation |
| iOS parity | Required for every Phase 0 capability that is technically applicable; document Android-only capabilities explicitly | Prevents an untracked platform gap while recognizing hardware-specific features |
| API hosting | Use the existing Supabase test-data project for database integration; use a local/non-Vercel API for Phase 0 testing; select a production host later | Vercel Git integration/deployments remain disabled; no replacement production endpoint has been approved |
| Recording consent / biometrics | Explicit recording consent in each capture mode; do not create voiceprints or persistent speaker identity profiles before legal review | Limits privacy and legal exposure |
| Crash telemetry | Local-only crash/recovery markers and sanitized diagnostics in Phase 0; no third-party crash SDK or audio/transcript payloads until a provider and disclosure are explicitly approved | Preserves zero-cost operation and avoids sending meeting content to an external telemetry service |
| Live chunk retention | Require a durable final-transcript marker, closed session and all chunks terminal; then retain chunk audio for 24 hours. Orphan objects: 24 hours | Safer against deleting audio before the full transcript is persisted. The cleanup worker remains disabled until the marker is implemented and this policy is approved |
| Scorecard | Use the provisional weights in phase0-parity-scorecard.md until the owner approves replacements | Provides a measurable starting baseline without treating it as a release score |

## Approval rule

Until these choices are approved, keep cloud inference and live-audio retention disabled, do not configure a production API endpoint, and do not describe the product as release-ready.
