"""Generic permission-scoped entity ID to display-name enrichment for datasets."""

from __future__ import annotations

import asyncio
from time import monotonic
from typing import Any

from smartcmp_provider.errors import SmartCmpAuthenticationError, SmartCmpError
from smartcmp_provider.models.datasets import Dataset
from smartcmp_provider.operations.resources import extract_items
from smartcmp_provider.transport.client import SmartCmpClient

MAX_DATASET_COLUMNS = 50
DEFAULT_ENRICHMENT_TIMEOUT_SECONDS = 15.0
DEFAULT_MAX_DIRECTORY_ITEMS = 2000

# Standard SmartCMP entity-reference columns paired with their companion display column and directory endpoint.
ENTITY_NAME_SPECS: tuple[tuple[str, str, str], ...] = (
    ("businessGroupId", "businessGroupName", "/stats/reports/queryBusinessGroup"),
    ("projectId", "projectName", "/stats/reports/queryGroup"),
    ("groupId", "groupName", "/stats/reports/queryGroup"),
    ("cloudEntryId", "cloudEntryName", "/cloudentries"),
    ("ownerId", "ownerName", "/stats/reports/queryUsers"),
    ("ownerIds", "ownerName", "/stats/reports/queryUsers"),
    ("createdBy", "createdByName", "/stats/reports/queryUsers"),
    ("updatedBy", "updatedByName", "/stats/reports/queryUsers"),
    ("resourceBundleId", "resourceBundleName", "/resource-bundles"),
)

# Endpoints that use Spring Data zero-based pagination (defaulting to size=20 if omitted).
_PAGED_DIRECTORY_ENDPOINTS = frozenset({"/cloudentries", "/resource-bundles"})


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _extract_id_tokens(value: Any) -> list[str]:
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, list):
        tokens: list[str] = []
        for item in value:
            if isinstance(item, str) and item.strip():
                tokens.append(item.strip())
        return tokens
    return []


def _build_unique_name_map(items: list[dict[str, Any]]) -> dict[str, str]:
    candidates: dict[str, set[str]] = {}
    for item in items:
        item_id = item.get("id")
        item_name = item.get("name")
        if not _is_blank(item_id) and not _is_blank(item_name):
            candidates.setdefault(str(item_id).strip(), set()).add(str(item_name).strip())
    return {key: next(iter(names)) for key, names in candidates.items() if len(names) == 1}


