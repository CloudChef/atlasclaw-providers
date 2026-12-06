# Visual interruption and preparation diagnostics: root acceptance

Scope: the two findings in `audit-visual-recovery-20261204-second-review.md`. Luna implemented the provider changes; root reviewed the production-relative delta and independently exercised the public skill entrypoint. This is recovery/diagnostic validation, not a fresh customer document business-audit acceptance.

## Reviewed behavior

- A writer holds an OS advisory lock for its complete visual attempt. Recovery locks the explicit previous attempt directory before changing a protocol-marked `running` manifest. Live writers remain untouched; the OS releases the lock after process termination.
- The platform's normal retry creates a new output directory and supplies the previous attempt as its cache. Complete group bytes and checksums survive recovery; model identity, prompt, image, context and response validation remain required for reuse. Incomplete groups/pages/attempts become interrupted. Legacy running manifests without the writer protocol remain conservative.
- An explicit same-directory cache is rejected before writes, preventing evidence from overwriting itself. No implicit reuse is introduced.
- Preparation manifests exist before PDF opening, marker checks, image reads and prompt construction. Failures have stable preparation codes and source identifiers; arbitrary exception bodies are not added to public diagnostics.
- Report formatting reads both per-group and root preparation diagnostics. Human-readable resources distinguish missing images, unreadable PDFs, page maps, rendering and prompt construction. Local preparation failures are not attributed to model inference.
- Complete preparation page lists are retained, including reports exceeding 200 pages. Report text summarizes at most 30 missing pages while displaying the total; the manifest remains complete.

## Review corrections applied

1. Recovery was moved to the actual old-cache/new-output retry entrypoint rather than relying on same-output execution.
2. Same-output cache use is rejected before any manifest mutation.
3. Root-level preparation diagnostics now reach `_visual_failure_details`; a formatter-only category test had missed this integration gap.
4. PDF, rendering and prompt failures have distinct explanations; generic preparation errors are not mislabeled as invalid PDFs.
5. Material image records are `prepared` until submission, avoiding a false submitted state on prompt-building failure.
6. The newly introduced 200-page diagnostic truncation was removed. The old exception-string regression now asserts structured missing-page evidence and zero model submissions.

## Independent evidence

Artifacts: `C:/Projects/atlas/outputs/audit-visual-boundaries-20261205`.

- `probe_boundaries.py` starts a real child process, waits for group 2's persisted successful response, checks a live retry is refused without changing its manifest, then kills only that isolated child. A retry submits pages 1–8 and reuses page 9; group 2's response checksum is unchanged.
- The same probe rejects same-output reuse without changing evidence, exercises missing-image, incomplete-page-map, invalid-PDF and prompt-build failures with zero external model calls, and confirms all 299 missing pages of a 300-page report are retained.
- Windows acceptance artifact: `run-4f49092aeacd4e9c98e4ed1d3cef1e63/result.json`; three further complete repetitions passed (`windows-probe-0.log` through `windows-probe-2.log`).
- One earlier Windows probe child exited during preparation and the harness's default stderr decoder masked its traceback. The harness now explicitly uses UTF-8. That isolated failure is retained in `run-e17ddb337006457880b1d2a14a615011`; its underlying exception was not recovered. Subsequent repeats and the independent Linux probes passed; do not describe this as a diagnosed production failure.
- `stage-linux-validation.json` verifies the exact three-file deployment package on Linux in an isolated temporary directory before activation. No production job or model was invoked.
- Existing cache tampering/path traversal, identity/context mismatch, cancellation, partial-group preservation and workflow tests are included in regression.

## Release status

- Final provider regression: **1028 passed, 2 deselected in 179.42 seconds** (`provider-regression.log`). The excluded pre-existing baseline cases are `test_preparation_version_invalidates_old_desensitization_cache` (old version 8 expectation versus current 10) and `test_material_classification_and_prepare_excel_are_independent_of_compile_status` (old two-category expectation versus current three). Neither belongs to this repair.
- Root independently ran the visual/workflow focused suite: **91 passed** before the final complete-page-list amendment. Luna's follow-up focused run covered 105 cases; the final root full regression above includes the amendment and updated release assertion.
- Deployed to **192.168.12.153** at **2026-12-05 11:58 Asia/Shanghai**. Activation completed with health HTTP 200 and no active audits. Only three provider runtime/resource files were changed.
- Reviewed manifest SHA-256: `5914f0f8874370d0181af9d1d85a5717970444ff9295e446f2f4336392c142db`.
- Backup: `/opt/atlasclaw-backups/audit-evidence-5914f0f88743-20261205T035843Z`.
- `production-activation.json`, `production-deployment.json` and `production-verification.json` record activation and post-deployment checks. **216** source/configuration hashes matched the baseline plus the exact package. Core/environment/configuration and model configuration fingerprints remained unchanged.
- Seven HTTP checks returned 200: health, extension JavaScript, document list, standards list, existing results, existing HTML preview and existing Word download. These do not claim a new customer audit was generated.
- `deployed-linux-validation.json` repeats the real process-kill/live-lock/new-directory retry and preparation probes against `/opt/atlasclaw` source after deployment. Success-group resubmission was false, retained response hash valid, and the 300-page diagnostics check passed. The fixture used temporary directories and **zero external model calls**.
- The two original review findings are closed for newly protocol-marked visual attempts. Historical running manifests without trustworthy liveness markers are not automatically promoted into reusable evidence.
