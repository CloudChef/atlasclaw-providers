# Customer report sections

## Requirement

Remove standalone structural-missing and material-completeness/audit-record sections from newly generated reports. An empty missing-content table is not useful to the customer. Actual limitations belong to the corresponding enabled-rule result; confirmed violations also belong to the findings list. Pending conclusions must retain the specific missing or unreadable evidence, source location, impact and required follow-up. Removing a section must not change a pending result into a pass or a failure.

## Scope

Update both active model report templates and their summary contracts, plus the matching skill documentation. Keep rule coverage, finding evidence fields, screenshots, statistics and supplementary observations unchanged. The current provider uses `build_summary_prompt`; `batch_audit.build_markdown` has test callers only and is outside this adjustment. Do not regenerate historical reports or deploy without carrying out and recording that separate action.

## Verification

Review assembled prompts for authorized-rule and legacy-rule paths: no standalone removed sections, no contradictory mandatory-section instruction, and explicit preservation of actual rule limitations. Run prompt and report rendering regression tests. No external model call is required for this template change; tests cannot prove that every future model response follows the contract.

## Result

Luna implemented the template/contract changes; root reviewed both paths and added authorized-rule prompt assertions. Initial template validation passed 23 prompt tests and 44 rendering tests.

The user subsequently authorized deployment and regeneration. Saved-report regeneration does not call the model, so it also required a presentation-only consolidation pass. Luna implemented it and root corrected header, row indexing, authorized-ID, prose and boundary handling through review. Concrete old-record limitations are retained under coverage; raw model outputs and business verdicts are unchanged. Final root local selection passed 88 tests; isolated Linux staging passed 70 tests.

Deployed to 12.153 on 2026-12-06 at 13:20:49 Asia/Shanghai. AtlasClaw's owner-scoped regeneration API generated the selected Word report at 13:21:20. See [deployment and acceptance](../reviews/audit-report-customer-sections-20261206.md). No Git commit was made in this task.
