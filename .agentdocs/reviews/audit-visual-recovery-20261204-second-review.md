# Visual recovery — independent second review

Date: 2026-12-04 (Asia/Shanghai)

## Conclusion

The previous acceptance statement was too broad. The normal caught-error retry scenario still passes, and production contains the reviewed package, but two additional failure boundaries are reproducibly incomplete. They are not fixed by this review. No production code or model configuration was changed.

## Findings

### P2: Abrupt worker termination prevents recovery of completed groups

Locations: `skills/audit-report/scripts/audit_visual.py:435`, `:500`; `api/store.py:453`.

Both completed-group loading and retry-cache loading reject a manifest whose overall status remains `running`. A worker killed after one group completes leaves exactly that state: the group's status is `complete`, its response file and hash are valid, but the aggregate state was never finalized. Restart recovery only updates the document database row to `failed`; it does not reconcile the visual manifest.

Independent reproduction starts a local fixture worker with group 1 blocked and group 2 completed, waits until the completed response is persisted, and kills only that fixture process. The resulting manifest is `running`, group 2 is `complete`, and the response hash verifies. The loader returns zero completed groups. An unchanged retry submits both `[1..8]` and `[9]`, including the previously successful group.

Impact: successful files survive on disk, but recovery does not consume them and the user pays/waits for repeated vision calls after an abrupt restart. This contradicts the unqualified claim that successful groups are always recovered.

Required repair: reconcile a confirmed interrupted prior attempt before reuse, retain complete groups after structural/hash/identity validation, and record interrupted groups explicitly. Do not simply accept a still-active attempt's `running` manifest without checking attempt ownership/liveness.

### P2: Preparation failures occur before diagnostic manifests exist

Locations: `skills/audit-report/scripts/audit_visual.py:48`, `:66`, `:77`, `:675`, `:710`; `skills/audit-report/scripts/run_document_audit.py:1254`.

Embedded image existence/read checks and prompt construction happen before `material-visual.json` is initialized. Opening the report PDF and splitting/validating its page markers likewise happen before `visual.json` is initialized. Exceptions from these paths bypass the new structured diagnostic records.

Independent reproduction supplies a missing embedded image and, separately, a nine-page PDF with only the first native-text page marker. Both fail with `ValueError` before any model request; neither writes its diagnostic manifest. The embedded-image report formatter then emits only: “嵌入图片的视觉转录未完成，相关图片内容待复核：视觉页组未能完成核查。” It does not identify the missing source or the preparation error.

Impact: callers can see an incomplete stage and an exception type, but cannot determine the actual reason from the new diagnostic manifest/report path. These are local preparation failures, not LLM failures.

Required repair: initialize stage records before preparation and wrap preparation, submission and validation in one diagnostic lifecycle. Retain safe source identifiers and expected/missing page metadata, distinguish preparation failure from model failure, and render the corresponding reason.

## Evidence and checks that still pass

- Production was rechecked read-only: 216 source/configuration hashes match the baseline plus the reviewed 12-file package. Health, extension JavaScript, document/standard lists, existing results, HTML preview and Word download return HTTP 200.
- The earlier actual Core/model replay artifacts were independently revalidated: the normal caught failure preserves successful group 2; the next attempt reuses group 2; the third reuses both. Response hashes are unchanged and actual call counts remain 1 / 1 / 0.
- New boundary reproduction uses synthetic callbacks and temporary local files only; external model calls: 0; production mutations: 0.
- Reproduction script: `C:/Projects/atlas/outputs/audit-visual-recovery-20261204/recheck/probe_boundaries.py`.
- Reproduction result: `C:/Projects/atlas/outputs/audit-visual-recovery-20261204/recheck/run-a568963e81144c98a0d9bc8405a9313f/result.json`.

## Validation scope correction

2026-12-05 follow-up: both findings above were repaired, independently validated and deployed. See [visual boundaries acceptance](audit-visual-boundaries-20261205-review.md) for real process-termination evidence, preparation diagnostics and the exact deployment receipts. Historical running attempts without the new writer protocol remain conservative.

The prior live model validation covered the vision bridge, group retention and cache retries. The production HTTP smoke check opened an existing report. Neither is a fresh end-to-end customer report audit through the deployed UI/API followed by verification of a newly generated report. Passing those checks should not have been described as complete business-output acceptance.
