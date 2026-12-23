# -*- coding: utf-8 -*-
# Copyright 2026  Qianyun, Inc., www.cloudchef.io, All rights reserved.

import importlib.util
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
MODULE_PATH = (
    REPO_ROOT
    / "providers"
    / "SmartCMP-Provider"
    / "src"
    / "smartcmp_provider"
    / "analysis"
    / "alarms.py"
)


def load_module():
    spec = importlib.util.spec_from_file_location("test_alarm_analysis_module", MODULE_PATH)
    assert spec is not None
    assert spec.loader is not None

    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


def make_alert(**overrides):
    alert = {
        "id": "alert-1",
        "alarmPolicyId": "policy-1",
        "alarmPolicyName": "CPU High",
        "status": "ALERT_FIRING",
        "level": 3,
        "triggerAt": "2026-03-27T00:00:00Z",
        "lastTriggerAt": "2026-03-28T00:00:00Z",
        "triggerCount": 5,
        "deploymentId": "deployment-1",
        "deploymentName": "prod-app",
        "nodeInstanceId": "node-1",
        "resourceExternalId": "i-abc",
        "resourceExternalName": "worker-01",
        "entityInstanceId": ["entity-1"],
        "entityInstanceName": "vm-01",
        "metricName": "node_cpu_seconds_total",
        "queryExpression": "avg(rate(node_cpu_seconds_total[5m]))",
        "ruleExpression": "cpu_usage > 90",
    }
    alert.update(overrides)
    return alert


def make_policy(**overrides):
    policy = {
        "id": "policy-1",
        "name": "CPU High",
        "description": "CPU usage over threshold",
        "category": "ALARM_CATEGORY_RESOURCE",
        "type": "ALARM_TYPE_METRIC",
        "metric": "node_cpu_seconds_total",
        "expression": "cpu_usage > 90",
        "resourceType": "VirtualMachine",
    }
    policy.update(overrides)
    return policy


def test_normalize_alert_fact_merges_alert_and_rule_fields():
    module = load_module()
    fact = module.normalize_alert_fact(make_alert(), make_policy())

    assert fact["alert_id"] == "alert-1"
    assert fact["status"] == "ALERT_FIRING"
    assert fact["level"] == 3
    assert fact["trigger_count"] == 5
    assert fact["trigger_at"] == "2026-03-27T00:00:00Z"
    assert fact["last_trigger_at"] == "2026-03-28T00:00:00Z"
    assert fact["resource"]["deployment_id"] == "deployment-1"
    assert fact["resource"]["resource_external_name"] == "worker-01"
    assert fact["resource"]["entity_instance_id"] == ["entity-1"]
    assert fact["resource"]["resource_context_available"] is False
    assert fact["resource"]["resolved_resources"] == []
    assert fact["rule"]["policy_id"] == "policy-1"
    assert fact["rule"]["name"] == "CPU High"
    assert fact["rule"]["metric"] == "node_cpu_seconds_total"
    assert fact["rule"]["expression"] == "cpu_usage > 90"
    assert fact["rule"]["resource_type"] == "VirtualMachine"


def test_normalize_alert_fact_merges_datasource_resource_context():
    module = load_module()
    fact = module.normalize_alert_fact(
        make_alert(),
        make_policy(),
        resource_records=[
            {
                "resourceId": "entity-1",
                "summary": {
                    "name": "vm-01",
                    "resourceType": "VirtualMachine",
                    "componentType": "cloudchef.nodes.Compute",
                    "status": "RUNNING",
                    "osType": "Linux",
                    "osDescription": "Ubuntu 22.04",
                },
                "resource": {"name": "vm-01"},
                "normalized": {
                    "type": "cloudchef.nodes.Compute",
                    "properties": {"instanceType": "c6.large"},
                },
                "fetchStatus": "ok",
                "errors": [],
            }
        ],
    )

    assert fact["resource"]["resource_context_available"] is True
    assert fact["resource"]["resolved_resource_count"] == 1
    assert fact["resource"]["resolved_name"] == "vm-01"
    assert fact["resource"]["resolved_type"] == "cloudchef.nodes.Compute"
    assert fact["resource"]["resolved_status"] == "RUNNING"
    assert fact["resource"]["resolved_resources"][0]["normalized"]["type"] == "cloudchef.nodes.Compute"


