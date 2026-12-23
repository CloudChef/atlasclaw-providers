---
name: "report"
description: "SmartCMP AC-134 统计与自定义报表：告警云资源统计、可降低成本云资源汇总、资源池存储扩容评估、上个月/周期最高成本云资源排行与成本排名；生成报表并导出Excel、CSV、Markdown 下载 / statistics, custom report, export excel, download report"
provider_type: "smartcmp"
instance_required: "true"
triggers: [统计报表, 自定义报表, 生成报表, 导出Excel, 导出CSV, 导出Markdown, 下载报表, 存储扩容, 资源池存储扩容, 容量使用率统计, 上个月成本最高, 成本排名, 告警云资源, 降低成本, statistics, custom report, export excel, export csv, export report, download report]
use_when: [用户需要告警云资源统计或可降本云资源汇总, 用户需要存储扩容评估或资源池容量使用率统计, 用户需要上月或指定周期最高成本云资源排行, 用户需要生成自定义报表或导出下载 Excel/CSV/Markdown 报表, User requests cloud statistics or custom downloadable reports]
avoid_when: [用户需要修改云资源, User requests resource mutations]
examples: [哪些云资源有告警？帮我统计告警云资源, 哪些云资源可以降低成本？, 哪个资源池我需要进行存储扩容？帮我生成一份自定义报表并导出Excel下载, 上个月成本最高的云资源有哪些？生成成本排名报表, 导出CSV并下载报表, Generate a custom report from statistics and export excel, Download report for the highest cost cloud resources last month]
tool_query_avoid_when: [用户需要修改云资源]
tool_query_name: "smartcmp_query_statistics"
tool_query_description: "涉及存储扩容评估、告警云资源统计、可降本云资源汇总、上月/周期最高成本云资源排行或任何需要导出下载 Excel/CSV/Markdown 报表时，必须先调用 smartcmp_query_statistics，再在用户要求导出/下载时调用 smartcmp_export_custom_report，不要调用 smartcmp_list_all_resource_pools。只读查询后交给模型分析，可在同轮继续调用导出工具。"
tool_query_entrypoint: "scripts/query_statistics.py"
tool_query_capability_class: "provider:smartcmp"
tool_query_groups: [cmp, report]
tool_query_priority: 120
tool_query_result_mode: "llm"
tool_query_parameters: |
  {
    "type": "object",
    "additionalProperties": false,
    "properties": {
      "time_range": {
        "type": "string",
        "enum": [
          "last_month",
          "this_month",
          "last_7_days",
          "last_30_days",
          "custom"
        ]
      },
      "start_date": {
        "type": "string"
      },
      "end_date": {
        "type": "string"
      },
      "statuses": {
        "type": "string"
      },
      "scope": {
        "type": "string"
      },
      "query_value": {
        "type": "string"
      },
      "sort_by": {
        "type": "string"
      },
      "sort_order": {
        "type": "string",
        "enum": [
          "asc",
          "desc"
        ]
      },
      "topic": {
        "type": "string",
        "enum": [
          "alarm_resources",
          "cost_optimization",
          "storage_expansion",
          "top_cost_resources",
          "resource_inventory"
        ]
      },
      "top_n": {
        "type": "integer",
        "default": 10
      },
      "threshold": {
        "type": "number",
        "default": 80
      },
      "days": {
        "type": "integer"
      }
    },
    "required": [
      "topic"
    ]
  }
