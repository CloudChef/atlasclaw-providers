# Repair the cross-project group plan

The prior plan did not pass the structural checks below. Return one corrected compact `audit_group_plan` JSON block with integer `schema_version` 2. Preserve supplied project, fact, rule, page, and unavailable-scope identities exactly. Declare each comparison relationship as a `comparison_scope`, then assign every scope intact to exactly one group. Independent relationships under one rule may use separate groups; a required relationship may not be split. Every supplied fact/rule relationship must be scoped or explicitly excluded for that rule with a reason. Group facts must equal the union of its assigned scopes. Keep page-only rule checks independent: every enabled rule must cover every unassigned page, and such a group may have no facts or comparison scopes. Acknowledge every failed project scope; missing facts from that scope do not prove absence. Do not audit source content or add facts.

Validation issues: {{ERRORS}}

Prior plan: {{PREVIOUS_PLAN}}
