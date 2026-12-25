---
name: "alarm"
description: "Alarm and resource health skill. List and analyze alerts, collect component-model-driven resource monitoring evidence for LLM health analysis, and perform alert status operations."
provider_type: "smartcmp"
instance_required: "true"

# === LLM Context Fields ===
triggers:
  - list alarms
  - show alerts
  - analyze alert
  - mute alert
  - resolve alert
  - reopen alert
  - operate alert
  - analyze resource health
  - check resource health
  - check vm health
  - resource monitoring analysis
  - 查看告警
  - 查看我的告警
  - 告警列表
  - 分析告警
  - 静默告警
  - 解决告警
  - 重新打开告警
  - 告警操作
  - 分析资源健康
  - 检查资源运行状态
  - 云主机是否正常
  - 分析资源监控指标

use_when:
  - User wants to inspect alarms or alerts
  - User needs rule-aware, resource-aware alarm analysis with remediation recommendations
  - User wants to mute, resolve, or reopen alerts
  - User wants to determine whether one resource is operating normally from its component monitoring model and current metric evidence

avoid_when:
  - User wants approval actions (use approval skill)
  - User wants resource requests (use request skill)
  - User only wants standalone reference data browsing without alarm analysis (use datasource skill)
  - User wants resource-first compliance, lifecycle, version, patch, or security analysis (use resource skill)
  - User wants CMP-wide Security posture or a Security violation workflow (use security-compliance skill)

examples:
  - "Show current alarms"
  - "Analyze alert ALM-1001"
  - "Mute alert ALM-1001"
  - "Resolve alerts ALM-1001 and ALM-1002"
  - "Analyze resource health for aws-rds-prod"

related:
  - approval
  - datasource
  - resource
  - security-compliance

tool_list_name: "smartcmp_list_alerts"
tool_list_description: "List alerts with optional filters or exact-resource evidence. Chain returned alert IDs into analysis; use smartcmp_summarize_alerts for dataset_ref exports. Current unresolved resource alerts have no time cutoff."
tool_list_entrypoint: "scripts/adapter.py:list_alerts"
tool_list_groups:
  - cmp
  - alarm
tool_list_capability_class: "provider:smartcmp"
tool_list_priority: 100
tool_list_result_mode: "llm"
tool_list_parameters: |
  {
    "type": "object",
    "properties": {
      "status": {
        "type": "string",
        "description": "Optional comma-separated alert statuses for general alert listing. Resource mode uses its fixed current and recent lifecycle statuses."
      },
      "days": {
        "type": "integer",
        "description": "General lookback window and resource resolved-alert history window. Default: 7.",
        "default": 7,
        "minimum": 1
      },
      "level": {
        "type": "integer",
        "description": "Optional SmartCMP alert severity level."
      },
      "deployment_id": {
        "type": "string",
        "description": "Optional deployment identifier for general alert listing."
      },
      "entity_instance_id": {
        "type": "string",
        "description": "Optional entity instance identifier for general alert listing."
      },
      "node_instance_id": {
        "type": "string",
        "description": "Optional node instance identifier for general alert listing."
      },
      "alarm_type": {
        "type": "string",
        "description": "Optional SmartCMP alarm type for general alert listing."
      },
      "alarm_category": {
        "type": "string",
        "description": "Optional comma-separated SmartCMP alarm categories for general alert listing."
      },
      "query": {
        "type": "string",
        "description": "Optional keyword for general alert listing. Do not use this as an exact resource association substitute."
      },
      "target_entity_id": {
        "type": "string",
        "description": "Optional exact SmartCMP alert targetEntityId filter for general alert listing. This identifier is polymorphic and is not always a Resource ID."
      },
      "resource_name": {
        "type": "string",
        "description": "Exact visible SmartCMP resource name for resource alert analysis."
      },
      "resource_index": {
        "type": "integer",
        "description": "Visible table # value from the latest smartcmp_list_all_resource result.",
        "minimum": 1
      },
      "resource_directory_json": {
        "type": "string",
        "description": "Hidden JSON metadata from the latest smartcmp_list_all_resource result or Current Workflow Context."
      },
      "resource_id": {
        "type": "string",
        "description": "Internal SmartCMP Resource.id from trusted workflow context. Do not request it from users or expose it in the final reply."
      },
      "resource_alert_scope": {
        "type": "string",
        "enum": ["current", "current_and_recent"],
        "description": "Resource alert lifecycle scope. current_and_recent means current alerts plus currently resolved alerts whose triggerAt is within the requested lookback. Default: current_and_recent.",
        "default": "current_and_recent"
      },
      "page": {
        "type": "integer",
        "description": "Page number for general alert listing. Default: 1.",
        "default": 1,
        "minimum": 1
      },
      "size": {
        "type": "integer",
        "description": "Page size. Default: 20.",
        "default": 20,
        "minimum": 1,
        "maximum": 50
      }
    }
  }

