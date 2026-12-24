"""Explicit, whitelisted SmartCMP builtin-report HTTP operations."""

from __future__ import annotations

from typing import Any
from smartcmp_provider.models.reports import BuiltinReportQuery, BuiltinReportId
from smartcmp_provider.transport.client import SmartCmpClient

BUILTIN_ENDPOINTS = {
    BuiltinReportId.OVERVIEW_RESOURCE: "/stats/reports/overview-resource",
    BuiltinReportId.OVERVIEW_ALL_RESOURCE: "/stats/reports/overview-all-resource",
    BuiltinReportId.EXPIRED_RESOURCE: "/stats/reports/expired-resource",
    BuiltinReportId.IPPOOL: "/stats/reports/ippool",
    BuiltinReportId.VSPHERE_STORAGE: "/stats/reports/vsphere-storage",
    BuiltinReportId.COST_CENTER_CHARGE: "/stats/reports/costCenterChargeStat",
    BuiltinReportId.PUBLIC_CLOUD_ACCOUNT_COST: "/stats/reports/publicCloudAccountCostReport",
}


async def fetch_builtin_report(client: SmartCmpClient, query: BuiltinReportQuery) -> list[dict[str, Any]]:
    """Fetch the selected report rows with allowed parameters; upstream failures propagate."""
    payload = await client.request_json("GET", BUILTIN_ENDPOINTS[query.report_id], params=query.params)
    if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
        raise ValueError("Invalid builtin report response: expected a table of objects.")
    return payload
