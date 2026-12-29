---
name: "report"
description: "SmartCMP analytics: billing and cost rankings, breakdowns and trends; resource pool capacity and storage expansion; alert and cost-optimization summaries; builtin reports and custom XLSX/CSV/MD exports."
provider_type: "smartcmp"
instance_required: "true"
triggers:
  - statistics report
  - billing analysis
  - top spend
  - storage expansion
  - resource pool capacity
  - builtin report
  - custom report
  - export excel
  - 统计报表
  - 自定义报表
  - 导出报表
  - 导出Excel
  - 费用分析
  - 成本排行
  - 账单统计
  - 存储扩容
  - 资源池容量
  - 告警统计
  - 降本统计
  - 内置报表
use_when:
  - User requests billing or cost totals, rankings, breakdowns, or trends
  - User requests storage expansion or resource pool capacity and usage analysis
  - User requests alert or potential savings summaries
  - User requests SmartCMP builtin reports or single-sheet/multi-sheet SmartCMP report exports with dataset_ref or extra_columns
avoid_when:
  - User requests resource mutations or remediation execution
  - User requests simple single-item CRUD or directory lookups
  - User requests general non-SmartCMP file generation or download from conversation notes or non-SmartCMP tables (use file-export skill)
related:
  - file-export
  - resource-pool
  - alarm
  - cost-optimization
  - resource

tool_billing_name: "smartcmp_query_billing_analysis"
tool_billing_description: "Query billing COST_AGGREGATE breakdowns, TOP_SPEND rankings, or COST_TREND over DAY, WEEK, MONTH; return dataset_ref. Default externalId covers all cloud resources; resourceId covers CMP-managed resources only."
tool_billing_entrypoint: "scripts/adapter.py:query_billing_analysis"
tool_billing_groups:
  - cmp
  - report
tool_billing_capability_class: "provider:smartcmp"
tool_billing_priority: 125
tool_billing_result_mode: "llm"
tool_billing_read_only: true
tool_billing_parameters: |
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
        "default": "externalId",
        "description": "Exact dimension key: externalId (all cloud resources, default), resourceId (CMP-managed resources only), businessGroupId (business group), projectId (project), cloudEntryId (cloud account), ownerId (owner), externalName (resource name), chargeModelType (charge model)."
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

tool_capacity_name: "smartcmp_get_resource_pool_usage"
tool_capacity_description: "Query pool capacity ratios and status thresholds. Returns summary, preview, coverage, and dataset_ref for chaining into smartcmp_export_custom_report."
tool_capacity_entrypoint: "scripts/adapter.py:get_resource_pool_usage"
tool_capacity_groups:
  - cmp
  - report
tool_capacity_capability_class: "provider:smartcmp"
tool_capacity_priority: 125
tool_capacity_result_mode: "llm"
tool_capacity_read_only: true
tool_capacity_parameters: |
  {
    "type": "object",
    "properties": {
      "sort_by": {
        "type": [
          "string",
          "null"
        ],
        "enum": [
          "storage",
          "cpu",
          "memory",
          "server",
          null
        ],
        "default": null
      },
      "warning_threshold": {
        "type": "number",
        "minimum": 0,
        "maximum": 100,
        "default": 80
      },
      "critical_threshold": {
        "type": "number",
        "minimum": 0,
        "maximum": 100,
        "default": 90
      }
    },
    "required": [],
    "additionalProperties": false
  }

tool_alerts_name: "smartcmp_summarize_alerts"
tool_alerts_description: "Summarize unresolved alerts and distinct affected entities with bounded pagination. Returns coverage and dataset_ref for chaining into smartcmp_export_custom_report."
tool_alerts_entrypoint: "scripts/adapter.py:summarize_alerts"
tool_alerts_groups:
  - cmp
  - report
