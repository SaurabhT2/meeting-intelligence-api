# Displaced scenario ownership reconciliation

Audit date: 2026-12-27

## Guardrails
- This is a proposed ownership matrix only. It does not modify the canonical feature register or `trackers/test-traceability.csv`.
- Preserve all 590 existing scenario rows and their unique `case_id` values.
- A destination feature is not evidence that its implementation or acceptance gate has passed.
- Keep CI, non-production database, device, real-provider, production and human-sign-off evidence distinct.
- PR #137 remains a draft/unmerged test-only change. Its tests are not current-main evidence.

## Proposed scenario destinations

| Existing case ID | Current scenario | Proposed canonical owner | Confidence | Rationale / remaining work |
|---|---|---|---|---|
| AND-P5-14-001 | Agent requests out-of-scope tool | UNRESOLVED — no exact canonical owner identified | Low | This tests tool-level authorization, not Email integration. P5-22 currently governs approval/audit/rollback but no explicit per-tool authorization matrix was found in current API agent/workflow routes. Do not force-map it; decide whether P5-22 scope is expanded or a dedicated authorization feature is added. |
| AND-P5-14-101 | Agent requests write scope when granted read-only | UNRESOLVED — no exact canonical owner identified | Low | This tests tool-level least privilege. Neither Email integration (P5-14) nor current approval/audit/rollback implementation (P5-22) establishes the required read-vs-write permission model. Product owner must decide whether to add that scope to P5-22 or create a distinct authorization feature. |
| AND-P5-20-001 | Change approval policy | P5-22 — Approval, audit and rollback | High | Approval-policy lifecycle/versioning is part of approval governance. The current scenario is not a webhook delivery test; P5-20 remains owner of webhook/external API transport scenarios. |
| AND-P5-20-101 | Approval was created under old policy version | P5-22 — Approval, audit and rollback | High | This verifies immutable approval binding to policy version and stale-approval handling. It belongs with approval governance. No matching main-branch test is currently recorded. |
| AND-P5-21-001 | Exhaust agent quota | UNRESOLVED — no exact canonical feature owner identified | Low | MCP server protocol ownership does not itself imply agent-quota enforcement. P5-10 workflow/escalation agents may be adjacent, but the canonical register has no explicit quota feature. Keep unassigned pending product ownership decision; do not map merely because the scenario sits under P5-21. |
| AND-P6-08-001 | Delete location history | P6-10 — Export and delete location metadata independently | High | The operation is location-data deletion, not location-aware briefing/conference mode. Existing main acceptance covers owner-scoped delete-all and preservation of source meetings. |
| AND-P6-08-101 | Delete one contextual record | P6-10 — Export and delete location metadata independently | High | Single-record deletion and cascade behavior are deletion semantics. Existing SQL acceptance covers derived-link cascade and preservation of unrelated records. |
| AND-P6-08-102 | Context record reaches retention boundary | P6-10 — Export and delete location metadata independently | Medium | Retention cutoff is a lifecycle/deletion control. Confirm whether retention is intended to be governed by P6-10 or a separate platform retention feature before finalizing. No matching scenario test is recorded. |
| AND-P6-10-001 | Context feature flag disabled | P6-01 — Optional recording location tagging | Medium | This is a release safety gate for optional location capture, not export/delete. Keep release-review/human sign-off as a separate execution gate. |
| AND-P6-10-101 | Context feature flag disabled in release build | P6-01 — Optional recording location tagging | Medium | Feature-off behavior belongs to the optional capture capability. Requires release-build verification; source/unit CI alone is insufficient. |
| AND-P6-10-102 | Context permission is revoked at OS level | P6-02 — Exact GPS or approximate locality | High | OS permission revocation directly tests location precision/consent enforcement. Requires real device/OS permission acceptance. |
| AND-P6-10-103 | Inspect network traffic with context feature disabled | P6-01 + P6-02 — optional capture and precision/consent | Medium | Cross-cutting privacy assertion: disabled capture and revoked/absent precision consent must not emit location payloads. Retain one scenario ID; document both feature dependencies rather than duplicate it. |
| AND-P6-10-104 | Context sampling configured at maximum supported frequency | P6-01 — Optional recording location tagging | Medium | Sampling cadence is a capture-policy/performance constraint, not export/delete. Requires device-farm or physical-device measurement. |
| AND-P6-10-105 | Context permission and source controls use TalkBack | P6-01 + P6-02 — capture controls and consent/precision controls | Medium | Accessibility spans optional capture and precision/consent controls. Keep a single scenario ID with both dependencies and require TalkBack/device acceptance. |

## Coverage gaps to add as new scenarios (do not repurpose existing IDs)

