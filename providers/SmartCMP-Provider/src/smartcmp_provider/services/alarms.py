"""Atomic alert summaries with explicit entity identity and source coverage."""

from __future__ import annotations

from collections import Counter
from typing import Any

from smartcmp_provider.domain.alarms import build_list_params
from smartcmp_provider.models.alarms import AlarmListQuery
from smartcmp_provider.models.datasets import Dataset, make_dataset
from smartcmp_provider.operations.alarms import list_alarms
from smartcmp_provider.services.dataset_collection import collect_pages
from smartcmp_provider.services.entity_enrichment import enrich_dataset_entity_names
from smartcmp_provider.transport.client import SmartCmpClient


async def summarize_alerts(client: SmartCmpClient, query: dict[str, Any]) -> Dataset:
    """Summarize current unresolved alerts; optional days/statuses filter rows or raise ValueError."""
    days = query.get("days")
    if days is not None and (isinstance(days, bool) or not isinstance(days, int) or days < 1):
        raise ValueError("days must be a positive integer.")
    statuses = query.get("statuses") or ["ALERT_FIRING", "ALERT_MUTED"]
    if any(status not in ("ALERT_FIRING", "ALERT_MUTED", "ALERT_RESOLVED") for status in statuses):
        raise ValueError("Unsupported alert status.")
    params = build_list_params(size=50, statuses=statuses, days=days)

    async def fetch(page: int) -> Any:
        return await list_alarms(client, AlarmListQuery(filters={**params, "page": page}))

    rows, total, complete, reason = await collect_pages(fetch, start_page=1)
    rows = [{key: value for key, value in row.items() if key != "available_operations"} for row in rows]
    entities = set()
    unknown = 0
    for row in rows:
        entity_type, entity_id = row.get("targetEntityType"), row.get("targetEntityId")
        if entity_type not in (None, "") and entity_id not in (None, ""):
            entities.add((entity_type, entity_id))
        else:
            unknown += 1
    summary = {"alert_count": len(rows), "total_alert_count": total,
               "distinct_affected_entity_count": len(entities), "unknown_entity_alert_count": unknown,
               "severity_breakdown": dict(Counter(str(row["level"] if row.get("level") is not None else row.get("severity") or "unknown") for row in rows))}
    dataset = make_dataset("Alert summary", "smartcmp_summarize_alerts", rows,
                           query_params={"days": days, "statuses": statuses}, total=total, complete=complete,
                           reason=reason, summary=summary)
    return await enrich_dataset_entity_names(client, dataset)
