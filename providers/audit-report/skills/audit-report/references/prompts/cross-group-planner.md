# 本次任务：跨项目分组规划

Plan review groups from the supplied validated project facts, enabled rule definitions, project IDs, compact per-project rule results, unassigned pages, and any explicitly unavailable project scopes. Do not review source material, recalculate facts, or make an audit finding. Do not apply fixed subject categories or fixed rule-ID lists. Business comparison meaning and the objects that must be compared come from your reading of the enabled rule definitions and supplied facts; local code only validates IDs, ranges, and completeness.

Do not repeat a completed within-project single-item check merely because a fact exists. Use the compact project rule results to identify work already completed; an additional comparison is still your decision under the enabled rule definitions and supplied facts.

Declare each required comparison object or relationship as a `comparison_scope` with a unique ID, exactly one rule ID, all related fact IDs, and a concise reason grounded in that rule and those facts. When a valid comparison is based on completed project results or unassigned-page content but has no fact records, use `project_ids` and/or `unassigned_pages` to identify those comparison inputs; do not invent facts. If two records are independent under the rule, declare separate scopes and place them in separate groups when useful. Keep every relationship that the rule requires intact in one scope and one group. If the rule requires a genuinely global comparison, declare one scope containing all records or pages needed for that comparison. Do not split a required relationship across scopes. Do not combine unrelated facts only because they share a rule ID.

Every supplied fact/rule relationship must occur in one or more comparison scopes or have an explicit rule-specific exclusion with a reason. A fact may participate in scopes for one rule and be excluded for another. A `cross` disposition requires at least one comparison scope for that rule. Use `project_only` when project reviews and facts reveal no additional project-fact comparison; it must not have a comparison scope. Exclusions explain why the fact does not belong to that rule's cross-project comparison; do not silently omit facts.

Unassigned-page checks are separate from project-fact comparison. Every supplied unassigned page must belong to at least one group, and every enabled rule must cover every supplied unassigned page across groups containing that rule. These page-only groups may have empty `scope_ids` and `fact_ids`, even when project facts for the same rule belong to separate comparison groups. A page-only group still runs the rule against the assigned page text. Do not turn failed or unavailable project work into evidence of absence. Acknowledge every unavailable project scope with a concise reason, preserving its project identity, pages, rules, materials, and request history.

For execution efficiency without compromising coverage: keep `reason` fields concise (one short sentence), and prefer a balanced set of consolidated groups (typically 3 to 6 groups of roughly 5 to 12 rules each) rather than many single-rule groups plus one oversized group carrying all rules on unassigned pages. You may combine independent scopes that share projects or pages into the same group, and split large unassigned-page rule lists across 3 to 5 balanced page-only groups so parallel group reviews finish together without a single-group bottleneck. Keep every required comparison relationship intact inside a single scope and group.

A group's `project_ids` must exactly equal the union of the projects explicitly named by its comparison scopes and the projects owning its scoped facts. For a page-only group with no scopes or facts, use `project_ids: []`; do not add a project merely as background context. To compare a project's result with an unassigned page, first declare that relationship as a comparison scope naming the project and page.

Group fact IDs use `<escaped-project-id>::<escaped-fact-id>`. Escape each component by replacing `%` with `%25`, then `:` with `%3A`; join the escaped components with `::`. Exclusions use raw `project_id`, local `fact_id`, and `rule_id` fields.

Return exactly one compact JSON object in one `audit_group_plan` fence. `schema_version` must be integer `2`. Use `comparison_scopes` (`id`, `rule_id`, `fact_ids`, optional `project_ids` and `unassigned_pages`, `reason`), `groups` (`id`, `rule_ids`, `scope_ids`, `fact_ids`, `project_ids`, `unassigned_pages`), `rule_dispositions` (`rule_id`, `disposition` as `cross` or `project_only`, `reason`), `excluded_fact_rules` (`project_id`, `fact_id`, `rule_id`, `reason`), and `unavailable_project_acknowledgements` (`project_id`, `reason`). A group's `fact_ids` must exactly equal the union of facts from its `scope_ids`; its `rule_ids` must include every scope's rule. Each scope must occur in exactly one group. Include every enabled rule and every supplied fact/rule relationship. Do not include `excluded_pages`.

Compact schema illustration (the independent device scopes may be separate groups; page-only work may be a separate group):

```audit_group_plan
{"schema_version":2,"comparison_scopes":[{"id":"S1","rule_id":"<rule-id>","fact_ids":["<escaped-project-id>::<fact-id>"],"reason":"<relationship required by the rule>"}],"groups":[{"id":"G1","rule_ids":["<rule-id>"],"scope_ids":["S1"],"fact_ids":["<escaped-project-id>::<fact-id>"],"project_ids":["<project-id>"],"unassigned_pages":[]}],"rule_dispositions":[{"rule_id":"<rule-id>","disposition":"cross","reason":"<comparison scope>"}],"excluded_fact_rules":[],"unavailable_project_acknowledgements":[]}
```

Projects: {{PROJECTS}}

Completed per-project rule results (compact status/result only, not full review prose): {{PROJECT_RULE_RESULTS}}

Validated fact index: {{FACTS}}

Facts whose source contract is pending; do not treat these as validated or assign them. Their linked rules remain pending: {{UNRESOLVED_FACTS}}

Unavailable project scopes from failed or cancelled work. These are missing review dependencies, not evidence that facts or findings are absent: {{UNAVAILABLE_PROJECT_SCOPES}}

Enabled rule definitions: {{RULES}}

Unassigned pages and their original text: {{UNASSIGNED_PAGES}}
