# Audit flow conformance review, 2026-12-03

Read-only review of current provider workflow and core bridge, compared with the approved four-step project/cross-review/summary/coverage design. No runtime code changed and no LLM calls were made. Existing evidence-workflow and prompt suites: 22 passed.

## Confirmed deviations and gaps

1. P1: Material-dependent results have no provenance enforcement. `_check_project` only requires each material ID/name to appear; `normalize_project_rule_table` checks row structure and material-kind availability, not actual evidence returned to that project. A synthetic one-rule result claiming M02 equipment consistency was accepted with no evidence retrieval and no cross-project fact index. This demonstrates a validation gap, not that the two real reports skipped their ledger checks.
2. P1: Coverage does not model project/rule/material relevance, evidence exposure, review disposition and exclusions together. It stores page assignment, returned rule rows and a global retrieval snapshot. Eagerly included rules/visual facts/report pages are not registered as retrieval; v4 VOC shows REPORT/M04/M05/M06 unread in the retrieval snapshot despite eager submission. Therefore unread is not unreviewed, and returned is not proven checked. The distinction is documented but not resolved into an auditable complete coverage ledger.
3. P2: Cross-project review is one call over serialized full project reviews plus unassigned pages, not independently scheduled groups of related records. The fact index exists in the prompt and both v4 responses, but is not parsed or checked by `_check_project`. Many-project context size and completeness depend on a single model call.
4. P2: `_materials_for_project` narrows `visual` records by page but copies every `visual-facts` source wholesale into each project. Global image facts and all embedded-material transcriptions are therefore repeated across projects rather than selected by relevance. This is input inflation, not evidence loss.

## Additional performance opportunity, not a contradiction of the four-step contract

All report/material visual tasks finish before `execute_audit` starts its text-only index; long-document index chunks are sequential with previous-scan dependency. Existing project concurrency is real (core instance limit 32); report visual groups use a 16-slot semaphore. The current pipeline is not streaming per-project readiness. Index/vision overlap and independent chunk scanning would require explicit dependency-safe changes and boundary tests.

## Confirmed implementation

Authorized snapshot and dynamic rules, local source parsing/redaction, complete text for assigned project page ranges, independent text calls, unbounded evidence read/search continuations with source locations, concurrent project tasks, separate cross-review, summary without default full raw report/material bodies, evidence retrieval on demand, and report generation with red evidence are implemented. A failed/incomplete stage is preserved and the outer pipeline can still publish an explicitly incomplete report.

## Sources

- `skills/audit-report/scripts/audit_workflow.py`: 84, 417, 717, 762, 1365, 1758, 1829, 1886, 1993.
- `skills/audit-report/scripts/audit_project_prompts.py`: 241, 262, 330.
- `skills/audit-report/scripts/run_document_audit.py`: 1402, 1560.
- Core `app/atlasclaw/core/provider_http_runtime.py`: 262, 518; `agent/agent_pool.py`: 36.
- Preserved v4 original attempts `6d9f43ae9c8748e5bb34d3b9ff4b5c77` and `8fb76b1d653c49a2a0ec813cc27f2c83` under `C:/Projects/atlas/outputs/audit-evidence-20261203-v4`.

Fix priority: enforce model-declared applicability/provenance with local structural checking (not local business judgments); build project/rule/material coverage; then group cross-project facts and narrow per-project derived evidence. Do not require reading irrelevant catalogue rows or replace missing evidence with automatic PASS.

## Implementation review and frozen verification

