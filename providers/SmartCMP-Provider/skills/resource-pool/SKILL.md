---
name: "resource-pool"
description: "Standalone SmartCMP resource-pool directory skill for listing, browsing, and searching resource pools. This skill is read-only and should query the UI directory endpoint directly without asking for businessGroupId, sourceKey, or nodeType."
provider_type: "smartcmp"
instance_required: "true"

triggers:
  - 查询可用的资源池
  - 查询资源池
  - 列出所有的资源池
  - 列出资源池
  - 查看资源池
  - list resource pools
  - show resource pools
  - show all resource pools

use_when:
  - User wants a standalone list of SmartCMP resource pools
  - User asks to browse all resource pools without entering the provisioning workflow
  - User wants to search resource pools by keyword through the SmartCMP directory endpoint

avoid_when:
  - User wants request-flow resource pools for a selected business group and component type (use request skill)
  - User wants to submit or modify a SmartCMP request (use request skill)

related:
  - datasource
  - request

tool_list_name: "smartcmp_list_all_resource_pools"
tool_list_description: "List standalone resource pools and chain their IDs into follow-up queries. For capacity summaries and dataset_ref exports, use smartcmp_get_resource_pool_usage. Do not use this directory for request submission."
tool_list_entrypoint: "scripts/adapter.py:list_resource_pools"
tool_list_groups:
  - cmp
  - datasource
tool_list_capability_class: "provider:smartcmp"
tool_list_priority: 95
tool_list_result_mode: "llm"
tool_list_avoid_when:
  - User requests storage expansion analysis or capacity utilization statistics (use smartcmp_get_resource_pool_usage)
  - User requests report generation, custom reports, or downloadable exports (use report skill)
tool_list_parameters: |
  {
    "type": "object",
    "properties": {
      "query_value": {
        "type": "string",
        "description": "Optional keyword used to filter resource pools. Omit or pass an empty string to list all resource pools."
      },
      "page": {
        "type": "integer",
        "description": "Page number. Default: 1.",
        "default": 1,
        "minimum": 1
      },
      "size": {
        "type": "integer",
        "description": "Page size. Default: 50.",
        "default": 50,
        "minimum": 1,
        "maximum": 50
      }
    }
  }

tool_usage_name: "smartcmp_get_resource_pool_usage"
tool_usage_description: "Query pool capacity ratios and status thresholds. Returns summary, preview, coverage, and dataset_ref for chaining into smartcmp_export_custom_report."
tool_usage_entrypoint: "scripts/adapter.py:get_resource_pool_usage"
tool_usage_groups:
  - cmp
  - report
tool_usage_capability_class: "provider:smartcmp"
tool_usage_priority: 125
tool_usage_result_mode: "llm"
tool_usage_parameters: |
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
---

# resource-pool

List SmartCMP resource pools through the same standalone directory endpoint used
by the CMP UI.

## Purpose

Provide a precise, read-only skill for direct resource-pool browsing.

- Query `/resource-bundles`
- Default to the first 50 resource pools and use `page` for further results
- Support optional keyword filtering with `query_value`
- Return a numbered list for the user and a machine-readable metadata block for follow-up actions

## Critical Rules

- Do not ask for `businessGroupId`, `sourceKey`, or `nodeType` when the user only wants to browse resource pools.
- Do not switch to the request workflow unless the user is actually preparing a request.
- For directory browsing, show a numbered list of resource-pool names; capacity queries return status and coverage.
- Treat IDs and other metadata as hidden backend state unless the user explicitly asks for them.

## Handler

`scripts/adapter.py:list_resource_pools` converts the optional Tool query and
calls the SmartCMP Provider directory operation. The same adapter also exposes the atomic capacity query.

## Capacity data

Use `smartcmp_get_resource_pool_usage` for storage, CPU, memory, or server utilization. Native percentages are 0..1 ratios; thresholds are percentages (defaults: warning 80, critical 90). Unknown/zero/unlimited storage totals produce unknown storage ratios. Status uses the selected sort metric (storage by default). Preserve cloudEntryName and storage units. Export via dataset_ref, not preview rows. This is read-only capacity analysis.