def test_classify_alert_pattern_distinguishes_persistent_and_noisy():
    module = load_module()

    persistent = module.normalize_alert_fact(
        make_alert(triggerCount=6, triggerAt="2026-03-27T00:00:00Z", lastTriggerAt="2026-03-28T00:00:00Z"),
        make_policy(),
    )
    noisy = module.normalize_alert_fact(
        make_alert(triggerCount=8, triggerAt="2026-03-28T00:00:00Z", lastTriggerAt="2026-03-28T00:30:00Z", level=1),
        make_policy(),
    )

    assert module.classify_alert_pattern(persistent) == "persistent"
    assert module.classify_alert_pattern(noisy) == "noisy"


def test_build_recommendations_include_required_fields():
    module = load_module()
    fact = module.normalize_alert_fact(make_alert(), make_policy())
    assessment = module.build_assessment(fact)
    recommendations = module.build_recommendations(fact, assessment)

    assert recommendations
    for item in recommendations:
        assert set(item) == {"action", "confidence", "reason", "evidence"}
        assert isinstance(item["evidence"], list)
        assert item["evidence"]


def test_stale_firing_alarm_is_surfaced_in_reasoning_and_evidence():
    module = load_module()
    fact = module.normalize_alert_fact(
        make_alert(lastTriggerAt="2000-01-01T00:00:00Z"),
        make_policy(),
    )
    assessment = module.build_assessment(fact)
    recommendations = module.build_recommendations(fact, assessment)

    assert fact["alarm_health"]["is_stale_firing"] is True
    assert any("last trigger timestamp is old" in item for item in assessment["reasoning"])
    assert any(
        evidence.startswith("last_trigger_age_days=")
        for recommendation in recommendations
        for evidence in recommendation["evidence"]
    )


def test_threshold_direction_mismatch_is_surfaced_for_prometheus_rules():
    module = load_module()
    fact = module.normalize_alert_fact(
        make_alert(
            ruleExpression='avg_over_time(cloudchef:smartcmp:cpu_usage{tenant_id="default"}[30m]) <= 80.0'
        ),
        make_policy(
            description="当cpu使用率(百分比)的平均值在过去30分钟内,大于80将触发警报",
            expression='avg_over_time(cloudchef:smartcmp:cpu_usage{tenant_id="default"}[30m]) <= 80.0',
        ),
    )
    assessment = module.build_assessment(fact)
    recommendations = module.build_recommendations(fact, assessment)

    assert fact["rule_consistency"] == {
        "description_direction": "greater-than",
        "expression_operator": "<=",
        "threshold_direction_mismatch": True,
    }
    assert any("threshold direction appear inconsistent" in item for item in assessment["reasoning"])
    assert any(
        "rule_threshold_direction_mismatch=true" in recommendation["evidence"]
        for recommendation in recommendations
    )


class _StubClient:
    """Minimal route-table SmartCMP client stub for unit tests."""

    def __init__(self, routes: dict[str, Any]) -> None:
        self._routes = routes

    async def request_json(self, method: str, path: str, *, params: dict[str, Any] | None = None, **_: Any) -> Any:
        handler = self._routes[path]
        return handler(params or {}) if callable(handler) else handler


def test_trigger_replay_keeps_chart_value_separate_from_unrelated_threshold():
    from smartcmp_provider.services.alarm_monitoring import _trigger_samples

    metric = 'memory{tenant_id="t",node_instance_id="n"}'
    data = {"data": {"result": [{"metric": {}, "values": [[100, "0.0000001"]]}]}}
    alert = {"queryExpression": metric, "ruleExpression": 'memory{tenant_id="t"} > 0'}
    (point,) = _trigger_samples(data, 100, alert, {})
    assert point["conditionMet"] is True and point["value"] == 0.0000001
    for rule in ('cpu{tenant_id="t"} > 0', 'memory{tenant_id="another"} > 0', metric + " > 0 or up > 0"):
        (point,) = _trigger_samples(data, 100, {**alert, "ruleExpression": rule}, {})
        assert "conditionMet" not in point


