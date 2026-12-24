"""AtlasClaw adapters for builtin queries and general dataset exports."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_SHARED_SCRIPTS = Path(__file__).resolve().parents[2] / "shared" / "scripts"
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))

from _atlasclaw_adapter import RunContext, tool_error, tool_result
from _dataset_adapter import dataset_store, execute_dataset, trusted_work_dir
from smartcmp_provider.models.reports import BuiltinReportQuery, ReportFormat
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
        spec = compose_report(title, refs, tables, dataset_store(ctx) if refs else None, summary)
        exported = export_report(spec, trusted_work_dir(ctx), format=ReportFormat(output_format), output_filename=filename)
        warnings = [sheet.metadata["warning"] for sheet in spec.sheets if "warning" in sheet.metadata]
        return tool_result({"download_path": exported.filename}, summary=exported.summary + " " + " ".join(warnings))
    except (ValueError, RuntimeError) as error:
        return tool_error(error)
    except OSError:
        return tool_error(ValueError("Report workspace is unavailable."))