tool_export_avoid_when: [用户需要修改云资源, 用户仅查询统计且未要求生成或导出报表]
tool_export_name: "smartcmp_export_custom_report"
tool_export_description: "涉及存储扩容评估、告警云资源统计、可降本云资源汇总、上月/周期最高成本云资源排行或任何需要导出下载 Excel/CSV/Markdown 报表时，必须先调用 smartcmp_query_statistics，再在用户要求导出/下载时调用 smartcmp_export_custom_report，不要调用 smartcmp_list_all_resource_pools。导出成功后交给模型输出清晰摘要与 workspace://<filename> 下载说明。"
tool_export_entrypoint: "scripts/export_report.py"
tool_export_capability_class: "artifact:report"
tool_export_groups: [cmp, report]
tool_export_priority: 125
tool_export_result_mode: "llm"
tool_export_parameters: |
  {
    "type": "object",
    "additionalProperties": false,
    "properties": {
      "output_filename": {
        "type": "string"
      },
      "format": {
        "type": "string",
        "enum": [
          "xlsx",
          "csv",
          "md"
        ],
        "default": "xlsx"
      },
      "report": {
        "type": "object",
        "required": [
          "sheets"
        ],
        "properties": {
          "title": {
            "type": "string"
          },
          "subtitle": {
            "type": "string"
          },
          "filters_summary": {
            "type": "string"
          },
          "metadata": {
            "type": "object"
          },
          "sheets": {
            "type": "array",
            "minItems": 1,
            "maxItems": 10,
            "items": {
              "type": "object",
              "required": [
                "name",
                "columns",
                "rows"
              ],
              "properties": {
                "name": {
                  "type": "string"
                },
                "columns": {
                  "type": "array",
                  "items": {
                    "type": "string"
                  }
                },
                "rows": {
                  "type": "array",
                  "items": {
                    "oneOf": [
                      {
                        "type": "object"
                      },
                      {
                        "type": "array"
                      }
                    ]
                  }
                },
                "summary_metrics": {
                  "type": "object"
                }
              }
            }
          }
        }
      }
    },
    "required": [
      "report"
    ]
  }
---
# 统计与报表

涉及存储扩容评估、告警云资源统计、可降本云资源汇总、上月/周期最高成本云资源排行或任何需要导出下载 Excel/CSV/Markdown 报表时，必须先调用 smartcmp_query_statistics，再在用户要求导出/下载时调用 smartcmp_export_custom_report，不要调用 smartcmp_list_all_resource_pools。AC-134 四类问题分别使用 `storage_expansion`、`alarm_resources`、`cost_optimization`、`top_cost_resources` 主题。

先确认主题、指标、时间范围及输出列，再查询统计数据并交给模型分析。用户要求导出/下载时，不得在查询完成后直接结束，应在同轮将统计结果组装成单个 report 对象并调用 `smartcmp_export_custom_report`。导出成功后，模型输出清晰的结果摘要与实际生成文件的 `workspace://<filename>` 下载说明。不得伪造缺失值；保留来源、币种、时间范围和完整性，并说明不完整结果。

statuses 使用逗号分隔或 all；默认查询活跃告警。快照主题不接受历史范围。成本默认 last_month，custom 需要 YYYY-MM-DD 起止日期，结束日期包含全天。无效或缺失时区回退 UTC 并记录 timezoneFallback。

report.sheets[].columns 为唯一字符串列名列表；rows 为按列顺序的数组或以列名为键的对象。metadata 保存来源和完整性，summary_metrics 保存摘要。CSV 只支持单 Sheet。导出需要已存在的 ATLASCLAW_WORK_DIR，CLI 可用 --output-dir。XLSX 依赖 openpyxl。

Limits: 100 pages, 75 seconds total pagination budget; combined stdout/stderr <= 1.5 MiB. Group summaries show at most 100 entries. Oversized output omits rows first, then summaries, marking detailsOmitted / summaryOmitted. Reports: 16 MiB, 10 sheets, 10000 rows per sheet, 50 columns, 4000 characters per cell.

示例：python skills/report/scripts/query_statistics.py --topic top_cost_resources --time-range last_month

Inline --report is limited to 24 KiB and is intended for concise summary reports (recommended: fewer than 100 rows). For larger reports use CLI --report-file with a UTF-8 JSON file (maximum 16 MiB; mutually exclusive with --report). Nested dict/list cells are serialized as compact JSON before length validation and formula sanitization.