| Canonical feature | Missing scenario family | Minimum proposed coverage |
|---|---|---|
| P3-13 — Detect unanswered questions | No scenario rows currently present | Positive unanswered question with evidence; no-unanswered-question abstention; malformed/unsupported evidence rejection; false-positive/false-negative adjudication on reviewed corpus. |
| P3-14 — Contradiction detection | No scenario rows currently present | Contradiction with two distinct evidence sources; non-contradiction control; same-source/duplicate evidence rejection; cross-meeting contradiction and human adjudication. |

## Unresolved decisions / gates
1. P5-21 quota scenario has no defensible one-to-one owner in the current 173-feature register. Product owner must decide whether quota is a P5-10 agent/workflow capability or a new cross-cutting feature.
2. Confirm P5-14 permission scenarios under P5-22; if P5-22 is intended to cover only approval/audit/rollback and not tool authorization, create an explicit authorization feature rather than assigning them to Email integration.
3. Confirm retention-boundary ownership for AND-P6-08-102.
4. Add new P3-13 and P3-14 scenario IDs only after the 106-feature audit scope is authoritatively identified. Do not assume the 173-feature catalogue is the 106-feature scope.
5. The exact source artifact defining the 106-feature audit cohort was not identified in this pass. The 173-row canonical register and 590-row traceability CSV remain separate baselines.

## Evidence baseline checked
- `SaurabhT2/meeting-intelligence` `main`: `trackers/test-traceability.csv` — 590 rows, 590 distinct case IDs.
- `SaurabhT2/meeting-intelligence` `main`: `trackers/product-status-register.md` — canonical 173-feature register.
- `SaurabhT2/meeting-intelligence-api` PR #137 — draft, open, unmerged; dedicated MCP tests remain proposed test evidence only.


## Clarification: 106-feature audit cohort

The 106-feature audit scope is **not** a separate 106-row canonical inventory. It is the implementation-classification subset of the 118-feature follow-on cohort used in the 26 December audit:

- 118 rows in the follow-on cohort.
- 106 rows classified Implemented in that audit snapshot.
- 8 rows classified Partial.
- 3 rows classified Deferred.
- 1 row classified Not implemented.

The 106 is therefore a scope count of rows classified Implemented, not a count of features independently accepted, tested, deployed or verified. The 173-feature Product Status Register remains the canonical inventory. The 590-row traceability CSV remains the scenario evidence register.

**Important reconciliation caveat:** the 26 December 106/8/3/1 classification snapshot must not be silently recomputed from the current Product Status Register. The current tracker README records a later 118-row cohort split of 103 Implemented, 8 Partial, 3 Pending, 3 Deferred and 1 Not implemented. That is a subsequent status snapshot, not proof that the original 106-feature audit scope changed. The original 118-row cohort membership list / 26 December snapshot file still needs to be located or reconstructed from its exact source commit before feature-level scope filtering is automated.

Until that source snapshot is recovered:
- retain the 106-feature scope as a historical audit cohort definition;
- do not use the 173-row inventory as if it were the 106-row subset;
- do not include Partial, Deferred or Not implemented rows in the 106-feature audit denominator;
- do not infer acceptance or verification from the Implemented classification.


## Additional source-level checks and proposed new QA scenarios

### P5-14 authorization ownership reclassified as unresolved

A current-main source review of `app/api/agents.py`, `app/api/workflows.py`, `app/schemas/workflows.py` and `docs/phase5-workflow-control-plane.md` confirms:
- Agent roles are bounded and selected by agent name.
- Agent-generated workflow proposals require approval.
- Workflow actions and approvals are owner-scoped.
- The workflow docs enumerate supported OAuth scopes and approved Gmail/Calendar actions.
- No general per-agent/per-tool permission grant model or explicit read-vs-write scope matrix was identified.

Therefore, P5-14 tool-permission scenarios must not be mapped to Email integration. P5-22 is adjacent but is not a proven owner for the missing authorization capability. Keep both P5-14 scenarios unassigned until the product owner either expands P5-22's feature definition or creates a distinct authorization feature.

### P5-21 quota ownership remains unresolved after source review

Current `app/api/agents.py` defines bounded agent roles and owner-scoped retrieval, but no agent quota enforcement was identified. `app/api/workflows.py` provides workflow/approval lifecycle endpoints and bounded list limits, not a per-agent execution quota contract. P5-10 describes specialist workflow/escalation agents, but does not specify quota accounting or enforcement. Do not assign quota exhaustion to P5-10 or P5-21 without a product decision and a defined quota boundary (per-user, per-agent, per-tenant, or global).

### New scenario proposals for P3-13 and P3-14