tool_alerts_capability_class: "provider:smartcmp"
tool_alerts_priority: 125
tool_alerts_result_mode: "llm"
tool_alerts_read_only: true
tool_alerts_parameters: |
  {
    "type": "object",
    "properties": {
      "days": {
        "type": [
          "integer",
          "null"
        ],
        "minimum": 1,
        "default": null
      },
      "statuses": {
        "type": [
          "array",
          "null"
        ],
        "items": {
          "type": "string",
          "enum": [
            "ALERT_FIRING",
            "ALERT_MUTED",
            "ALERT_RESOLVED"
          ]
        },
        "default": null
      }
    },
    "required": [],
    "additionalProperties": false
  }

tool_savings_name: "smartcmp_summarize_cost_recommendations"
tool_savings_description: "Summarize recommendation counts and potential monthly/annual savings. Returns coverage and dataset_ref for chaining into smartcmp_export_custom_report."
tool_savings_entrypoint: "scripts/adapter.py:summarize_cost_recommendations"
tool_savings_groups:
  - cmp
  - report
tool_savings_capability_class: "provider:smartcmp"
tool_savings_priority: 125
tool_savings_result_mode: "llm"
tool_savings_read_only: true
tool_savings_parameters: |
  {
    "type": "object",
    "properties": {
      "status": {
        "type": "string",
        "default": "ACTIVED"
      }
    },
    "required": [],
    "additionalProperties": false
  }

tool_builtin_name: "smartcmp_query_builtin_report"
tool_builtin_description: "Query a whitelisted builtin report. Returns summary, preview, coverage, and dataset_ref for data chaining into smartcmp_export_custom_report."
tool_builtin_entrypoint: "scripts/adapter.py:query_builtin_report"
tool_builtin_groups:
  - cmp
  - report
tool_builtin_capability_class: "provider:smartcmp"
tool_builtin_priority: 125
tool_builtin_result_mode: "llm"
tool_builtin_read_only: true
tool_builtin_parameters: |
  {
    "type": "object",
    "properties": {
      "report_id": {
        "type": "string",
        "enum": [
          "overview_resource",
          "overview_all_resource",
          "expired_resource",
          "ippool",
          "vsphere_storage",
          "cost_center_charge",
          "public_cloud_account_cost"
        ]
      },
      "params": {
        "type": [
          "object",
          "null"
        ],
        "additionalProperties": {
          "type": "string"
        },
        "default": null
      }
    },
    "required": [
      "report_id"
    ],
    "additionalProperties": false
  }

tool_export_name: "smartcmp_export_custom_report"
tool_export_description: "Export dataset_refs and/or inline sections as XLSX/CSV/MD. Each dataset_refs object accepts {dataset_ref, sheet_name, columns, column_labels, extra_columns} (ops: diff/sum/ratio/map/constant); returns download link."
tool_export_entrypoint: "scripts/adapter.py:export_custom_report"
tool_export_groups:
  - cmp
  - report
