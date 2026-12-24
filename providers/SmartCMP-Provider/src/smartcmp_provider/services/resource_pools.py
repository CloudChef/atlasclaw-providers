"""Resource-pool capacity dataset orchestration."""

from smartcmp_provider.domain.resource_pools import normalize_pool_usage
from smartcmp_provider.models.datasets import Dataset, make_dataset
from smartcmp_provider.models.resource_pools import ResourcePoolUsageQuery
from smartcmp_provider.operations.resource_pools import fetch_resource_pool_usage
from smartcmp_provider.transport.client import SmartCmpClient


async def get_resource_pool_usage(client: SmartCmpClient, query: ResourcePoolUsageQuery) -> Dataset:
    """Return current pool status and snapshot rows for query; upstream failures propagate."""
    summary, rows = normalize_pool_usage(await fetch_resource_pool_usage(client), query)
    return make_dataset("Resource pool usage", "smartcmp_get_resource_pool_usage", rows,
                        query_params=query.model_dump(mode="json"), total=len(rows), complete=True,
                        column_types={"storageTotal": "decimal", "storageUsed": "decimal",
                                      "storageUsedPercentage": "percentage", "cpuUsedPercentage": "percentage",
                                      "memoryUsedPercentage": "percentage", "serverNumberUsedPercentage": "percentage"},
                        unit="ratio (0..1); storage quantities retain source units", summary=summary)