async def fetch_directory_items(
    client: SmartCmpClient,
    endpoint: str,
    *,
    page_size: int = 200,
    max_pages: int = 10,
    max_items: int = DEFAULT_MAX_DIRECTORY_ITEMS,
    deadline: float | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Fetch visible directory records within bounded page, item, and time budgets.

    Returns (items, complete). When truncated by page/item/time caps, complete is False.
    """
    end_at = deadline if deadline is not None else monotonic() + DEFAULT_ENRICHMENT_TIMEOUT_SECONDS
    remaining = end_at - monotonic()
    if remaining <= 0:
        return [], False

    if endpoint not in _PAGED_DIRECTORY_ENDPOINTS:
        payload = await asyncio.wait_for(client.request_json("GET", endpoint), timeout=remaining)
        items = extract_items(payload)
        if len(items) > max_items:
            return items[:max_items], False
        return items, True

    collected: list[dict[str, Any]] = []
    for page in range(max_pages):
        remaining = end_at - monotonic()
        if remaining <= 0:
            return collected, False
        payload = await asyncio.wait_for(
            client.request_json("GET", endpoint, params={"page": page, "size": page_size}),
            timeout=remaining,
        )
        page_items = extract_items(payload)
        collected.extend(page_items)
        if len(collected) > max_items:
            return collected[:max_items], False
        if not isinstance(payload, dict):
            return collected, True
        total_pages = payload.get("totalPages")
        total_elements = payload.get("totalElements")
        if not page_items:
            incomplete = (payload.get("last") is False
                          or (isinstance(total_pages, int) and not isinstance(total_pages, bool) and page + 1 < total_pages)
                          or (isinstance(total_elements, int) and not isinstance(total_elements, bool) and len(collected) < total_elements))
            return collected, not incomplete
        if payload.get("last") is True:
            return collected, True
        if isinstance(total_pages, int) and not isinstance(total_pages, bool):
            if page + 1 >= total_pages:
                return collected, True
            continue
        if isinstance(total_elements, int) and not isinstance(total_elements, bool):
            if len(collected) >= total_elements:
                return collected, True
            continue
        if payload.get("last") is False:
            continue
        if len(page_items) < page_size:
            return collected, True
    return collected, False


async def enrich_dataset_entity_names(
    client: SmartCmpClient,
    dataset: Dataset,
    *,
    timeout_seconds: float = DEFAULT_ENRICHMENT_TIMEOUT_SECONDS,
    max_items: int = DEFAULT_MAX_DIRECTORY_ITEMS,
) -> Dataset:
    """Populate missing companion *Name columns for known SmartCMP entity IDs without violating column limits.

    Only fetches a permission-scoped directory when at least one row has a non-blank entity ID
    whose companion display-name column is absent or blank. Incomplete, timed-out, or failed
    optional directory lookups leave original rows and IDs intact; authentication errors propagate.
    """
    if not dataset.rows:
        return dataset

    col_set = set(dataset.columns)
    needed: list[tuple[str, str, str]] = []
    for id_col, name_col, endpoint in ENTITY_NAME_SPECS:
        if id_col not in col_set:
            continue
        if any(not _is_blank(row.get(id_col)) and _is_blank(row.get(name_col)) for row in dataset.rows):
            needed.append((id_col, name_col, endpoint))

    if not needed:
        return dataset

    deadline = monotonic() + timeout_seconds
    endpoints: list[str] = []
    for endpoint in dict.fromkeys(endpoint for _, _, endpoint in needed):
        if len(dataset.columns) >= MAX_DATASET_COLUMNS and all(
            name_col not in col_set for _, name_col, needed_endpoint in needed if needed_endpoint == endpoint
        ):
            continue
        endpoints.append(endpoint)

    async def fetch_name_map(endpoint: str) -> dict[str, str]:
        if monotonic() >= deadline:
            return {}
        try:
            items, complete = await fetch_directory_items(
                client, endpoint, max_items=max_items, deadline=deadline
            )
        except SmartCmpAuthenticationError:
            raise
        except (SmartCmpError, TimeoutError):
            return {}
        # Only build a uniqueness map from complete directory reads.
        return _build_unique_name_map(items) if complete else {}

    tasks = [asyncio.create_task(fetch_name_map(endpoint)) for endpoint in endpoints]
    try:
        name_maps = await asyncio.gather(*tasks)
    except (SmartCmpAuthenticationError, asyncio.CancelledError):
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    directory_cache = dict(zip(endpoints, name_maps))

    new_columns = list(dataset.columns)
    enriched_rows = [dict(row) for row in dataset.rows]
    added_names: set[str] = set()
    mutated = False

    for id_col, name_col, endpoint in needed:
        name_map = directory_cache.get(endpoint, {})
        if not name_map:
            continue
        needs_new_column = name_col not in col_set and name_col not in added_names
        if needs_new_column and len(new_columns) >= MAX_DATASET_COLUMNS:
            # Do not add columns beyond the enrichment limit; preserve original IDs.
            continue
        resolved_any = False
        for row in enriched_rows:
            if not _is_blank(row.get(name_col)):
                continue
            tokens = _extract_id_tokens(row.get(id_col))
            if not tokens:
                continue
            resolved = [name_map[token] for token in tokens if token in name_map]
            if len(resolved) == len(tokens):
                row[name_col] = ", ".join(resolved)
                resolved_any = True
                mutated = True
        if resolved_any and needs_new_column:
            insert_at = new_columns.index(id_col) + 1
            new_columns.insert(insert_at, name_col)
            added_names.add(name_col)

    if not mutated and not added_names:
        return dataset
    return Dataset.model_validate({**dataset.model_dump(), "columns": new_columns, "rows": enriched_rows})
