# Audit evidence retrieval and page-number reliability

## Approved objective

Reduce real audit elapsed time without dropping report pages, authorized rules or relevant materials. Correct page-number findings that confuse Word conversion pagination with the author's original layout. Root designs and reviews; Luna implements. Existing deployment and working changes must remain intact.

## Evidence

The two real runs took 575.323 and 581.060 seconds. Each contained one project and two visual groups, so raising concurrency to 32/16 alone did not help. Project requests contained about 210k input tokens and summary requests about 220k because both repeated the entire ledger and standard catalogue. Original DOCX and converted/desensitized PDF page correspondence has not been verified against the customer's Word/WPS renderer; matching two converted PDFs cannot establish original pagination correctness.

## Contracts

- Keep complete project pages, authorized dynamic rule definitions, relevant visual observations and traceable evidence.
- `EvidenceStore(materials, report_text, page_count)` indexes only the authorized run snapshot. `catalog()` describes sources, `resolve()` performs requested read/search without business judgments, and `snapshot()` distinguishes retrieved from unread source positions.
- Model requests are JSON `evidence_requests` with stable `reference_id`, `operation` (`search` or `read`), terms or source ranges. `REPORT` refers to the complete report. All matching evidence is returned; no arbitrary count/content truncation. Unknown references and unreadable inputs return explicit errors. Final model responses retain the existing Markdown contract.
- Preserve per-call responses, hashes, source locations and timings. Requests with no new evidence are reported explicitly; no silent completion and no endless repeated identical retrieval.
- Projects run concurrently. Cross-project checks separately inspect grouped facts/results and pages not assigned to projects, retrieving original evidence when necessary. Final synthesis receives audit results and coverage, not report/material full text by default.
- Coverage records every physical page's assignment, every actual dynamic rule response and material retrieval. Local code must not mark a rule passed or treat retrieval as verification.
- Word conversion provenance is submitted to the LLM. Physical, printed and original editable-document pages are distinct. A converted-page mismatch alone cannot establish an original TOC defect; describe the specific uncertainty. Do not suppress defects supported by actual original-page evidence.

## Ownership

1. `luna_page_accuracy`: source pagination provenance, common evidence instructions, targeted tests; no workflow or project prompt builder edits.
2. `luna_evidence_store`: new evidence module and its tests; no runtime orchestration edits.
3. `luna_performance_design`: workflow, project/cross/summary prompt builders and dedicated templates, integration tests.
4. Root: interface review, combined regression, measurements with real AtlasClaw runs, report inspection and deployment after validation.

## Validation and delivery

- Test full retrieval, source isolation, all matches, empty/error cases, page ranges, duplicate content at distinct positions and truthful coverage.
- Test multi-round retrieval continuity, no-progress responses, independent project execution, cross-stage coverage, summary prompt absence of unrequested full materials, dynamic rule IDs and no-project reports.
- Re-run original two customer DOCX audits through AtlasClaw. Compare actual wall time and call tokens with preserved baseline; verify colour-difference and temperature findings, VOC elapsed-date finding, TOC provenance and readable Word evidence.
- Do not report performance gains from unit tests or concurrency settings. Do not claim deployments or GitHub changes without checking them.

## Native Word pagination evidence, 2026-12-03

- Root exported the unchanged customer DOCX through local Microsoft Word `DispatchEx` + `ExportAsFixedFormat` in read-only mode; the source SHA-256 remained unchanged. Native rendering is `C:/Projects/atlas/outputs/audit-evidence-20261203/native-word/source-native.pdf` (9 pages), with reviewed `page-3.png` and `page-4.png`.
- The native Word PDF's printed directory on physical page 3 lists the sample photos and test sample information on page 4, and the conclusion section on page 5. Physical page 4 visibly contains the incoming-sample photos and the “2. 测试样品信息” section. This confirms those directory entries against native Word pagination.
- The server LibreOffice conversion places the incoming-sample photos and test-sample-information start on physical page 3 and the conclusion section on page 4. Its automatic chapter numbering also differs from native Word, so these converter-generated page and numbering differences do not establish defects in the customer DOCX.
- DOCX preparation now records only structural booleans for automatic paragraph numbering and PAGE/NUMPAGES/SECTIONPAGES fields; it does not extract or send unredacted source paragraph text. Prompt contracts require conversion-only page/numbering discrepancies to remain pending review unless manual source numbering or verified native Word/WPS evidence independently confirms an error.


