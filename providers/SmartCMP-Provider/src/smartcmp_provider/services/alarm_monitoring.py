"""Collect historical alarm-chart samples through CMP's Grafana viewer session."""

from __future__ import annotations

import asyncio
import json
import operator
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from smartcmp_provider.analysis.alarms import parse_timestamp
from smartcmp_provider.analysis.resource_health import (
    build_resource_identity,
    build_scoped_metric_query,
    downsample_points,
    summarize_prometheus_payload,
)
from smartcmp_provider.errors import (
    SmartCmpAuthenticationError,
    SmartCmpRateLimitError,
)
from smartcmp_provider.transport.client import SmartCmpClient

_UNSAFE_PROMQL_TOKENS = re.compile(r"(?<![\w:])\{|@|\boffset\b|#")
_SELECTOR_PATTERN = re.compile(r"([a-zA-Z_:][a-zA-Z0-9_:]*)\{([^{}]*)\}")
_IDENTIFIER_PATTERN = re.compile(r"(?<![a-zA-Z0-9_:])([a-zA-Z_:][a-zA-Z0-9_:]*)(?![a-zA-Z0-9_:])")
_PROMQL_KEYWORDS = {
    "and",
    "bool",
    "by",
    "group_left",
    "group_right",
    "ignoring",
    "inf",
    "nan",
    "offset",
    "on",
    "or",
    "unless",
    "without",
}
_UNSCOPED_VECTOR_FUNCS = re.compile(
    r"\b(?:vector\s*\(|(?:day_of_month|day_of_week|day_of_year|days_in_month|hour|minute|month|year)\s*\(\s*\))",
    flags=re.IGNORECASE,
)
_CAPACITY_TERMS = ("cloudchef:smartcmp:rb:", "ip_pool_", "rb_")
_CAPACITY_ID_LABELS = (
    "resource_bundle_id",
    "ip_pool_id",
    "network_profile_id",
    "cloud_entry_id",
    "target_entity_id",
)
_OPERATORS = {
    ">": operator.gt,
    "<": operator.lt,
    ">=": operator.ge,
    "<=": operator.le,
    "==": operator.eq,
    "!=": operator.ne,
}


