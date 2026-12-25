"""Billing dimensions, UTC date windows, and identity-preserving aggregation."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from smartcmp_provider.models.billing import BillingQuery

# Only verified permission-filtered directories are used for display enrichment.
DIMENSIONS = {
    "externalId": {"analysis_type": "System", "lookup": "/nodes/search"},
    "externalName": {"analysis_type": "System", "lookup": None},
    "resourceId": {"analysis_type": "System", "lookup": "/nodes/search"},
    "businessGroupId": {"analysis_type": "BusinessGroup", "lookup": "/stats/reports/queryBusinessGroup"},
    "projectId": {"analysis_type": "Project", "lookup": "/stats/reports/queryGroup"},
    "cloudEntryId": {"analysis_type": "System", "lookup": "/cloudentries"},
    "ownerId": {"analysis_type": "User", "lookup": "/stats/reports/queryUsers"},
    "chargeModelType": {"analysis_type": "System", "lookup": None},
}


def billing_request(query: BillingQuery, *, now: datetime | None = None) -> dict[str, Any]:
    """Map query to the verified backend body; invalid or contradictory dates raise ValueError."""
    current = now or datetime.now(timezone.utc)
    period = query.period or ("custom" if query.start_date or query.end_date else "last_month")
    if period == "custom":
        if not all(value and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) for value in (query.start_date, query.end_date)):
            raise ValueError("Custom dates must use YYYY-MM-DD and include both start_date and end_date.")
        start = datetime.strptime(query.start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        last = datetime.strptime(query.end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        if start > last:
            raise ValueError("The start date must not be after the end date.")
        end = last + timedelta(days=1) - timedelta(milliseconds=1)
    else:
        if query.start_date is not None or query.end_date is not None:
            raise ValueError("Explicit dates cannot be combined with a named period.")
        month_start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if period == "last_month":
            start, end = (month_start - timedelta(days=1)).replace(day=1), month_start - timedelta(milliseconds=1)
        elif period == "this_month":
            start, end = month_start, current
        else:
            start, end = current - timedelta(days=7 if period == "last_7_days" else 30), current
    filters = {field: values for field, values in (
        ("businessGroupId", query.business_group_ids), ("projectId", query.project_ids),
        ("cloudEntryId", query.cloud_entry_ids), ("ownerId", query.owner_ids)) if values}
    return {"billChartCategory": query.category, "groupField": query.group_field,
            "billChartFilterItem": filters, "requestStartTime": int(start.timestamp() * 1000),
            "requestEndTime": int(end.timestamp() * 1000), "topNumber": query.top_number,
            "billChartTimeInterval": query.time_interval, "analysisType": DIMENSIONS[query.group_field]["analysis_type"]}


def normalize_billing_items(items: list[dict[str, Any]], query: BillingQuery,
                            names: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group items by dimension/key (and trend date); retain ambiguous names and all amounts."""
    groups: dict[tuple[str, Any], dict[str, Any]] = {}
    for item in items:
        key = item.get("legend")
        if key is not None and not isinstance(key, str):
            raise ValueError("Billing group keys must be strings or null.")
        identity = (query.group_field, key)
        row = groups.setdefault(identity, {"group_field": query.group_field, "group_key": key, "amounts": {}})
        bucket = item.get("date") if query.category == "COST_TREND" else None
        try:
            amount = Decimal(str(item["totalAmount"]))
            if not amount.is_finite():
                raise ValueError("Billing amount must be finite.")
        except (KeyError, InvalidOperation):
            raise ValueError("Billing response contains an invalid amount.") from None
        row["amounts"][bucket] = row["amounts"].get(bucket, Decimal(0)) + amount
    result = []
    for row in groups.values():
        key = row["group_key"]
        for date, amount in row["amounts"].items():
            result.append({"group_field": query.group_field, "group_key": key, "display_name": key,
                           "name_status": "unresolved", "totalAmount": amount,
                           **({"date": date} if query.category == "COST_TREND" else {})})
    if query.category == "COST_TREND":
        result.sort(key=lambda row: (str(row["date"]), str(row["group_key"])))
    else:
        result.sort(key=lambda row: (-row["totalAmount"], str(row["group_key"])))
    return enrich_billing_names(result, names)


def enrich_billing_names(rows: list[dict[str, Any]], names: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return copies of grouped rows enriched by directory names, preserving identities and amounts.

    Missing names remain unresolved; conflicting names remain ambiguous. No lookup errors are raised.
    """
    labels: dict[str, set[str]] = {}
    for item in names:
        if item.get("id") not in (None, "") and item.get("name") not in (None, ""):
            labels.setdefault(str(item["id"]), set()).add(str(item["name"]))
    result = []
    for row in rows:
        key = row["group_key"]
        candidates = labels.get(str(key), set()) if key not in (None, "") else set()
        status = "resolved" if len(candidates) == 1 else "ambiguous" if candidates else "unresolved"
        name = next(iter(candidates)) if status == "resolved" else key
        if row["group_field"] in ("externalName", "chargeModelType") and key not in (None, ""):
            name, status = key, "resolved"
        result.append({**row, "display_name": name, "name_status": status})
    return result
