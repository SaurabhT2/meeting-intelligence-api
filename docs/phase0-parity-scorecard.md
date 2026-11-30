# Meeting Intelligence parity scorecard — Phase 0 baseline

**Baseline date:** 30 November 2026  
**Status:** Provisional; owner approval required  
**Method:** Capability score × capability weight; coverage and quality are tracked separately.

## Provisional weights and scores

| Capability | Weight | Score | Weighted points | Basis |
|---|---:|---:|---:|---|
| Capture | 15 | 0.50 | 7.50 | Android capture exists; multi-device and iOS validation remain open |
| Transcription | 15 | 0.50 | 7.50 | Local GPU path exists; multilingual quality and device limits need benchmarking |
| Summaries | 15 | 0.50 | 7.50 | Structured notes pipeline exists; broader schema/template quality remains |
| Search | 10 | 0.00 | 0.00 | Not yet available in the product baseline |
| AI chat | 15 | 0.00 | 0.00 | Not yet available in the product baseline |
| Briefings | 5 | 0.00 | 0.00 | Not yet available in the product baseline |
| Live assistance | 5 | 0.25 | 1.25 | Live transcript beta; retention and full end-to-end acceptance remain |
| Integrations | 10 | 0.00 | 0.00 | No external integrations in this baseline |
| Enterprise governance | 10 | 0.10 | 1.00 | Owner-scoped RLS foundation; no SSO, team roles or certifications |
| **Total** | **100** | — | **24.75** | **24.75% provisional weighted coverage** |

Calculation: sum(weight × score) / sum(weight) = 24.75 / 100 = **24.75%**.

## Scoring scale

- 0.00 — unavailable
- 0.25 — prototype or partial
- 0.50 — implemented with important gaps
- 0.75 — production-ready for a limited scope or platform
- 1.00 — production-ready and validated

## Guardrails

- This is a capability-coverage score, not an ASR/summary quality score, reliability score, security certification or release-readiness score.
- A feature is not scored as complete merely because code exists; integration and acceptance evidence are required.
- The score must be recalculated when the owner changes weights or when new acceptance evidence changes a capability score.
- The weights and starting scores are carried forward as a proposal from the combined product plan; they are not owner-approved.

## Owner decisions required

1. Approve or replace the nine capability weights.
2. Confirm whether the score should represent individual-user parity, small-team parity or a hybrid product direction.
3. Approve the provisional 24.75% baseline or provide revised starting scores.
