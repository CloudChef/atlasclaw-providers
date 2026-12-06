# Report sections deployment and acceptance

## Change and review

User requested removal of standalone structural-missing and material-completeness sections, retaining genuine issues and pending reasons in the rule results. Both active model templates and summary contracts now instruct this layout. The saved-report API reuses original model Markdown, so the publication layer also consolidates old sections into coverage without changing raw data, rule outcomes or findings.

Luna implementation was reviewed by root. Corrections covered real coverage headers (`#`), relative table indexing, custom authorized rule IDs, non-table missing-content notes, unknown record rows, empty values, section boundaries and display-heading aliases. No rule verdict is inferred by the new presentation pass. If a usable coverage table is absent, the original sections are conservatively retained rather than silently losing restrictions. The existing appendix-fallback machine-field difference on repeated presentation is unchanged and outside this delta.

## Validation

- Root local prompt, HTML/Word rendering and saved-report regeneration selection: **88 passed**.
- Isolated Linux staging of the exact seven deployment files: **70 passed**.
- Initial Linux harness attempt stopped at a mismatched temporary-directory prefix assertion; the harness prefix was corrected before any production changes.
- Preflight: no active audits, no source/config drift. Configuration and model settings stayed unchanged.
- Deployed source/protected-file verification: **217 hashes** matched; seven health/UI/list/result/preview/download requests returned HTTP 200.

## Actual report

Selected `散发测试日期超过有效期.docx`, document `ec99534c27354657951e51816306b19a`.
Used the actual owner-scoped `POST .../report/regenerate` API. No fresh model review was requested.
Prior attempt `85ebf832ec7347f48ae5b22f13ff3cb5` remains preserved; new attempt is `45b6a9a5263b4966a5524696dc8c2c50`.

Compared actual before/after Word artifacts, canonical verification JSON and raw model files:

- No standalone structural-missing or material-completeness/audit-record headings; no empty structural table.
- All **46 rule results** retain their original status and reason text: 24 pass, 3 fail, 11 review, 8 not applicable.
- The **3 confirmed findings** and severity totals are unchanged; all 12 detail tables and 24 pending-section paragraphs remain.
- All **4 embedded evidence images** retain identical content hashes.
- Eight old-record limitation fragments and the native-DOCX-pagination restriction remain visible under coverage. Routine read-count text and the empty structural claim are absent.
- `audit-raw.md` and `audit-main-raw.md` are byte-identical to the originals.
- Actual Word download content hash matches the generated file; preview and download both return HTTP 200.

## Receipts

Artifacts: `C:/Projects/atlas/outputs/audit-report-sections-20261206/`.
Primary receipts: `report-acceptance.json`, `regeneration-collect.json`, `production-activation.json`, `production-verification.json`, `stage-linux-validation.json`.

Manifest SHA256: `b58dfae754fd02d2599957fe33a8ed4990f74bda78de057033165b3e7daf8bf8`.
Backup: `/opt/atlasclaw-backups/audit-evidence-b58dfae754fd-20261206T052049Z`.
Deployment: 2026-12-06 13:20:49 Asia/Shanghai; regenerated report: 13:21:20.
Customer copy: `散发测试日期超过有效期_审核报告_20261206_132120.docx` in the artifact directory.
