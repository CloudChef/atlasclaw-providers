"""Bounded pagination shared by atomic dataset summary services."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any


async def collect_pages(fetch_page: Callable[[int], Awaitable[Any]], *, start_page: int,
                        max_pages: int = 20, size: int = 50) -> tuple[list[dict[str, Any]], int | None, bool, str | None]:
    """Collect bounded unique rows; return partial coverage on repeated pages, limits, or timeout."""
    if not 1 <= max_pages <= 20 or not 1 <= size <= 50:
        raise ValueError("Collection is limited to 20 pages of at most 50 rows.")
    rows, seen = [], set()
    total = None
    total_changed = False
    try:
        async with asyncio.timeout(75):
            for page in range(start_page, start_page + max_pages):
                result = await fetch_page(page)
                if result.total is not None:
                    total_changed = total_changed or (total is not None and total != result.total)
                    total = result.total
                batch = list(result.items)
                repeated = False
                for item in batch[:size]:
                    identifier = item.get("id") or item.get("violationId")
                    if identifier is not None:
                        if identifier in seen:
                            repeated = True
                            continue
                        seen.add(identifier)
                    rows.append(item)
                if len(batch) > size:
                    return rows, total, False, "The source exceeded the requested page size."
                if repeated:
                    return rows, total, False, "Repeated records were detected during pagination."
                if total is not None and len(rows) >= total:
                    complete = len(rows) == total and not total_changed
                    return rows, total, complete, None if complete else "The source total changed during pagination."
                if len(batch) < size:
                    complete = (total is None or len(rows) == total) and not total_changed
                    reason = "The source total changed during pagination." if total_changed else "The source ended before its reported total."
                    return rows, total, complete, None if complete else reason
    except TimeoutError:
        return rows, total, False, "The 75-second collection budget was exhausted."
    return rows, total, False, f"The {max_pages}-page / {max_pages * size}-row collection limit was reached."