## Real validation, v2 (2026-12-03)

The same two original DOCX files, authorized rules/ledger/standard snapshots and OpenRouter model IDs were audited through the isolated AtlasClaw API. Root reviewed native Word pagination and the actual generated editable reports. Detailed evidence is under `C:/Projects/atlas/outputs/audit-evidence-20261203-v2`.

| Document | Baseline wall seconds | v2 wall seconds | Baseline tokens | v2 tokens | v2 LLM interval union seconds | v2 other seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 色差计算错误&照片温湿度错误.docx | 573.663 | 793.204 | 631611 | 370381 | 765.677 | 27.527 |
| 散发测试日期超过有效期.docx | 579.810 | 468.404 | 619828 | 369376 | 442.507 | 25.897 |

These are measured runs, not a guarantee of faster latency. The first run was slower despite lower input; its three visual calls ran concurrently for 210.722/220.644/307.306 seconds, followed by a 249.607-second project evidence continuation. Both documents contain one detected project, so they cannot demonstrate a 32-project concurrency speedup. No slow model call was aborted or truncated.

The v2 project stage actually retrieved authorized equipment and standard evidence before giving its judgment. Final summaries completed without format-repair retries. R33 temperature mismatch, both R43 colour calculations and R11 17-day versus 15-day limit were detected. R02/R17/R18 conversion-only discrepancies were not published as confirmed errors.

Final delivery verification found that R43's two quoted numeric rows had a repeated column-label prefix and ideographic spaces. The screenshot locator did not locate them and correctly withheld a confirmed finding. A narrowly scoped table-row localization fix and report-only regeneration are required before production deployment; the LLM audit results must remain unchanged. Report-only regeneration time must not replace the original audit benchmark duration.


## Final screenshot regression and deployment

- The table locator matches every quoted numeric row on a single geometric baseline and checks that its repeated column label belongs to the same adjacent ruled column. Missing/wrong rows, wrong headers, mixed ordinary text and partial numeric matches have regression coverage.
- API regeneration exposed a superscript regression: broad NFKC converted the equipment model m³ to m3. This was corrected before deployment; only layout whitespace is normalized, all substantive codepoints remain exact. Root independently ran the final screenshot/delivery suite: **93 passed**.
- Final report-only regeneration used AtlasClaw's existing `/report/regenerate` API. Usage remained 16 rows before and after, with zero extra model calls. The first document now publishes R19, R33 and R43 as confirmed, with verified red evidence (including both colour-table rows); the second retains R11 as confirmed and conversion-only R02/R17/R18 as pending with explicit reasons. Root inspected the actual red screenshots.
- Production received the reviewed 29-file provider allowlist at **2026-12-03 16:09 Asia/Shanghai**, manifest SHA256 `14174ace29979726f7930239c745121c3574e5fd32ad5ba9e40c37edc5d169cb`. Existing core/config hashes were preserved. Backup: `/opt/atlasclaw-backups/audit-evidence-14174ace2997-20261203T080934Z`.
- A first archive-upload attempt failed before provider-file replacement because Paramiko's exclusive mode lacked its write flag; the wrapper restored the running service. The upload helper was corrected to `wxb` and deployment then succeeded. This helper correction is outside product source.
- Post-deployment checks: service active; health, extension registry, audit UI asset, document list and shared standards API all returned HTTP 200. The authorized shared-library response was identical before/after. Full measured timing and call records remain under the v2 output directory; regeneration did not overwrite benchmark timestamps.

## Prompt duplicate-output reduction (2026-12-03)

