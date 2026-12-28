"""Pure presentation and spreadsheet-safety helpers for general reports."""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable
from decimal import Decimal
from typing import Any


XML_ILLEGAL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_CJK_PATTERN = re.compile(r"[\u4e00-\u9fff]")
_LATIN_WORD_PATTERN = re.compile(r"[A-Za-z]{2,}")
_FILENAME_UNSAFE = re.compile(r'[/\\:*?"<>|\x00-\x1f]+')
_CONSECUTIVE_DOTS = re.compile(r"\.{2,}")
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
_ZH_METRIC_LABELS: dict[str, str] = {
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
_TECHNICAL_INTRO_METRICS = frozenset({
    "category",
    "group_field",
    "status_metric",
    "annual_savings_basis",
})


def contains_cjk(text: str | None) -> bool:
    """Return whether text contains CJK ideographs."""
    return bool(text and _CJK_PATTERN.search(text))


def detect_zh_report(title: str, column_headers: Iterable[str]) -> bool:
    """Detect whether structural report labels (title and headers) are predominantly Chinese."""
    structural = " ".join([title, *column_headers])
    cjk_count = len(_CJK_PATTERN.findall(structural))
    if cjk_count == 0:
        return False
    latin_words = len(_LATIN_WORD_PATTERN.findall(structural))
    return cjk_count >= latin_words


def display_width(text: str) -> int:
    """Estimate spreadsheet column width accounting for wide CJK characters."""
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def safe_title_stem(title: str, *, fallback: str = "report", max_length: int = 60) -> str:
    """Derive a safe filesystem filename stem from a report title."""
    cleaned = XML_ILLEGAL_CHARACTERS.sub("", title or "")
    cleaned = _FILENAME_UNSAFE.sub("_", cleaned)
    cleaned = _CONSECUTIVE_DOTS.sub("_", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._")[:max_length].rstrip(" ._")
    if not cleaned or is_reserved_basename(cleaned):
        return fallback
    return cleaned


def localize_metric_label(key: str, *, is_zh: bool) -> str:
    """Return a readable metric label localized when exporting a Chinese report."""
    if is_zh and key in _ZH_METRIC_LABELS:
        return _ZH_METRIC_LABELS[key]
    return _label(key)


def is_technical_intro_metric(key: str) -> bool:
    """Return whether a summary metric key is technical metadata best kept in the audit sheet."""
    return key in _TECHNICAL_INTRO_METRICS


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


def is_reserved_basename(value: str) -> bool:
    """Return whether a basename names a Windows device, consistently on Python 3.11 and 3.14."""
    stem = value.split(".", 1)[0].rstrip(" ")
    return re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3]", stem, re.IGNORECASE) is not None


def sanitize_spreadsheet_cell(value: Any, *, max_length: int = 4000) -> Any:
    """Prepare a scalar for safe spreadsheet display.

    Args:
        value: Scalar or JSON-compatible collection to display.
        max_length: Maximum string length, including the protective prefix.

    Returns:
        Original numeric scalar or a truncated, formula-neutralized string.

    Raises:
        ValueError: If max_length is not positive.
    """
    if max_length < 1:
        raise ValueError("max_length must be positive.")
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    elif value is not None and not isinstance(value, (str, int, float, bool, Decimal)):
        value = str(value)
    if isinstance(value, str):
        value = XML_ILLEGAL_CHARACTERS.sub("", value)
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
            value = "'" + value
        value = value[:max_length]
    return value


def _display(value: Any) -> str:
    if value is None:
        return "Unknown"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):
        return "; ".join(f"{_label(str(key))}: {_display(child)}" for key, child in value.items())
    if isinstance(value, (list, tuple)):
        return "; ".join(_display(child) for child in value) or "None"
    return str(value)


def _label(value: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", value).replace("_", " ").capitalize()


def _markdown_cell(value: Any) -> str:
    return _display(value).replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", "<br>").replace("<", "&lt;").replace(">", "&gt;")

