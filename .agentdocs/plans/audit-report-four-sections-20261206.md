# Four-section customer report

## Approved output

1. 审核结论
2. 已确认问题
3. 待复核检查
4. 审核规则检查结果

The rule-result table includes pass, fail, not-applicable and pending results. Separate N/A, supplementary-observation, structural-missing and execution-record chapters are removed. No renamed catch-all such as 其他资料限制 or generic 未核实事项/文本证据限制 lists are published. Actual rule/finding reasons and evidence remain authoritative; publication does not change raw model decisions or infer findings.

## Implementation ownership

Luna updates active templates/contracts/skill instructions, publication resources and presentation logic, with tests. Root reviews real saved-report behavior, validates locally and with isolated Linux source, deploys the reviewed delta, then calls AtlasClaw's owner-scoped regeneration API. Existing raw artifacts remain preserved; no new LLM business review is requested.

## Acceptance

Use `散发测试日期超过有效期.docx`, document `ec99534c27354657951e51816306b19a`, latest pre-change attempt `45b6a9a5263b4966a5524696dc8c2c50`.

Compare actual Word files and verification data: exactly four public chapter headings; 3 confirmed findings, all 46 rule outcomes and reasons, all 11 pending-rule causes, 12 finding-detail tables, 24 pending-section paragraphs and 4 embedded screenshots retained. Preserve raw model files byte-for-byte. The eight N/A standalone explanations were manually compared with coverage: each already has a substantive equivalent rationale. Do not append a second differently worded copy merely because strings differ. An empty/missing canonical reason may use the matching N/A reason as fallback. Remove the previous generic limitations block without removing canonical reasons.

Artifacts: `C:/Projects/atlas/outputs/audit-report-four-sections-20261206/`. No commit or merge is requested for this task.

## Completion

Implemented, root-reviewed, tested and deployed on 2026-12-06. AtlasClaw regenerated the selected saved report successfully. All stated acceptance comparisons passed; the rendered Word was visually inspected across all 12 pages. See [acceptance record](../reviews/audit-report-four-sections-20261206.md) for counts, receipts and deployment identifiers.