- The rejected trial changed the four project/summary prompt templates to reduce repeated prose. Those four files have now been restored byte-for-byte to the v3 `source-baseline`; trial copies are preserved under `outputs/audit-evidence-20261203-v3/rejected-prompt-trial`. Trial-only assertions were removed while retaining the earlier prompt/workflow tests.
- Recomputed from the canonical `projects[0].completed_response_file` paths recorded in each v2 `workflow.json`, the two project responses were 13,616 and 12,832 characters; their `规则核查` sections were 1,541 and 2,203 characters. Both files have all 46 dynamic rule rows and three Finding headings. The earlier 14,925/13,854 and 2,919/2,712 estimates came from non-canonical files and should not be used. The section sizes are only a rough upper bound for removable duplication because unique reasoning must remain; the prompt change imposes no output limit.
- For the canonical v2 summaries, the confirmed-issue and pending-explanation paragraphs under `## 1. 审核结论` total 487 characters for 潮湿老化 (204 + 283) and 1,072 for VOC (257 + 815). These are paragraph sizes, not fully removable duplication: the revised opening can be shorter while each required table row retains its complete reason.
- The first v3 canonical project response (`projects/001-raw.md`) is 10,088 characters, 3,528 fewer than its v2 counterpart (13,616; 25.9%). This is not an isolated template measurement: v2 assigned PDF pages 3–9 to the project, while v3 assigned pages 4–9 and handled pages 1–3/10 in cross-review. Also, v2 retrieved the M02/M03 rows during project review, while v3 left those requests to cross-review; v3's cross-review response itself is 6,953 characters and its evidence retrieval adds further model input. The batch elapsed times were **1,594.661 seconds for v3** versus **1,261.608 seconds for v2** (v3 slower by 333.053 seconds, about 26.4%). The 25.9% project-response reduction therefore is not a whole-workflow saving and does not prove a performance improvement; this template trial is rejected and must not be deployed.
- The trial attempted to reduce the summary's repeated confirmed-issue facts and itemized pending causes while preserving complete reasons in every corresponding table row. The slower measured batch time provides no performance evidence for retaining that change.
- Output-character measurements are not a substitute for wall time. Do not deploy the four-template trial based on project-only character reduction; its templates have been restored to the v3 baseline and its trial copies retained for review.

### Root review boundaries

- Root rejected replacing per-rule pending evidence with references to another table. Every required rule/candidate row retains its original complete evidence/reason contract; only duplicate opening prose is removed. Summary Finding details remain unchanged because the existing appendix assembly does not explicitly distinguish reused details from changed page/quote/coordinate evidence.
- Root independently ran the prompt-builder, workflow and evidence-workflow regression suites: 124 passed before the rollback. The four trial template files are backed up and restored to the v3 baseline; no Python scheduling, model configuration, output limits or coverage changes were part of the trial.
- Material-image transcription currently has no reusable cross-run cache. It already overlaps report-page visual review; caching it would not shorten a run when page review is slower. Cache work is deferred rather than counted as a latency improvement. Any future cache must include authorized content, image/prompt hashes and effective model identity and must not reuse failures or bypass authorization.

## Excel evidence structural context validation (2026-12-03)

- The minimal Excel context fix preserves physical row boundaries and supplies reliable table/filter/print-title context to matching rows, including multi-line cells and merged header anchors. It adds evidence context metadata to model continuations without treating retrieved content as reviewed. This is an evidence-completeness change intended to avoid unnecessary follow-up retrieval rounds; it is not a business judgment or a measured performance claim.
- Root's combined regression suites passed **185 tests**. The targeted Excel/evidence/material suites also passed **29 tests**.
- Replaying the original M03 search (`Q/JLY J7110274D-2020`, `J7110274`) against the v3 workbook preserved the original matched physical row 380 and all prior matching rows. The old response was 620 characters; the new response was 683 characters and additionally included the complete structural header at physical rows 5–6, including the split column-label continuation cells. `read_material` took about **1.13 seconds** and evidence search about **0.015 seconds**; no LLM was called.
- Both isolated v4 real-report runs have completed. The measurements below show no overall latency improvement. Report-only regeneration verification and the four-file production deployment completed as recorded below.


## v4 real-run acceptance and performance limits (2026-12-03)

