# Four-section customer report acceptance

Supersedes the section layout in `audit-report-customer-sections-20261206.md`.

## Accepted contract

The customer report has four chapters: 审核结论, 已确认问题, 待复核检查, 审核规则检查结果. N/A reasons remain with their rules. Separate structural-missing, observations, execution-record and generic limitations sections are omitted. Existing rule/finding decisions are not re-audited or changed.

Luna updated the templates, skill instructions, presentation resources and assembly. Root reviewed and corrected pending-reason preservation, including standalone prose and wrapped bullets. Review caught loss of appendix-derived pending details and same-rule/different-cause suppression; both were fixed before deployment. Repeated publication preserves reasons without reintroducing the legacy catch-all.

## Validation

- Root local regression: 91 passed across report rendering, DOCX, prompt contracts and saved-report regeneration.
- Exact seven-file deployment delta tested on isolated server Python: 73 passed.
- Real saved Markdown and already-published Markdown both produce the four sections, all 46 rule rows, six finding detail blocks and four screenshot references.
- Actual regenerated Word compared with its prior version: 3 confirmed findings; PASS 24 / FAIL 3 / REVIEW 11 / NA 8; 12 unchanged finding detail tables; all 24 pending-section paragraphs retained; four embedded images have identical hashes. Both raw model outputs are byte-identical.
- All 12 pages of a rendered copy of the final Word were inspected; no clipping or overlap was observed. Existing styles were retained.

## Deployment and regeneration

Deployed to `192.168.12.153` at 2026-12-06 13:54:39 Asia/Shanghai. Manifest SHA256: `5da0c09cd787d94eeadd03c3b8446c15ffdc5567121870147a6d6ee1bf756d86`.

Backup: `/opt/atlasclaw-backups/audit-evidence-5da0c09cd787-20261206T055439Z`. Core/config and model settings unchanged. All 217 expected deployed source/config hashes verified; health, provider UI, list and report endpoints returned HTTP 200.

AtlasClaw's saved-report regeneration API regenerated `散发测试日期超过有效期.docx` at 13:55:11, document `ec99534c27354657951e51816306b19a`, attempt `270ef4d725624efb849ea6bbeee0ee19`. No new LLM business audit was requested. HTTP preview/download verified; downloaded Word matches the server artifact SHA256 `1916269ea5a719230deaf5b88b095bfc4313c00ffdde8d29ca4335bbbc6e43d4`.

Receipts and final artifact: `C:/Projects/atlas/outputs/audit-report-four-sections-20261206/`. This task did not commit or merge Git changes.
