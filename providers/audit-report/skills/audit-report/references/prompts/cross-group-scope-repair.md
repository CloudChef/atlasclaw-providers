All validation errors are invalid fact/rule links in these scopes: {{SCOPE_IDS}}.
For this retry, the following response format overrides the initial planning format. Return a single `audit_group_plan` fence containing only the `scope_updates` object:

    {"scope_updates":{"<scope-id>":{"fact_ids":["<fact linked to this scope's rule>"],"reason":"<required comparison>","project_ids":["<project, only if needed>"]}}}

Include each listed scope exactly once. Supply its complete corrected fact list and comparison reason. Omit `project_ids` to retain its previous project inputs. Preserve the required comparison and all relevant source evidence. If a source belongs to a fact recorded under a different rule, identify the original source ID and line range to read in the comparison reason. Use an owning project as a project input when needed. The reviewer can request that source range. If preserving the comparison requires changing other scopes, exclusions or groups, return a complete corrected plan using the original schema.

Validation issues: {{ERRORS}}

Prior plan: {{PREVIOUS_PLAN}}
