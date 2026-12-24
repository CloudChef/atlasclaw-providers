"""Resource-pool usage HTTP operations."""

from typing import Any
from smartcmp_provider.transport.client import SmartCmpClient


async def fetch_resource_pool_usage(client: SmartCmpClient) -> list[dict[str, Any]]:
    """GET current pool usage rows for client; upstream failures propagate."""
    payload = await client.request_json("GET", "/stats/resource-bundles/usage")
    if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
        raise ValueError("Invalid resource-pool usage response: expected a table of objects.")
    return payload
