"""AtlasClaw adapter for atomic billing analysis and dataset chaining."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_SHARED_SCRIPTS = Path(__file__).resolve().parents[2] / "shared" / "scripts"
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))

from _atlasclaw_adapter import RunContext, tool_error
from _dataset_adapter import execute_dataset
from smartcmp_provider.models.billing import BillingQuery
from smartcmp_provider.services.billing import query_billing_analysis as query_billing


async def query_billing_analysis(ctx: RunContext[Any], category: str = "COST_AGGREGATE",
                                 group_field: str = "externalId", period: str | None = None,
                                 start_date: str | None = None, end_date: str | None = None,
                                 top_number: int = 10, time_interval: str = "DAY",
                                 business_group_ids: list[str] | None = None,
                                 project_ids: list[str] | None = None,
                                 cloud_entry_ids: list[str] | None = None,
                                 owner_ids: list[str] | None = None) -> dict[str, Any]:
    """Query billing dimensions/dates/filters; return summary, preview, and ref or a tool error."""
    try:
        query = BillingQuery(category=category, group_field=group_field, period=period,
                             start_date=start_date, end_date=end_date, top_number=top_number,
                             time_interval=time_interval, business_group_ids=business_group_ids or [],
                             project_ids=project_ids or [], cloud_entry_ids=cloud_entry_ids or [],
                             owner_ids=owner_ids or [])
        return await execute_dataset(ctx, query_billing, query)
    except (ValueError, RuntimeError) as error:
        return tool_error(error)