- Stage-local exposure now tracks actual canonical source spans and real read/search request outcomes. Exact dynamic rules/materials/facts are structurally validated; missing/invalid evidence is repaired or explicitly pending. Root corrected unavailable traces, malformed fields, material-rule linkage, unclosed JSON removal, and colon-containing fact IDs.
- Planner coverage validates rule disposition, fact grouping/exclusion, and every unassigned page. Group tasks have isolated source ledgers; exceptions preserve raw attempts and drain sibling tasks. Root found and corrected an eager-visual ledger entry whose body had not been sent, overbroad page filtering, malformed-value crashes, and unresolved-fact status.
- Index starts beside vision, source/rule/hash matching prevents stale reuse, and every actual index request is retained without duplicate submission. Empty/failed retry raw files are validated independently.
- Summary receives result records and compact coverage rather than full input documents. Original evidence remains retrievable on demand; upstream provenance failures cannot be promoted to confirmed findings.
- Final provider regression: 878 passed, 2 known baseline failures excluded after reproducing them on source-before. Independent frozen workflow/evidence/document/role suite:188 passed; provenance/groups/index:40 passed; prompt suite:18 passed.
- Only 27 runtime/documentation delta files are staged; core/config/model bindings unchanged. Real AtlasClaw validation is in progress. These tests do not establish real report accuracy or performance improvement.

## First actual validation: not accepted

- Both official AtlasClaw API runs completed and Word/HTML/result exports returned 200, but correctness and performance acceptance failed. Production was not updated; isolated port 8001 was stopped after both runs completed.
- Color/temperature report: 809.617 seconds versus v4 713.124; 19 model calls versus 9. VOC report: 798.024 seconds versus v4 674.668; 22 calls versus 8. No speed improvement is claimed.
- Fixes required: distinguish authorized rule-definition provenance from business evidence; use actual source identity metadata; avoid redundant material/rule linkage rejection; pass verified upstream failed lookups without granting citation rights; preserve canonical decisions when a self-merged alias repeats them; locate both numeric table rows precisely instead of falling back to an unmarked full page.
- Further coverage review found that assigning each unassigned page to some group does not prove every enabled rule covered that page. The VOC report's final English page was not reviewed under its language rule. Require every enabled rule's groups to cover all unassigned pages. Local validation checks assignment only; the model still determines applicability and conclusions.
- The second validation must use new attempts and preserve the first batch unchanged. Inspect published findings, exact red evidence, dynamic rule/material coverage, summary/API counts and measured wall/model time before deployment.

## V2 code gate and isolated deployment

- Root broad regression: 906 passed, 2 baseline failures deselected. It exposed an API parser variable shadowing the overall verdict; Luna renamed it and root reran the broad suite successfully.
- Root final workflow/evidence/document/prompt/group checks: 217 passed after adding immediate per-resolution evidence persistence, including failure after a successful source read. Latest source metadata, rule-payload hashes and upstream failure traces were independently reviewed.
- Exact runtime delta: 31 files. Isolated stage manifest SHA-256 `75c973ea812f1675aaeaa47eea4d8057349fe03edfd6dc9b37ee7c22f09f517e`; production candidate manifest `828f7cf9705016c23d15b2e02fda1703ba012ef47e0c37bdac582d29d0badffe`. Before hashes matched both targets.
- Port 8001 is healthy with the v2 delta (PID 162729); stage backup is `performance-verification/backups/20261203T233935Z`. Production port 8000 remains unchanged. Luna was authorized to trigger the two official audits once under the separate v2 namespace; actual accuracy/performance acceptance is pending.

## V2 actual validation and delivery corrections

- Both official AtlasClaw runs completed; original attempts and raw responses remain preserved. Color report: 670.450 seconds versus baseline 713.124; VOC: 677.802 versus 674.668. LLM waiting union: 629.934 and 636.915 seconds. One sample improved about 6%; the other was essentially unchanged. Total tokens increased; no general speed or token reduction is claimed.
- Project indexing overlapped vision. Cross-review groups were actually scheduled concurrently; color used one group, VOC used five rule/fact groups. Every enabled rule covers all unassigned pages. The final English declaration page is now reviewed and its issue located, while DOCX pagination uncertainty remains explicitly pending instead of a confirmed defect.
- Final code review caught format-handling defects: qualified evidence-type labels were wrongly rejected; explicit confirmed-Finding references in rule coverage were treated as missing answers; a withdrawn duplicate alias could remove its confirmed canonical finding from API counts. These are delivery/parser corrections, not replacement business judgments.
- Qualified evidence types now accept a canonical type with one unambiguous balanced parenthetical note. Actual red annotations are still mandatory. Main-report coverage normalization requires matching rule/Finding and consistent confirmed dispositions; appendix or conflicting decisions cannot promote a row to FAIL.
- Root visually inspected the two full numeric table rows and both duplicated-photo pages. Independent first-report replay preserved all 46 dynamic fixture rules: 19 PASS, 4 FAIL, 13 REVIEW, 10 NA; five confirmed findings (3 A / 2 B), each with verified red evidence. Both temperature comparison sides are retained. Focused root regression: 310 passed.
- Read-only summary-context review confirmed that full 589/738 KB audit ledgers remain on disk: summary receives compact coverage (~50/62k characters), no complete exposure arrays or source document bodies. Actual summary request sizes were ~153/165k and ~174k characters, including results and necessary evidence.
- Stage PID 162729 was stopped only after both audits completed and active audit count was zero. Production remains unchanged pending final API-alias regression, official report regeneration, and root acceptance.

