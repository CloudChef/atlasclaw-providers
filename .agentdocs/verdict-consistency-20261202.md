# Audit verdict consistency and fresh-run acceptance

## Authorized work

The user requested complete reruns of two supplied reports, then asked for an audit-list toolbar adjustment and visible percentage progress. After seeing a report with an unexplained pending verdict and contradictory duplicate findings, the user explicitly asked for subagents to fix it. Luna implements; root reviews and verifies; AtlasClaw performs actual model audits.

## Observed failures

- Fresh report 91b9d61d8aaf46f4a8dea932fba8852d / attempt 369c5cb934da4882b272f8411409a451 completed after 986.093 seconds but fell back after a delivery ValueError. Stable ID mapping occurred after canonicalization, so a final mapped finding and its project copy became duplicates. The delivered report showed conflicting duplicate rows, zero confirmed findings and unexplained pending totals.
- Fresh report ec99534c27354657951e51816306b19a / attempt 1ae9235374c94f11934702389ca97e5d completed after 570.457 seconds but an obsolete global-only ID namespace check rejected both model summaries. Its shell marked all 46 selected rules pending despite substantial model findings.
- The first model overlooked a formula already supplied in the authorized Excel image transcription and treated absent optional report attachments as pending despite the rule's explicit not-applicable condition. Fix evidence-use instructions, never fabricate business verdicts locally.

All original responses, outputs, model usage and source hashes are preserved under C:/Projects/atlas/outputs/audit-full-rerun-20261202.

## Design and ownership

- Technical Luna: validate summaries containing both existing project candidates and new global findings; resolve explicit ID mappings before deduplication; preserve the final summary's authority; keep genuinely conflicting evidence distinguishable; correct real delivery errors. Accept valid model structure without obsolete naming gates. Preserve authorization of actual rules.
- Presentation Luna: every overall verdict includes its substantive basis. Confirmed findings and unresolved rule/finding reasons must be consistent with the final tables. Do not depend on one legacy phrase to insert reasons. Include unresolved rules without a Finding, preserve existing useful model explanations, remove empty technical headings, and externalize report wording. Intermediate per-project IDs must remain unique; normalize final published IDs to F-Rxx-0000.
- Root: review both deltas together, replay both current real outputs through actual rendering, test regressions, deploy with backup, then ask the trigger subagent to run both existing documents through the official retry API. No manual editing of model conclusions.

## UI work already deployed

Audit toolbar no longer contains Select this page; Upload is at the right of that toolbar. Running rows use actual backend progress and a subtle animated bar with reduced-motion support. JS cache version 25 and CSS version 20. All 75 UI tests passed; root confirmed the toolbar in Edge. Static-only deployment kept service PID 110931 unchanged. Backup: /opt/atlasclaw-backups/audit-ui-toolbar-progress-20261202.

## Acceptance

- No duplicate active Finding IDs, contradictory duplicate dispositions, empty issue rows, missing reason-only conclusions or swallowed delivery ValueError.
- All rules actually selected from the authorized snapshot are covered with traceable IDs and specific reasons for pending conclusions.
- Color report: detect measurement points 2 and 6 only (0.15 versus calculated 0.12; 0.25 versus 0.05), detect 70 degrees versus required 80 +/- 2, do not report humidity 90 as outside 90 +/- 5. Do not apply the emission-specific 15-day rule to humidity aging.
- VOC report: detect the 17-day completion interval against its authorized 15-day rule, the standard version mismatch and the explicitly specified unit formatting rule. Root visually confirmed that pages 3 and 8 reuse the same sample photo; its finding requires both evidence images.
- No supplied report-specific attachments means follow the selected rule's applicability condition; do not mislabel the standard catalog as the full standard or as a report attachment.
- New retry setup is prepared under C:/Projects/atlas/outputs/audit-verdict-rerun-20261202. It must wait for reviewed deployment and root GO, use the two existing IDs with {retry:true}, preserve frozen materials and prior runs, and record actual end-to-end/model timing.

No commit or merge has been requested in this turn; retain unrelated dirty work.
