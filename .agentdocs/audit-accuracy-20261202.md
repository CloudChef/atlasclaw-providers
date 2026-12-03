# Accuracy acceptance, 2026-12-02

## Verified defects and user correction

- The authorized workbook has two visible worksheets. Parsing both produced 91 entries (45 from `覆盖审核规则`, 46 from `Sheet1`). The user identifies the intended rule set as 46 entries. `Sheet1` is the corresponding numbered source, not an additional set to append. R71 in the baseline is source Sheet1 rule 26, not a genuine source rule 71.
- Use explicit administrator-owned worksheet selection for ambiguous Excel rule documents; do not infer by filename or hardcode a sheet name or rule count in code. Configure this existing authorized document to Sheet1. Preserve its ACL, tags and original file bytes. Freeze selection for each audit.
- Preserve unambiguous numeric source rule numbers. Never silently renumber conflicting definitions into apparently original rule IDs. Trace all runtime/presentation consumers before changing identity handling.
- Latest user clarification: rule count is never fixed at 46. Resolve the current user's authorized, selected sources each time; a 30-rule source selection audits those 30 source rules, retaining original numbers and gaps. Merge identical checks once while retaining every authorized source. Equal IDs with different requirements are not duplicates. Do not use title similarity or unit-normalizing Unicode transforms as a duplicate test; operative titles, requirements, severity, notes and embedded formula evidence matter.
- Rule spreadsheet drawings contain a mathematical formula omitted by text-only parsing. Extract drawings with source worksheet/cell anchors, submit selected-source images to the existing vision model, and carry observations into the text audit. Local code does not calculate business verdicts.
- Final report reconciliation duplicated already-disposed candidates under new IDs and marked the duplicates pending. Preserve identity mappings across project, summary, normalization and evidence delivery. Keep genuinely unresolved candidates pending.

## Acceptance procedure

1. Regression tests reproduce source sheet/ID selection, original embedded image propagation, and candidate linkage defects.
2. Root reviews subagent changes and runs relevant provider/skill/UI suites. No hardcoded answers, business math or source-specific verdict exceptions.
3. Back up deployed runtime and metadata, deploy verified changes to 192.168.12.153, configure Sheet1 without changing document permissions.
4. Subagent submits both original Chinese-named Word documents through AtlasClaw with the same three authorized materials. No expected-answer file or acceptance hints in model inputs.
5. Root inspects final Word and actual evidence: selected rule IDs R01–R46; color arithmetic and temperature photo checked using supplied formula/method; acceptable humidity not flagged; emission completion interval assessed under selected source rule 11; equipment-reference matches verified; no contradictory duplicate findings; confirmed issues have correct highlighted source screenshots. Missing or ambiguous evidence is stated honestly.
6. Record actual start/end times and model/backend timing from platform records. Fix discovered code defects and rerun rather than treating successful report generation as accuracy acceptance.

## Implementation ownership

- luna_rule_sheet_selection: selected_rules, standards API/UI and related tests.
- luna_excel_visual_source: material drawing extraction and model-input integration; coordinate selected sheet metadata with parser owner.
- luna_fix_candidate_linkage: delivery reconciliation and tests.
- Root: acceptance criteria, reviews, deployment coordination and independent final content verification.

## Findings from the first new production audit

- The selected-sheet snapshot contains exactly the 46 source IDs for this specific workbook. A separate authorized-source test covers 30 nonconsecutive IDs, duplicate source merging and exclusion of an unauthorized document; 46 is not a platform constant.
- The first production rerun detected both incorrect color differences (0.15 versus 0.12, and 0.25 versus 0.05), the 70.0-degree photo versus the specified 80±2 range, and the equipment ledger date mismatch. It did not classify the photographed 90.0 percent humidity as incorrect.
- Global review correctly moved the directory finding from project page 9 to the actual incorrect directory on page 2. However, `_check_global` demoted its final detail heading and retained the historical project detail as the evidence source. Correct final details must take precedence by explicit identity; historical raw responses must remain preserved separately and cannot override final coordinates or quotations. Regeneration must apply the same reconciliation to preserved raw model outputs.
- Text evidence for table rows split every cell into independent page-wide searches. A point number such as 2 matched unrelated digits in report numbers and other rows. Complete row/quotation matching must preserve spatial and token context; independently occurring cell values do not establish a verified quote. Do not guess coordinates or business verdicts.
- The generated Word repeats full finding cards, final details and historical project details. Customer-facing rendering must present each final finding once with its evidence, retain all selected-rule coverage in readable columns, and preserve original model responses as internal artifacts. Presentation fixes must not rewrite audit conclusions.

## Final deployment and acceptance

- Final guarded deployment to 192.168.12.153: backup `/opt/atlasclaw-backups/audit-evidence-final-20261202`, 36 runtime files, no remote source conflicts and health check passed.
- Both audits were performed through AtlasClaw by the trigger subagent; original durations 762.943 seconds and 863.968 seconds. Root checked reported business facts against source evidence. Pending rule totals remain 11 and 14; no claim of universal conclusive coverage.
- Full regression before the last presentation adjustment: 701 passed. Final presentation/regeneration focused suite: 41 passed. Actual second report explicitly withdrawn R38 detail removed, confirmed and pending details retained, R38 coverage retained.
- Platform API regenerated both official Word files without new model usage. Root inspected all 14/15 rendered pages and checked unique finding details, expected rule IDs, embedded images and server/download SHA equality. Original model responses, ACLs, tags and material bytes unchanged.
- Evidence and acceptance record: `C:/Projects/atlas/outputs/audit-evidence-final-20261202/acceptance.md`. Original audit runs remain under `C:/Projects/atlas/outputs/audit-accuracy-verify-20261202`.
- Requirements workbook D5/D31/D35 now explicitly covers dynamic authorized rule count, administrator worksheet selection, source numbering and duplicate merging; other values/formulas unchanged.
- No Git commit or merge performed in this verification task.