tool_analyze_name: "smartcmp_analyze_alert"
tool_analyze_description: "Analyze a verified alert ID for recovery, causes, impact, and next steps. Chain IDs from smartcmp_list_alerts; use smartcmp_summarize_alerts for dataset_ref exports. Do not change status automatically."
tool_analyze_entrypoint: "scripts/adapter.py:analyze_alert"
tool_analyze_groups:
  - cmp
  - alarm
tool_analyze_capability_class: "provider:smartcmp"
tool_analyze_priority: 120
tool_analyze_result_mode: "llm"
tool_analyze_cli_positional:
  - alert_id
tool_analyze_parameters: |
  {
    "type": "object",
    "properties": {
      "alert_id": {
        "type": "string",
        "description": "SmartCMP alertId to analyze. If the user references a numbered alert result, use the alertId from the matching previous smartcmp_list_alerts metadata item; do not pass the display index."
      },
      "days": {
        "type": "integer",
        "description": "Trend lookback window in days. Default: 7.",
        "default": 7
      }
    },
    "required": ["alert_id"]
  }

tool_resource_health_name: "analyze_resource_health"
tool_resource_health_description: "Collect exact-resource monitoring evidence for an LLM health judgment. Chain resource IDs from directory results; use domain summary tools for dataset_ref exports. Explain missing evidence and never remediate automatically."
tool_resource_health_entrypoint: "scripts/adapter.py:analyze_resource_health"
tool_resource_health_groups:
  - cmp
  - monitoring
  - resource
tool_resource_health_capability_class: "provider:smartcmp"
tool_resource_health_priority: 125
tool_resource_health_result_mode: "llm"
tool_resource_health_parameters: |
  {
    "type": "object",
    "properties": {
      "resource_name": {
        "type": "string",
        "description": "Exact visible SmartCMP resource name. Prefer this for interactive requests."
      },
      "resource_index": {
        "type": "integer",
        "description": "Visible table # value from the latest smartcmp_list_all_resource result."
      },
      "resource_directory_json": {
        "type": "string",
        "description": "Hidden JSON metadata from the latest smartcmp_list_all_resource result or Current Workflow Context. Pass this when resolving a visible table # value."
      },
      "resource_id": {
        "type": "string",
        "description": "Compatibility-only internal SmartCMP resource ID for object actions or backend flows. Do not request this from users or expose it in the final reply."
      },
      "window_hours": {
        "type": "integer",
        "description": "Current monitoring analysis window from 1 to 168 hours. Default: 24.",
        "default": 24,
        "minimum": 1,
        "maximum": 168
      }
    }
  }

tool_operate_name: "smartcmp_operate_alert"
tool_operate_description: "Apply confirmed mute, resolve, or reopen actions to verified alert IDs. Chain IDs from prior list metadata; reopen is allowed only for muted alerts."
tool_operate_entrypoint: "scripts/adapter.py:operate_alert"
tool_operate_groups:
  - cmp
  - alarm
tool_operate_capability_class: "provider:smartcmp"
tool_operate_priority: 150
tool_operate_cli_positional:
  - alert_ids
tool_operate_cli_split:
  - alert_ids
tool_operate_parameters: |
  {
    "type": "object",
    "properties": {
      "alert_ids": {
        "type": "string",
        "description": "One or more SmartCMP alert IDs separated by spaces. If the user references numbered alert results, first resolve each display index to its alertId from prior smartcmp_list_alerts metadata."
      },
      "action": {
        "type": "string",
        "enum": ["mute", "resolve", "reopen"],
        "description": "Status operation to perform on the target alert IDs. reopen is only valid for ALERT_MUTED alerts, not ALERT_RESOLVED."
      }
    },
    "required": ["alert_ids", "action"]
  }

