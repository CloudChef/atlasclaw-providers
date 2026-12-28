"""Direct billing chart reads and permission-scoped batch display-name reads."""

from __future__ import annotations

import asyncio
from decimal import Decimal, InvalidOperation
from time import monotonic
from typing import Any
from smartcmp_provider.domain.billing import DIMENSIONS
from smartcmp_provider.errors import SmartCmpError, SmartCmpAuthenticationError
from smartcmp_provider.operations.resources import extract_items
from smartcmp_provider.services.entity_enrichment import fetch_directory_items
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


async def _lookup_bill_external_names(
    client: SmartCmpClient,
    unresolved_keys: list[str],
    bill_body: dict[str, Any] | None,
    *,
    page_size: int = 500,
    max_pages: int = 5,
    timeout_seconds: float = 10.0,
    deadline: float | None = None,
) -> list[dict[str, Any]]:
    """Resolve unmanaged/public-cloud externalId names from complete bounded aggregate-bill pages."""
    if not unresolved_keys or not bill_body:
        return []
    base_params: dict[str, Any] = {"size": page_size}
    if bill_body.get("requestStartTime") is not None:
        base_params["startTime"] = str(bill_body["requestStartTime"])
    if bill_body.get("requestEndTime") is not None:
        base_params["endTime"] = str(bill_body["requestEndTime"])
    filters = bill_body.get("billChartFilterItem") or {}
    for src_key, dst_key in (
        ("businessGroupId", "businessGroupIds"),
        ("projectId", "projectIds"),
        ("cloudEntryId", "cloudEntryIds"),
        ("ownerId", "ownerIds"),
    ):
        values = filters.get(src_key)
        if values:
            base_params[dst_key] = ",".join(str(v) for v in values)

    deadline = deadline if deadline is not None else monotonic() + timeout_seconds
    collected: list[dict[str, Any]] = []
    complete = False
    for page in range(max_pages):
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        try:
            payload = await asyncio.wait_for(
                client.request_json(
                    "POST",
                    "/bills/aggregate/search",
                    params={**base_params, "page": page},
                    json_body={"externalIds": unresolved_keys},
                ),
                timeout=remaining,
            )
        except SmartCmpAuthenticationError:
            raise
        except (SmartCmpError, TimeoutError):
            return []

        page_items = extract_items(payload)
        collected.extend(page_items)
        if not isinstance(payload, dict):
            complete = True
            break
        total_pages = payload.get("totalPages")
        total_elements = payload.get("totalElements")
        if not page_items:
            complete = not (payload.get("last") is False
                            or (isinstance(total_pages, int) and not isinstance(total_pages, bool) and page + 1 < total_pages)
                            or (isinstance(total_elements, int) and not isinstance(total_elements, bool) and len(collected) < total_elements))
            break
        if payload.get("last") is True:
            complete = True
            break
        if isinstance(total_pages, int) and not isinstance(total_pages, bool):
            if page + 1 >= total_pages:
                complete = True
                break
            continue
        if isinstance(total_elements, int) and not isinstance(total_elements, bool):
            if len(collected) >= total_elements:
                complete = True
                break
            continue
        if payload.get("last") is False:
            continue
        if len(page_items) < page_size:
            complete = True
            break

    if not complete:
        # Never claim uniqueness from truncated pages where later pages may hold conflicting names.
        return []

    explicit_names: dict[str, set[str]] = {}
    service_labels: dict[str, set[str]] = {}
    target_keys = set(unresolved_keys)
    for item in collected:
        key = item.get("externalId")
        if not isinstance(key, str) or key not in target_keys:
            continue
        for field in ("resourceName", "externalName"):
            candidate = item.get(field)
            if isinstance(candidate, str) and candidate.strip() and candidate.strip() != key:
                explicit_names.setdefault(key, set()).add(candidate.strip())
                break
        for svc_field in ("businessCodeName", "productCodeName", "itemCodeName"):
            svc = item.get(svc_field)
            if isinstance(svc, str) and svc.strip():
                service_labels.setdefault(key, set()).add(svc.strip())
                break

    resolved: list[dict[str, Any]] = []
    for key in unresolved_keys:
        candidates = explicit_names.get(key)
        if candidates:
            resolved.extend({"id": key, "name": name} for name in sorted(candidates))
            continue
        services = service_labels.get(key)
        if services and len(services) == 1:
            resolved.append({"id": key, "name": f"{next(iter(services))} ({key})"})
    return resolved


async def lookup_billing_names(client: SmartCmpClient, group_field: str,
                               keys: list[str | None] | None = None,
                               *, bill_body: dict[str, Any] | None = None,
                               timeout_seconds: float = 10.0) -> list[dict[str, Any]]:
    """Read visible names for a dimension and up to 50 distinct resource keys.

    Return id/name records within timeout_seconds across all phases; authentication and cancellation propagate.
    """
    deadline = monotonic() + timeout_seconds
    path = DIMENSIONS[group_field]["lookup"]
    if path is None:
        return []
    if group_field in ("externalId", "resourceId"):
        names = []
        match_field = "externalId" if group_field == "externalId" else "id"
        unique_keys = list(dict.fromkeys(key for key in (keys or []) if key not in (None, "")))[:50]
        resolved_keys: set[str] = set()
        semaphore = asyncio.Semaphore(5)

        async def lookup_key(key: str) -> list[dict[str, Any]]:
            async with semaphore:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return []
                try:
                    payload = await asyncio.wait_for(client.request_json("GET", path, params={
                        "queryValue": key, "page": 0, "size": 100, "category": "-1",
                        "sort": "createdDate,desc", "relation": "AND", "fullMatch": "false",
                    }), timeout=remaining)
                except SmartCmpAuthenticationError:
                    raise
                except (SmartCmpError, TimeoutError):
                    return []
            items = extract_items(payload)
            if isinstance(payload, dict) and (payload.get("totalElements", len(items)) > len(items)
                                              or payload.get("totalPages", 1) > 1
                                              or payload.get("last") is False):
                # Later pages may contain conflicting names for the same key.
                return []
            return [{"id": key, "name": item.get("name")} for item in items
                    if item.get(match_field) == key and item.get("name") not in (None, "")]

        tasks = [asyncio.create_task(lookup_key(key)) for key in unique_keys]
        try:
            results = await asyncio.gather(*tasks)
        except (SmartCmpAuthenticationError, asyncio.CancelledError):
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        for key, matched in zip(unique_keys, results):
            if matched:
                resolved_keys.add(key)
                names.extend(matched)
        if group_field == "externalId":
            unresolved = [key for key in unique_keys if key not in resolved_keys]
            names.extend(await _lookup_bill_external_names(client, unresolved, bill_body, deadline=deadline))
        return names
    try:
        items, complete = await fetch_directory_items(client, path, deadline=deadline)
        return items if complete else []
    except SmartCmpAuthenticationError:
        raise
    except (SmartCmpError, TimeoutError):
        return []
