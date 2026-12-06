# Audit provenance, coverage and grouped execution implementation plan

Goal: Implement the approved four-stage workflow without trusting ungrounded model PASS results or inflating repeated evidence. User explicitly approved implementation and deployment; Luna implements, root reviews and validates.
Architecture: Provider-owned structural provenance contract over the authorized per-run EvidenceStore, concurrent project reviews, model-planned cross-project groups, compact result-only synthesis. Core remains business-neutral. Python 3.13 compatible, existing libraries only.
Spec: `.agentdocs/reviews/audit-flow-conformance-20261203.md` plus the contracts below.

## Constraints
- Preserve existing dirty work. Baseline snapshot is `C:/Projects/atlas/outputs/audit-flow-conformance-20261203/source-before.zip`.
- No hardcoded rule meaning/IDs, no local business judgments, no arbitrary truncation/time/output/call limits. Preserve all pages, relevant records and original responses. Local completeness failure may demote to specifically explained REVIEW, never fabricate PASS/FAIL or prevent report publication.
- All AI instructions/report wording stay in reference templates. Existing red evidence, comparison images, Word/HTML delivery, user isolation and RBAC remain.
- No Git push/merge or production writes before root validation; no mass reset. Test via AtlasClaw official APIs. Keep original timing artifacts separate from regeneration.

## Stage contract and provenance
- A final project/cross-group Markdown response includes one fenced `audit_contract` JSON block, removed from published user report but persisted verbatim and parsed separately.
- Schema version 1: `rules` list of {rule_id, evidence:[{reference_id,line_start,line_end}], reason}; `materials` list of {reference_id,status:used|not_applicable|unavailable,rule_ids:[],reason,evidence:[]}; `facts` list of {id,rule_ids:[],group_key,value,evidence:[]}.
- Expected dynamic rule IDs and material IDs must be accounted for exactly; unknown/duplicate IDs, invalid ranges, citations outside stage-exposed evidence or contradictory used-without-evidence claims are structural errors. NA rules may have no evidence only with explicit explanation. PASS/FAIL rows require valid applicable evidence; material-dependent PASS cannot be grounded by merely naming a source.
- Materials considered irrelevant require an explicit model rationale, not local inference. A non-rule reference available on disk is not evidence available to a model. A `used` material must have evidence exposed to that same stage and link to the applicable rule IDs. Successful searches with no match/errors remain recorded; do not invent successful evidence from them.
- Track exposure and actual model citations separately, per stage and source: eager text, rules derived from authorized files, read/search content, failed/no-match requests. Persist content hashes and full source line/page/Excel locations. Index-only exposure cannot authorize an audit-stage citation. Unknown eager source spans must remain unproven, never silently widened to the whole source.
- Every project must emit `facts`, including explicit empty list with an explanation when no cross facts apply. Existing headings alone are insufficient. Only the LLM chooses relevance, scopes, categories and verdicts.
- Contract repair uses existing format correction mechanism with precise errors and already collected evidence. If repair still fails, preserve raw output and produce specifically pending affected rules/findings, rather than falsely complete or discarding valid evidence.

## Task 1 — Provenance primitives (Luna A)
- Own new `scripts/audit_provenance.py`, focused tests, and small additive EvidenceStore APIs.
- Expose: `StageEvidence(stage_id, store)` with `expose(reference_id,line_start,line_end,mode)`, `record_resolution(response)`, `catalog()` for stage-exposed ranges, `validate_contract(markdown,rule_ids,material_ids,rule_results)` returning stripped Markdown + contract + explicit errors, `snapshot()`.
- EvidenceStore additive `source_text(reference_id)`, `source_ranges(reference_id,pages=None)` (full or requested physical page spans), `validate_range(reference_id,start,end)` and metadata as needed. Do not mutate retrieval when merely exposing eager text.
- Unit checks: no retrieval fake PASS, unrelated stage cannot borrow evidence, partial range/outside/unknown refs, multiline Excel, direct eager text counted, exclusions and failed/no-match materials, duplicate/missing rule/material/fact refs. Tighten schema in coordination with root; avoid arbitrary metadata size limits.

## Task 2 — Enforce contracts in existing workflow (Luna B, after Task1 interface)
- Own workflow.py/project_prompts.py and reference contracts, integration tests; use Task1 API.
- Register exact eager project pages/frontmatter, rule sources as actually included, filtered visual evidence; all retrieval returns per-stage recorded before validation. Supply line coordinates to model for direct evidence; evidence continuation includes exposure map.
- Parse/validate final contract before accepting project and cross results. Save contract per stage, complete coverage includes stage exposures/citations/model material disposition/rule outcome. Do not conflate available/retrieved/submitted/cited/reviewed. Preserve per-page routing and missing required results.
- Replace generic material-name-only acceptance for new workflow (legacy standalone helper may stay compatible) with enforced stage provenance.
- Root first gate: fake PASS reproduction now produces explicit repair/pending; normal dynamic cases and original workflow tests remain valid (upgrade fixtures to real contracts, no production bypass flag).