class GrafanaViewerSession:
    """Reusable same-origin Grafana proxy client for a single alert analysis run."""

    def __init__(self, client: SmartCmpClient) -> None:
        self._client = client
        self._viewer: httpx.AsyncClient | None = None
        self._datasource_uids: dict[str, str] = {}
        self._unavailable_reason: str = ""
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> GrafanaViewerSession:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP client if opened."""
        if self._viewer is not None:
            await self._viewer.aclose()
            self._viewer = None

    async def query_path(self, source: str) -> tuple[httpx.AsyncClient | None, str, str]:
        """Resolve and cache the Prometheus query_range proxy path for ``source``."""
        async with self._lock:
            if self._unavailable_reason:
                return None, "", self._unavailable_reason
            if self._viewer is None:
                try:
                    session = await self._client.request_json(
                        "GET", "/monitor-dashboards/grafana/viewer-token"
                    )
                except (SmartCmpAuthenticationError, SmartCmpRateLimitError):
                    raise
                except Exception:
                    self._unavailable_reason = "Grafana viewer session unavailable"
                    return None, "", self._unavailable_reason
                if not isinstance(session, dict) or not session.get("session"):
                    self._unavailable_reason = "Grafana viewer session unavailable"
                    return None, "", self._unavailable_reason
                instance = self._client.request.context.instance
                origin = urlsplit(instance.base_url)
                prefix = origin.path.rstrip("/").removesuffix("/platform-api")
                self._viewer = httpx.AsyncClient(
                    base_url=f"{origin.scheme}://{origin.netloc}{prefix}/grafana/api/",
                    cookies={"grafana_session": str(session["session"])},
                    verify=instance.tls.ca_bundle or instance.tls.verify,
                    timeout=instance.timeout_seconds,
                    follow_redirects=False,
                    trust_env=False,
                )
            uid = self._datasource_uids.get(source)
            if not uid:
                try:
                    response = await self._viewer.get(f"datasources/name/{source}")
                    response.raise_for_status()
                    datasource = response.json()
                except (httpx.HTTPError, ValueError):
                    return self._viewer, "", "alarm chart datasource unavailable"
                if (
                    not isinstance(datasource, dict)
                    or datasource.get("type") != "prometheus"
                    or not datasource.get("uid")
                ):
                    return self._viewer, "", "alarm chart datasource unavailable"
                uid = str(datasource["uid"])
                self._datasource_uids[source] = uid
            return (
                self._viewer,
                f"datasources/proxy/uid/{quote(uid, safe='')}/api/v1/query_range",
                "",
            )


async def collect_alarm_chart(
    client: SmartCmpClient,
    alert: dict[str, Any],
    record: dict[str, Any],
    windows: dict[str, tuple[int, int]],
    *,
    exporter_binding: dict[str, Any] | None = None,
    metric_labels: Mapping[str, Any] | None = None,
    viewer_session: GrafanaViewerSession | None = None,
) -> dict[str, Any]:
    """Replay a resource-scoped expression across trigger and current windows."""
    identity = build_resource_identity(
        str(record.get("resourceId") or ""),
        record,
        exporter_binding or {},
    )
    expression = str(alert.get("queryExpression") or "").strip()
    if not expression or not windows:
        return {"coverage": "unavailable", "reason": "missing chart expression or timestamps"}
    if _UNSAFE_PROMQL_TOKENS.search(expression):
        return {"coverage": "unavailable", "reason": "unsupported chart selector or time override"}

    candidates, reason = _resource_label_candidates(
        expression,
        identity,
        exporter_binding=exporter_binding,
        metric_labels=metric_labels,
    )
    if not candidates:
        return {"coverage": "unavailable", "reason": reason}

    rendered_queries: list[str] = []
    for labels in candidates:
        query, _, error = build_scoped_metric_query(
            {"definition": expression, "metricLabels": labels},
            identity,
        )
        if not error and query and query not in rendered_queries:
            rendered_queries.append(query)
    if not rendered_queries:
        return {"coverage": "unavailable", "reason": "unscoped or unsupported chart expression"}

    return await _run_with_session(
        client,
        viewer_session,
        source=_select_datasource_name(alert, expression),
        rendered_queries=rendered_queries,
        windows=windows,
        alert=alert,
        identity=identity,
    )


async def collect_scoped_object_chart(
    client: SmartCmpClient,
    alert: dict[str, Any],
    windows: dict[str, tuple[int, int]],
    *,
    required_labels: Mapping[str, str],
    viewer_session: GrafanaViewerSession | None = None,
) -> dict[str, Any]:
    """Replay a single-deployment or single-pool expression with verified exact matchers."""
    expression = str(alert.get("queryExpression") or "").strip()
    if not expression or not windows:
        return {"coverage": "unavailable", "reason": "missing chart expression or timestamps"}
    query, error = _build_scoped_non_resource_query(expression, required_labels)
    if error or not query:
        return {"coverage": "unavailable", "reason": error or "unscoped chart expression"}

    return await _run_with_session(
        client,
        viewer_session,
        source=_select_datasource_name(alert, expression),
        rendered_queries=[query],
        windows=windows,
        alert=alert,
        identity={k: str(v) for k, v in required_labels.items() if v},
    )


async def _run_with_session(
    client: SmartCmpClient,
    viewer_session: GrafanaViewerSession | None,
    *,
    source: str,
    rendered_queries: list[str],
    windows: dict[str, tuple[int, int]],
    alert: dict[str, Any],
    identity: dict[str, str],
) -> dict[str, Any]:
    if viewer_session is not None:
        return await _execute_chart_candidates(
            viewer_session,
            source=source,
            rendered_queries=rendered_queries,
            windows=windows,
            alert=alert,
            identity=identity,
        )
    async with GrafanaViewerSession(client) as temp_session:
        return await _execute_chart_candidates(
            temp_session,
            source=source,
            rendered_queries=rendered_queries,
            windows=windows,
            alert=alert,
            identity=identity,
        )


def _resource_label_candidates(
    expression: str,
    identity: Mapping[str, str],
    *,
    exporter_binding: Mapping[str, Any] | None,
    metric_labels: Mapping[str, Any] | None,
) -> tuple[list[dict[str, str]], str]:
    """Select ordered Prometheus label bindings for cloud-exporter and tenant-agent metrics."""
    selectors_text = " ".join(re.findall(r"\{([^{}]*)\}", expression))
    has_verified_exporter = bool(
        exporter_binding is not None
        and identity.get("external_id")
        and identity.get("cloud_entry_id")
        and identity["external_id"] == str(exporter_binding.get("externalId") or "").strip()
        and identity["cloud_entry_id"] == str(exporter_binding.get("cloudEntryId") or "").strip()
    )

    if isinstance(metric_labels, Mapping) and metric_labels:
        return [{str(k): "" for k in metric_labels}], ""

    if not selectors_text and exporter_binding is not None:
        candidates: list[dict[str, str]] = []
        if has_verified_exporter and "cloudchef:smartcmp:" not in expression:
            candidates.append({"external_id": "", "cloud_entry_id": ""})
        agent_label = next(
            (key for key in ("node_instance_id", "resource_id") if identity.get(key)),
            None,
        )
        if identity.get("tenant_id") and agent_label:
            candidates.append({agent_label: "", "tenant_id": ""})
        if not candidates:
            reason = (
                "unverified exporter identity"
                if not identity.get("tenant_id")
                else "missing tenant or resource binding"
            )
            return [], reason
        return candidates, ""

    uses_cloud_exporter = bool(
        re.search(r"\bcloud_entry_id\s*=", selectors_text)
        or (
            re.search(r"\bexternal_id\s*=", selectors_text)
            and not re.search(r"\b(?:tenant_id|node_instance_id)\s*=", selectors_text)
        )
    )
    if uses_cloud_exporter:
        if (exporter_binding is not None and not has_verified_exporter) or not (
            identity.get("external_id") and identity.get("cloud_entry_id")
        ):
            return [], "unverified exporter identity"
        return [{"external_id": "", "cloud_entry_id": ""}], ""

    resource_keys = ("node_instance_id", "resource_id", "external_id")
    label = next(
        (k for k in resource_keys if re.search(rf"\b{k}\s*=", selectors_text) and identity.get(k)),
        None,
    ) or next((k for k in resource_keys if identity.get(k)), None)
    if not identity.get("tenant_id") or not label:
        if has_verified_exporter:
            return [{"external_id": "", "cloud_entry_id": ""}], ""
        return [], "missing tenant or resource binding"

    base_labels = {label: "", "tenant_id": ""}
    if re.search(r"\bdeployment_id\s*=", selectors_text) and identity.get("deployment_id"):
        return [{**base_labels, "deployment_id": ""}], ""
    if label == "node_instance_id" and identity.get("deployment_id") and "cloudchef:smartcmp:" in expression:
        return [{**base_labels, "deployment_id": ""}, base_labels], ""
    candidates = [base_labels]
    if has_verified_exporter and label == "external_id":
        candidates.append({"external_id": "", "cloud_entry_id": ""})
    return candidates, ""


def _build_scoped_non_resource_query(
    expression: str,
    required_labels: Mapping[str, str],
) -> tuple[str, str]:
    """Validate and bind exact matchers for a single deployment or capacity-pool query."""
    if _UNSAFE_PROMQL_TOKENS.search(expression) or _UNSCOPED_VECTOR_FUNCS.search(expression):
        return "", "unsupported chart selector or time override"
    clean_required = {
        str(k).strip(): str(v).strip()
        for k, v in required_labels.items()
        if str(k).strip() and str(v).strip()
    }
    if "tenant_id" not in clean_required or len(clean_required) < 2:
        return "", "missing tenant or object scope binding"
    if not _SELECTOR_PATTERN.search(expression) or _has_bare_metric(expression):
        return "", "unscoped or unsupported chart expression"

    conflict = False

    def merge(match: re.Match[str]) -> str:
        nonlocal conflict
        metric_name, body = match.group(1), match.group(2).strip()
        missing: list[str] = []
        for label, value in sorted(clean_required.items()):
            existing = list(
                re.finditer(rf'(?<![\w:])\b{re.escape(label)}\s*(=~|!~|!=|=)\s*"([^"]*)"', body)
            )
            if existing:
                if any(m.group(1) != "=" or m.group(2) != value for m in existing):
                    conflict = True
                continue
            if re.search(rf"(?<![\w:])\b{re.escape(label)}\s*(?:=~|!~|!=|=)", body):
                conflict = True
                continue
            missing.append(f"{label}={json.dumps(value, ensure_ascii=False)}")
        extra = ",".join(missing)
        combined = f"{body},{extra}" if body and extra else (body or extra)
        return f"{metric_name}{{{combined}}}"

    rendered = _SELECTOR_PATTERN.sub(merge, expression)
    if conflict:
        return "", "conflicting scope label in chart expression"
    for match in _SELECTOR_PATTERN.finditer(rendered):
        body = match.group(2)
        for label, value in clean_required.items():
            pattern = re.compile(
                rf"(?<![!~])\b{re.escape(label)}\s*=\s*{re.escape(json.dumps(value, ensure_ascii=False))}"
                rf"(?=\s*(?:,|$))"
            )
            if not pattern.search(body):
                return "", "unscoped or unsupported chart expression"
    return rendered, ""


def _has_bare_metric(expression: str) -> bool:
    scrubbed = re.sub(r'"(?:\\.|[^"])*"', '""', expression)
    scrubbed = _SELECTOR_PATTERN.sub(" ", scrubbed)
    scrubbed = re.sub(
        r"\b(?:by|without|on|ignoring|group_left|group_right)\s*\([^)]*\)",
        " ",
        scrubbed,
        flags=re.IGNORECASE,
    )
    for match in _IDENTIFIER_PATTERN.finditer(scrubbed):
        token = match.group(1)
        remainder = scrubbed[match.end() :].lstrip()
        if remainder.startswith("(") or token.lower() in _PROMQL_KEYWORDS:
            continue
        return True
    return False


def _select_datasource_name(alert: Mapping[str, Any], expression: str) -> str:
    category = str(alert.get("category") or "")
    capacity = any(term in expression for term in _CAPACITY_TERMS) or category in {
        "ALARM_CATEGORY_RESOURCE_BUNDLE",
        "ALARM_CATEGORY_IP_POOL",
        "ALARM_CATEGORY_CLOUD_ENTRY_BALANCE",
    }
    if not capacity and category in {
        "ALARM_CATEGORY_RESOURCE",
        "ALARM_CATEGORY_APPLICATION",
        "ALARM_CATEGORY_CONTAINER",
    }:
        return "prometheus"
    return "prometheus_long"


async def _execute_chart_candidates(
    viewer_session: GrafanaViewerSession,
    *,
    source: str,
    rendered_queries: list[str],
    windows: dict[str, tuple[int, int]],
    alert: dict[str, Any],
    identity: dict[str, str],
) -> dict[str, Any]:
    viewer, path, error = await viewer_session.query_path(source)
    if viewer is None or not path:
        return {"coverage": "unavailable", "reason": error or "alarm chart datasource unavailable"}

    last_result: dict[str, Any] = {"coverage": "unavailable"}
    for query in rendered_queries:
        last_result = await _run_single_chart_query(
            viewer,
            path=path,
            source=source,
            query=query,
            windows=windows,
            alert=alert,
            identity=identity,
        )
        if any(
            isinstance(w, dict) and w.get("coverage") in {"observed", "partial"}
            for w in (last_result.get("windows") or {}).values()
        ):
            return last_result
    return last_result


async def _run_single_chart_query(
    viewer: httpx.AsyncClient,
    *,
    path: str,
    source: str,
    query: str,
    windows: dict[str, tuple[int, int]],
    alert: dict[str, Any],
    identity: dict[str, str],
) -> dict[str, Any]:
    forecast = re.fullmatch(
        r"predict_linear\(\s*([\w:]+\{[^{}]+\})\[([0-9]+[smhdwy])\]\s*,\s*([0-9]+)\s*\)",
        query,
    )
    queries = {"windows": query}
    result: dict[str, Any] = {"source": source}
    if forecast:
        queries["measuredWindows"] = forecast[1]
        result["forecast"] = {"lookback": forecast[2], "horizonSeconds": int(forecast[3])}

    window_names = list(windows.keys())
    for group, expression_to_run in queries.items():
        coros = []
        for name in window_names:
            start, end = windows[name]
            anchor_key = {"firstTrigger": "triggerAt", "lastTrigger": "lastTriggerAt"}.get(name)
            anchor = parse_timestamp(alert.get(anchor_key)) if anchor_key else None
            coros.append(
                _chart_window(
                    viewer,
                    path,
                    expression_to_run,
                    start,
                    end,
                    int(anchor.timestamp()) if anchor else None,
                    alert if group == "windows" else {},
                    identity,
                )
            )
        result[group] = dict(zip(window_names, await asyncio.gather(*coros), strict=True))
    return result


async def _chart_window(
    viewer: httpx.AsyncClient,
    path: str,
    expression: str,
    start: int,
    end: int,
    anchor: int | None,
    alert: dict[str, Any],
    identity: dict[str, str],
) -> dict[str, Any]:
    try:
        response = await viewer.get(
            path,
            params={"query": expression, "start": start, "end": end, "step": 60},
        )
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPStatusError as error:
        return {"coverage": "forbidden" if error.response.status_code in (401, 403) else "unavailable"}
    except (httpx.HTTPError, ValueError):
        return {"coverage": "unavailable"}
    if (
        not isinstance(data, dict)
        or data.get("status") != "success"
        or not isinstance(data.get("data"), dict)
        or data["data"].get("resultType") != "matrix"
        or not isinstance(data["data"].get("result"), list)
    ):
        return {"coverage": "unavailable"}
    summary = summarize_prometheus_payload(
        data,
        include_points=True,
        expected_samples=(end - start) // 60 + 1,
        identity_values=list(identity.values()),
    )
    for series in summary["series"]:
        series["points"] = downsample_points(series.get("points", []), 6)
    if not summary["seriesCount"]:
        summary["coverage"] = "no_samples"
    elif summary["seriesTruncated"] or summary["summary"].get("coverage") != 1:
        summary["coverage"] = "partial"
    else:
        summary["coverage"] = "observed"
    if anchor is not None:
        summary["atTrigger"] = _trigger_samples(data, anchor, alert, identity)
    return summary


def _trigger_samples(
    data: dict[str, Any],
    anchor: int,
    alert: dict[str, Any],
    identity: dict[str, str],
) -> list[dict[str, Any]]:
    """Compare exact trigger-time chart evaluations for simple numeric threshold rules."""

    def shape(expression: str) -> str:
        return re.sub(r"\s+", "", re.sub(r"\{[^{}]*\}", "{}", expression))

    rule = shape(str(alert.get("ruleExpression") or ""))
    comparator = re.fullmatch(
        re.escape(shape(str(alert.get("queryExpression") or ""))) + r"(>=|<=|==|!=|>|<)(-?\d+(?:\.\d+)?)",
        rule,
    )
    # The chart may narrow the rule to one object, but must retain all rule filters.
    rule_selectors = re.findall(r"\{([^{}]*)\}", str(alert.get("ruleExpression") or ""))
    chart_selectors = re.findall(r"\{([^{}]*)\}", str(alert.get("queryExpression") or ""))
    for required, actual in zip(rule_selectors, chart_selectors):
        if not {part.strip() for part in required.split(",") if part.strip()}.issubset(
            {part.strip() for part in actual.split(",")}
        ):
            comparator = None

    results = []
    for series in data["data"]["result"]:
        if not isinstance(series, dict):
            continue
        points = [
            point
            for point in series.get("values", [])
            if isinstance(point, list)
            and len(point) == 2
            and isinstance(point[0], (int, float))
            and point[0] == anchor
        ]
        if not points:
            continue
        sample = {"data": {"result": [{"metric": series.get("metric"), "values": [points[0]]}]}}
        projected = summarize_prometheus_payload(
            sample,
            include_points=False,
            identity_values=list(identity.values()),
        )
        if not projected["series"]:
            continue
        value = float(points[0][1])
        point: dict[str, Any] = {
            "epochSeconds": anchor,
            "value": value,
            "labels": projected["series"][0]["labels"],
        }
        if comparator:
            op, threshold = comparator.groups()
            point.update(
                operator=op,
                threshold=float(threshold),
                conditionMet=_OPERATORS[op](value, float(threshold)),
            )
        results.append(point)
        if len(results) == 8:
            break
    return results


def observation_windows(
    alert: Mapping[str, Any],
    now: int,
    *,
    lookback: int = 1800,
) -> dict[str, tuple[int, int]]:
    """Build bounded UTC windows for first trigger, latest trigger and present state."""
    windows: dict[str, tuple[int, int]] = {}
    for label, key in (("firstTrigger", "triggerAt"), ("lastTrigger", "lastTriggerAt")):
        anchor = parse_timestamp(alert.get(key))
        if anchor:
            timestamp = int(anchor.timestamp())
            interval = (timestamp - lookback, min(timestamp + 600, now))
            if interval[0] < interval[1] and interval not in windows.values():
                windows[label] = interval
    if windows:
        windows["current"] = (now - 1800, now)
    return windows


def extract_capacity_scope_labels(alert: Mapping[str, Any]) -> dict[str, str]:
    """Extract verified tenant and single-object pool matchers for capacity alerts."""
    expression = str(alert.get("queryExpression") or "").strip()
    tenant_id = str(alert.get("tenantId") or "").strip()
    target_id = str(alert.get("targetEntityId") or "").strip()
    if not expression or not tenant_id or tenant_id == "-1":
        return {}
    selectors = re.findall(r"\{([^{}]*)\}", expression)
    if not selectors:
        return {}
    found: dict[str, str] = {"tenant_id": tenant_id}
    for key in _CAPACITY_ID_LABELS:
        match = re.search(rf'(?<![!~])\b{re.escape(key)}\s*=\s*"([^"]+)"', selectors[0])
        if match:
            value = match.group(1).strip()
            if value and value != "-1" and (not target_id or target_id == "-1" or value == target_id):
                found[key] = value
                break
    if len(found) < 2 and target_id and target_id != "-1":
        fallback_key = {
            "ALARM_CATEGORY_RESOURCE_BUNDLE": "resource_bundle_id",
            "ALARM_CATEGORY_IP_POOL": "ip_pool_id",
        }.get(str(alert.get("category") or ""))
        if fallback_key:
            found[fallback_key] = target_id
    return found if len(found) >= 2 else {}
