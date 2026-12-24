"""Atomic cost-recommendation summaries using native zero-based pagination."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from smartcmp_provider.errors import SmartCmpAuthenticationError, SmartCmpError
from smartcmp_provider.models.cost import CostListQuery
from smartcmp_provider.models.datasets import Dataset, make_dataset
from smartcmp_provider.operations.cost import get_currency_evidence, list_cost_violations
from smartcmp_provider.services.dataset_collection import collect_pages
from smartcmp_provider.transport.client import SmartCmpClient


async def summarize_cost_recommendations(client: SmartCmpClient, query: CostListQuery) -> Dataset:
    """Return recommendation counts and potential savings for query; source errors propagate."""
    filters = {"status": "ACTIVED", **query.filters}

    async def fetch(page: int) -> Any:
        return await list_cost_violations(client, CostListQuery(filters=filters, page=page, size=50, max_pages=1))

    rows, total, complete, reason = await collect_pages(fetch, start_page=0)
    monthly = Decimal(0)
    unknown = 0
    breakdown: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        key = (str(row.get("policyId") or row.get("policyName") or "unknown"),
               str(row.get("savingOperationType") or "unknown"))
        group = breakdown.setdefault(key, {"policy": key[0], "type": key[1], "count": 0,
                                           "monthly_saving": Decimal(0), "unknown_saving_count": 0})
        group["count"] += 1
        try:
            amount = Decimal(str(row.get("monthlySaving")))
            if not amount.is_finite():
                raise InvalidOperation
        except InvalidOperation:
            unknown += 1
            group["unknown_saving_count"] += 1
        else:
            monthly += amount
            group["monthly_saving"] += amount
    summary = {"recommendation_count": len(rows), "total_recommendations": total,
               "potential_monthly_savings": monthly, "potential_annual_savings": monthly * 12,
               "annual_savings_basis": "Monthly savings multiplied by 12; potential, not realized savings.",
               "unknown_saving_count": unknown, "breakdown": list(breakdown.values())}
    try:
        evidence = await get_currency_evidence(client)
        currency = evidence.symbol or evidence.code or None
    except SmartCmpAuthenticationError:
        raise
    except SmartCmpError:
        currency = None
    return make_dataset("Cost recommendation summary", "smartcmp_summarize_cost_recommendations", rows,
                        query_params=filters, total=total, complete=complete, reason=reason, summary=summary,
                        currency=currency, column_types={"monthlySaving": "decimal", "monthly_saving": "decimal",
                            "potential_monthly_savings": "decimal", "potential_annual_savings": "decimal",
                            "count": "integer", "recommendation_count": "integer",
                            "total_recommendations": "integer", "unknown_saving_count": "integer"})
