"""Read incident evidence for an authorized, unambiguous single alert target."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Mapping
from typing import Any
from urllib.parse import quote

import httpx

from smartcmp_provider.analysis.alarms import parse_timestamp
from smartcmp_provider.analysis.resource_health import (
    build_effective_monitoring_model,
    sanitize_error_text,
)
from smartcmp_provider.domain.resource_normalization import build_normalized_resource
from smartcmp_provider.domain.time import normalize_timestamp
from smartcmp_provider.errors import (
    SmartCmpAuthenticationError,
    SmartCmpError,
    SmartCmpPermissionError,
    SmartCmpRateLimitError,
)
from smartcmp_provider.services.alarm_monitoring import (
    GrafanaViewerSession,
    collect_alarm_chart,
    collect_scoped_object_chart,
    extract_capacity_scope_labels,
    observation_windows,
)
from smartcmp_provider.transport.client import SmartCmpClient

_SCRIPT_DETAIL_OPERATIONS = {"run_script", "add_node", "update_credential", "component_script"}
_TERMINAL_TASK_STATES = {"FINISHED", "FAILED", "CANCELLED", "APPROVAL_REJECTED", "SUBMITTED"}
_CORE_METRIC_HINTS = (
    ("up", "health", "power_state", "alive", "ready"),
    ("connections", "threads_connected", "qps", "tps", "latency", "response", "error", "slow"),
    ("cpu", "load"),
    ("memory", "mem"),
    ("disk", "fs", "storage", "iops", "io", "datastore"),
    ("network", "net", "rx", "tx", "bandwidth", "traffic"),
)
_APP_DB_TOKENS = (
    "software", "paas", "rds", "dbms", "mysql", "postgres", "oracle", "sqlserver",
    "redis", "mongo", "kafka", "rabbit", "tomcat", "nginx", "apache", "weblogic",
    "application", "container", "caas", "k8s", "kubernetes",
)
_COMPUTE_HOST_TOKENS = ("machine", "host", "compute", "instance", "server", "hypervisor")
_SNAPSHOT_KEYS = (
    "name", "componentType", "resourceType", "externalId", "status", "powerState",
    "cpu", "memoryInGB", "deleted", "recycled", "monitorEnabled", "workflowId",
)


async def _read(operation: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    try:
        return await operation
    except (SmartCmpAuthenticationError, SmartCmpRateLimitError):
        raise
    except SmartCmpPermissionError:
        return {"coverage": "forbidden"}
    except httpx.HTTPStatusError as exc:
        return {"coverage": "forbidden" if exc.response.status_code in (401, 403) else "unavailable"}
    except (SmartCmpError, httpx.HTTPError, ValueError) as exc:
        return {"coverage": "unavailable", "reason": type(exc).__name__}


async def _optional_json(
    client: SmartCmpClient,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    try:
        data = await client.request_json(method, path, params=params, allow_empty=True)
    except (SmartCmpAuthenticationError, SmartCmpRateLimitError):
        raise
    except Exception:
        return None
    return data if isinstance(data, dict) and data else None


def _unwrap_mapping(payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict):
        for key in ("data", "result", "content", "item"):
            if isinstance(payload.get(key), dict):
                return payload[key]
        return payload
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        return payload[0]
    return {}


def _enrich_resource_dict(raw: dict[str, Any], fallback_id: str = "") -> dict[str, Any]:
    unwrapped = dict(_unwrap_mapping(raw))
    rid = str(unwrapped.get("id") or fallback_id).strip()
    if not rid:
        return unwrapped
    normalized = build_normalized_resource({"resourceId": rid, "data": unwrapped, "fetchStatus": "ok"})
    norm_props = normalized.get("properties") if isinstance(normalized.get("properties"), Mapping) else {}
    if not unwrapped.get("componentType") and normalized.get("type"):
        unwrapped["componentType"] = normalized["type"]
    for src_key, dst_key in (
        ("status", "status"),
        ("powerState", "powerState"),
        ("monitorEnabled", "monitorEnabled"),
        ("cpu", "cpu"),
        ("memory", "memoryInGB"),
    ):
        if unwrapped.get(dst_key) is None and norm_props.get(src_key) is not None:
            unwrapped[dst_key] = norm_props[src_key]
    return unwrapped


def _snapshot(resource: Mapping[str, Any]) -> dict[str, Any]:
    snap = {key: resource[key] for key in _SNAPSHOT_KEYS if resource.get(key) not in (None, "")}
    snap["recordUpdatedAt"] = normalize_timestamp(resource.get("updatedDate"))
    return snap


def _in_window(value: Any, windows: Mapping[str, tuple[int, int]]) -> bool:
    stamp = parse_timestamp(value)
    return bool(stamp and any(lo <= stamp.timestamp() <= hi for lo, hi in windows.values()))


def operation_windows(alert: Mapping[str, Any], now: int) -> dict[str, tuple[int, int]]:
    """Build 2-hour lookback windows around alert triggers plus current window."""
    return observation_windows(alert, now, lookback=7200)


async def _task_logs(
    client: SmartCmpClient,
    task: dict[str, Any],
    resource: dict[str, Any],
    windows: Mapping[str, tuple[int, int]],
) -> dict[str, Any]:
    """Read full-task-lifecycle events and instance-scoped orchestration logs from CMP."""
    task_id = str(task["id"])
    result: dict[str, Any] = {
        "source": "CMP execution events (ES log-deployment or process history)",
        "events": [],
    }
    task_start = parse_timestamp(task.get("createdDate"))
    task_end = parse_timestamp(task.get("updatedDate"))
    upper_bound = max(
        max((hi for _, hi in windows.values()), default=0),
        int(task_end.timestamp()) + 60 if task_end else 0,
    )
    node_id = str(resource.get("nodeId") or "").strip()
    node_instance_id = str(resource.get("nodeInstanceId") or "").strip()
    seen_keys: set[tuple[str, str, str]] = set()

    def add_row(row: Mapping[str, Any]) -> None:
        projected = _project_log_row(
            row,
            task_start=task_start,
            upper_bound=upper_bound,
            node_id=node_id,
            node_instance_id=node_instance_id,
        )
        if projected is None:
            return
        dedup_key = (projected["time"], str(projected.get("type") or ""), projected["message"])
        if dedup_key not in seen_keys:
            seen_keys.add(dedup_key)
            result["events"].append(projected)

    for page in (1, 2):
        data = await client.request_json(
            "GET",
            "/logs/events",
            params={"id": task_id, "type": "event", "page": page, "size": 50},
        )
        rows = data.get("content") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return {"coverage": "unavailable"}
        for event in rows:
            add_row(event)
        if data.get("last") or len(rows) < 50:
            break
        if page == 2:
            result["truncated"] = True

    if node_instance_id or str(task.get("operationName") or "").upper() == "PROVISION_BP":
        log_data = await _optional_json(
            client,
            "GET",
            "/logs/events",
            params={"id": task_id, "type": "log", "page": 1, "size": 50},
        )
        for row in (log_data or {}).get("content") or ():
            if not isinstance(row, Mapping):
                continue
            raw_msg = str(row.get("message") or row.get("text") or "")
            level = str(row.get("level") or "").lower()
            if (
                (node_instance_id and node_instance_id in raw_msg)
                or level in {"error", "warn", "warning"}
                or "duration_ms=" in raw_msg
                or "exception" in raw_msg.lower()
            ):
                add_row(row)

    events = sorted(result["events"], key=lambda item: item["time"])
    if len(events) > 14:
        priority = [
            ev
            for ev in events
            if ev.get("level") in {"error", "warn", "warning"}
            or "fail" in str(ev.get("type") or "").lower()
            or ev.get("scope") == "target_instance"
        ]
        keep_ids = {id(ev) for ev in (priority[:8] + events[:3] + events[-3:])}
        result["events"] = [ev for ev in events if id(ev) in keep_ids][:14]
        result["truncated"] = True
    else:
        result["events"] = events
    result["coverage"] = (
        "partial" if result.get("truncated") else "observed" if events else "no_window_events"
    )
    return result


def _project_log_row(
    event: Mapping[str, Any],
    *,
    task_start: Any,
    upper_bound: int,
    node_id: str,
    node_instance_id: str,
) -> dict[str, Any] | None:
    raw_ts = event.get("timestamp") or event.get("timeInMillis")
    event_time = parse_timestamp(raw_ts)
    if event_time is None:
        return None
    epoch = event_time.timestamp()
    if (task_start and epoch < task_start.timestamp() - 5) or (upper_bound and epoch > upper_bound):
        return None

    raw_msg = str(event.get("message") or event.get("text") or "")
    node = str(event.get("node_name") or event.get("nodeName") or "").strip()
    if node_instance_id and node_instance_id in raw_msg:
        scope = "target_instance"
    elif node:
        scope = "target_template" if node_id and node == node_id else "other_template"
    else:
        scope = "task"
    return {
        "time": normalize_timestamp(raw_ts),
        "scope": scope,
        "type": event.get("event_type") or event.get("eventType") or event.get("level"),
        "message": sanitize_error_text(raw_msg).split(":{outputs=")[0][:240],
        "level": event.get("level"),
    }


async def _script_detail(client: SmartCmpClient, task: dict[str, Any]) -> dict[str, Any]:
    task_id = str(task["id"])
    data = await client.request_json("GET", f"/logs/{quote(task_id, safe='')}/detail", allow_empty=True)
    if (
        (not isinstance(data, dict) or not _has_execution_log(data))
        and (task.get("exts") or {}).get("isTerraformTask")
        and task.get("executionId")
    ):
        exec_id = str(task["executionId"])
        for step in ("apply", "plan", "destroy"):
            tf_data = await _optional_json(
                client,
                "GET",
                f"/logs/terraform/{quote(exec_id, safe='')}",
                params={"step": step},
            )
            if tf_data and _has_execution_log(tf_data):
                data = tf_data
                break

    if not isinstance(data, dict) or not _has_execution_log(data):
        return {"coverage": "no_detail"}
    if (
        task.get("executionId")
        and data.get("execution_id")
        and not (task.get("properties") or {}).get("taskInstanceId")
        and not str(data["execution_id"]).startswith(str(task["executionId"]))
    ):
        return {"coverage": "unverified_execution"}

    errors = [
        line
        for line in str(data.get("log") or "").splitlines()
        if re.search(r"\b(error|failed|exception|traceback|fatal)\b", line, re.IGNORECASE)
    ]
    detail: dict[str, Any] = {
        "coverage": "observed",
        "status": data.get("status"),
        "startedAt": data.get("started_at"),
        "finishedAt": data.get("finished_at"),
        "errors": [sanitize_error_text(x)[:240] for x in errors[:4]],
    }
    if data.get("script_name"):
        detail["scriptName"] = sanitize_error_text(data["script_name"])[:160]
    if data.get("failed_reason"):
        detail["failedReason"] = sanitize_error_text(data["failed_reason"])[:240]
    return detail


def _has_execution_log(data: Mapping[str, Any]) -> bool:
    return any(
        data.get(key) not in (None, "")
        for key in ("execution_id", "script_name", "status", "log", "failed_reason")
    )


def _should_read_execution_detail(task: Mapping[str, Any]) -> bool:
    op = str(task.get("operationName") or "").strip().lower().replace(" ", "_")
    exts = task.get("exts") if isinstance(task.get("exts"), Mapping) else {}
    props = task.get("properties") if isinstance(task.get("properties"), Mapping) else {}
    return bool(
        op in _SCRIPT_DETAIL_OPERATIONS
        or exts.get("isTerraformTask")
        or props.get("taskInstanceId")
        or (not task.get("orchestratedOperation") and task.get("state") == "FAILED")
    )


def _classify_task_scope(task: Mapping[str, Any], resource: Mapping[str, Any]) -> str | None:
    target_id = str(resource.get("id") or "").strip()
    dep_id = str(resource.get("deploymentId") or "").strip()
    ids = [str(x).strip() for x in (task.get("resourceIds") or ()) if x and str(x).strip() != "-1"]
    direct_id = str(task.get("resourceId") or "").strip()
    if direct_id == "-1":
        direct_id = ""

    if target_id and (target_id in ids or target_id == direct_id):
        return "multi_resource" if len(ids) > 1 else "target_resource"
    # Day-1 PROVISION_BP and deployment workflows store resourceIds=['-1'] and bind via deploymentId.
    if dep_id and str(task.get("deploymentId") or "").strip() == dep_id and not ids and not direct_id:
        return "deployment"
    return None


async def _operations(
    client: SmartCmpClient,
    resource: dict[str, Any],
    windows: Mapping[str, tuple[int, int]],
    *,
    trigger_epoch: int | None = None,
    include_logs: bool = True,
) -> dict[str, Any]:
    """Query CMP tasks correlated with the target resource or its deployment."""
    matched_raw: list[tuple[dict[str, Any], str, str, float | None]] = []
    fallback_candidate: tuple[float, dict[str, Any], str] | None = None
    partial = False
    is_deployment_only = bool(resource.get("_deploymentOnly"))
    dep_id = str(resource.get("deploymentId") or resource.get("id") or "").strip()
    trigger_intervals = [span for key, span in windows.items() if key != "current"] or list(windows.values())
    current_interval = windows.get("current") if len(windows) > 1 else None

    for page in range(1, 4):
        if is_deployment_only:
            result = await client.request_json(
                "GET",
                f"/deployments/{quote(dep_id, safe='')}/tasks",
                params={"page": page, "size": 50},
            )
        else:
            result = await client.request_json(
                "GET",
                "/tasks",
                params={
                    "queryByResourceId": "",
                    "resourceId": resource["id"],
                    "sort": "createdDate,desc",
                    "page": page,
                    "size": 50,
                },
            )
        if not isinstance(result, dict) or not isinstance(result.get("content"), list):
            return {"coverage": "unavailable"}

        for task in result["content"]:
            start = parse_timestamp(task.get("createdDate"))
            if not start:
                continue
            end = parse_timestamp(task.get("updatedDate"))
            scope = (
                "deployment"
                if is_deployment_only and str(task.get("deploymentId") or dep_id) == dep_id
                else _classify_task_scope(task, resource)
            )
            if scope is None:
                continue

            terminal = task.get("state") in _TERMINAL_TASK_STATES
            in_trigger = any(
                start.timestamp() <= hi and (not terminal or not end or end.timestamp() >= lo)
                for lo, hi in trigger_intervals
            )
            in_current = bool(
                current_interval
                and start.timestamp() <= current_interval[1]
                and (not terminal or not end or end.timestamp() >= current_interval[0])
            )
            if in_trigger or in_current:
                if len(matched_raw) == 5:
                    partial = True
                    break
                relation = "incident_window" if in_trigger else "current_window"
                matched_raw.append((task, scope, relation, None))
                continue

            if trigger_epoch is not None:
                effective_end = (end or start).timestamp()
                if trigger_epoch - 86400 <= effective_end < trigger_epoch - 7200:
                    if fallback_candidate is None or effective_end > fallback_candidate[0]:
                        fallback_candidate = (effective_end, task, scope)

        if partial or result.get("last") or len(result["content"]) < 50:
            break
        partial = page == 3

    has_trigger_task = any(rel == "incident_window" for _, _, rel, _ in matched_raw)
    if not has_trigger_task and fallback_candidate is not None and trigger_epoch is not None:
        end_ts, fb_task, fb_scope = fallback_candidate
        mins_before = round((trigger_epoch - end_ts) / 60.0, 1)
        if len(matched_raw) < 5:
            matched_raw.append((fb_task, fb_scope, "prior_24h_latest", mins_before))
        else:
            partial = True

    async def build_task_entry(
        task: dict[str, Any],
        scope: str,
        relation: str,
        mins_before: float | None,
    ) -> dict[str, Any]:
        start = parse_timestamp(task.get("createdDate"))
        end = parse_timestamp(task.get("updatedDate"))
        entry: dict[str, Any] = {
            "taskId": task.get("id"),
            "operation": task.get("operationName"),
            "state": task.get("state"),
            "subStage": task.get("subStage"),
            "scope": scope,
            "windowRelation": relation,
            "createdAt": start.isoformat() if start else None,
            "updatedAt": end.isoformat() if end else None,
        }
        for key in ("workflowId", "genericRequestId"):
            if task.get(key):
                entry[key] = task[key]
        if mins_before is not None:
            entry["minutesBeforeTrigger"] = mins_before
        if include_logs:
            if _should_read_execution_detail(task):
                entry["events"], entry["executionDetail"] = await asyncio.gather(
                    _read(_task_logs(client, task, resource, windows)),
                    _read(_script_detail(client, task)),
                )
            else:
                entry["events"] = await _read(_task_logs(client, task, resource, windows))
        return entry

    tasks = list(
        await asyncio.gather(*(build_task_entry(*item) for item in matched_raw))
    )

    return {
        "coverage": "partial" if partial else "observed" if tasks else "no_matching_task",
        "tasks": sorted(tasks, key=lambda item: str(item.get("createdAt") or "")),
    }


async def _alert_operation_history(client: SmartCmpClient, alert: Mapping[str, Any]) -> dict[str, Any]:
    """Read auto/manual remediation history triggered by this alert when operationNum > 0."""
    alert_id = str(alert.get("id") or "").strip()
    if not alert_id:
        return {"coverage": "unavailable"}
    data = await client.request_json(
        "GET",
        "/alarm-operation-history/search",
        params={"alarmAlertId": alert_id, "page": 1, "size": 10},
    )
    rows = data.get("content") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return {"coverage": "unavailable"}
    items = [
        {
            "type": row.get("type"),
            "status": row.get("status") or row.get("state"),
            "operation": sanitize_error_text(
                row.get("operationName") or row.get("name") or row.get("detail") or ""
            )[:200],
            "createdAt": normalize_timestamp(row.get("createdDate") or row.get("createdAt")),
            "taskInstanceId": row.get("taskInstanceId"),
        }
        for row in rows[:10]
        if isinstance(row, Mapping)
    ]
    return {
        "coverage": "partial" if data.get("last") is False else "observed" if items else "no_history",
        "items": items,
    }


async def _attach_alert_ops(
    client: SmartCmpClient,
    alert: Mapping[str, Any],
    result: dict[str, Any],
) -> dict[str, Any]:
    if int(alert.get("operationNum") or 0) > 0:
        result["alertOperations"] = await _read(_alert_operation_history(client, alert))
    return result


def _select_peer_metrics(
    metrics: list[dict[str, Any]],
    alert_expression: str,
) -> list[dict[str, Any]]:
    """Choose up to 2 component metrics: primary (overlap or core fallback) + capacity/secondary."""
    eligible = [
        metric
        for metric in metrics
        if re.fullmatch(r"[a-zA-Z_:][\w:]*", str(metric.get("name") or ""))
        and str(metric.get("definition") or "")
        in {
            f"{metric['name']}{{${{label}}}}",
            f"${{function}}({metric['name']}{{${{label}}}}[${{rangeMin}}m])",
        }
    ]
    if not eligible:
        return []

    expr_names = re.findall(r"([a-z_:][a-z0-9_:]*)\s*\{", alert_expression.lower())
    tokens = set(re.findall(r"[a-z]+", " ".join(expr_names))) - {"cloudchef", "smartcmp", "avg", "over", "time"}
    if tokens:
        scored = sorted(
            eligible,
            key=lambda m: len(tokens.intersection(re.findall(r"[a-z]+", m["name"].lower()))),
            reverse=True,
        )
        if tokens.intersection(re.findall(r"[a-z]+", scored[0]["name"].lower())):
            primary = scored[0]
            companion = _find_capacity_companion(primary, eligible)
            return [primary, companion] if companion is not None else [primary]

    selected: list[dict[str, Any]] = []
    for hint_group in _CORE_METRIC_HINTS:
        for candidate in eligible:
            if candidate in selected:
                continue
            cname = candidate["name"].lower()
            ctokens = set(re.findall(r"[a-z0-9]+", cname))
            if any((hint in cname if "_" in hint else hint in ctokens) for hint in hint_group) and not cname.endswith(
                ("_max", "_total", "_limit")
            ):
                selected.append(candidate)
                companion = _find_capacity_companion(candidate, eligible)
                if companion is not None and len(selected) < 2:
                    selected.append(companion)
                break
        if len(selected) >= 2:
            break
    return (selected or [eligible[0]])[:2]


def _find_capacity_companion(
    primary: Mapping[str, Any],
    eligible: list[dict[str, Any]],
) -> dict[str, Any] | None:
    pname = str(primary.get("name") or "")
    for suffix in ("_usage", "_used", "_allocated", "_consumed"):
        if pname.endswith(suffix):
            prefix = pname[: -len(suffix)]
            for cap_suffix in ("_max", "_total", "_capacity", "_limit"):
                for item in eligible:
                    if item.get("name") == prefix + cap_suffix and item is not primary:
                        return item
    return None


async def _component_charts(
    client: SmartCmpClient,
    resource: dict[str, Any],
    alert: dict[str, Any],
    windows: dict[str, tuple[int, int]],
    *,
    viewer_session: GrafanaViewerSession | None = None,
    flatten_primary: bool = False,
) -> dict[str, Any]:
    """Collect up to 2 scoped component metrics (with display names and units) for a resource."""
    model = await client.request_json(
        "GET",
        "/alarm-policies/alarm-metric-groups",
        params={"resourceType": resource["componentType"]},
    )
    metrics = build_effective_monitoring_model(resource["componentType"], model)["metrics"]
    chosen = _select_peer_metrics(metrics, str(alert.get("queryExpression") or ""))
    if not chosen:
        return {"coverage": "unavailable", "reason": "no scoped component metric"}

    binding = await _optional_json(client, "GET", f"/nodes/{quote(str(resource['id']), safe='')}/monitor") or {}

    async def query_one(metric_def: dict[str, Any]) -> dict[str, Any]:
        chart = await collect_alarm_chart(
            client,
            {"queryExpression": metric_def["name"], "category": "ALARM_CATEGORY_RESOURCE"},
            {"resourceId": resource["id"], "data": resource},
            windows,
            exporter_binding=binding,
            metric_labels=metric_def.get("metricLabels") or None,
            viewer_session=viewer_session,
        )
        return {
            "metric": metric_def["name"],
            "displayName": metric_def.get("displayName") or "",
            "displayEnName": metric_def.get("displayEnName") or "",
            "unit": metric_def.get("unit") or "",
            "description": metric_def.get("description") or "",
            "kind": "raw component metric",
            **chart,
        }

    items = list(await asyncio.gather(*(query_one(m) for m in chosen)))
    if flatten_primary:
        return items[0] if len(items) == 1 else {**items[0], "companionMetrics": items[1:]}
    return {"coverage": items[0].get("coverage", "unavailable"), "metrics": items}


def _peer_priority_key(rid: str, meta: tuple[list[str], str]) -> tuple[int, str]:
    lowered = meta[1].lower()
    if any(tok in lowered for tok in _APP_DB_TOKENS):
        return (0, rid)
    if any(tok in lowered for tok in _COMPUTE_HOST_TOKENS):
        return (1, rid)
    return (2, rid)


async def _related(
    client: SmartCmpClient,
    resource: dict[str, Any],
    alert: dict[str, Any],
    chart_windows: dict[str, tuple[int, int]],
    task_windows: Mapping[str, tuple[int, int]],
    *,
    viewer_session: GrafanaViewerSession | None = None,
) -> dict[str, Any]:
    data = await client.request_json(
        "POST",
        "/nodes/related-topology",
        json_body={"resourceIds": [resource["id"]], "drewNodeIds": []},
    )
    source = (
        next((row for row in data if row.get("sourceResourceId") == resource["id"]), None)
        if isinstance(data, list)
        else None
    )
    if not source or not isinstance(source.get("topologyNodes"), list):
        return {"coverage": "unavailable"}

    related: dict[str, tuple[list[str], str]] = {}
    for edge in source["topologyNodes"]:
        rel_res = edge.get("relatedResource") or {}
        rid = str(rel_res.get("id") or "").strip()
        if not rid or rid == resource["id"]:
            continue
        direction = str(
            edge.get("directionRelationshipName") or edge.get("relationshipTypeKey") or "related"
        )
        comp = str(edge.get("componentType") or rel_res.get("resourceType") or "")
        if rid not in related:
            related[rid] = ([direction], comp)
        elif direction not in related[rid][0]:
            related[rid][0].append(direction)

    ordered_peers = sorted(related.items(), key=lambda item: _peer_priority_key(item[0], item[1]))

    async def inspect_peer(rid: str, directions: list[str]) -> dict[str, Any]:
        raw_obj = await _read(client.request_json("PATCH", f"/nodes/{quote(rid, safe='')}/view"))
        if raw_obj.get("coverage") in {"forbidden", "unavailable"}:
            return {"coverage": raw_obj["coverage"]}
        obj = _enrich_resource_dict(raw_obj, fallback_id=rid)
        if obj.get("id") != rid:
            return {"coverage": "unavailable"}

        coros: dict[str, Awaitable[dict[str, Any]]] = {
            "alerts": _read(_peer_alerts(client, rid, chart_windows)),
            "recentOperations": _read(_operations(client, obj, task_windows, include_logs=False)),
        }
        if obj.get("componentType"):
            coros["monitoring"] = _read(
                _component_charts(client, obj, alert, chart_windows, viewer_session=viewer_session)
            )
        keys = list(coros.keys())
        values = await asyncio.gather(*(coros[k] for k in keys))
        return {"relationship": directions, "currentState": _snapshot(obj), **dict(zip(keys, values, strict=True))}

    objects = list(await asyncio.gather(*(inspect_peer(rid, meta[0]) for rid, meta in ordered_peers[:3])))
    return {
        "coverage": "partial" if len(related) > 3 else "observed",
        "visibleCount": len(related),
        "objects": objects,
    }


async def _peer_alerts(
    client: SmartCmpClient,
    rid: str,
    windows: Mapping[str, tuple[int, int]],
) -> dict[str, Any]:
    data = await client.request_json(
        "GET",
        "/alarm-alert",
        params={"query": "", "targetEntityId": rid, "page": 1, "size": 50, "sort": "lastTriggerAt,desc"},
    )
    rows = data.get("content") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return {"coverage": "unavailable"}
    relevant = []
    for row in rows:
        if row.get("targetEntityId") != rid:
            continue
        start = parse_timestamp(row.get("triggerAt"))
        resolved = parse_timestamp(row.get("resolveAt"))
        if (
            row.get("status") in {"ALERT_FIRING", "ALERT_MUTED"}
            or (
                start
                and resolved
                and any(start.timestamp() <= hi and resolved.timestamp() >= lo for lo, hi in windows.values())
            )
            or _in_window(row.get("lastTriggerAt"), windows)
            or _in_window(row.get("triggerAt"), windows)
        ):
            relevant.append(row)
    partial = (
        len(relevant) > 5
        or data.get("last") is False
        or any(row.get("targetEntityId") != rid for row in rows)
    )
    return {
        "coverage": "partial" if partial else "observed",
        "items": [
            {k: row.get(k) for k in ("alarmActivityName", "status", "triggerAt", "lastTriggerAt", "resolveAt")}
            for row in relevant[:5]
        ],
    }


async def _collect_deployment_incident(
    client: SmartCmpClient,
    alert: dict[str, Any],
    chart_windows: dict[str, tuple[int, int]],
    task_windows: dict[str, tuple[int, int]],
    trigger_epoch: int | None,
) -> dict[str, Any]:
    """Collect state, chart and execution logs when the single alert target is a Deployment."""
    dep_id = str(alert.get("deploymentId") or "").strip()
    raw_dep = await _read(client.request_json("GET", f"/deployments/{quote(dep_id, safe='')}"))
    if raw_dep.get("coverage") in {"forbidden", "unavailable"}:
        return {"coverage": raw_dep["coverage"], "reason": "deployment unavailable"}
    dep = _unwrap_mapping(raw_dep)
    if str(dep.get("id") or "").strip() != dep_id:
        return {"coverage": "unavailable", "reason": "deployment identity unverified"}
    if alert.get("tenantId") and dep.get("tenantId") and alert["tenantId"] != dep["tenantId"]:
        return {"coverage": "unavailable", "reason": "deployment tenant mismatch"}

    tenant_id = str(dep.get("tenantId") or alert.get("tenantId") or "").strip()
    result: dict[str, Any] = {
        "targetKind": "deployment",
        "currentState": {
            key: dep[key]
            for key in ("name", "status", "state", "serviceCategory", "workflowId", "deleted", "recycled")
            if dep.get(key) not in (None, "")
        }
        | {"recordUpdatedAt": normalize_timestamp(dep.get("updatedDate"))},
        "windowsEpochSeconds": chart_windows,
    }

    if not chart_windows:
        return await _attach_alert_ops(
            client, alert, result | {"coverage": "partial", "reason": "missing trigger time"}
        )

    async with GrafanaViewerSession(client) as viewer_session:
        mon_coro = (
            _read(
                collect_scoped_object_chart(
                    client,
                    alert,
                    chart_windows,
                    required_labels={"tenant_id": tenant_id, "deployment_id": dep_id},
                    viewer_session=viewer_session,
                )
            )
            if alert.get("queryExpression") and tenant_id
            else asyncio.sleep(0, result={"coverage": "unavailable", "reason": "missing deployment chart expression"})
        )
        ops_coro = _read(
            _operations(
                client,
                {"id": dep_id, "deploymentId": dep_id, "_deploymentOnly": True},
                task_windows,
                trigger_epoch=trigger_epoch,
            )
        )
        result["monitoring"], result["operations"] = await asyncio.gather(mon_coro, ops_coro)
    return await _attach_alert_ops(client, alert, result)


async def collect_incident_evidence(
    client: SmartCmpClient,
    alert: dict[str, Any],
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    """Collect scoped state, samples, dependencies and task/ES evidence for a single alert target."""
    now = int(time.time())
    chart_windows = observation_windows(alert, now)
    task_windows = operation_windows(alert, now)
    first_anchor = parse_timestamp(alert.get("triggerAt") or alert.get("lastTriggerAt"))
    trigger_epoch = int(first_anchor.timestamp()) if first_anchor else None

    matches = [record for record in records if record.get("fetchStatus") == "ok"]
    if len(matches) > 1:
        return {"coverage": "unavailable", "reason": "ambiguous multiple candidate resources"}

    if not matches:
        dep_id = str(alert.get("deploymentId") or "").strip()
        if dep_id and dep_id != "-1":
            return await _collect_deployment_incident(client, alert, chart_windows, task_windows, trigger_epoch)
        if not chart_windows:
            return {"coverage": "unavailable", "reason": "no unique resource"}
        cap_labels = extract_capacity_scope_labels(alert)
        if cap_labels:
            result: dict[str, Any] = {
                "targetKind": "capacity_object",
                "windowsEpochSeconds": chart_windows,
                "monitoring": await _read(
                    collect_scoped_object_chart(client, alert, chart_windows, required_labels=cap_labels)
                ),
            }
            return await _attach_alert_ops(client, alert, result)
        return {"coverage": "unavailable", "reason": "no unique resource"}

    record = matches[0]
    resource = _enrich_resource_dict(record.get("data") or {}, fallback_id=str(record.get("resourceId") or ""))
    entity_ids = alert.get("entityInstanceId") or []
    if not isinstance(entity_ids, list):
        entity_ids = [entity_ids]
    associated = resource.get("id") in entity_ids or any(
        alert.get(a) and alert[a] == resource.get(b)
        for a, b in (
            ("targetEntityId", "id"),
            ("resourceId", "id"),
            ("resourceExternalId", "externalId"),
            ("nodeInstanceId", "nodeInstanceId"),
        )
    )
    if not resource.get("id") or resource["id"] != record.get("resourceId") or not associated:
        return {"coverage": "unavailable", "reason": "resource identity unverified"}

    result = {
        "targetKind": "resource",
        "currentState": _snapshot(resource),
        "windowsEpochSeconds": chart_windows,
    }
    if not chart_windows:
        return await _attach_alert_ops(
            client, alert, result | {"coverage": "partial", "reason": "missing trigger time"}
        )

    async with GrafanaViewerSession(client) as viewer_session:
        exporter_binding: dict[str, Any] | None = None
        if alert.get("queryExpression"):
            selectors_text = " ".join(re.findall(r"\{([^{}]*)\}", str(alert["queryExpression"])))
            if re.search(r"\bcloud_entry_id\s*=", selectors_text) or (
                re.search(r"\bexternal_id\s*=", selectors_text)
                and not re.search(r"\btenant_id\s*=", selectors_text)
            ):
                exporter_binding = await _optional_json(
                    client, "GET", f"/nodes/{quote(str(resource['id']), safe='')}/monitor"
                )
            mon_coro = _read(
                collect_alarm_chart(
                    client,
                    alert,
                    {**record, "data": resource},
                    chart_windows,
                    exporter_binding=exporter_binding,
                    viewer_session=viewer_session,
                )
            )
        elif resource.get("componentType"):
            mon_coro = _read(
                _component_charts(
                    client,
                    resource,
                    alert,
                    chart_windows,
                    viewer_session=viewer_session,
                    flatten_primary=True,
                )
            )
        else:
            mon_coro = asyncio.sleep(
                0, result={"coverage": "unavailable", "reason": "missing metric and component type"}
            )

        result["monitoring"], result["relatedObjects"], result["operations"] = await asyncio.gather(
            mon_coro,
            _read(_related(client, resource, alert, chart_windows, task_windows, viewer_session=viewer_session)),
            _read(_operations(client, resource, task_windows, trigger_epoch=trigger_epoch)),
        )
    return await _attach_alert_ops(client, alert, result)
