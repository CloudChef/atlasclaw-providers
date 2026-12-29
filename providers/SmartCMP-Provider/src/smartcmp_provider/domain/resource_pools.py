"""Normalize native resource-pool ratios without treating unknown capacity as zero."""

from __future__ import annotations

import math
from collections import Counter
from decimal import Decimal
from typing import Any
from smartcmp_provider.models.resource_pools import ResourcePoolUsageQuery

USAGE_FIELDS = {"storage": "storageUsedPercentage", "cpu": "cpuUsedPercentage",
                "memory": "memoryUsedPercentage", "server": "serverNumberUsedPercentage"}


def _number(value: Any) -> float | None:
    try:
        number = float(value)
        return number if math.isfinite(number) and not isinstance(value, bool) else None
    except (ValueError, TypeError):
        return None


def normalize_pool_usage(items: list[dict[str, Any]], query: ResourcePoolUsageQuery) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return status counts and sorted rows, retaining all finite nonnegative ratios."""
    rows = []
    for item in items:
        # The backend returns an empty placeholder when no resource pools exist.
        if all(item.get(key) is None or str(item[key]).strip() == "" for key in ("id", "name", "cloudEntryName")) and all(
            item.get(key) is None or str(item[key]).strip() == "" or _number(item[key]) == 0
            for key in ("storageTotal", "storageUsed", *USAGE_FIELDS.values())
        ):
            continue
        row = {key: item.get(key) for key in ("id", "name", "resourceBundleId", "resourceBundleName", "cloudEntryName", "storageUnit")}
        total, used = _number(item.get("storageTotal")), _number(item.get("storageUsed"))
        known_total = total is not None and 0 < total < 2147483647
        row.update(storageTotal=total if known_total else None,
                   storageUsed=used if used is not None and used >= 0 else None)
        for metric, field in USAGE_FIELDS.items():
            ratio = _number(item.get(field))
            if metric == "storage":
                if "storageTotal" in item and not known_total:
                    ratio = None
                elif known_total and used is not None and used >= 0:
                    ratio = used / total
            row[field] = ratio if ratio is not None and math.isfinite(ratio) and ratio >= 0 else None
        ratio = row[USAGE_FIELDS[query.sort_by or "storage"]]
        if ratio is not None:
            if (query.sort_by or "storage") == "storage" and known_total and used is not None and used >= 0:
                percentage = Decimal(str(item["storageUsed"])) * Decimal("100")
                denominator = Decimal(str(item["storageTotal"]))
            else:
                percentage = Decimal(str(item[USAGE_FIELDS[query.sort_by or "storage"]])) * Decimal("100")
                denominator = Decimal("1")
        row["status"] = "unknown" if ratio is None else (
            "critical" if percentage >= Decimal(str(query.critical_threshold)) * denominator else
            "warning" if percentage >= Decimal(str(query.warning_threshold)) * denominator else "normal")
        rows.append(row)
    field = USAGE_FIELDS[query.sort_by or "storage"]
    rows.sort(key=lambda row: (row[field] is None, -(row[field] or 0), str(row.get("id"))))
    counts = Counter(row["status"] for row in rows)
    return {"resource_pool_count": len(rows), "status_metric": query.sort_by or "storage",
            **{status: counts[status] for status in ("critical", "warning", "normal", "unknown")}}, rows
