# Full audit execution review — 2026-12-05

## Scope and verdict

Review only; no runtime edits, deployment, external model calls, or production data changes.
Traced Provider submission and authorized material snapshots through preparation, directory/vision work,
project review, evidence retrieval, cross-project planning/groups, summary validation, capture and publication.
Also checked Core model admission/concurrency against the deployed source baseline.

The normal path implements the approved design. Three reproducible exception/contract gaps remain.
Do not describe the complete execution flow as fully accepted until findings 1–3 are closed.
Expected use includes multiple users, multi-project reports and hundreds of pages. This review verifies
control flow and failure boundaries, not production throughput or model judgment accuracy on a new report.

## Findings

### 1. P1 — comparison evidence can bypass the two-image publication gate

Location: `providers/audit-report/skills/audit-report/scripts/audit_delivery.py:686`, callers at 770 and 1008.
The authorized-document path enables comparison checks only when the Markdown contains the exact
`需要对照截图` or `对照证据区域` field. A finding explicitly describing a duplicate photograph and providing
`对照依据：第 1 页右下照片区域[0.5,0.5,0.8,0.8]` is not recognized as requiring comparison.
The ordinary issue image is captured and red-annotated, but the comparison image is omitted.
The result still records `evidence_verified=true` and `comparison_images=[]`.

Reproduction: a two-page synthetic PDF, dynamic rule R02, issue on page 2 and explicit comparison
coordinates on page 1. Real delivery produced a DOCX and the incorrect successful evidence status.
This is not a request to hardcode R32: authorized rule numbers vary.

Minimum correction: recognize the comparison fields supported by the parser consistently and validate
the model's comparison-evidence declaration before publication. Explicit comparison references must
require both issue and comparison captures; an incomplete comparison declaration must not pass the gate.
Add a regression using dynamic rule IDs and the existing `对照依据` field, plus missing-field cases.

### 2. P1 — a planner request exception skips final consolidation

Location: `providers/audit-report/skills/audit-report/scripts/audit_workflow.py:2831`.
Invalid planner response formats have a pending fallback, but an exception from the planner call does not.
After a completed project, a planner TimeoutError escapes the workflow, so no summary call occurs.
The planner and its attempt remain `running` although the request is `failed` and the workflow has ended.
The outer wrapper publishes an incomplete report shell and preserves raw project output; it does not
finish the normal consolidated report. Thus the problem is lost consolidation, not deleted raw evidence
or a total absence of a downloadable report.

Reproduction: valid one-project index and contract, followed by a synthetic transport timeout at the
group-planning call. Project status was `complete`; summary call count was zero.

Minimum correction: handle non-cancellation planner exceptions at the stage boundary, finalize the
planner's failure status/reason, mark affected cross-project scopes unresolved, and continue summary
with completed project results and explicit failed scopes. Preserve cancellation semantics.

### 3. P2 — early index failure has no complete coverage ledger

Location: `providers/audit-report/skills/audit-report/scripts/run_document_audit.py:1988`;
coverage initialization is inside `audit_workflow.py:2167`.
Provider execution starts index work alongside vision before calling `execute_audit`. If this precomputed
index fails, the wrapper skips `execute_audit` and publishes an incomplete report directly.
`index/index-stage.json` survives, but neither `coverage.json` nor `workflow.json` exists. The run cannot
provide the promised complete page/rule/material status matrix identifying work that was never submitted.
It does not incorrectly mark all checks passed; the report is pending, but the coverage audit trail is incomplete.

Reproduction: invoked the existing failed-overlapped-index regression and then checked its output directory.
The existing assertions passed while both coverage and workflow files were absent.

Minimum correction: initialize the run's page/rule/material coverage before parallel index/vision work,
or emit the same ledger on this early-failure path. Distinguish index failure, successful visual observations,
and project/cross/summary scopes that were never submitted. Do not retry the index merely to create a ledger.

## Design conformance

| Area | Current implementation | Remaining boundary |
| --- | --- | --- |
| Project evidence | Complete project page ranges and front matter; material catalog with on-demand original reads; rules/material dispositions and range/hash validation | Finding 1 affects final comparative screenshot publication |
| Coverage | Actual requests, received responses and validated results are distinct; unresolved rules/materials/pages remain visible; summary provenance is checked | Finding 3 on precomputed index failure |
| Cross-project review | Validated facts are grouped by model-declared comparison scopes; group/rule/fact/page coverage is validated; groups execute independently | Finding 2 at the planner request boundary |
| Summary | Results, rule definitions, coverage and evidence catalog; no report/attachment bodies by default; original ranges can be requested for confirmation | Planner exceptions bypass this otherwise present path |
| Concurrency | Index and vision overlap; project tasks parallel; cross-group tasks parallel after planning; sibling failures are retained | Core has 32 slots per agent/model instance; visual inspection has its own 16-group semaphore, not 48 independent guaranteed slots |
| Visual recovery | Successful groups are retained and identity/hash checked; dead-process recovery reuses complete groups; preparation diagnostics precede model calls | Fresh process probe passed; no regression of the two previously fixed boundaries found |

## Verification

- Fresh focused regression: **443 passed in 135.83 seconds**, covering workflow/index, retrieval,
  provenance, summary provenance, cross grouping, visual recovery, delivery and publication.
- Three additional probes reproduced findings 1–3. These are gaps beyond the passing existing assertions.
- Fresh actual child-process interruption probe: successful page 9 reused; retry submitted only pages 1–8;
  live writer left unchanged; missing image, invalid PDF, prompt construction and missing page markers
  recorded before model calls; all 299 missing pages in a 300-page case retained.
- Read-only production check: **216 files matched the last reviewed deployment baseline**.
  The two raw-byte differences against local provider files (`api/store.py`, `references/report-template.md`)
  were line endings only; decoded text matched. The three finding locations match deployed code.
- Production Core startup and pool both specify 32; current provider vision semaphore is 16.
- No new customer-document LLM run, Linux process-kill run, or throughput benchmark in this review.
  The previous deployment's Linux acceptance is historical evidence, not a new result here.

Artifacts: `C:/Projects/atlas/outputs/audit-flow-review-20261205/`

- `probe_review.py`, `probe-results.json`, `comparison-field/report.docx`
- `regression.log`
- `recovery-probe.log`, `run-50e562172df544e3ad0ccd891e91603b/result.json`
- `production-source-check.json` (read-only, zero external model calls)