tool_export_capability_class: "provider:smartcmp"
tool_export_priority: 125
tool_export_result_mode: "llm"
tool_export_parameters: |
  {
    "type": "object",
    "properties": {
      "title": {
        "type": "string"
      },
      "output_format": {
        "type": "string",
        "enum": [
          "xlsx",
          "csv",
          "md"
        ],
        "default": "xlsx"
      },
      "filename": {
        "type": [
          "string",
          "null"
        ],
        "default": null,
        "description": "Optional basename in the user's language (for Chinese requests, use a concise Chinese filename such as '上月费用分布.xlsx', NEVER English kebab-case slugs; omit to auto-generate from title)."
      },
      "summary": {
        "type": [
          "string",
          "null"
        ],
        "default": null
      },
      "dataset_refs": {
        "type": [
          "array",
          "null"
        ],
        "default": null,
        "maxItems": 10,
        "items": {
          "anyOf": [
            {
              "type": "string"
            },
            {
              "type": "object",
              "properties": {
                "dataset_ref": {
                  "type": "string"
                },
                "sheet_name": {
                  "type": "string"
                },
                "columns": {
                  "type": "array",
                  "items": {
                    "type": "string"
                  },
                  "minItems": 1,
                  "maxItems": 50,
                  "uniqueItems": true,
                  "description": "Select and order raw or extra columns; omit to export readable business columns (omitting technical ID columns) followed by extra columns."
                },
                "column_labels": {
                  "type": "object",
                  "additionalProperties": {
                    "type": "string",
                    "minLength": 1
                  },
                  "description": "Map raw or extra column names to nonblank display headers. Headers must remain unique after spreadsheet sanitization."
                },
                "extra_columns": {
                  "type": "array",
                  "items": {
                    "type": "object",
                    "properties": {
                      "name": {
                        "type": "string",
                        "minLength": 1,
                        "description": "New derived column key (must not collide with raw columns)."
                      },
                      "op": {
                        "type": "string",
                        "enum": ["diff", "sum", "ratio", "map", "constant"],
                        "description": "Operation: diff/sum/ratio use left+right(+optional type); map uses source+mapping(+optional default); constant uses value."
                      },
                      "left": {
                        "type": "string",
                        "description": "Raw column name for left operand (diff/sum/ratio only)."
                      },
                      "right": {
                        "type": "string",
                        "description": "Raw column name for right operand (diff/sum/ratio only)."
                      },
                      "type": {
                        "type": "string",
                        "enum": ["decimal", "integer", "percentage"],
                        "description": "Optional numeric display type (diff/sum/ratio only; ratio defaults to percentage)."
                      },
                      "source": {
                        "type": "string",
                        "description": "Raw column name to map from (map only)."
                      },
                      "mapping": {
                        "type": "object",
                        "additionalProperties": {
                          "type": "string"
                        },
                        "description": "String-to-string lookup table (map only)."
                      },
                      "default": {
                        "type": "string",
                        "description": "Optional fallback string when null or unmatched (map only)."
                      },
                      "value": {
                        "type": "string",
                        "description": "Static string value (constant only)."
                      },
                      "label": {
                        "type": "string",
                        "minLength": 1,
                        "description": "Optional display header for this derived column (equivalent to column_labels[name])."
                      }
                    },
                    "required": ["name", "op"],
                    "additionalProperties": false
                  },
                  "description": "Declarative derived columns from raw dataset columns. Shapes: {name, op:'diff'|'sum'|'ratio', left, right, type?, label?}, {name, op:'map', source, mapping, default?, label?}, or {name, op:'constant', value, label?}."
                }
              },
              "required": [
                "dataset_ref"
              ],
              "additionalProperties": false
            }
          ]
        }
      },
      "sections": {
        "type": [
          "array",
          "null"
        ],
        "default": null,
        "maxItems": 10,
        "items": {
          "type": "object",
          "properties": {
            "name": {
              "type": "string"
            },
            "columns": {
              "type": "array",
              "items": {
                "type": "string"
              },
              "minItems": 1,
              "maxItems": 50
            },
            "rows": {
              "type": "array",
              "maxItems": 10000,
              "items": {
                "anyOf": [
                  {
                    "type": "array",
                    "items": {}
                  },
                  {
                    "type": "object",
                    "additionalProperties": true
                  }
                ]
              }
            },
            "summary_metrics": {
              "type": "object",
              "additionalProperties": true
            }
          },
          "required": [
            "name",
            "columns"
          ],
          "additionalProperties": false
        }
      }
    },
    "required": [
      "title"
    ],
    "additionalProperties": false
  }
---

# Analytics and report exports

## Language and readable presentation

