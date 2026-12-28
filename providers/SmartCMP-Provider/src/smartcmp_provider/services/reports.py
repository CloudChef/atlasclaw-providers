"""Builtin SmartCMP report reads, dataset composition, and shared-engine workspace exports."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from smartcmp_provider._file_export_engine import (
    ExportFormat,
    ExportSheet,
    ExportSpec,
    export_file,
)
from smartcmp_provider.domain.reports import (
    TECHNICAL_INTRO_METRICS,
    XML_ILLEGAL_CHARACTERS,
    ZH_METRIC_LABELS,
    default_readable_columns,
    detect_zh_report,
    localize_coverage_reason_zh,
    localize_table_cell,
    localize_unit_zh,
    sanitize_spreadsheet_cell,
)
from smartcmp_provider.models.datasets import Dataset, make_dataset
from smartcmp_provider.models.reports import (
    BuiltinReportQuery,
    CustomReportSheet,
    CustomReportSpec,
    DatasetReportReference,
    ExportedReportResult,
    ReportFormat,
)
from smartcmp_provider.operations.reports import fetch_builtin_report
from smartcmp_provider.services.dataset_store import DatasetStore
from smartcmp_provider.services.entity_enrichment import enrich_dataset_entity_names
from smartcmp_provider.transport.client import SmartCmpClient


async def query_builtin_report(client: SmartCmpClient, query: BuiltinReportQuery) -> Dataset:
    """Return a builtin table with coverage; invalid input or upstream failures propagate."""
    rows = await fetch_builtin_report(client, query)
    columns = list(dict.fromkeys(key for row in rows for key in row))
    if len(rows) == 1 and all(
        value is None or (isinstance(value, str) and not value.strip())
        for key, value in rows[0].items()
        if key != "reportDate"
    ):
        rows = []
    dataset = make_dataset(
        query.report_id.value.replace("_", " ").title(),
        "smartcmp_query_builtin_report",
        rows,
        query_params=query.model_dump(mode="json"),
        total=len(rows),
        complete=True,
        columns=columns,
        summary={"row_count": len(rows)},
    )
    return await enrich_dataset_entity_names(client, dataset)


def compose_report(
    title: str,
    dataset_refs: list[str | dict[str, Any]],
    sections: list[dict[str, Any]],
    store: DatasetStore | None,
    summary: str | None = None,
    *,
    language: str | None = None,
) -> CustomReportSpec:
    """Resolve refs and inline sections into sheets; invalid refs or tables raise ValueError."""
    sheets = []
    for reference in dataset_refs:
        options = DatasetReportReference.model_validate(
            {"dataset_ref": reference} if isinstance(reference, str) else reference
        )
        if store is None:
            raise ValueError("A scoped dataset store is required.")
        dataset = store.read(options.dataset_ref)
        columns, rows, column_types, raw_columns = _transform_dataset(dataset, options)
        metadata = {
            "source_tool": dataset.source_tool,
            "as_of": dataset.coverage.as_of.isoformat(),
            "coverage": dataset.coverage.model_dump(mode="json"),
            "query_params": dataset.query_params,
            "unit": dataset.unit,
            "currency": dataset.currency,
        }
        if not dataset.coverage.complete:
            metadata["warning"] = "Partial source coverage: " + (
                dataset.coverage.reason or "Not all source rows were fetched."
            )
        sheets.append(
            CustomReportSheet(
                name=options.sheet_name or dataset.title,
                columns=columns,
                column_types=column_types,
                raw_columns=raw_columns,
                rows=rows,
                summary_metrics=dataset.summary,
                metadata=metadata,
            )
        )
    sheets.extend(CustomReportSheet.model_validate(section) for section in sections)
    return CustomReportSpec(title=title, subtitle=summary or "", language=language, sheets=sheets)


def _operand(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        raise ValueError("Arithmetic operands must not be boolean.")
    if value is None or not isinstance(value, (str, int, float, Decimal)):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    if not number.is_finite():
        raise ValueError("Arithmetic operands must be finite.")
    return number


def _transform_dataset(
    dataset: Dataset, options: DatasetReportReference
) -> tuple[list[str], list[dict[str, Any]], dict[str, str], dict[str, str]]:
    raw = set(dataset.columns)
    available = list(dataset.columns)
    types = dict(dataset.column_types)
    for extra in options.extra_columns:
        if not extra.name.strip() or extra.name in available:
            raise ValueError("Extra column names must be nonblank, unique, and distinct from raw columns.")
        sources = (
            [extra.left, extra.right]
            if extra.op in ("diff", "sum", "ratio")
            else [extra.source]
            if extra.op == "map"
            else []
        )
        if set(sources) - raw:
            raise ValueError("Extra columns may reference raw dataset columns only.")
        available.append(extra.name)
        types[extra.name] = extra.type if extra.op in ("diff", "sum", "ratio") else "text"
    if "columns" in options.model_fields_set:
        columns = options.columns
    else:
        extra_names = {extra.name for extra in options.extra_columns}
        columns = default_readable_columns(available, keep=set(options.column_labels) | extra_names, rows=dataset.rows)
    if len(set(columns)) != len(columns) or set(columns) - set(available):
        raise ValueError("Selected columns must be unique known column names.")
    columns = [*columns, *(extra.name for extra in options.extra_columns if extra.name not in columns)]
    if set(options.column_labels) - set(available):
        raise ValueError("Column labels must reference known column names.")
    effective_labels = dict(options.column_labels)
    for extra in options.extra_columns:
        if extra.label is not None:
            if extra.name in effective_labels and effective_labels[extra.name] != extra.label:
                raise ValueError("Conflicting display labels specified for extra column.")
            effective_labels[extra.name] = extra.label
    if any(not XML_ILLEGAL_CHARACTERS.sub("", label).strip() for label in effective_labels.values()):
        raise ValueError("Column labels must not be blank.")
    rows = []
    for raw_row in dataset.rows:
        row = dict(raw_row)
        for extra in options.extra_columns:
            if extra.op == "constant":
                value = extra.value
            elif extra.op == "map":
                source = raw_row.get(extra.source)
                default = extra.default if "default" in extra.model_fields_set else None
                value = (
                    default
                    if source is None
                    else extra.mapping.get(str(source), default if "default" in extra.model_fields_set else source)
                )
            else:
                left, right = _operand(raw_row.get(extra.left)), _operand(raw_row.get(extra.right))
                if left is None or right is None or (extra.op == "ratio" and right == 0):
                    value = None
                else:
                    value = left - right if extra.op == "diff" else left + right if extra.op == "sum" else left / right
            row[extra.name] = value
        rows.append(row)
    if len(columns) > 50:
        raise ValueError("A report supports at most 50 output columns.")
    labels = [effective_labels.get(column, column) for column in columns]
    headers = [sanitize_spreadsheet_cell(label) for label in labels]
    if any(not XML_ILLEGAL_CHARACTERS.sub("", label).strip() for label in labels) or len(set(headers)) != len(headers):
        raise ValueError("Display headers must be nonblank and unique after sanitization.")
    raw_columns = {header: column for column, header in zip(columns, headers) if column in raw}
    return (
        headers,
        [{header: row.get(column) for column, header in zip(columns, headers)} for row in rows],
        {header: types[column] for column, header in zip(columns, headers) if column in types},
        raw_columns,
    )


def _is_zh_report(spec: CustomReportSpec) -> bool:
    if spec.language is not None:
        return spec.language == "zh"
    headers = [column for sheet in spec.sheets for column in sheet.columns]
    return detect_zh_report(spec.title, headers)


def _adapt_spec_for_engine(spec: CustomReportSpec) -> ExportSpec:
    """Adapt a SmartCMP CustomReportSpec into a generic ExportSpec without mutating caller data."""
    is_zh = _is_zh_report(spec)
    adapted_sheets: list[ExportSheet] = []
    for sheet in spec.sheets:
        localized_rows: list[list[Any]] = []
        for row in sheet.rows:
            values = [row.get(column) for column in sheet.columns] if isinstance(row, dict) else list(row)
            if len(values) != len(sheet.columns):
                raise ValueError(f"Row width does not match the columns in sheet '{sheet.name}'.")
            localized_row = []
            for column, value in zip(sheet.columns, values):
                column_type = sheet.column_types.get(column)
                if column_type in ("decimal", "integer", "percentage"):
                    localized_row.append(value)
                else:
                    raw_col = sheet.raw_columns.get(column, "") if sheet.raw_columns is not None else column
                    localized_row.append(localize_table_cell(value, raw_col, is_zh=is_zh))
            localized_rows.append(localized_row)

        merged_meta = {**spec.metadata, **sheet.metadata}
        coverage = merged_meta.get("coverage") if isinstance(merged_meta.get("coverage"), dict) else {}
        coverage_reason = str(coverage.get("reason") or "")
        unit_text = str(merged_meta.get("unit") or "")

        adapted_sheets.append(
            ExportSheet(
                name=sheet.name,
                columns=list(sheet.columns),
                column_types=dict(sheet.column_types),
                rows=localized_rows,
                summary_metrics=dict(sheet.summary_metrics),
                metadata=dict(sheet.metadata),
                metric_labels=dict(ZH_METRIC_LABELS) if is_zh else {},
                hidden_intro_metrics=list(TECHNICAL_INTRO_METRICS) if is_zh else [],
                coverage_reason_override=localize_coverage_reason_zh(coverage_reason) if (is_zh and coverage_reason) else None,
                unit_override=localize_unit_zh(unit_text) if (is_zh and unit_text) else None,
                warning_override="当前工作表为部分数据覆盖（如 Top N 排行或分页上限），请结合口径解读。" if is_zh else None,
            )
        )

    return ExportSpec(
        title=spec.title,
        subtitle=spec.subtitle,
        filters_summary=spec.filters_summary,
        language="zh" if is_zh else "en",
        metadata=dict(spec.metadata),
        sheets=adapted_sheets,
    )


def export_custom_report(
    spec: CustomReportSpec,
    output_dir: Path,
    *,
    format: ReportFormat = ReportFormat.XLSX,
    output_filename: str | None = None,
) -> ExportedReportResult:
    """Export a validated SmartCMP report by delegating file generation to the shared export engine.

    Args:
        spec: Report metadata, bounded sheets, and table values.
        output_dir: Destination directory without symbolic links or reparse points.
        format: XLSX, single-sheet CSV, or structured Markdown.
        output_filename: Optional basename; its extension must match the format.

    Returns:
        Created artifact path, byte size, sheet count, and data row count.

    Raises:
        ValueError: If names, paths, row widths, or format constraints are invalid.
        RuntimeError: If the shared engine or openpyxl dependency is unavailable.
        OSError: If the destination cannot be created or written.
    """
    report_format = ReportFormat(format)
    export_spec = _adapt_spec_for_engine(spec)
    result = export_file(
        export_spec,
        output_dir,
        format=ExportFormat(report_format.value),
        output_filename=output_filename,
    )
    return ExportedReportResult(
        filename=result.filename,
        path=result.path,
        format=report_format,
        sheet_count=result.sheet_count,
        row_count=result.row_count,
        byte_size=result.byte_size,
        summary=result.summary,
    )