def test_conflicting_target_id_rejects_reused_node_and_external_ids():
    from smartcmp_provider.services.alarm_analysis import _consistent_resource

    alert = {
        "category": "ALARM_CATEGORY_RESOURCE",
        "targetEntityId": "deleted",
        "deploymentId": "original",
        "nodeInstanceId": "node",
        "resourceExternalId": "vm",
    }
    reused = {"id": "replacement", "deploymentId": "new", "nodeInstanceId": "node", "externalId": "vm"}
    assert not _consistent_resource(alert, reused)
    assert not _consistent_resource({**alert, "targetEntityId": "node"}, reused)
    assert _consistent_resource(alert, {**reused, "id": "deleted", "deploymentId": "original"})


def test_running_and_provision_bp_tasks_preserve_scope_workflow_and_es_logs():
    import asyncio
    from smartcmp_provider.services.alarm_runtime import _operations, operation_windows

    client_running = _StubClient(
        {
            "/tasks": {
                "last": True,
                "content": [
                    {
                        "id": "task",
                        "state": "STARTED",
                        "operationName": "restart",
                        "resourceIds": ["vm", "another"],
                        "createdDate": 100,
                        "updatedDate": 110,
                    }
                ],
            },
            "/logs/events": {
                "last": True,
                "content": [{"timestamp": 200, "level": "error", "node_name": "Compute", "message": "timeout"}],
            },
        }
    )
    (running_task,) = asyncio.run(
        _operations(client_running, {"id": "vm", "nodeId": "Compute"}, {"firstTrigger": (180, 220)})
    )["tasks"]
    assert running_task["scope"] == "multi_resource"
    assert running_task["events"]["events"][0]["scope"] == "target_template"

    trigger_ms = 1_796_387_299_000
    finished_ms = trigger_ms - 355_000
    client_prov = _StubClient(
        {
            "/tasks": {
                "last": True,
                "content": [
                    {
                        "id": "task-prov",
                        "state": "FINISHED",
                        "operationName": "PROVISION_BP",
                        "deploymentId": "dep-1",
                        "resourceIds": ["-1"],
                        "workflowId": "RES20261204000638",
                        "genericRequestId": "req-1",
                        "createdDate": trigger_ms - 1_200_000,
                        "updatedDate": finished_ms,
                    }
                ],
            },
            "/logs/events": lambda p: {
                "last": True,
                "content": (
                    [{"timestamp": finished_ms - 10_000, "event_type": "task_succeeded", "node_name": "Win", "message": "ok"}]
                    if p.get("type") == "event"
                    else [
                        {"timestamp": finished_ms - 5_000, "level": "info", "message": "node_instance_id=Win_1 duration_ms=10"},
                        {"timestamp": finished_ms - 4_000, "level": "debug", "message": "noise"},
                    ]
                ),
            },
        }
    )
    win = operation_windows({"triggerAt": trigger_ms}, int(trigger_ms // 1000) + 600)
    (prov_task,) = asyncio.run(
        _operations(
            client_prov,
            {"id": "res-1", "deploymentId": "dep-1", "nodeId": "Win", "nodeInstanceId": "Win_1"},
            win,
            trigger_epoch=int(trigger_ms // 1000),
        )
    )["tasks"]
    assert prov_task["scope"] == "deployment" and prov_task["workflowId"] == "RES20261204000638"
    assert {e["scope"] for e in prov_task["events"]["events"]} == {"target_template", "target_instance"}


def test_prior_24h_fallback_preserved_even_when_post_trigger_current_task_exists():
    import asyncio
    from smartcmp_provider.services.alarm_runtime import _operations, operation_windows

    trigger_s = 1_796_387_299
    now_s = trigger_s + 36_000
    client = _StubClient(
        {
            "/tasks": {
                "last": True,
                "content": [
                    {
                        "id": "task-now",
                        "state": "FINISHED",
                        "operationName": "RUN_SCRIPT",
                        "resourceIds": ["vm-1"],
                        "createdDate": (now_s - 120) * 1000,
                        "updatedDate": (now_s - 60) * 1000,
                    },
                    {
                        "id": "task-10h",
                        "state": "FINISHED",
                        "operationName": "resize",
                        "resourceIds": ["vm-1"],
                        "createdDate": (trigger_s - 36_060) * 1000,
                        "updatedDate": (trigger_s - 36_000) * 1000,
                    },
                    {
                        "id": "task-30h",
                        "state": "FINISHED",
                        "operationName": "restart",
                        "resourceIds": ["vm-1"],
                        "createdDate": (trigger_s - 108_060) * 1000,
                        "updatedDate": (trigger_s - 108_000) * 1000,
                    },
                ],
            },
            "/logs/events": {"last": True, "content": []},
            "/logs/task-now/detail": {},
        }
    )
    win = operation_windows({"triggerAt": trigger_s * 1000}, now_s)
    tasks = asyncio.run(_operations(client, {"id": "vm-1"}, win, trigger_epoch=trigger_s))["tasks"]
    by_id = {t["taskId"]: t for t in tasks}
    assert set(by_id) == {"task-10h", "task-now"}
    assert by_id["task-10h"]["windowRelation"] == "prior_24h_latest"
    assert by_id["task-10h"]["minutesBeforeTrigger"] == 600.0
    assert by_id["task-now"]["windowRelation"] == "current_window"
    assert "executionDetail" in by_id["task-now"]


def test_label_modes_peer_metrics_and_detail_helpers():
    import asyncio
    from smartcmp_provider.services.alarm_monitoring import (
        _build_scoped_non_resource_query,
        _resource_label_candidates,
        extract_capacity_scope_labels,
    )
    from smartcmp_provider.services.alarm_runtime import (
        _alert_operation_history,
        _peer_priority_key,
        _script_detail,
        _select_peer_metrics,
    )

    identity = {
        "resource_id": "r1",
        "node_instance_id": "Comp_1",
        "external_id": "vm-1",
        "cloud_entry_id": "ce-1",
        "deployment_id": "dep-1",
        "tenant_id": "default",
    }
    cloud, err = _resource_label_candidates(
        'vmware_vm_mem{cloud_entry_id="ce-1",external_id="vm-1"}',
        identity,
        exporter_binding={"externalId": "vm-1", "cloudEntryId": "ce-1"},
        metric_labels=None,
    )
    agent, err2 = _resource_label_candidates(
        'avg_over_time(cloudchef:smartcmp:memory_usage{tenant_id="default"}[30m])',
        identity,
        exporter_binding=None,
        metric_labels=None,
    )
    assert not err and cloud == [{"external_id": "", "cloud_entry_id": ""}]
    assert not err2 and {"node_instance_id": "", "tenant_id": ""} in agent

    peers = [("n", (["C"], "iaas.network")), ("h", (["B"], "vmware_host")), ("d", (["D"], "software.rds.mysql"))]
    assert [r for r, _ in sorted(peers, key=lambda x: _peer_priority_key(x[0], x[1]))] == ["d", "h", "n"]

    host_defs = [
        {"name": "vmware_host_memory_max", "definition": "${function}(vmware_host_memory_max{${label}}[${rangeMin}m])"},
        {"name": "vmware_host_memory_usage", "definition": "${function}(vmware_host_memory_usage{${label}}[${rangeMin}m])"},
    ]
    assert [m["name"] for m in _select_peer_metrics(host_defs, "memory_usage{}")] == [
        "vmware_host_memory_usage",
        "vmware_host_memory_max",
    ]
    db_defs = [
        {"name": "mysql_global_status_threads_connected", "definition": "mysql_global_status_threads_connected{${label}}"},
        {"name": "mysql_up", "definition": "mysql_up{${label}}"},
    ]
    assert [m["name"] for m in _select_peer_metrics(db_defs, "http_5xx{}")] == [
        "mysql_up",
        "mysql_global_status_threads_connected",
    ]

    cap_labels = extract_capacity_scope_labels(
        {
            "category": "ALARM_CATEGORY_RESOURCE_BUNDLE",
            "tenantId": "default",
            "targetEntityId": "rb-1",
            "queryExpression": 'cloudchef:smartcmp:rb:cpu_rate{tenant_id="default"}',
        }
    )
    rendered, q_err = _build_scoped_non_resource_query(
        'cloudchef:smartcmp:rb:cpu_rate{tenant_id="default",resource_bundle_id="rb-1"}', cap_labels
    )
    _, conflict_err = _build_scoped_non_resource_query(
        'cloudchef:smartcmp:rb:cpu_rate{tenant_id="other"}', cap_labels
    )
    assert cap_labels == {"tenant_id": "default", "resource_bundle_id": "rb-1"}
    assert not q_err and rendered.count('resource_bundle_id="rb-1"') == 1
    assert conflict_err == "conflicting scope label in chart expression"

    import pytest
    from smartcmp_provider.errors import SmartCmpAuthenticationError
    from smartcmp_provider.services.alarm_monitoring import GrafanaViewerSession
    from smartcmp_provider.services.alarm_runtime import _optional_json

    def raise_auth(_params):
        raise SmartCmpAuthenticationError("expired")

    auth_stub = _StubClient({"/monitor-dashboards/grafana/viewer-token": raise_auth, "/logs/events": raise_auth})
    with pytest.raises(SmartCmpAuthenticationError):
        asyncio.run(GrafanaViewerSession(auth_stub).query_path("prometheus"))
    with pytest.raises(SmartCmpAuthenticationError):
        asyncio.run(_optional_json(auth_stub, "GET", "/logs/events"))

    stub = _StubClient(
        {
            "/logs/t1/detail": {
                "execution_id": "e1",
                "status": "failed",
                "failed_reason": "HTTP 500",
                "log": "INFO ok\nERROR refused",
            },
            "/alarm-operation-history/search": {
                "last": True,
                "content": [{"type": "AUTO", "status": "SUCCESS", "operationName": "restart_svc", "createdDate": 1796387300000}],
            },
        }
    )
    detail = asyncio.run(_script_detail(stub, {"id": "t1", "properties": {"taskInstanceId": "ti-1"}}))
    hist = asyncio.run(_alert_operation_history(stub, {"id": "a1"}))
    assert detail["failedReason"] == "HTTP 500" and detail["errors"] == ["ERROR refused"]
    assert hist["items"][0]["operation"] == "restart_svc"


def test_resource_health_cmp_template_and_grafana_proxy_collection(monkeypatch):
    import asyncio, httpx
    from smartcmp_provider.analysis.resource_health import build_scoped_metric_query
    from smartcmp_provider.services import resource_health as rh

    m = lambda n: {"name": n, "definition": f"${{function}}({n}{{${{label}}}}[${{rangeMin}}m])", "metricLabels": {}}
    identity = {"node_instance_id": "Comp_1", "deployment_id": "dep-1", "tenant_id": "default"}
    assert build_scoped_metric_query(m("vmware_vm_overall_cpu_usage"), identity)[0] == 'vmware_vm_overall_cpu_usage{deployment_id="dep-1",node_instance_id="Comp_1",tenant_id="default"}'
    assert build_scoped_metric_query(m("vmware_vm_overall_cpu_usage"), {})[2]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/series"):
            return httpx.Response(200, json={"status": "success", "data": [{"__name__": "vmware_vm_mount_points_usage"}, {"__name__": "cloudchef:smartcmp:cpu_usage"}]}, request=req)
        val, labels = ("3.4", {"mountpoint": "/", "owner_ids": "u-1"}) if "mount_points_usage" in req.url.params.get("query", "") else ("0.5", {"owner_ids": "u-1"})
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "matrix", "result": [{"metric": labels, "values": [[1700000000, val]]}]}}, request=req)

    class _Viewer:
        def __init__(self, _c): self._v = httpx.AsyncClient(base_url="https://cmp.example/grafana/api/", transport=httpx.MockTransport(handler))
        async def __aenter__(self): return self
        async def __aexit__(self, *_a): await self._v.aclose()
        async def query_path(self, _s): return self._v, "datasources/proxy/uid/p/api/v1/query_range", ""

    monkeypatch.setattr(rh, "GrafanaViewerSession", _Viewer)
    stub = _StubClient({"/alarm-policies/alarm-metric-groups": [{"name": "Global", "metrics": [m("cloudchef:smartcmp:cpu_usage")]}]})
    obs, active = asyncio.run(rh._collect_via_grafana_viewer(stub, component_type="resource.iaas.machine.instance.vsphere", monitoring_model={"metrics": [m("vmware_vm_mount_points_usage"), m("node_cpu_seconds_total")]}, monitor_payload={"dashboard": {"resourceType": "resource.iaas.machine"}}, identity=identity, window_hours=1))
    by_name = {o["name"]: o for o in obs}
    assert {x["name"] for x in active} == set(by_name) == {"vmware_vm_mount_points_usage", "cloudchef:smartcmp:cpu_usage"}
    assert by_name["cloudchef:smartcmp:cpu_usage"]["current"]["summary"]["latest"] == 0.5 and by_name["cloudchef:smartcmp:cpu_usage"]["current"]["series"] == []
    assert by_name["vmware_vm_mount_points_usage"]["current"]["series"][0]["labels"] == {"mountpoint": "/"}
