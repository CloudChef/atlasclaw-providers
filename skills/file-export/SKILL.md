---
name: "file-export"
description: "Primary skill to generate and download new Excel (.xlsx), CSV, JSON, Markdown (.md), or TXT files from chat tables, summaries, or tool outputs with a direct workspace download link."
license: MIT-0
artifact_types:
  - xlsx
  - csv
  - json
  - md
  - txt
triggers:
  - export file
  - download file
  - export excel
  - export csv
  - export markdown
  - export json
  - export txt
  - generate downloadable file
  - 导出文件
  - 生成文件
  - 下载文件
  - 生成Excel
  - 导出Excel
  - 导出CSV
  - 导出JSON
  - 导出Markdown
  - 生成表格下载
use_when:
  - User wants to generate and download a clean .xlsx, .csv, .md, .txt, or .json file from conversation tables, summaries, notes, or non-SmartCMP provider outputs
  - User asks to export structured inline tables into single-sheet or multi-sheet Excel, CSV, Markdown, text, or JSON with a workspace download link
avoid_when:
  - User is querying SmartCMP billing, capacity, alerts, cost optimization, or builtin reports with dataset_ref or extra_columns (use SmartCMP report skill's smartcmp_export_custom_report instead)
  - User wants to edit an existing spreadsheet workbook, preserve a template, or build complex Excel formulas with LibreOffice recalculation (use xlsx skill)
  - User wants a PowerPoint deck (use pptx skill), Word document (use docx skill), or PDF document (use pdf skill)
related:
  - xlsx
  - text
  - pptx

tool_export_name: "export_file"
tool_export_description: "Generate and save a downloadable Excel (.xlsx), CSV, JSON, Markdown (.md), or TXT file in the workspace from structured tables or text; returns a download link."
tool_export_entrypoint: "scripts/handler.py:export_file_handler"
tool_export_groups:
  - export
  - fs
tool_export_capability_class: "artifact:file_export"
tool_export_priority: 115
tool_export_result_mode: "llm"
tool_export_keywords:
  - export
  - download
  - excel
  - xlsx
  - csv
  - json
  - markdown
  - txt
  - 导出文件
  - 下载文件
  - 生成Excel
  - 导出表格
tool_export_use_when:
  - User asks to generate or export a downloadable XLSX, CSV, MD, TXT, or JSON file from inline tables or text
tool_export_avoid_when:
  - SmartCMP analytics dataset_ref exports belong to smartcmp_export_custom_report
  - PPTX, DOCX, PDF, or existing-template Excel editing belong to their dedicated skills
tool_export_parameters: |
  {
    "type": "object",
    "properties": {
      "title": {
        "type": "string",
        "minLength": 1,
        "description": "Document or workbook title in the user's language (also used to derive a safe default filename when filename is omitted)."
      },
      "output_format": {
        "type": "string",
        "enum": ["xlsx", "csv", "md", "txt", "json"],
        "default": "xlsx",
        "description": "Target file format: xlsx (1-10 sheets), csv (exactly 1 sheet), md, txt, or json."
      },
      "filename": {
        "type": ["string", "null"],
        "default": null,
        "description": "Optional basename in the user's language (for Chinese requests, use a concise Chinese filename such as '项目进度汇总.xlsx', NEVER English kebab-case slugs; omit to auto-generate from title)."
      },
      "summary": {
        "type": ["string", "null"],
        "default": null,
        "description": "Optional subtitle or summary description shown in tabular exports."
      },
      "language": {
        "type": ["string", "null"],
        "enum": ["en", "zh", null],
        "default": null,
        "description": "Optional explicit report layout language ('en' or 'zh'); omit to auto-detect from title and headers."
      },
      "sheets": {
        "type": ["array", "null"],
        "default": null,
        "maxItems": 10,
        "description": "Structured tables for xlsx/csv/md/txt/json export (mutually exclusive with content). Required for xlsx and csv.",
        "items": {
          "type": "object",
          "properties": {
            "name": {
              "type": "string",
              "minLength": 1
            },
            "columns": {
              "type": "array",
              "items": {"type": "string"},
              "minItems": 1,
              "maxItems": 50,
              "uniqueItems": true
            },
            "column_types": {
              "type": "object",
              "additionalProperties": {
                "type": "string",
                "enum": ["text", "integer", "decimal", "percentage"]
              }
            },
            "rows": {
              "type": "array",
              "maxItems": 10000,
              "items": {
                "anyOf": [
                  {"type": "array", "items": {}},
                  {"type": "object", "additionalProperties": true}
                ]
              }
            },
            "summary_metrics": {
              "type": "object",
              "additionalProperties": true
            }
          },
          "required": ["name", "columns"],
          "additionalProperties": false
        }
      },
      "content": {
        "description": "Raw content for md (string), txt (string), or json (any JSON value). For json objects or arrays, pass the object or array directly rather than a stringified JSON string. Mutually exclusive with sheets."
      }
    },
    "required": ["title"],
    "additionalProperties": false
  }
---

# Generic File Export and Download

Use `export_file` to create clean, downloadable files in the user's AtlasClaw workspace across any conversation or provider workflow.

## Presentation and Language Rules

1. Match `title`, `summary`, `sheets[].name`, `sheets[].columns`, and `filename` to the user's language.
2. For Chinese requests, either omit `filename` (so the exporter derives a safe Chinese filename from `title`) or pass a concise Chinese filename (for example `项目进度汇总.xlsx`). Never invent English kebab-case filenames for Chinese requests.
3. Call `export_file` at most once per requested file; once it succeeds, do not re-export merely to tweak wording.
4. Provide either `sheets` (for `xlsx`, `csv`, or structured `md`/`txt`/`json`) or `content` (for raw `md`/`txt`/`json`), never both.
5. `csv` supports exactly one sheet; `xlsx` supports 1 to 10 sheets with automatic freeze panes, auto-filters, CJK column widths, and spreadsheet formula protection.
