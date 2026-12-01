# Report preview entry

## Approved requirement (2026-12-01)

The user wants the report link labeled `审核问题报告`, without a Word format label. Clicking it previews the report, rather than downloading a DOCX or regenerating the report.

## Implementation boundary

- Reuse the existing owned HTML report route and `reportPreviewUrl` / `openInlineReport` frontend helpers.
- Current DOCX and historical PDF/HTML reports use the same preview action where the server permits viewing results.
- Consolidate modal report actions into one preview action; retain its embedded preview.
- Preserve DOCX generation and authenticated download API contracts for existing integrations. No new model call, report conversion, or data migration is required.
- Retain Word in the supported upload-format description.
- Increment static UI asset version from 18 to 19.

## Additional user feedback in the same task

- Remove the audit document table's Actions column and the View result link. Deletion stays in the toolbar.
- Completed results retain only the desensitized document and audit findings report preview links.
- Show a red result icon for confirmed findings, green for a completed clear result, and amber for unresolved review results. Icons include accessible labels.
- Add an audit time column using the published report's `report_generated_at`; missing times remain empty rather than substituting upload/update timestamps.
- Keep pending audit start and failed retry reachable in the status cell after removing the Actions column.
- Add a Supplementary materials column before Status, showing only the attached documents used in the current audit, not shared standards. Use the frozen manifest for started audits and owned current attachments before auditing.
- Verify user directory isolation and ownership enforcement for uploaded reports, attachments, and audit input snapshots. Keep shared standards role-scoped and shared.

Production read-only inspection found 11 reports under their tenant/user/document directories and no uploaded attachment records. No path violations were found; two-user fixture tests must cover attachment isolation.

## Verification

The production historical report used to reproduce the PDF-preview issue already returns inline HTML successfully at `/report?preview=html` (HTTP 200). Verify list and modal actions, browser click behavior, and no POST/download request when previewing.

## Completed review and release

- Added `audit_attachments` from frozen audit inputs and `audit_rule_counts` from saved verification data. Shared library documents are excluded from the supplemental column.
- Root corrected incomplete frontend edits, removed duplicate/obsolete helpers and DOM references, retained start/retry/re-audit under Status, and added responsive table styles and accessible red/green/amber indicators. Green requires completed rule verification with PASS > 0 and no FAIL, review, or confirmed findings.
- Backend material/handler/storage checks passed (92 tests before the count field addition); updated handler suite passed 69 tests. Final frontend suite passed 64 tests.
- Browser fixture verified actual preview link navigation, zero download events, zero POST requests, supplemental names, new columns, and no document-level overflow at widths 375/1280/1440/1920.
- Deployed five provider files to 192.168.12.153, static assets v19. Backup: `/opt/atlasclaw-backups/library-toolbar-20261201-192620`. Source/served asset hashes matched the release manifest and `/api/health` returned 200.
- Live verification created two temporary users, each with a report and attachment. Eight cross-user GETs and two cross-user deletion attempts were denied; owner access and physical tenant/user/document paths passed. Temporary documents and users were removed afterward.
- Actual saved report preview returned HTTP 200, HTML, and inline disposition. No audit/model execution was triggered by verification.
- No Git commit/push was performed in this turn.

## Timestamp display follow-up

The user confirmed year/month/day/hour/minute: `YYYYMMDD HH:mm`. The shared formatter now renders this fixed 24-hour format in the browser's local timezone for upload, audit, and library timestamps. Empty/invalid values remain `—`. All 64 UI tests and direct date-format checks passed. Deployed only app.js and index.html (script v20), verified both served hashes and health 200; backup `/opt/atlasclaw-backups/report-preview-ui-20261201-202811`.

## Empty cells and filename column follow-up

The user subsequently requested blank cells for missing data and removal of the file-type badge from the audit table's filename column. Removed the badge in that row renderer and changed UI missing-value fallbacks from `—` to empty strings, including timestamps, supplemental files, uploader, and result details. Filename extensions remain part of the actual filename. The setup report card is unchanged. All 64 UI tests passed. Deployed app.js and index.html (script v21), verified both served hashes and health 200; backup `/opt/atlasclaw-backups/report-preview-ui-20261201-205327`.