1. **Response language**: Always reply strictly in the user's language. Never expose raw `ds_...` dataset references, raw English tool summaries, raw English status enums (`started`, `stopped`, `lost`, `failed`, `initialized`, `normal`, `warning`, `critical`, `unknown`, `Unknown`), or internal dot-notation types (`resource.iaas.machine.instance.vsphere`). Translate every business status and type into natural user-language wording (e.g., for Chinese: `运行中`, `已关机`, `失联`, `失败`, `正常`, `未知`, `vSphere 云主机`).
2. **Table language**: Keep chat tables, Excel `title`, `summary`, `sheet_name`, column headers, and inline cell values consistently in the user's language. Always display human-readable names (`display_name`, `*Name`) as primary columns and omit internal UUIDs, raw technical IDs, and redundant identifier columns (`id`, `group_key`, `group_field`, `name_status`, `externalId`, `ownerIds`, `cloudEntryId`, `groupId`, `businessGroupId`, `resourceBundleId`, `updatedBy` when `updatedByName` exists) unless the user explicitly asks for IDs. Do not show raw ID columns side-by-side with readable name columns by default. ALWAYS pass `column_labels` as a JSON object/dict, for example `{"raw_col": "Readable Header"}`, NEVER a list. Label every exported column in the user's language even when translated headers were not explicitly requested. Percentage columns are automatically formatted as `%` in Excel, so do not add `(0-1)` suffixes to percentage headers. Use the preview's `Available columns:` line for exact raw keys in `columns`, `column_labels`, and `extra_columns`. For inline sections, supply readable headers directly.
3. **Export filename language**: ALWAYS match `filename` to the user's language (for Chinese requests, either omit `filename` so the exporter automatically derives a safe Chinese filename from `title`, or pass a concise Chinese filename such as `上月云账号费用分布.xlsx`; NEVER invent English kebab-case filenames like `last-month-cost.xlsx` for Chinese requests).

Use exact underscore period enums: `last_month`, `this_month`, `last_7_days`, `last_30_days`, or `custom`; never spaced values such as "last month". Use `group_field: "externalId"` (default) for all cloud resources and `group_field: "resourceId"` for CMP-managed resources only. When `category` is `TOP_SPEND`, `totalAmount` in the summary is the all-resource chart total, NOT the sum of only the Top-N rows — never label `totalAmount` as the sum of the Top-N table.

## Three layers

1. Use `smartcmp_query_builtin_report` for native reports.
2. Use `smartcmp_query_billing_analysis`, `smartcmp_get_resource_pool_usage`, `smartcmp_summarize_alerts`, or `smartcmp_summarize_cost_recommendations` for atomic domain evidence.
3. Use `smartcmp_export_custom_report` only when a file is requested. Call it at most once per requested file; once an export succeeds, do not re-export merely to rephrase summary text or tweak wording. Pass dataset references, optionally assigning sheet names and column presentation, and/or inline table sections. For `extra_columns`, always pass flat objects (never nest under `"diff"`): `{"name": "free", "label": "Free", "op": "diff", "left": "total", "right": "used"}`, `{"name": "note", "label": "Advice", "op": "map", "source": "status", "mapping": {"normal": "OK"}, "default": "Check"}`, or `{"name": "tag", "label": "Tag", "op": "constant", "value": "v1"}`. For `sections`, each sheet requires `"name"`, `"columns"`, and `"rows"`. The exporter contains no domain query logic.

## Builtin reports

| report_id | Relative endpoint | Optional params |
| --- | --- | --- |
| overview_resource | /stats/reports/overview-resource | None |
| overview_all_resource | /stats/reports/overview-all-resource | None |
| expired_resource | /stats/reports/expired-resource | None |
| ippool | /stats/reports/ippool | None |
| vsphere_storage | /stats/reports/vsphere-storage | None |
| cost_center_charge | /stats/reports/costCenterChargeStat | costCenterId, startDate, endDate |
| public_cloud_account_cost | /stats/reports/publicCloudAccountCostReport | accountId, startDate, endDate |

A single all-empty placeholder row is removed. Zero-valued records are retained.

## Data chaining

Queries return a short preview and an opaque `dataset_ref`. The snapshot contains all retained rows, source_tool, query_params, coverage, as_of, unit, and currency. Preview size does not limit the exported dataset.

References expire after 30 minutes and bind user_id, tenant_id, instance_name, and session_key. Never substitute a path/URL, reuse another session's reference, or silently re-query a missing/expired reference. Explain the error and explicitly query again when needed. Snapshots are capped at 10,000 rows and 8 MiB; oversized results fail and must be narrowed.