## Task 3 — Grouped cross-project checks and relevant derived evidence (Luna B after first gate)
- Parse grounded fact indices, then model plans groups from facts/locations and dynamic rules, not complete project prose. Planner specifies groups with IDs, rule_ids, fact_ids, project_ids and unassigned report pages; all facts/pages accounted for, every dynamic rule classified cross or project-only with rationale. No fixed business category/ID lists.
- Validate plan references and coverage before launching group tasks concurrently. Planner omission or grouping failure remains explicit pending, not a fallback silently dropping work.
- Each group receives only relevant facts, rules, located evidence and its unassigned pages plus material catalogue, with on-demand original retrieval. Each rule may span multiple groups; preserve every result and have final LLM synthesis resolve contradictions. Namespace unique Findings, preserve all group/fact membership and failures.
- Final summary receives compact audit results/facts/coverage and group results, never default raw full report/all attachments. No local semantic verdict aggregation.
- Filter visual-facts per project using actual source/page/rule linkage; common rule-image formulas remain shared required evidence. If a source cannot safely be filtered, catalogue + retrieval, not silent discard or wholesale every-project duplication.

## Task 4 — Overlap pure-text indexing with vision (Luna C after first gate)
- Own run_document_audit.py + new index helper/targeted tests; coordinate workflow hook with B before edits.
- Extract existing index logic into separately awaitable helper (preserve exact index/chunk validations and raw request recording). Launch after text/rules ready concurrently with visual tasks. execute_audit accepts validated precomputed index artifact, records same input hashes and does not call index again.
- Cancel/await all children cleanly on interruption. Index failure must not erase completed visual evidence; outer delivery still publishes incomplete report. Do not launch a project's audit before its required visual facts are available in this initial overlap change.
- Do not blindly parallelize long-document chunks: previous-chunk identity dependencies must be resolved before that larger change; make current boundary/coverage semantics explicit.

## Task 5 — Root integration and actual validation
- Verify all requirements and changes against baseline; meaningful focused/full provider regression and deterministically concurrent fake model tests (no performance claims from unit tests).
- Isolated 12.153 stage using current production model/bindings/authorized three-source snapshot. Luna triggers two customer reports through AtlasClaw; root inspects actual findings, evidence, material provenance coverage, no false converted pagination findings, Word/HTML. Also run multi-project synthetic integration covering grouped comparison/overlapping records and omissions; real many-project test if feasible to demonstrate concurrency.
- Preserve phase wall/LLM timings and all calls; compare v4 honestly. No guarantee speedup until measured. Fix actual misjudgments/integration faults before deploy.
- Deploy only reviewed delta with remote hashes, no active audits, backups and rollback; preserve core/config/models/templates unrelated to this task. Postcheck health/UI/documents/standards/download. Record results, limitations and exact deployed files.

## Progress
- Plan approved by user intent; root baseline/read-only review complete.
- Gate1 accepted: Task1 + standalone index helper independently passed 40 focused tests. Root reviewed malformed values, stage-local citations and material-rule linkage.
- Task2 reviewed and independently passed 184 workflow/evidence/document/prompt tests, including upstream pending preservation through delivery. Broad provider run: 852 passed, 3 failed; role-snapshot fake response needs a contract fixture update, and two unrelated existing expectations are being checked against the before snapshot.
- Task3 and Task4 integration GO given after Gate1. Model-planned groups now receive validated facts, dynamic rules, only submitted source spans, assigned unowned pages, and page-filtered visual records; each group has isolated evidence/contract state and concurrent failures are drained while valid sibling results continue. Compact planner coverage, rule dispositions, excluded-fact reasons, and planner timing are persisted for summary and audit.
- Task4 index artifact adoption and fallback both use the shared helper; adopted request/response paths and input identity are recorded without issuing a duplicate index request.
- Latest focused workflow suite: `test_audit_workflow.py` — 118 passed, including colon-containing fact-ID mapping, unresolved-fact status preservation, planner failure publication, and concurrent group failure/drain coverage. No production deployment has occurred.
- Task5 isolated validation helpers prepared; production remains unchanged and active on port 8000. Port 8001 is stopped and available for the reviewed test build.

- Root frozen verification: 188 workflow/evidence/document/role tests, 40 provenance/group/index tests, and 18 prompt tests passed independently. Broad pre-freeze run: 874 passed, two preexisting failures confirmed on source-before and two transient test wording failures corrected; final frozen broad run in progress.
- Stage updated with 27 hash-pinned files (manifest 53efe7c99328a68d6b96fa2652ea819d6c035f13f5c4435bc6f4018ee96905b3); 8001 healthy PID158955. Production remains unchanged. Luna is invoking official AtlasClaw audits for the two authorized DOCX inputs.

- Frozen broad provider regression complete: 878 passed, 2 deselected (confirmed preexisting desensitization cache-version and Excel source-position expectations). Independent final focused suites: 188 + 40 + 18 passed.

- First actual two-document validation failed acceptance despite successful exports: 809.617 / 798.024 seconds, slower than v4 713.124 / 674.668. Isolated service stopped, production unchanged. Preserve these results under `validation/`; v2 uses separate namespace/artifacts.
- V2 corrects rule-definition identity/hash accounting, redundant evidence linkage, inherited lookup failures, canonical alias counts, and multi-row red evidence. Coverage must additionally validate every enabled rule against every unassigned page, rather than page presence in any group. No local business applicability decisions are introduced.
- Root inspected the actual numeric-table screenshot: two red rectangles cover complete rows 2 and 6, including their reported values, with surrounding table context. Independent targeted v2 evidence/provenance/capture/API checks: 129 passed. Full frozen regression and second real batch remain required.

## Completion
All five implementation/validation/deployment tasks completed. Final regression:953 passed, two unrelated preexisting failures independently reproduced and excluded. Two official AtlasClaw audits and saved-output regeneration passed root artifact acceptance. Production deployed and read-only health/UI/artifact checks passed; exact hashes, backup and measured performance limitations are recorded in the review. No broad performance improvement is claimed from the two samples.