## Final publication gate

- The official first regeneration exposed two additional publication-path defects despite correct local counts: stale `coverage_row_missing` warnings survived regeneration, and the evidence publication parser let a withdrawn duplicate self-map overwrite the canonical standard-version finding. Production was not updated with either defect.
- Regeneration now recomputes only coverage-missing warnings from current raw/main source; other genuine pipeline warnings remain. Publication recognizes only an explicit same-rule self-map with duplicate-merge semantics; missing canonical records and real rule/verdict/grade conflicts remain pending. Conflict state cannot be cleared by a later alias. All visible explanations are resource templates.
- Root reviewed the implementation and independent real-source replays: color 5 verified findings / 4 failing rules, VOC 6 verified findings / 5 failing rules; each has 13 genuinely pending rules with reasons. Both retain model overall verdict not passed.
- Frozen final provider regression: **953 passed, 2 baseline tests deselected** (unchanged existing cache-version and Excel source-position expectations). Final runtime delta:35 files. Stage manifest `1f2d180a2cd8a1efbe7c783e549d26aaf4c19bf01bb7f9ba78bb591e0c0852ff`; production manifest `11e1686a46971a1888f13a01f48c45fe768ff16a8beeaea41d9d649bc96e932d`. Baselines match both targets.
- Final official regeneration uses new attempts under `validation-v2/regenerated-final`, preserving original attempts and earlier regenerations. Raw hashes and model-usage delta are checked; deployment remains gated on root artifact acceptance.

## Accepted artifacts and production deployment

- Root official-artifact acceptance passed for final attempts `f1eff84d869c424bb57e0f0e9de7b155` (color) and `39cd1c9fb6bf48aba9f8c2c516f10e4a` (VOC): expected 5/6 confirmed findings, 4/5 FAIL rules, 13 REVIEW each, no false pipeline warnings, all 46 authorized fixture rules represented exactly once. The Word files contain 7/8 embedded evidence images; HTML and download endpoints returned 200. Root visually checked exact color rows, both temperature evidence sides and both duplicated-photo pages. Genuine pending reasons are retained; this is two-sample acceptance, not a guarantee of perfect model accuracy for all documents.
- Original raw-response hashes remain unchanged and final regeneration added zero model calls. Performance uses the original complete audit timings, not the later regeneration timestamps.
- Production activation succeeded with manifest `11e1686a46971a1888f13a01f48c45fe768ff16a8beeaea41d9d649bc96e932d`. Backup: `/opt/atlasclaw-backups/audit-evidence-11e1686a4697-20261204T012321Z`. No running production audits were interrupted.
- Post-deployment verified 35 provider file hashes and four unchanged protected core/config hashes. Model configuration fingerprint remains `0a348ce00d1bc18d37a7dae27c6f28a67af43e7d0ccc6f10d01f56e542813719`. Health, extension JavaScript, standards, documents, HTML preview and Word download all returned HTTP 200.
- Isolated stage PID166842 was stopped after confirming zero active audits. Original runs and reports remain preserved. Source changes are local and deployed; no Git push/merge was performed in this task.
- Evidence directory: `C:/Projects/atlas/outputs/audit-flow-conformance-20261203/validation-v2/`; final published artifacts and integrity/acceptance records are in `regenerated-final/`.
