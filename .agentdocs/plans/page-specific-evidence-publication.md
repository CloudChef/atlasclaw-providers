# Page-specific findings and publication evidence

## User-approved contract
- Each Finding identifies one rule, one physical PDF problem page, and one concrete issue. Cross-page comparison goes into 对照依据. Normal comparison pages are not findings. Distinct errors on other pages receive separate IDs.
- Final IDs remain F-RXX-NNNN. LLM performs all business judgment; Python must not fabricate/split findings mechanically.
- Every confirmed issue requires a localized red annotation in its screenshot. Unlocatable evidence is pending review and cannot be counted as a confirmed failure. An overall report must still be generated.
- Raw model output remains immutable. Published Markdown, PDF, metadata, and API statistics must agree.
- Customer-facing report begins with compact file identity and audit conclusion; omit internal implementation narrative and metadata tables.

## Ownership and sequence
1. Luna style: prompt contracts and capture_evidence localized text/visual annotation metadata.
2. Luna presentation: publication formatting, delivery capture result validation, call evidence publication gate before rendering.
3. Luna review: pure publication gate, consistent findings/rules/summary, sync published Markdown on both normal and saved regeneration paths.
4. Root: inspect all diffs and call sites, run targeted regressions and PDF visual checks, deploy reviewed source, invoke normal provider audit on current uploaded report and review downloaded output.

## Evidence contract
- Optional Finding field 证据区域 uses [x0,y0,x1,y1] normalized to the full displayed page. Visual records supply the actual region; downstream prompts may not invent it.
- capture sidecar contains page, annotation_mode, annotated_rects. Only actual located text or explicit valid issue rectangles count; full-page fallback or screenshot border does not.
- Text sidecars also require search_complete=true: the entire query, every source line, or every exact cell separated by layout column whitespace must match. A matching sentence or equipment label from an otherwise unmatched narrative is insufficient. Prompt excerpts separate 前文/问题处/后文; extract only the labeled problem block, preserving multiline layout and internal literal characters.
- Delivery findings carry evidence_verified and verification_reason; all failures remain publishable with review status.
- Gate marks unsupported original confirmed findings pending and removes their final grade. A rule retains FAIL when another supported confirmed finding exists. A previous FAIL lacking any supported finding becomes REVIEW, never automatic PASS.
- When the gate downgrades a finding, replace its final disposition and explicit 判定依据/不规范说明 verdict fields with the pending reason; preserve source quotations and factual descriptions, and leave raw model responses intact.
- UI findings_review retains its existing rule-count meaning; do not introduce an unrelated schema change.

## Verification
- Preserve quotes, source names, business facts and appendix evidence; do not remove legitimate AI-rule names.
- Prove correct pixel annotation and no normal comparison-page capture; cover invalid/missing/rotated coordinates and full-page fallback.
- Mixed confirmed/pending findings under one rule, all-unverified failures, no-detail failures, withdrawn findings, final summary counts and regeneration paths.
- Real PDF review, downloadable server PDF, rule coverage and each confirmed finding single-page and annotated.
