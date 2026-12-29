"""Compose atomic billing analysis without changing server-side totals."""

from __future__ import annotations

from smartcmp_provider.domain.billing import billing_request, enrich_billing_names, normalize_billing_items
from smartcmp_provider.errors import SmartCmpAuthenticationError, SmartCmpError
from smartcmp_provider.models.billing import BillingQuery
from smartcmp_provider.models.datasets import Dataset, make_dataset
from smartcmp_provider.operations.billing import fetch_billing_analysis, lookup_billing_names
from smartcmp_provider.operations.cost import get_currency_evidence
from smartcmp_provider.transport.client import SmartCmpClient


async def query_billing_analysis(client: SmartCmpClient, query: BillingQuery) -> Dataset:
    """Return grouped billing rows and exact server total; invalid input/upstream failures propagate."""
    body = billing_request(query)
    payload = await fetch_billing_analysis(client, body)
    rows = normalize_billing_items(payload["billChartItems"], query, [])
    total_grouped_items = len(rows)
    if query.category == "TOP_SPEND":
        rows = rows[:query.top_number]
    names = await lookup_billing_names(
        client, query.group_field, [row["group_key"] for row in rows], bill_body=body
    )
    rows = enrich_billing_names(rows, names)
    currency = payload.get("currency")
    if not currency:
        try:
            evidence = await get_currency_evidence(client)
            currency = evidence.symbol or evidence.code or None
        except SmartCmpAuthenticationError:
            raise
        except SmartCmpError:
            currency = None
    complete = query.category != "TOP_SPEND"
    reason = None if complete else (
        "TOP_SPEND returns only the top N rows; totalAmount is the server chart total across all grouped items, not the sum of only the top N rows."
    )
    return make_dataset("Billing analysis", "smartcmp_query_billing_analysis", rows,
                        query_params={**query.model_dump(mode="json"), "request": body},
                        total=len(rows) if complete else None, complete=complete, reason=reason,
                        currency=currency, column_types={"totalAmount": "decimal"},
                        summary={"totalAmount": payload["totalAmount"], "category": query.category,
                                 "group_field": query.group_field, "grouped_item_count": len(rows),
                                 "total_grouped_items": total_grouped_items})
