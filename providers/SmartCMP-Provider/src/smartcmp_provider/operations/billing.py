"""Direct billing chart reads and permission-scoped batch display-name reads."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any
from smartcmp_provider.domain.billing import DIMENSIONS
from smartcmp_provider.errors import SmartCmpError, SmartCmpAuthenticationError
from smartcmp_provider.operations.resources import extract_items
from smartcmp_provider.transport.client import SmartCmpClient


async def fetch_billing_analysis(client: SmartCmpClient, body: dict[str, Any]) -> dict[str, Any]:
    """POST a verified chart body and return its response; upstream errors propagate."""
    payload = await client.request_json("POST", "/bills/analysis-chart-data", json_body=body)
    if not isinstance(payload, dict) or "totalAmount" not in payload or not isinstance(payload.get("billChartItems"), list):
        raise ValueError("Invalid billing chart response.")
    if any(not isinstance(item, dict) for item in payload["billChartItems"]):
        raise ValueError("Invalid billing chart items.")
    try:
        if not Decimal(str(payload["totalAmount"])).is_finite():
            raise InvalidOperation
    except InvalidOperation:
        raise ValueError("Invalid billing chart totalAmount.") from None
    return payload


async def lookup_billing_names(client: SmartCmpClient, group_field: str,
                               keys: list[str | None] | None = None) -> list[dict[str, Any]]:
    """Read visible names for a dimension and up to 50 distinct resource keys.

    Return id/name records; failed optional reads are skipped and authentication errors propagate.
    """
    path = DIMENSIONS[group_field]["lookup"]
    if path is None:
        return []
    if group_field in ("externalId", "resourceId"):
        names = []
        match_field = "externalId" if group_field == "externalId" else "id"
        unique_keys = list(dict.fromkeys(key for key in (keys or []) if key not in (None, "")))[:50]
        for key in unique_keys:
            try:
                payload = await client.request_json("GET", path, params={
                    "queryValue": key, "page": 0, "size": 100, "category": "-1",
                    "sort": "createdDate,desc", "relation": "AND", "fullMatch": "false",
                })
            except SmartCmpAuthenticationError:
                raise
            except SmartCmpError:
                continue
            items = extract_items(payload)
            if isinstance(payload, dict) and (payload.get("totalElements", len(items)) > len(items)
                                              or payload.get("totalPages", 1) > 1
                                              or payload.get("last") is False):
                # Later pages may contain conflicting names for the same key.
                continue
            names.extend({"id": key, "name": item.get("name")} for item in items
                         if item.get(match_field) == key)
        return names
    try:
        return extract_items(await client.request_json("GET", path))
    except SmartCmpAuthenticationError:
        raise
    except SmartCmpError:
        return []
