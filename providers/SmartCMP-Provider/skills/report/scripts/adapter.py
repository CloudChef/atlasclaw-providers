"""AtlasClaw adapters for read-only analytics, builtin reports, and dataset exports."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

_SHARED_SCRIPTS = Path(__file__).resolve().parents[2] / "shared" / "scripts"
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))

from _atlasclaw_adapter import RunContext, tool_error, tool_result
from _dataset_adapter import dataset_store, execute_dataset, trusted_work_dir
from smartcmp_provider.models.billing import BillingQuery
from smartcmp_provider.services.billing import query_billing_analysis as query_billing
from smartcmp_provider.models.resource_pools import ResourcePoolUsageQuery
from smartcmp_provider.services.resource_pools import get_resource_pool_usage as query_usage
from smartcmp_provider.services.alarms import summarize_alerts as summarize_alert_dataset
from smartcmp_provider.models.cost import CostListQuery
from smartcmp_provider.services.cost_optimization import summarize_cost_recommendations as summarize_cost_dataset
from smartcmp_provider.models.reports import BuiltinReportQuery, CustomReportSpec, ExportedReportResult, ReportFormat
from smartcmp_provider.services.reports import compose_report, query_builtin_report as query_builtin
from smartcmp_provider.services.reports import export_custom_report as export_report


async def query_builtin_report(ctx: RunContext[Any], report_id: str,
                               params: dict[str, str] | None = None) -> dict[str, Any]:
    """Query a whitelisted report with params; return summary/ref or a normalized tool error."""
    try:
        return await execute_dataset(ctx, query_builtin, BuiltinReportQuery(report_id=report_id, params=params or {}))
    except (ValueError, RuntimeError) as error:
        return tool_error(error)


async def export_custom_report(ctx: RunContext[Any], title: str, output_format: str = "xlsx",
                               filename: str | None = None, summary: str | None = None,
                               dataset_refs: list[str | dict[str, Any]] | None = None,
                               sections: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Export refs and/or inline tables into the user workspace; return a link or validation error."""
    try:
        refs, tables = dataset_refs or [], sections or []
        if output_format == "csv" and len(refs) + len(tables) != 1:
            raise ValueError("CSV export requires exactly one table or dataset reference.")
        if len(refs) + len(tables) > 10:
            raise ValueError("A report supports at most 10 sheets.")
        def generate() -> tuple[CustomReportSpec, ExportedReportResult]:
            spec = compose_report(title, refs, tables, dataset_store(ctx) if refs else None, summary)
            exported = export_report(spec, trusted_work_dir(ctx), format=ReportFormat(output_format), output_filename=filename)
            return spec, exported

        spec, exported = await asyncio.to_thread(generate)
        warnings = [sheet.metadata["warning"] for sheet in spec.sheets if "warning" in sheet.metadata]
        download_path = [exported.filename, exported.metadata_filename] if exported.metadata_filename else exported.filename
        summary = exported.summary if not warnings else f"{exported.summary} {' '.join(warnings)}"
        return tool_result({"download_path": download_path}, summary=summary)
    except (ValueError, RuntimeError) as error:
        message = str(error)
        if "extra_columns" in message:
            message += (
                " | Hint: extra_columns items must be flat objects using 'name' and 'op' "
                "(e.g. {name, label?, op:'diff'|'sum'|'ratio', left, right} or "
                "{name, label?, op:'map', source, mapping, default?} or "
                "{name, label?, op:'constant', value})."
            )
        elif "CustomReportSheet" in message:
            message += " | Hint: each sections item requires 'name' (str), 'columns' (list[str]), and 'rows'."
        return tool_error(ValueError(message))
    except OSError:
        return tool_error(ValueError("Report workspace is unavailable."))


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


async def get_resource_pool_usage(ctx: RunContext[Any], sort_by: str | None = None,
                                  warning_threshold: float = 80, critical_threshold: float = 90) -> dict[str, Any]:
    """Query capacity with metric/threshold inputs; return status, preview, and ref or a tool error."""
    try:
        query = ResourcePoolUsageQuery(sort_by=sort_by, warning_threshold=warning_threshold,
                                       critical_threshold=critical_threshold)
        return await execute_dataset(ctx, query_usage, query)
    except (ValueError, RuntimeError) as error:
        return tool_error(error)


async def summarize_alerts(ctx: RunContext[Any], days: int | None = None,
                          statuses: list[str] | None = None) -> dict[str, Any]:
    """Summarize alerts with optional days/statuses; return coverage and dataset_ref or a tool error."""
    try:
        return await execute_dataset(ctx, summarize_alert_dataset, {"days": days, "statuses": statuses})
    except (ValueError, RuntimeError) as error:
        return tool_error(error)


async def summarize_cost_recommendations(ctx: RunContext[Any], status: str = "ACTIVED") -> dict[str, Any]:
    """Summarize recommendations for status; return potential savings, coverage, and ref or an error."""
    try:
        filters = {"status": status.strip()} if status and status.strip() else {}
        return await execute_dataset(ctx, summarize_cost_dataset, CostListQuery(filters=filters))
    except (ValueError, RuntimeError) as error:
        return tool_error(error)
