"""SmartCMP-specific report presentation, ID filtering, and localization helpers.

Generic file sanitization, width calculation, and language detection are imported
from the shared ``atlasclaw_file_export`` engine via ``_file_export_engine``.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from typing import Any

from smartcmp_provider._file_export_engine import (
    XML_ILLEGAL_CHARACTERS,
    contains_cjk,
    detect_zh_report,
    display_width,
    format_display as _display,
    humanize_label as _label,
    is_reserved_basename,
    markdown_cell as _markdown_cell,
    safe_title_stem,
    sanitize_spreadsheet_cell,
)

_TECHNICAL_EXACT_COLUMNS = frozenset({
    "id",
    "group_field",
    "group_key",
    "name_status",
    "available_operations",
})
_STATUS_RAW_COLUMNS = frozenset({
    "status",
    "state",
    "alertStatus",
    "alert_status",
    "resourceStatus",
    "resource_status",
})
_COMPONENT_TYPE_RAW_COLUMNS = frozenset({
    "componentType",
    "component_type",
    "resourceType",
    "resource_type",
})
_COMPANION_NAME_COLUMNS: dict[str, tuple[str, ...]] = {
    "id": ("name",),
    "group_key": ("display_name",),
    "externalId": ("externalName", "display_name", "name"),
    "resourceId": ("resourceName", "name"),
    "businessGroupId": ("businessGroupName",),
    "projectId": ("projectName",),
    "groupId": ("groupName",),
    "cloudEntryId": ("cloudEntryName",),
    "ownerId": ("ownerName",),
    "ownerIds": ("ownerName",),
    "createdBy": ("createdByName",),
    "updatedBy": ("updatedByName",),
    "resourceBundleId": ("resourceBundleName",),
    "networkProfileId": ("networkProfileName",),
    "deploymentId": ("deploymentName",),
    "entityInstanceId": ("entityInstanceName",),
    "alarmPolicyId": ("alarmPolicyName", "policyName"),
    "policyId": ("policyName",),
    "accountId": ("accountName",),
}
_ZH_STATUS_VALUES: dict[str, str] = {
    "started": "运行中",
    "running": "运行中",
    "stopped": "已关机",
    "initialized": "初始化中",
    "initializing": "初始化中",
    "lost": "失联",
    "failed": "失败",
    "deleted": "已删除",
    "recycled": "已回收",
    "normal": "正常",
    "warning": "预警",
    "critical": "严重",
    "unknown": "未知",
    "alert_firing": "告警中",
    "alert_muted": "已静默",
    "alert_resolved": "已恢复",
    "occupied": "占用",
    "reserved": "预留",
    "available": "可用",
    "unavailable": "不可用",
}
_ZH_VENDOR_LABELS: dict[str, str] = {
    "vsphere": "vSphere",
    "vmware": "VMware",
    "sangforcloud": "深信服",
    "sangfor": "深信服",
    "fusioncompute": "FusionCompute",
    "openstack": "OpenStack",
    "aliyun": "阿里云",
    "alicloud": "阿里云",
    "aws": "AWS",
    "azure": "Azure",
    "huaweicloud": "华为云",
    "huawei": "华为云",
    "tencentcloud": "腾讯云",
    "qcloud": "腾讯云",
    "gcp": "GCP",
    "ucloud": "UCloud",
    "ctyun": "天翼云",
    "kubernetes": "Kubernetes",
    "k8s": "Kubernetes",
}
_ZH_RESOURCE_KIND_LABELS: dict[str, str] = {
    "instance": "云主机",
    "vm": "云主机",
    "physical_machine": "物理主机",
    "host": "物理主机",
    "volume": "云硬盘",
    "disk": "云硬盘",
    "storage": "存储",
    "datastore": "数据存储",
    "vpc": "VPC网络",
    "subnet": "子网",
    "security_group": "安全组",
    "eip": "弹性公网IP",
    "loadbalancer": "负载均衡",
    "slb": "负载均衡",
    "rds": "云数据库",
    "database": "数据库",
    "oss": "对象存储",
    "bucket": "对象存储",
    "nas": "文件存储",
    "cluster": "集群",
    "network": "网络资源",
}
ZH_METRIC_LABELS: dict[str, str] = {
    "totalAmount": "总费用",
    "grouped_item_count": "分组数量",
    "total_grouped_items": "全部分组数",
    "row_count": "记录数",
    "resource_pool_count": "资源池总数",
    "critical": "严重",
    "warning": "预警",
    "normal": "正常",
    "unknown": "未知",
    "alert_count": "告警数",
    "total_alert_count": "总告警数",
    "distinct_affected_entity_count": "受影响对象数",
    "unknown_entity_alert_count": "未知对象告警数",
    "recommendation_count": "优化建议数",
    "total_recommendations": "总优化建议数",
    "potential_monthly_savings": "预计月度节省",
    "potential_annual_savings": "预计年度节省",
    "unknown_saving_count": "金额未知建议数",
}
TECHNICAL_INTRO_METRICS = frozenset({
    "category",
    "group_field",
    "status_metric",
    "annual_savings_basis",
})


def localize_metric_label(key: str, *, is_zh: bool) -> str:
    """Return a readable SmartCMP metric label localized for Chinese reports."""
    if is_zh and key in ZH_METRIC_LABELS:
        return ZH_METRIC_LABELS[key]
    return _label(key)


def is_technical_intro_metric(key: str) -> bool:
    """Return whether a SmartCMP summary metric key belongs only in the audit sheet."""
    return key in TECHNICAL_INTRO_METRICS


def localize_coverage_reason_zh(reason: str) -> str:
    """Translate known SmartCMP coverage reasons into concise Chinese."""
    if "TOP_SPEND" in reason:
        return "仅含成本排名前 N 项，总费用为全量汇总口径"
    if "page" in reason.lower() or "limit" in reason.lower():
        return "已达到分页抓取上限，可能未覆盖全部记录"
    return reason


def localize_unit_zh(unit: str) -> str:
    """Translate known SmartCMP dataset unit descriptions into concise Chinese."""
    if "percentage" in unit.lower() and "storage" in unit.lower():
        return "百分比（%）；存储沿用源单位"
    if "percentage" in unit.lower():
        return "百分比（%）"
    if "ratio" in unit.lower():
        return "比例"
    return unit


def localize_component_type_zh(value: str) -> str:
    """Format SmartCMP dot-notation component types (resource.*) into readable Chinese."""
    parts = [part.strip().lower() for part in value.split(".") if part.strip()]
    if len(parts) < 2 or parts[0] != "resource":
        return value
    vendor = ""
    kind = ""
    for part in reversed(parts[1:]):
        if not vendor:
            for token, label in _ZH_VENDOR_LABELS.items():
                if part == token or part.startswith(token + "_"):
                    vendor = label
                    break
        if not kind:
            for token, label in _ZH_RESOURCE_KIND_LABELS.items():
                if part == token or part.endswith("_" + token):
                    kind = label
                    break
    if vendor and kind:
        return f"{vendor} {kind}"
    if kind:
        return kind
    if vendor:
        return f"{vendor} 资源"
    return value


def localize_table_cell(value: Any, raw_column: str, *, is_zh: bool) -> Any:
    """Localize explicit SmartCMP status and componentType columns for Chinese reports only."""
    if not is_zh or not isinstance(value, str):
        return value
    stripped = value.strip()
    if not stripped:
        return value
    if raw_column in _COMPONENT_TYPE_RAW_COLUMNS and stripped.startswith("resource."):
        return localize_component_type_zh(stripped)
    if raw_column in _STATUS_RAW_COLUMNS:
        lowered = stripped.lower()
        if lowered in _ZH_STATUS_VALUES:
            return _ZH_STATUS_VALUES[lowered]
    return value


def _is_blank_cell(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _companion_name_column(column: str, all_columns: Collection[str]) -> str | None:
    for candidate in _COMPANION_NAME_COLUMNS.get(column, ()):
        if candidate in all_columns:
            return candidate
    if f"{column}Name" in all_columns:
        return f"{column}Name"
    if f"{column}_name" in all_columns:
        return f"{column}_name"
    if column.endswith("Id") and f"{column[:-2]}Name" in all_columns:
        return f"{column[:-2]}Name"
    if column.endswith("_id") and f"{column[:-3]}_name" in all_columns:
        return f"{column[:-3]}_name"
    return None


def _id_needed_for_identity(
    id_col: str,
    name_col: str | None,
    rows: Iterable[dict[str, Any]],
) -> bool:
    """Return True if omitting id_col would hide an unresolved or colliding identity."""
    if id_col in ("group_field", "name_status", "available_operations"):
        return False
    row_list = list(rows)
    if not row_list:
        return False
    if name_col is None:
        return any(not _is_blank_cell(row.get(id_col)) for row in row_list)
    seen_name_to_id: dict[str, str] = {}
    for row in row_list:
        raw_id = row.get(id_col)
        if _is_blank_cell(raw_id):
            continue
        raw_name = row.get(name_col)
        if _is_blank_cell(raw_name):
            return True
        if id_col in ("group_key", "id"):
            name_str = str(raw_name).strip()
            id_str = str(raw_id).strip()
            prev = seen_name_to_id.get(name_str)
            if prev is not None and prev != id_str:
                return True
            seen_name_to_id[name_str] = id_str
    return False


def is_technical_id_column(column: str, all_columns: Collection[str]) -> bool:
    """Return whether a column is an internal identifier or superseded by a companion name column."""
    if column in _TECHNICAL_EXACT_COLUMNS:
        return True
    if column.endswith(("Id", "Ids", "_id", "_ids")):
        return True
    return f"{column}Name" in all_columns or f"{column}_name" in all_columns


def default_readable_columns(
    columns: Iterable[str],
    *,
    keep: Collection[str] = (),
    rows: Iterable[dict[str, Any]] = (),
) -> list[str]:
    """Omit redundant technical ID columns while retaining unresolved or colliding identities."""
    ordered = list(columns)
    all_columns = set(ordered)
    kept = set(keep)
    row_list = list(rows)
    readable = []
    for column in ordered:
        if column in kept or not is_technical_id_column(column, all_columns):
            readable.append(column)
            continue
        companion = _companion_name_column(column, all_columns)
        if _id_needed_for_identity(column, companion, row_list):
            readable.append(column)
    return readable or ordered


__all__ = [
    "TECHNICAL_INTRO_METRICS",
    "XML_ILLEGAL_CHARACTERS",
    "ZH_METRIC_LABELS",
    "_display",
    "_label",
    "_markdown_cell",
    "contains_cjk",
    "default_readable_columns",
    "detect_zh_report",
    "display_width",
    "is_reserved_basename",
    "is_technical_id_column",
    "is_technical_intro_metric",
    "localize_component_type_zh",
    "localize_coverage_reason_zh",
    "localize_metric_label",
    "localize_table_cell",
    "localize_unit_zh",
    "safe_title_stem",
    "sanitize_spreadsheet_cell",
]
