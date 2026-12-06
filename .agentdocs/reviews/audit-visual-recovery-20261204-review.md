# Visual recovery review — 2026-12-04

Second review correction: two reproducible boundary gaps remain (abrupt-exit cache recovery and preparation-stage diagnostics). See `audit-visual-recovery-20261204-second-review.md`. The deployment/test facts below remain valid; the earlier unqualified no-open-items conclusion is superseded.

## Scope

Root designed and reviewed the repair; Luna implemented it. The repair covers successful sibling evidence retention, structured visual failure diagnostics, authenticated same-document retry reuse, and truthful visual stage progress. It does not change business audit rules, model configuration, concurrency, or model request limits.

## Review findings and corrections

- Partial failure now reads completed groups through the manifest, including nested response paths. A response must have successful group/page states, exact page membership, valid structure and a matching response hash. Invalid or unvalidated raw responses remain private artifacts and are not promoted as evidence.
- Successful group numbers and source page locations survive partial failure. Missing or corrupted complete records are included in the unavailable-page complement instead of disappearing from coverage.
- Cache reuse requires identical prompt, image content/metadata, pages/context, wrapper/system context and currently authorized model identity. The Core identity includes the actual selected credential fingerprint, endpoint/model identity, capabilities, effective settings and user/provider/skill context. Missing identity disables reuse. Changed credentials, permissions, inputs or response hashes cannot silently reuse old results.
- Retry enters through the normal API material snapshot and current role-access checks. The prior visual directory is confined to the same user's document. Each new retry stores its own verified copy and identity, supporting successive retries without losing the successful group.
- Core diagnostics preserve safe upstream HTTP status, error code, cause chain, finish reason and response metadata; response/prompt/reasoning bodies and credentials are excluded. Skill manifests retain diagnostics at attempt, group and aggregate levels. Material-image transcription has equivalent failure records. Format errors include structured expected/missing/duplicate/unexpected page headings.
- Cancellation drains outstanding tasks and preserves completed sibling records. Failure/partial/not-run progress is distinct from completed visual review.
- Root review corrected lost actual-call identity on corrected responses, lost identity on cache hits, generic wrapper HTTP categorization, incomplete diagnostic propagation, stale test mocks, category-schema mismatches across Core, skill and report rendering, and a replay-harness callback signature before accepting deployment.

## Complete execution-flow review

| Stage | Verified behavior |
| --- | --- |
| Inputs and authorization | Report and attachments remain user/document scoped. Selected shared materials and rule documents are checked against current role grants, frozen, and hash checked. Explicit retry revalidates grants before using the prior snapshot. |
| Preparation | Local scripts prepare/desensitize the report and parse selected materials. Read failures remain visible with their source identities; they do not silently disappear. |
| Index and visual work | Native report text drives project indexing. Independent index/visual work is started concurrently; visual groups are parallel, with per-page status and per-group raw response records. Successful siblings survive failures. |
| Project checks | Each project gets its complete selected page range, front matter, applicable visual observations, authorized rule definitions and the source catalog. The LLM retrieves needed standard/ledger/attachment passages through the evidence loop. Each retrieval and submitted range is recorded. |
| Cross-project checks | A separate LLM planner groups relevant facts and unassigned page scopes. Group-plan validation detects omitted scopes. Independent groups run concurrently and record rule responses and provenance. Local code does not make business findings. |
| Final summary | The summary receives project/cross-group results, source catalogs and coverage/provenance metadata, rather than the full report and all attachments. Additional original evidence can be fetched when needed. Unresolved upstream scopes require fresh evidence before they can be treated as settled. |
| Coverage and publication | Page, rule, material and stage evidence records are persisted. Missing/invalid coverage becomes an explicit unresolved result. Findings are normalized and evidence screenshots are checked; findings lacking verified annotated evidence are downgraded for review. Word output and preview remain available when audit stages are incomplete. |
| Performance | Text concurrency remains 32 and visual group concurrency 16. This repair saves repeated successful visual calls on an unchanged explicit retry; it does not claim to reduce every first-run model latency. |

## Verification

- Core bridge/runtime/binding-security regression after final diagnostic and cancellation changes: 58 passed.
- Full provider API and skill regression after all final changes: 1021 passed, 2 known pre-existing baseline assertions deselected (preparation version and material classification).
- Final page-validation diagnostic change plus workflow/handler/material-selection integration: 169 passed.
- Git diff whitespace checks passed. Only existing LF/CRLF normalization notices were emitted in the provider worktree.
- Actual Core/model replay on the original nine-page VOC report: attempt 1 had one controlled group failure and one successful real model response (101.683 s); attempt 2 submitted only the failed group and reused the successful response (121.007 s); attempt 3 reused both groups with zero model calls (2.395 s). Actual model calls were 1 / 1 / 0. Response hashes and actual-call identities were preserved.
- The replay harness caught its normal `SystemExit(0)` and mislabeled its final summary after all scenario assertions passed. The original artifact remains unchanged. Root independently re-read all three remote manifests and response files, verified hashes, validated loader output, checked nested 429 metadata at attempt/group/aggregate levels, and checked the report failure formatter. Acceptance is recorded in `live-replay-acceptance.json`. The harness entrypoint was corrected with a mocked-success regression; no additional model calls were made.
- Production activation completed on 2026-12-04 (Asia/Shanghai). AtlasClaw restarted, health returned 200, and the activation recorded zero active audits. The exact 12-file package was installed atomically with backup.
- Post-deployment full-flow re-review used byte-verified deployed sources: 216 code/configuration files matched the original baseline plus the reviewed delta. Model configuration fingerprint was unchanged. Health, extension JavaScript, document list, standards list, existing results, HTML preview and Word download all returned HTTP 200.
- No unresolved blocker was found in the four repair areas or their integration with the existing indexing, project, cross-project, summary, coverage and publication flow. This is a bounded code/test review, not a guarantee that every future LLM judgment is correct.

## Limits of the evidence

The old visual group's historical failure subtype cannot be reconstructed: the old code retained only the wrapper exception type. A previous identical-payload Core replay succeeded. The new diagnostics make future failures distinguishable; they do not establish an unsupported cause for that old failure.

Controlled visual recovery validation is not a fresh business-accuracy audit of every customer document. It verifies actual Core/model execution, evidence preservation and retry behavior, supported by API/workflow regression tests.

## Deployment receipt

- Manifest SHA-256: `f0b1d9e50edce92b1eeba3b5eef20c1405c468adfdaac5d62f0d7cdada647ad6`
- Backup: `/opt/atlasclaw-backups/audit-evidence-f0b1d9e50edc-20261204T103033Z`
- Local evidence directory: `C:/Projects/atlas/outputs/audit-visual-recovery-20261204`
