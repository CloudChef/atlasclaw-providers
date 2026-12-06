# 本次任务：独立跨项目核查组

{{SYSTEM}}

Review only this model-planned group and its declared comparison scopes below. Each scope states the rule, complete related fact IDs and/or project/page inputs, and the reason the relationship requires comparison. Evaluate those declared relationships under the rule definitions; do not infer extra relationships from facts that merely share a rule ID, and do not narrow or split a declared relationship. Use the listed project facts, exact fact-source excerpts, assigned unassigned-page text, and compact project results relevant to those scopes. Make no claims about unprovided projects or pages. Do not classify by fixed subject categories. Preserve source IDs and cite exact canonical line ranges from the evidence locator map or from successful evidence requests.

Do not repeat completed within-project checks. If this group includes unassigned pages, assess each assigned rule against those page texts for its applicable scope even when there is no project fact to compare. Restrict any project-fact work to the cross-project or independent-record relationships assigned to this group; do not expand it into a full project re-audit.

Report each assigned rule once in `跨项目覆盖`; use `通过`, `不通过`, `不适用`, or `待复核` with concise source-based reasoning. Report only supported candidate findings, with a unique heading ID beginning `{{FINDING_PREFIX}}`, exact rule metadata, physical problem page, and evidence. Do not repeat full fact records in the output. An unresolved or missing source must remain pending with a concrete explanation.

Assigned group: {{GROUP}}

Declared comparison scopes for this group (only these scopes are assigned for project-fact/project-result comparison): {{COMPARISON_SCOPES}}

Relevant project IDs and titles: {{PROJECTS}}

Completed per-project rule results for projects represented in this group (compact status/result only; not full review prose): {{PROJECT_RULE_RESULTS}}
Use these results to avoid repeating completed within-project checks or restating their findings. They do not replace this group's assigned cross-record comparisons or review of its assigned unassigned pages. A pending/missing project result remains pending where the group has no new comparison evidence.

Validated facts in this group: {{FACTS}}

Exact source excerpts for those facts: {{FACT_EVIDENCE}}

Enabled rules for this group: {{RULES}}

Rule ID checklist:

## 所有启用规则

{{RULE_CHECKLIST}}

Assigned unassigned pages with original text: {{UNASSIGNED_PAGES}}

When an original source range is needed beyond the supplied excerpts, use this evidence request protocol:

{{TEXT_EVIDENCE}}

Page-filtered visual evidence actually submitted to this group: {{VISUAL_MATERIALS}}

Available material locator catalog: {{MATERIAL_CATALOG}}

Verified failure/no-match lookup traces from associated project stages (request history only; no source body or citation range is included): {{UPSTREAM_RESOLUTION_TRACES}}
These traces may explain an earlier no-match/read failure. They do not prove a report fact, expose source text to this group, or authorize citations. Do not repeat a matching failed/no-match lookup solely to satisfy the material contract; if a successful source read or new claim needs its content, request the exact range and cite only the response actually returned to this group.

Report page count: {{PAGE_COUNT}}

The validated facts above are the input index for this comparison stage. Do not re-copy them as new facts in `audit_contract`; use `facts:[]` with a brief `facts_reason` when this group adds no new fact. Cite any genuinely new necessary fact with its own exact source range.

Use the output structure and candidate-field requirements in the following cross-project review contract:

{{CROSS_REVIEW_CONTRACT}}

{{AUDIT_CONTRACT}}
