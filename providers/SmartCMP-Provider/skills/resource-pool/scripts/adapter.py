"""AtlasClaw Tool adapter for standalone SmartCMP resource-pool browsing."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any


_SHARED_SCRIPTS = Path(__file__).resolve().parents[2] / "shared" / "scripts"
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))

from _atlasclaw_adapter import (  # noqa: E402
    RunContext,
    execute_with_request,
    list_workflow_internal,
    tool_error,
    tool_result,
    validate_list_page_size,
)
from smartcmp_provider.models.directory import DirectorySearchQuery  # noqa: E402
from _dataset_adapter import execute_dataset  # noqa: E402
from smartcmp_provider.models.resource_pools import ResourcePoolUsageQuery  # noqa: E402
from smartcmp_provider.services.resource_pools import get_resource_pool_usage as query_usage  # noqa: E402
from smartcmp_provider.operations.directory import (  # noqa: E402
    list_resource_pool_directory,
)


async def list_resource_pools(
    ctx: RunContext[Any],
    query_value: str | None = None,
    page: int = 1,
    size: int = 50,
) -> dict[str, Any]:
    """List standalone resource pools visible to the current principal."""

    try:
        size = validate_list_page_size(size)
        result, request = await execute_with_request(
            ctx,
            list_resource_pool_directory,
            DirectorySearchQuery(
                query_value=query_value or "",
                page=page,
                size=size,
            ),
        )
        return tool_result(
            result,
            summary=f"Found {result.total or len(result.items)} resource pools.",
            internal=list_workflow_internal(
                result.items,
                fields=("id", "name"),
                total=result.total,
                extra={
                    "pagination": {
                        "page": page,
                        "size": size,
                        "query_value": query_value or "",
                    }
                },
            ),
            request=request,
        )
    except (ValueError, RuntimeError) as error:
        return tool_error(error)


async def get_resource_pool_usage(ctx: RunContext[Any], sort_by: str | None = None,
                                  warning_threshold: float = 80, critical_threshold: float = 90) -> dict[str, Any]:
    """Query capacity with metric/threshold inputs; return status, preview, and ref or a tool error."""
    try:
        query = ResourcePoolUsageQuery(sort_by=sort_by, warning_threshold=warning_threshold,
                                       critical_threshold=critical_threshold)
        return await execute_dataset(ctx, query_usage, query)
    except (ValueError, RuntimeError) as error:
        return tool_error(error)