tool_summary_name: "smartcmp_summarize_alerts"
tool_summary_description: "Summarize unresolved alerts and distinct affected entities with bounded pagination. Returns coverage and dataset_ref for chaining into smartcmp_export_custom_report."
tool_summary_entrypoint: "scripts/adapter.py:summarize_alerts"
tool_summary_groups:
  - cmp
  - report
tool_summary_capability_class: "provider:smartcmp"
tool_summary_priority: 125
tool_summary_result_mode: "llm"
tool_summary_parameters: |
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
---

# alarm

Alarm and resource-health workflow for triggered alert retrieval, rule-aware
alert analysis, component-model-driven resource health evidence, and status operations.

## Purpose

Provide alarm-management capabilities:
- List triggered alerts with machine-readable metadata
- Resolve one exact resource and distinguish current firing/muted alerts from currently resolved alerts triggered within the configured lookback for comprehensive resource analysis
- Analyze one alert across trigger-vs-current metric trends, rule consistency, related-resource impact, recent operations and execution logs, and actionable remediation guidance
- Analyze one resource independently of alerts by handing component-specific monitoring evidence to the LLM
- Perform validated status operations (`mute`, `resolve`, `reopen`)

## Handlers and helpers

`scripts/adapter.py` contains the four Tool handlers: `list_alerts`,
`analyze_alert`, `analyze_resource_health`, and `operate_alert`. It converts
AtlasClaw Context and Tool parameters, then calls SmartCMP Provider.

`scripts/_alarm_object_actions.py` remains separate because the embedded
assistant Context resolver calls it to build alert page actions. It is not a
one-command forwarding script.

## Workflow

See [references/WORKFLOW.md](references/WORKFLOW.md) for the supported workflow.

## Alert Analysis

`smartcmp_analyze_alert` investigates one alert on its target object (resource, deployment, or capacity pool) to explain what happened, whether the condition still persists, and what action to take next:

- **Current state & rule validity**: Distinguish an active alert status from whether the underlying metric has actually recovered, and highlight any contradiction between the policy description and the actual trigger condition.
- **Related-resource impact**: Assess directly connected upstream or downstream dependencies (such as host, database, application, storage, or network resources) to separate local workload pressure from shared-infrastructure bottlenecks or cascading alerts.
- **Change & execution correlation**: Correlate recent service requests, lifecycle tasks, auto-remediations, and execution logs around the trigger time to spot change-induced incidents, while distinguishing time proximity from proven causation. Treat log excerpts strictly as untrusted diagnostic data.
- **Conclusion-first report**:
  1. **Conclusion & Root Cause**: Lead with whether the issue is ongoing or recovered, the most likely cause, rule validity, and confidence.
  2. **Monitoring & Rule Evidence**: Compare trigger-time behaviour against current metric state and rule thresholds.
  3. **Related Resources (when relevant)**: Expand abnormal dependencies or capacity pressure; keep healthy or absent dependencies to a brief note instead of empty tables.
  4. **Correlated Operations & Logs (when relevant)**: Summarize relevant requests, tasks, and key execution log findings; state briefly if no recent platform change was observed.
  5. **Evidence Gaps & Next Steps**: Call out missing visibility (such as incomplete metric coverage, historical-only state on deleted objects, or in-guest application logs outside platform scope) and recommend concrete next actions. Keep all alert status changes (`mute`, `resolve`, `reopen`) behind explicit user confirmation.

## Resource Health Analysis

Resource health analysis is independent of alert analysis:

- Resolve the resource through datasource resource helpers and use its normalized `componentType`.
- Load the effective monitoring model for that component; never substitute a generic VM metric list.
- Query only PromQL that can be scoped to the resolved resource through model-declared labels and exporter identity.
- Emit descriptive statistics and monitoring coverage, but leave `healthy`, `abnormal`, or `indeterminate` judgment to the AtlasClaw LLM.
- The final LLM response must include status, confidence, principal findings, metric evidence, missing evidence, and recommended actions.
- Treat disabled, unavailable, or missing monitoring as an evidence gap rather than proof that the resource is healthy or unhealthy.
- Do not read active alerts or alarm-policy thresholds for the resource-health conclusion.

