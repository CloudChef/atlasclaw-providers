# Audit flow follow-up fixes implementation plan

Goal: close the four reproduced conformance gaps without local business judgments, repeated full-document summaries, arbitrary truncation, or loss of independently completed work.
Spec: .agentdocs/reviews/audit-flow-conformance-followup-20261204.md and user-approved fixes in the conversation.
Architecture: provider-local structural provenance, incremental execution coverage, independent project tasks and model-declared comparison scopes. Retain current core transport and concurrency (32 text / 16 vision); do not overwrite newer production core.
Baseline: C:/Projects/atlas/outputs/audit-flow-fixes-20261204/before.zip and before-manifest.json. Existing dirty edits are authorized prior work and must be preserved. Do not commit, push, reset, or deploy before root review. Existing approval covers post-verification deployment to 12.153; no new Git merge requested.

## Shared invariants
- Business relevance, judgments, comparison semantics, applicability and outcomes remain LLM-owned. Local checks validate identity, ranges, transport state and completeness.
- Dynamic role-authorized rule snapshot only; no hardcoded rule counts/categories.
- Templates own prompts and user-facing report wording. No new model caps/timeouts/page truncation.
- Existing confirmed red evidence, two-sided comparison evidence, Word+HTML delivery, RBAC/user isolation remain.
- A failed audit subtask does not become PASS, and report publication remains possible with specific unresolved scope/reasons.
- Preserve successful independent Findings even if another scope under the same rule fails; no global downgrade of valid evidence merely because a sibling task failed.

## Task A — Summary provenance (Luna A)
Files: new audit_summary_provenance.py as needed; summary-only integration region in audit_workflow.py (summary preparation/checking); summary prompts/templates; dedicated new tests. Do not change project execution or group planner regions.
1. Reproduce unknown/unread source acceptance and write focused tests.
2. Build inherited evidence catalogue from only validated upstream rule/fact citations, with stage identity and original range/hash; distinguish inherited reviewed evidence from new source content actually read in summary. Never grant arbitrary stage-exposed-but-uncited sources.
3. Require final structured summary provenance for dynamic rule outcomes and final findings. Preserve upstream evidence references; validate additions/changed decisions with source linkage. Invalid contract retries use existing format mechanism; afterward demote only affected outcomes and preserve raw outputs and concrete reasons. Do not request all documents again.
4. Reject unknown references, missing/duplicate rules/final findings, wrong-rule or unvalidated upstream links, malformed/out-of-range/unexposed added citations. Validate final Markdown decisions against contract declarations. A new PASS must not rely on nonexistent/unread material. Inherited valid evidence must not require another LLM call.
5. Coordinate return shape with root and Task B. Integration test covers real execute_audit summary path, not _check_global alone; original summary publication fixtures updated narrowly without a production bypass.

## Task B — Project isolation and truthful coverage (Luna B)
Files: project scheduling and coverage helpers in audit_workflow.py; dedicated coverage helper module if useful; error templates; dedicated tests. Own early and incremental coverage persistence hooks, not summary validator or planner schema.
1. Reproduce one failed project cancelling siblings; write regression expecting independent completion.
2. Drain independent tasks without cancelling siblings on a project-local exception. Record failed project results with exact pages/rules/material availability, preserve raw evidence, pass explicit incomplete results onward. User cancellation still cancels/drains children.
3. Initialize coverage before indexing; incrementally persist actual planned/submitted/returned/validated/failed/cancelled scopes from request/stage records. All exit paths retain coverage. Never infer calls from ownership or nonempty placeholder Markdown.
4. Continue independent cross work and summary, propagate only actual missing dependencies. Do not falsely downgrade valid confirmed independent Findings. Failed-project rule scope remains explicit; it must not allow whole-report PASS.
5. Tests: failed/slow/successful project; all failed; index/plan failures; user cancellation; no false cross response without actual call; returned invalid contract vs accepted result separate. Coordinate failure record shape with Task A and group dependencies with root.

