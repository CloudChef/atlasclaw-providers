# Audit exception-path fixes, performance and deployment — 2026-12-06

## Scope and ownership

User authorized the three findings from `audit-flow-full-review-20261205.md`, performance review,
Luna implementation, root review/verification and deployment to 192.168.12.153.
Luna owned separate delivery, planner and early-index coverage changes. Root rejected initial false
positive comparison gating and visual placeholder status handling, requested corrections, then reviewed
the exact three-script delta against both saved originals and a fresh production snapshot.

No Core, model, credential, concurrency or authorized-rule selection configuration changes are included.
No commit, GitHub merge or customer-document LLM execution is claimed for this task.

## Accepted behavior

1. Dynamic comparison capture recognizes the supported `对照依据` page/region declaration instead of
   relying on a historic rule number. It cannot be bypassed by a contradictory screenshot flag or by
   listing an inapplicable area before a later comparison reference. Missing/invalid comparison locations
   remain pending; actual paired capture output includes both annotated images in Word. Ordinary textual
   material references and noncomparison template fields remain accepted without a second screenshot.
2. Planner transport/provider/empty-response failures finalize the attempt and planner as failed, preserve
   completed project originals and evidence, mark cross-review scopes pending and execute normal summary.
   Malformed-plan repair behavior remains unchanged. Cancellation still propagates with cancelled states.
   Safe exception type/code/status are recorded; raw exception text is not copied into the diagnostic.
3. A failed overlapped directory index emits `workflow.json` and `coverage.json` atomically using the
   existing ledger helper. All report pages, authorized rule IDs and material references remain present;
   actual index attempts are retained, unavailable semantic stages are marked not submitted, and successful
   visual observations are distinct from completed project audit. Partial visual pages and the visual
   manifest are linked. Creating the ledger adds no model request.

## Root verification

- **465 local tests passed** across two disjoint selections: 189 delivery/wrapper tests and 276
  workflow/index/evidence/provenance/summary/cross-group/visual tests.
- The previous independent three-finding reproduction was converted into acceptance assertions and passed
  again against the final implementation. This includes actual two-page image capture and DOCX embedding,
  summary invocation after timeout, and the early-failure page/rule/material coverage file.
- Linux staged source: **22 selected cases passed**, plus real child-process interruption/recovery and
  pre-model error probes. Page 9 was reused, only pages 1–8 resubmitted, and live-writer state was untouched.
- Staging failures were harness setup defects: missing temporary pytest shim/metadata and omitted test rule
  directory. Corrected the isolated harness, without installing packages in production or modifying runtime
  configuration. Tests use the server's existing Python 3.11 and document libraries.
- `git diff --check` passed; line-ending warnings concern existing working-tree files.

Artifacts: `C:/Projects/atlas/outputs/audit-flow-fixes-20261206/`.
Key receipts: `root-delivery-coverage.log`, `root-workflow-regression.log`, `probe-results.json`,
`stage-linux-validation.json`, `reviewed-manifest.json`, `reviewed-delta.patch`.

## Performance results and limits

The successful `send()` path previously persisted the same completed request in both the success block
and `finally`. Removed only the redundant checkpoint. The pre-submit and terminal checkpoints remain;
raw model responses and their identity/hash records are unchanged.

Independent benchmark executes the exact old/new `send()` and coverage code with real JSON disk writes:
300 pages, 25 concurrent synthetic project requests, 100 requests total, three alternating before/after runs.
The final measurement ran after the local regression processes had finished.

| Metric | Before | After |
| --- | ---: | ---: |
| Workflow/coverage JSON writes | 600 | 400 |
| Median local elapsed seconds | 4.876 | 3.381 |

This is 33% fewer send-path ledger writes and about 31% less local time for this benchmark. It excludes
cloud model latency and report rendering, so it is not an end-to-end customer-audit speedup claim.

The wider performance review confirmed that project/group calls are already parallel, index and vision
overlap, and summary does not repeat full report/material bodies. Cross planning depends on project facts;
summary depends on the resulting reviews. Removing those dependencies would change correctness.
Material reads remain sequential: identical-content material images share a digest-derived output path,
so naive concurrent parsing can collide. Existing historical real runs were dominated by model latency;
no new real-model benchmark establishes an optimal overall duration. No arbitrary page/token/model limit
or additional retry policy was added. Core 32 and vision 16 remain unchanged.

## Explicit scope limits / observations

- Text extraction failing before a page count/index exists is outside the observed overlapped-index-failure
  finding. This task does not claim the new ledger branch covers that earlier failure.
- The additional Windows child-process recovery probe hit an intermittent `WinError 5` during replacement
  of `visual.json` while the probe reads the same file. The affected visual writer is unchanged in this delta.
  Preserve `recovery-probe.log`; do not describe Windows process-recovery acceptance as passing in this run.
  The production target is Linux; its staged process-recovery probe passed. Do not generalize that result
  into Windows deployment certification.

## Deployment

Manifest: `f1d5a948a910d7b3397f301ccf1758341a63bc9decfcb81b6a71ca1971cb1d3f`.
Preflight found zero active audits, no source/config drift and readable audit databases.
Activated on 2026-12-06 at 10:51:12 Asia/Shanghai. Only the three reviewed runtime scripts were deployed.
Backup: `/opt/atlasclaw-backups/audit-evidence-f1d5a948a910-20261206T025112Z`.
Service health, extension assets, document/library lists, results, report preview and Word download
returned HTTP 200 (seven checks). Verified 216 source/protected hashes; configuration and model settings
were unchanged.

Against deployed Linux source, 22 selected tests passed in 14.72 seconds. The real child-process
recovery probe also passed: completed visual evidence was reused, only the unfinished group was
resubmitted, live-writer state remained unchanged, and pre-call failure diagnostics were retained.
These checks made no external model calls; they are not a fresh end-to-end customer report benchmark.
Receipts: `production-activation.json`, `production-verification.json`,
`deployed-linux-validation.json` under the artifact directory above.