- Luna executed both original customer documents through AtlasClaw in the isolated 8001 service; root inspected the saved results and red evidence. These runs used restored baseline prompt templates plus the reviewed Excel context and explicit finding-merge fixes. No model/page/token cutoff was added.
- Original start/completion timestamps and model usage are preserved under `C:/Projects/atlas/outputs/audit-evidence-20261203-v4`; `v2-v3-v4-comparison.json` excludes report-only regeneration. LLM elapsed time is the union of call intervals, not the sum of overlapping calls.

| Document | v2 seconds | v4 seconds | v4 LLM seconds | v4 other seconds | v4 calls |
| --- | ---: | ---: | ---: | ---: | ---: |
| 色差计算错误&照片温湿度错误.docx | 793.204 | 713.124 | 670.650 | 42.473 | 9 |
| 散发测试日期超过有效期.docx | 468.404 | 674.668 | 646.499 | 28.169 | 8 |

- Combined wall time increased from 1261.608 to 1387.792 seconds (about 10%). One sample improved while the other regressed; this is not a stable performance gain. Most elapsed time is model-call latency. The records do not establish whether upstream queueing, reasoning or generation caused its variation.
- The VOC project retrieved complete M03 header rows 5–6 with its matched standard row, without a subsequent header-only request. This validates the evidence-context fix, not a guaranteed end-to-end speedup.
- Both workflows completed with all 46 rules in this authorized test fixture (the product still uses dynamically authorized rules). Confirmed results include the colour table errors, 70 C versus 80±2 C mismatch, equipment calibration mismatch, and VOC 17-day interval exceeding 15 days. Conversion-only pagination/numbering issues remain pending with reasons.
- Root found and fixed a false API format warning: the model's candidate-to-final-ID mapping table was interpreted as a final disposition table. The actual published enriched Markdown parsed as complete after the targeted fix, with four confirmed and three pending findings in the first report. Genuine missing final conclusions/evidence still remain pending. The separate report/API regression suite passed 85 tests; the earlier combined workflow/evidence suite passed 185 tests (overlapping suites, not a combined unique count).
- Project reviews are already concurrent. Cross-project review consumes completed project results, and final synthesis consumes both; simply launching these dependent calls together would change the evidence contract. Further scheduling redesign has not been implemented or credited as a gain.


## v4 report regeneration and production deployment

- Existing official `/report/regenerate` requests produced new attempts without re-running the LLM: `eedc7203b8d349288eb764f07dcaec81` and `68ef648603914280ba4dd559220ef8a5`. Original audit attempts, completion timestamps and model usage remain preserved. Regeneration artifacts are separately stored in `audit-evidence-20261203-v4/regeneration-validation`.
- Both regenerated reports have `completion_status=complete`, no pipeline warnings and all 46 fixture rules. This means processing is complete, not that all audit checks passed; rule-specific pending judgments and reasons remain. The first has four confirmed findings; the second retains the confirmed R11 date violation. Official HTML preview and Word download both returned HTTP 200 for both reports. Model usage stayed at 17 calls, with no added usage rows.
- Root deployed only the four reviewed provider files at **2026-12-03 19:32:58 Asia/Shanghai**. Manifest: `1dc5ec724a6f4ed88b73f9d7085f521ddb87a7baf39041ed1a9e6a872a1b0143`. Backup: `/opt/atlasclaw-backups/audit-evidence-1dc5ec724a6f-20261203T113258Z`. The active-audit count was zero before service restart; service health returned HTTP 200 afterwards. The four rejected prompt changes were not deployed.
- Packaging preflight protection tests passed 5 cases. Original core/config and prompt hashes were pinned; no model/provider credential or concurrency configuration was changed by this deployment. No GitHub commit or merge is claimed for this turn.

- Final production read-only checks returned HTTP 200 for health, extension icon/JavaScript, document list and shared standards. All three expected standards were ready; all four deployed source hashes, four preserved prompt hashes and protected core/config hashes matched. Isolated stage 8001 was stopped after verifying no active audits. Test documents remained isolated and were not copied into production. Receipts: `production-postcheck.json` and `regeneration-validation/stage-stop-result-after-regeneration.json`.
