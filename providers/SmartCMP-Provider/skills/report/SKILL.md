---
name: "report"
description: "Query whitelisted SmartCMP builtin reports and export dataset_refs or inline tables as styled XLSX, single-table CSV, or Markdown."
provider_type: "smartcmp"
instance_required: "true"
triggers:
  - builtin report
  - export report
  - custom report
  - excel report
  - 内置报表
  - 导出报表
  - 自定义报表
  - 导出Excel
use_when:
  - User requests a native SmartCMP builtin report
  - User requests a downloadable file from existing dataset references or supplied tables
avoid_when:
  - User needs atomic billing, capacity, alert, or savings evidence (query the corresponding data-domain skill first)
  - User wants to modify infrastructure
related:
  - billing
  - resource-pool
  - alarm
  - cost-optimization

tool_query_name: "smartcmp_query_builtin_report"
tool_query_description: "Query a whitelisted builtin report. Returns summary, preview, coverage, and dataset_ref for data chaining into smartcmp_export_custom_report."
tool_query_entrypoint: "scripts/adapter.py:query_builtin_report"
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
        "default": null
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
                  "description": "Select and order raw or extra columns; omit to include all raw columns followed by extra columns."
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
                      }
                    },
                    "required": ["name", "op"],
                    "additionalProperties": false
                  },
                  "description": "Declarative derived columns from raw dataset columns. Shapes: {name, op:'diff'|'sum'|'ratio', left, right, type?}, {name, op:'map', source, mapping, default?}, or {name, op:'constant', value}."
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

# General reports and export

## Three layers

1. Use `smartcmp_query_builtin_report` for native reports.
2. Use `smartcmp_query_billing_analysis`, `smartcmp_get_resource_pool_usage`, `smartcmp_summarize_alerts`, or `smartcmp_summarize_cost_recommendations` for atomic domain evidence.
3. Use `smartcmp_export_custom_report` only when a file is requested. Pass dataset references, optionally assigning sheet names and column presentation, and/or inline table sections. The exporter contains no domain query logic.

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

```json
{
  "title": "Operations report",
  "output_format": "xlsx",
  "dataset_refs": [
    {"dataset_ref": "ds_<opaque_id>", "sheet_name": "Capacity"},
    {"dataset_ref": "ds_<another_id>", "sheet_name": "Alerts"}
  ]
}
```

For user-facing exports, use `column_labels` for human-readable headers in the user's language. Use `columns` to hide internal IDs when unnecessary and to set the output order. Use `extra_columns` when users request derived or annotated columns.

A dataset reference may be a string or an object with required `dataset_ref` and optional `sheet_name`, `columns`, `column_labels`, and `extra_columns`:

- `columns` must be a nonempty list of unique raw or extra column names. Unknown names fail validation.
- `column_labels` maps known raw or extra column names to nonblank labels. Empty or duplicate display headers after spreadsheet sanitization and control-character cleanup fail validation.
- Arithmetic extra columns use `name`, `op` (`diff`, `sum`, or `ratio`), `left`, `right`, and optional `type` (`decimal`, `integer`, or `percentage`). Operands reference raw columns only. Calculations use Decimal, never eval or exec. Boolean, NaN, and infinite operands are rejected; null or nonnumeric operands and division by zero yield empty cells. Ratios retain fractional values (for example, 0.25 for 25%) and default to `percentage`; diff and sum default to `decimal`.
- Map extra columns use `name`, `op: "map"`, `source`, `mapping` (string keys and string values), and optional string `default`. Nonnull values use `str(value)` for lookup. Null yields the default or an empty cell. Unmatched values retain the original value unless a default is supplied.
- Constant extra columns use `name`, `op: "constant"`, and string `value` for a static annotation.

Extra definitions reject unknown fields, duplicate names, raw-name collisions, and references to other extra columns. Extras are computed from raw rows before selection. Without `columns`, all raw columns are followed by extras in definition order. The selected output may have at most 50 columns. Labels are applied last, with rows and numeric display types kept aligned. Stored datasets are unchanged.

Inline sections use `name`, `columns`, `rows`, and optional `summary_metrics`. They can accompany dataset sheets. At least one table is required; at most ten sheets are supported.

## Output

- XLSX uses styled sheets, frozen headers, filters, and formula-injection protection. Business sheets have a compact source, coverage, and unit introduction, a prominent partial-coverage warning, and up to four scalar key metrics. Verbose metadata and remaining metrics go into one trailing `Metadata` audit sheet (with a unique name if needed); long audit values are split across rows. The reported sheet count includes business sheets only. Requires `smartcmp-provider[report]`.
- CSV accepts exactly one table and uses UTF-8 BOM. Source metadata is written as a companion `<actual_filename>.metadata.json` file and described in the tool summary.
- Markdown includes each sheet's metadata, summary, and table.
- Filenames must be safe basenames. Exports stay in the trusted authenticated user's workspace and never overwrite existing files.
- After export, provide concise conclusions in the user's language and a clickable `[filename](workspace://filename)` link. Disclose partial coverage and unknown units/currencies.