These are **proposed new IDs only**. They are not yet inserted into the canonical CSV.

| Proposed case ID | Canonical owner | Scenario | Expected assertion | Test layer |
|---|---|---|---|---|
| AND-P3-13-001 | P3-13 | Detect an unanswered explicit question | Finding cites source evidence and is classified unanswered | API |
| AND-P3-13-002 | P3-13 | No unanswered questions in a fully resolved meeting | Return an empty finding set; no fabricated question | API |
| AND-P3-13-003 | P3-13 | Finding cites an unknown evidence ID | Reject or suppress the finding; never emit unsupported evidence | API |
| AND-P3-13-004 | P3-13 | Ambiguous question with an answer in a later meeting segment | Correctly resolve or flag uncertainty; score against adjudicated expected label | Evaluation / human review |
| AND-P3-14-001 | P3-14 | Two distinct sources contain conflicting decisions | Emit a potential contradiction citing both distinct evidence IDs | API |
| AND-P3-14-002 | P3-14 | Two sources express compatible statements | Do not emit a contradiction | API |
| AND-P3-14-003 | P3-14 | Contradiction cites the same evidence ID twice | Reject or suppress the finding; require two distinct sources | API |
| AND-P3-14-004 | P3-14 | Conflicting statements occur across meetings | Correctly link the two source records and expose uncertainty for human adjudication | Evaluation / human review |

Before insertion, validate the candidate IDs against the latest canonical CSV and confirm the scenario naming convention. P3-13/P3-14 remain Implemented / Partially verified; these proposed tests do not change implementation or verification status.


## Recovered 118-row follow-on cohort membership (source-verified)

The 118-row cohort membership is now recoverable from the 24 December tracker definition: it is the 173-feature register excluding the explicitly enumerated original 55-row cohort. The original 55 are P0-02, P0-10, P0-11, P0-12, P0-13, P0-17, P0-19; P1-16; P2-26; P3-01, P3-02, P3-08, P3-15; P4-01 through P4-25; P5-01 through P5-13; P5-17 through P5-19; and P5-22. Applying that exclusion to the 173-feature inventory yields exactly 118 IDs:

- **P0:** P0-01, P0-03, P0-04, P0-05, P0-06, P0-07, P0-08, P0-09, P0-14, P0-15, P0-16, P0-18, P0-20, P0-21, P0-22
- **P1:** P1-01, P1-02, P1-03, P1-04, P1-05, P1-06, P1-07, P1-08, P1-09, P1-10, P1-11, P1-12, P1-13, P1-14, P1-15, P1-17, P1-18, P1-19, P1-20, P1-21, P1-22, P1-23, P1-24, P1-25, P1-26, P1-27, P1-28, P1-29, P1-30, P1-31, P1-32, P1-33, P1-34, P1-35
- **P2:** P2-01, P2-02, P2-03, P2-04, P2-05, P2-06, P2-07, P2-08, P2-09, P2-10, P2-11, P2-12, P2-13, P2-14, P2-15, P2-16, P2-17, P2-18, P2-19, P2-20, P2-21, P2-22, P2-23, P2-24, P2-25, P2-27, P2-28, P2-29, P2-30, P2-31, P2-32, P2-33, P2-34, P2-35, P2-36, P2-37, P2-38, P2-39
- **P3:** P3-03, P3-04, P3-05, P3-06, P3-07, P3-09, P3-10, P3-11, P3-12, P3-13, P3-14, P3-16, P3-17, P3-18, P3-19
- **P4:** P4-26
- **P5:** P5-14, P5-15, P5-16, P5-20, P5-21
- **P6:** P6-01, P6-02, P6-03, P6-04, P6-05, P6-06, P6-07, P6-08, P6-09, P6-10

The 25 December source snapshot at governance commit `6c01588af9c06c68df41fd4cac646b93f035b786` records the later 118-row implementation split as **103 Implemented, 8 Partial, 3 Pending, 3 Deferred, 1 Not implemented** (and verification 2 / 91 / 25). This is a later status snapshot, not the 26 December 106/8/3/1 classification asserted in the audit history. The archived `master-feature-classification.csv` at the 24 December baseline is an older evidence snapshot and does not reproduce the README's later 100/6/9/2/1 split; it must not be used as the authoritative status source.

**106-row filter remains unresolved:** the exact 26 December row-level membership of the 106 Implemented subset is still not recoverable from the sources inspected. We now have the complete 118-row parent cohort, but must not infer the 106 by subtracting a later snapshot's Partial/Pending/Deferred/Not-implemented rows. The historical 106/8/3/1 counts remain a claim awaiting its exact source snapshot or commit.
