# Explicit pending-review reasons

User approval, 2026-12-02: every pending audit item must explain exactly why no conclusion can be reached. This is a bounded extension of existing audit reporting, not a request for a new autonomous retry engine or different business verdicts.

## Design

- Model-produced pending conclusions retain the actual checked facts, identify the unresolved document/page/field/clause/image and the specific cause, and state what additional evidence or processing would resolve it. Missing input, uploaded-but-unreadable input, illegible image details, missing acceptance criteria and conflicting evidence are distinct.
- Prompt contracts live under references. Avoid compulsory wording gates for otherwise specific reasons. No new call budget, hard report failure, fixed rule count or rule-ID-specific logic.
- If the model supplies only a generic reason, expose that the model did not explain the cause. Do not invent a missing file or a diagnosis. Reports remain available.
- Local evidence downgrades identify the actual finding and verification failure, including shared findings referenced by another rule. Explain system evidence-location/capture failure as such; never label it missing user input.
- Keep model pending reasons separate from local capture failures. Existing model reasons must not be prefixed with an unrelated assertion that the issue region could not be located.
- Preserve original model output, findings, dispositions, grades, source ACLs and timing. Report regeneration updates explanations only and must not require model calls.

## Ownership and validation

- Luna presentation: model prompt contracts and generic model-reason fallback.
- Luna evidence: publication gate, specific local evidence reasons and regression cases.
- Root: review scope and interactions; relevant tests; both saved real reports regenerated locally and through the platform after guarded deployment; verify every current pending coverage row retains a cause, R02 references R17 evidence failure correctly, real missing/illegible evidence reasons remain, verdict/counts unchanged, repeated rendering is idempotent, preview/download remain usable.

## Verification and deployment (2026-12-02)

- Root reviewed the helper boundaries and unchanged-text behavior; 201 focused workflow, publication, delivery and regeneration tests passed after regression corrections. The final source-context reason path passed 3 focused root tests; Luna also verified 13 regeneration cases.
- Full-suite discovery initially reported 713 passed and 8 failures: seven obsolete total-review wording expectations and one trailing-newline preservation regression. These were corrected and covered by the focused rerun; no claim of a subsequent full-suite run is made.
- Root rejected the first server output because source-context captures still hid the explicit search failure. The final fix propagates the recorded search_complete=false reason for text captures without changing evidence acceptance or business verdicts.
- Final guarded deployment backup: /opt/atlasclaw-backups/audit-pending-reasons-final-20261202. Health and source hashes passed.
- AtlasClaw officially regenerated both saved reports. Root checked all 46 selected rule statuses in each report against the previous output and read all 11/14 pending reasons. R02/R17 explicitly identify incomplete original-text location and the resulting red-box verification failure. Both Word documents were rendered for visual QA (14/15 pages).
- Existing model response hashes, source files, material ACLs/tags and business counts are unchanged. No new model usage rows were recorded. Preview and download endpoints returned 200. Original audit timing is preserved in the acceptance records.
- Acceptance artifacts: C:/Projects/atlas/outputs/audit-pending-reasons-final-20261202/regenerated-reports/root-pending-reason-check.json and final-delivery-verification.json.
- This turn does not commit or merge the existing working-tree changes.