## Task C — Relationship grouping (Luna C)
Files: audit_cross_groups.py, planner/group templates, group-plan builders and planner/group-only workflow integration; dedicated group tests. Do not change project scheduler or summary validation.
1. Reproduce independent devices sharing a dynamic rule rejected by all-facts-in-one-group guard.
2. Model declares explicit comparison scopes (rule and related fact IDs, reason), and groups cover each required relationship intact. Validate every fact/rule relationship is grouped or explicitly excluded under a valid rationale, without local semantic clustering. Different objects under the same rule can run in separate groups; same required relationship cannot be split. Global scope can still group all records when required by rule.
3. Separate unassigned-page coverage from cross-object comparison: every enabled rule still covers every unassigned page, but this must not force all project facts into page-only work or repeat finished within-project checks. Project-only business comparison classification may coexist with unassigned-page checks.
4. Group execution receives only relevant facts/rule definitions and actual source snippets. Preserve omissions/errors, dynamic rules, no silent fallback dropping facts. Legacy malformed plans retry with new template; old saved artifacts regeneration remains readable.
5. Tests: disjoint same-rule objects accepted; linked records split rejected; orphan facts/rules/pages rejected; multiple-rule facts need not force unrelated rules into every group; page-only group not forced all facts; genuine global comparison supported.

## Root verification and deployment
- Review each task diff against before snapshot and design; focused tests then full provider suite (baseline 2 known preexisting failures only).
- Freeze hashes and fresh unit/synthetic end-to-end multi-project tests. Re-run both small reports through isolated AtlasClaw with child agent, inspect all confirmed evidence and pending reasons. Include many-project fixture/real run where practical, keep complete timings and no unsupported speed claims.
- Only after acceptance deploy exact changed provider files to 12.153 with live before-hash checks, no active audits, backup, protected core/config/model fingerprints, health/UI/preview/Word checks.

## Preflight interface review / rulings
- A/B share workflow.py but disjoint ownership; B adds evidence/state to records A consumes. Communicate exact changes before integration; never rewrite whole stale file.
- B/C share failure dependency records; C may not infer absent facts imply absence in failed projects. Failed scope must remain explicit.
- A/C both consume parsed dynamic contracts. Keep project/cross source records stable; additions only.
- Task A is corrective contract enforcement, not local audit decision logic. Task B preserves current error publication requirement. Task C replaces overbroad structural grouping, not all relationship coverage.
- Ruling: user approved all four fixes and previous Luna/review/deploy workflow. Proceed without further design permission; no Git publication is part of this turn.

## Progress
- Baseline captured; tasks dispatched after root preflight.

## Approved implementation interfaces
- A: final `summary_provenance` fence maps exact main-report dynamic rule outcomes and final findings to deterministic evidence IDs. Server-side catalogue binds IDs to validated upstream rule/fact citations (stage/rule/range/hash) or successful summary reads. Explicit reasons for unsettled/changed judgments. Machine block stripped from published report. Source IDs claimed in final basis must be consistent with declared references; avoid forcing a reread of inherited evidence.
- B: failed project record adds failure_scope with exact page ranges, dynamic rule IDs, material IDs and request sequences. Coverage exposes unavailable_project_scopes. Real request/stage outcomes drive all submitted/returned/validated flags; cross-group-plan is not an audit group response. Task cancellation is distinct from local stage failure.
- C: comparison_scopes declare id/rule_id/fact_ids/reason; groups list scope_ids; excluded_fact_rules explicitly account for unused fact/rule pairs. Each required comparison scope must remain intact in a group; same rule's independent scopes can run separately. Page coverage independent from business comparison disposition, so project_only may coexist with page-only checks.
- Root ruling: grouped comparison correctness remains model-declared; local verification ensures IDs, source provenance, required relations and complete assignment rather than inventing business group keys. Confirmed independent findings must survive failures elsewhere under the same rule.
