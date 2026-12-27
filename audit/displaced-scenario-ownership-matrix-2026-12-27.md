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
| AND-P5-14-001 | Agent requests out-of-scope tool | P5-22 — Approval, audit and rollback | Medium; review required | This is an authorization/approval-boundary scenario, not Gmail integration. Current mapped unknown-action test only proves fail-closed handling for an unknown action; explicit per-tool scopes and read-only/write denial remain uncovered. |
| AND-P5-14-101 | Agent requests write scope when granted read-only | P5-22 — Approval, audit and rollback | Medium; review required | Least-privilege and action authorization align with the workflow control plane, not P5-14 Email integration. Add a direct permission-matrix test before treating coverage as mapped. |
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
