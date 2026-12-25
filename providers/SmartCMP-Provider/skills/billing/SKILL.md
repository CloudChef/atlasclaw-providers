---
name: "billing"
description: "Query atomic SmartCMP billing dimensions and return summaries, preview rows, coverage, and dataset_ref for subsequent report exports."
provider_type: "smartcmp"
instance_required: "true"
triggers:
  - billing analysis
  - top spend
  - cost trend
use_when:
  - User asks for billing totals, rankings, grouping, or trends
avoid_when:
  - User wants optimization recommendations (use cost-optimization)
related:
  - report

tool_query_name: "smartcmp_query_billing_analysis"
tool_query_description: "COST_AGGREGATE: complete grouped distribution by business group/project/cloud account/owner. TOP_SPEND: Top-N ranked leaderboard only. COST_TREND: DAY/WEEK/MONTH time series. Returns summary, preview, coverage, and dataset_ref for export."
tool_query_entrypoint: "scripts/adapter.py:query_billing_analysis"
tool_query_groups:
  - cmp
  - report
tool_query_capability_class: "provider:smartcmp"
tool_query_priority: 125
tool_query_result_mode: "llm"
tool_query_parameters: |
  {
    "type": "object",
    "properties": {
      "category": {
        "type": "string",
        "enum": [
          "TOP_SPEND",
          "COST_AGGREGATE",
          "COST_TREND"
        ],
        "default": "COST_AGGREGATE",
        "description": "COST_AGGREGATE: complete grouped distribution or breakdown by business group, project, cloud account, or owner. TOP_SPEND: Top-N ranked leaderboard only. COST_TREND: time-series trend over DAY, WEEK, or MONTH."
      },
      "group_field": {
        "type": "string",
        "enum": [
          "externalId",
          "externalName",
          "resourceId",
          "businessGroupId",
          "projectId",
          "cloudEntryId",
          "ownerId",
          "chargeModelType"
        ],
        "default": "externalId"
      },
      "period": {
        "type": [
          "string",
          "null"
        ],
        "enum": [
          "last_month",
          "this_month",
          "last_7_days",
          "last_30_days",
          "custom",
          null
        ],
        "default": null
      },
      "start_date": {
        "type": [
          "string",
          "null"
        ],
        "default": null
      },
      "end_date": {
        "type": [
          "string",
          "null"
        ],
        "default": null
      },
      "top_number": {
        "type": "integer",
        "minimum": 1,
        "maximum": 100,
        "default": 10
      },
      "time_interval": {
        "type": "string",
        "enum": [
          "DAY",
          "WEEK",
          "MONTH"
        ],
        "default": "DAY"
      },
      "business_group_ids": {
        "type": [
          "array",
          "null"
        ],
        "items": {
          "type": "string"
        },
        "default": null
      },
      "project_ids": {
        "type": [
          "array",
          "null"
        ],
        "items": {
          "type": "string"
        },
        "default": null
      },
      "cloud_entry_ids": {
        "type": [
          "array",
          "null"
        ],
        "items": {
          "type": "string"
        },
        "default": null
      },
      "owner_ids": {
        "type": [
          "array",
          "null"
        ],
        "items": {
          "type": "string"
        },
        "default": null
      }
    },
    "required": [],
    "additionalProperties": false
  }
---

# Billing

Call `smartcmp_query_billing_analysis` for billing evidence. No file is created unless the user requests an export.
Use `dataset_ref` in `smartcmp_export_custom_report.dataset_refs` to export the stored rows without copying preview rows.

- Defaults: COST_AGGREGATE, externalId, last month, DAY intervals. top_number defaults to 10 and applies only to TOP_SPEND. Dates use UTC; explicit start/end dates are inclusive and imply custom when period is omitted.
- Use COST_AGGREGATE for a complete grouped distribution or breakdown (for example, cost by business group, project, cloud account, or owner).
- Pass TOP_SPEND explicitly for a Top-N ranked leaderboard only (for example, the top 10 most expensive resources).
- Use COST_TREND for a time-series trend over DAY, WEEK, or MONTH.
- POST `/bills/analysis-chart-data` directly. Never use the details endpoint for billing analysis.
- Group by `(group_field, group_key)`; trend rows also retain date buckets. Display names never become aggregation keys.
- Resolve businessGroupId, projectId, and ownerId in one permission-filtered directory request. Unsupported/missing lookups keep the raw key with unresolved status; conflicting labels are ambiguous.
- Preserve exact server `totalAmount`. TOP_SPEND covers a bounded chart, not the full billing ledger; disclose partial coverage and never infer a ledger total from ranked rows.
- Missing currency remains unknown. Do not invent a currency or silently combine currencies.
- Filters use IDs obtained from trusted SmartCMP evidence. Do not ask users to manufacture internal IDs.
- Dataset references expire after 30 minutes and are bound to user, tenant, instance, and session. Rejected refs require an explicit new query.