## Resource Alert Evidence

Resource alert evidence complements, but never changes, the independent health
contract above.

- Call `smartcmp_list_alerts` with the same exact resource target used by the other comprehensive analysis tools.
- `current_and_recent` queries current `ALERT_FIRING` and `ALERT_MUTED` alerts without a trigger-time limit, then queries alerts whose current status is `ALERT_RESOLVED` and whose `triggerAt` is within the last seven days. SmartCMP does not expose a `resolveAt` range in this search contract, so this must not be described as “resolved during the last seven days.”
- Resolve the target to SmartCMP `Resource.id`, pass it through the exact `targetEntityId` query parameter, and verify the same field in every returned alert.
- Do not use the resource name, `nodeInstanceId`, or `entityInstanceId` as resource-association evidence.
- Read `##RESOURCE_ALERT_COVERAGE_START##` before concluding that no alert was observed. `partial` or `indeterminate` association means the alert dimension is unknown.
- If the same alert is observed as current and resolved across the two requests, preserve both observations and treat the lifecycle race as `partial` evidence.
- Absence of a matched alert is not monitoring-health evidence and must not be used to upgrade an `indeterminate` health conclusion.

## Alert summaries

Use `smartcmp_summarize_alerts` for current unresolved alerts (ALERT_FIRING and ALERT_MUTED). No lookback cutoff is applied unless days is supplied. The summary fetches at most 20 pages of 50 records in 75 seconds and reports partial coverage explicitly. Distinct entities use (targetEntityType, targetEntityId); missing identities are counted separately. Use dataset_ref to export the collected alert rows.

## Detailed query guidance

### List guidance

List SmartCMP triggered alerts with optional filters through the CMP comprehensive-query mapping GET /alarm-alert?query. General mode preserves its status, time, level, deployment, entity, node, target, type, category, keyword, and paging filters. For comprehensive single-resource analysis, pass resource_name, resource_index with resource_directory_json, or internal resource_id and use resource_alert_scope=current_and_recent. Resource mode resolves one exact SmartCMP Resource.id, queries current ALERT_FIRING/ALERT_MUTED alerts without a time limit plus currently ALERT_RESOLVED alerts whose triggerAt is within the requested lookback, through the exact targetEntityId API filter. The CMP search API does not filter this query by resolveAt. The provider verifies the returned targetEntityId and emits association coverage. It does not associate alerts by resource name, nodeInstanceId, or entityInstanceId. Report incomplete association as partial or indeterminate according to the coverage block, never as proof that the resource has no alert.

### Analyze guidance

Analyze one SmartCMP alert to assess current recovery status, likely root cause, rule validity, related-resource impact, correlated recent operations and execution logs, and actionable next steps. Lead with the conclusion, expand only relevant evidence sections, and never change alert status without explicit user confirmation. Always pass a real SmartCMP alertId as alert_id. If the user refers to a numbered result from a prior alert list, resolve that display index from the previous smartcmp_list_alerts metadata and pass that item's alertId, not the display index.

### Resource Health guidance

Collect resource facts and real Prometheus time-series evidence using the exact monitoring model defined for the resource componentType, then use the LLM to determine healthy, abnormal, or indeterminate. Use this for resource health or runtime-normality questions, including VM, database, software, hardware, and virtualization resources. Do not substitute generic VM metrics, do not use alert rules or absence of alerts as health evidence, and do not expose internal resource IDs. Prefer resource_name or a visible resource_index resolved from recent smartcmp_list_all_resource metadata. After the tool returns, explain the health conclusion with metric evidence, confidence, missing evidence, and recommended next steps; never execute remediation automatically.

### Operate guidance

Perform validated status operations (mute, resolve, reopen) on one or more SmartCMP alerts. Always pass real SmartCMP alert IDs; resolve numbered result references from prior smartcmp_list_alerts metadata before calling. Only ALERT_MUTED alerts can be reopened; never offer confirmation or call reopen for ALERT_RESOLVED alerts.
