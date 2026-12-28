"""Builtin SmartCMP report reads and topic-independent workspace exports."""

from __future__ import annotations

import csv
import io
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path, PureWindowsPath
from typing import Any
from urllib.parse import quote

from smartcmp_provider.domain.reports import (
    XML_ILLEGAL_CHARACTERS,
    _display,
    _label,
    _markdown_cell,
    default_readable_columns,
    detect_zh_report,
    display_width,
    is_reserved_basename,
    is_technical_intro_metric,
    localize_metric_label,
    localize_table_cell,
    safe_title_stem,
    sanitize_spreadsheet_cell,
)
from smartcmp_provider.models.datasets import Dataset, make_dataset
from smartcmp_provider.models.reports import BuiltinReportQuery, CustomReportSheet, CustomReportSpec, DatasetReportReference, ExportedReportResult, ReportFormat
from smartcmp_provider.operations.reports import fetch_builtin_report
from smartcmp_provider.services.dataset_store import DatasetStore
from smartcmp_provider.services.entity_enrichment import enrich_dataset_entity_names
from smartcmp_provider.transport.client import SmartCmpClient


async def query_builtin_report(client: SmartCmpClient, query: BuiltinReportQuery) -> Dataset:
    """Return a builtin table with coverage; invalid input or upstream failures propagate."""
    rows = await fetch_builtin_report(client, query)
    columns = list(dict.fromkeys(key for row in rows for key in row))
    if len(rows) == 1 and all(value is None or (isinstance(value, str) and not value.strip())
                              for key, value in rows[0].items() if key != "reportDate"):
        rows = []
    dataset = make_dataset(query.report_id.value.replace("_", " ").title(),
                           "smartcmp_query_builtin_report", rows, query_params=query.model_dump(mode="json"),
                           total=len(rows), complete=True, columns=columns, summary={"row_count": len(rows)})
    return await enrich_dataset_entity_names(client, dataset)


def compose_report(title: str, dataset_refs: list[str | dict[str, Any]], sections: list[dict[str, Any]],
                   store: DatasetStore | None, summary: str | None = None,
                   *, language: str | None = None) -> CustomReportSpec:
    """Resolve refs and inline sections into sheets; invalid refs or tables raise ValueError."""
    sheets = []
    for reference in dataset_refs:
        options = DatasetReportReference.model_validate(
            {"dataset_ref": reference} if isinstance(reference, str) else reference)
        if store is None:
            raise ValueError("A scoped dataset store is required.")
        dataset = store.read(options.dataset_ref)
        columns, rows, column_types, raw_columns = _transform_dataset(dataset, options)
        metadata = {"source_tool": dataset.source_tool, "as_of": dataset.coverage.as_of.isoformat(),
                    "coverage": dataset.coverage.model_dump(mode="json"), "query_params": dataset.query_params,
                    "unit": dataset.unit, "currency": dataset.currency}
        if not dataset.coverage.complete:
            metadata["warning"] = "Partial source coverage: " + (dataset.coverage.reason or "Not all source rows were fetched.")
        sheets.append(CustomReportSheet(name=options.sheet_name or dataset.title, columns=columns,
                                        column_types=column_types, raw_columns=raw_columns,
                                        rows=rows, summary_metrics=dataset.summary, metadata=metadata))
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


def _transform_dataset(dataset: Dataset, options: DatasetReportReference) -> tuple[list[str], list[dict[str, Any]], dict[str, str], dict[str, str]]:
    raw = set(dataset.columns)
    available = list(dataset.columns)
    types = dict(dataset.column_types)
    for extra in options.extra_columns:
        if not extra.name.strip() or extra.name in available:
            raise ValueError("Extra column names must be nonblank, unique, and distinct from raw columns.")
        sources = [extra.left, extra.right] if extra.op in ("diff", "sum", "ratio") else [extra.source] if extra.op == "map" else []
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
                value = default if source is None else extra.mapping.get(str(source), default if "default" in extra.model_fields_set else source)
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
    return headers, [{header: row.get(column) for column, header in zip(columns, headers)} for row in rows], {
        header: types[column] for column, header in zip(columns, headers) if column in types}, raw_columns


def _metadata_rows(values: dict[str, Any], prefix: str = "") -> list[list[Any]]:
    rows = []
    for key, value in values.items():
        label = f"{prefix} / {_label(str(key))}" if prefix else _label(str(key))
        if isinstance(value, dict):
            rows.extend(_metadata_rows(value, label))
        else:
            rows.append([label, _display(value)])
    return rows


def _sheet_rows(sheet: CustomReportSheet) -> list[list[Any]]:
    rows = []
    for row in sheet.rows:
        values = [row.get(column) for column in sheet.columns] if isinstance(row, dict) else row
        if len(values) != len(sheet.columns):
            raise ValueError(f"Row width does not match the columns in sheet '{sheet.name}'.")
        rows.append(values)
    return rows


def _is_zh_report(spec: CustomReportSpec) -> bool:
    if spec.language is not None:
        return spec.language == "zh"
    headers = [column for sheet in spec.sheets for column in sheet.columns]
    return detect_zh_report(spec.title, headers)


def _display_localized(value: Any, *, is_zh: bool) -> str:
    if not is_zh:
        return _display(value)
    if value is None:
        return "未知"
    if isinstance(value, bool):
        return "是" if value else "否"
    return _display(value)


def _format_as_of(as_of: Any, *, is_zh: bool) -> str:
    text = str(as_of or "").strip()
    if not text:
        return "未知" if is_zh else "Unknown"
    if is_zh and "T" in text:
        date_part, _, time_part = text.partition("T")
        time_clean = time_part.split(".", 1)[0].replace("+00:00", "").replace("Z", "")
        return f"{date_part} {time_clean} (UTC)"
    return text


def _localize_unit_zh(unit: str) -> str:
    if "percentage" in unit.lower() and "storage" in unit.lower():
        return "百分比（%）；存储沿用源单位"
    if "percentage" in unit.lower():
        return "百分比（%）"
    if "ratio" in unit.lower():
        return "比例"
    return unit


def _intro_metrics(sheet: CustomReportSheet, *, is_zh: bool = False) -> dict[str, Any]:
    return dict(list((key, value) for key, value in sheet.summary_metrics.items()
                     if not isinstance(value, (dict, list, tuple))
                     and (not is_zh or not is_technical_intro_metric(key)))[:4])


def _report_intro(spec: CustomReportSpec, sheet: CustomReportSheet, *, is_zh: bool = False) -> list[list[Any]]:
    metadata = {**spec.metadata, **sheet.metadata}
    coverage = metadata.get("coverage", {})
    fetched, total = coverage.get("fetched"), coverage.get("total")
    if is_zh:
        if coverage:
            status = "完整" if coverage.get("complete") else "部分"
            count = f"共 {fetched}/{total} 条" if total is not None else f"已获取 {fetched} 条"
            coverage_text = f"{status}（{count}）"
            reason = str(coverage.get("reason") or "")
            if "TOP_SPEND" in reason:
                coverage_text += " - 仅含成本排名前 N 项，总费用为全量汇总口径"
            elif "page" in reason.lower() or "limit" in reason.lower():
                coverage_text += " - 已达到分页抓取上限，可能未覆盖全部记录"
            elif reason:
                coverage_text += " - " + reason
        else:
            coverage_text = "未提供"
        rows = [["标题", spec.title]]
        if spec.subtitle:
            rows.append(["说明", spec.subtitle])
        rows.extend([["数据时间", _format_as_of(metadata.get("as_of"), is_zh=True)],
                     ["数据覆盖", coverage_text]])
        unit_parts = []
        if metadata.get("currency"):
            unit_parts.append(str(metadata["currency"]))
        if metadata.get("unit"):
            unit_parts.append(_localize_unit_zh(str(metadata["unit"])))
        if unit_parts:
            rows.append(["币种 / 单位", " / ".join(unit_parts)])
        if metadata.get("warning") or (coverage and not coverage.get("complete")):
            rows.append(["提示", "当前工作表为部分数据覆盖（如 Top N 排行或分页上限），请结合口径解读。"])
        rows.extend([["关键指标 / " + localize_metric_label(key, is_zh=True), _display_localized(value, is_zh=True)]
                     for key, value in _intro_metrics(sheet, is_zh=True).items()])
        return rows

    if coverage:
        status = "Complete" if coverage.get("complete") else "Partial"
        count = f"{fetched}/{total}" if total is not None else f"{fetched} fetched"
        coverage_text = f"{status} ({count})"
        if coverage.get("reason"):
            coverage_text += " - " + str(coverage["reason"])
    else:
        coverage_text = "Not provided."
    rows = [["Title", spec.title]]
    if spec.subtitle:
        rows.append(["Subtitle", spec.subtitle])
    rows.extend([["Source", f"{metadata.get('source_tool', 'Unknown')} / {metadata.get('as_of', 'Unknown')}"],
                 ["Coverage", coverage_text]])
    units = " / ".join(str(metadata[key]) for key in ("currency", "unit") if metadata.get(key))
    if units:
        rows.append(["Currency / Unit", units])
    if metadata.get("warning") or (coverage and not coverage.get("complete")):
        rows.append(["Warning", metadata.get("warning") or "Partial source coverage."])
    rows.extend([["Key Metrics / " + _label(key), _display(value)] for key, value in _intro_metrics(sheet).items()])
    return rows


def _audit_rows(spec: CustomReportSpec, sheet: CustomReportSheet, name: str, *, is_zh: bool = False) -> list[list[str]]:
    metadata = {**spec.metadata, **sheet.metadata}
    # Retain structured coverage in the audit even though the intro summarizes it.
    omitted_meta = {"as_of", "unit", "currency", "warning"} if is_zh else {"source_tool", "as_of", "unit", "currency", "warning"}
    details = {key: value for key, value in metadata.items()
               if key not in omitted_meta and value is not None and value != {}}
    shown = _intro_metrics(sheet, is_zh=is_zh)
    remaining = {key: value for key, value in sheet.summary_metrics.items() if key not in shown}
    if remaining:
        details["summary_metrics"] = remaining
    if spec.filters_summary:
        details["filters"] = spec.filters_summary
    rows = []
    for field, value in _metadata_rows(details):
        # Leave room for a formula-neutralizing prefix on every independent chunk.
        for offset in range(0, max(1, len(value)), 3999):
            rows.append([name, field, value[offset:offset + 3999]])
    return rows


def _write_xlsx(spec: CustomReportSpec, stream: Any) -> None:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise RuntimeError("openpyxl is required for XLSX export. Install smartcmp-provider[report].") from exc

    is_zh = _is_zh_report(spec)
    workbook = Workbook()
    workbook.remove(workbook.active)
    names: set[str] = set()
    audit_rows = []
    try:
        for sheet in spec.sheets:
            base = re.sub(r"[\[\]:*?/\\\x00-\x1f]", "_", XML_ILLEGAL_CHARACTERS.sub("", sheet.name)).strip("'")[:31] or "Sheet"
            name = base
            suffix = 2
            while name.casefold() in names:
                tail = f"_{suffix}"
                name = base[:31 - len(tail)] + tail
                suffix += 1
            names.add(name.casefold())
            worksheet = workbook.create_sheet(name)
            audit_rows.extend(_audit_rows(spec, sheet, name, is_zh=is_zh))
            for values in _report_intro(spec, sheet, is_zh=is_zh):
                worksheet.append([sanitize_spreadsheet_cell(value) for value in values])
                worksheet.cell(worksheet.max_row, 1).font = Font(bold=True)
                if values[0] in ("Warning", "提示"):
                    for cell in worksheet[worksheet.max_row]:
                        cell.font = Font(bold=True, color="9C0006")
                        cell.fill = PatternFill("solid", fgColor="FFC7CE")
            while worksheet.max_row < 6:
                worksheet.append([""])
            worksheet.append([])
            worksheet.append([sanitize_spreadsheet_cell(column) for column in sheet.columns])
            header_row = worksheet.max_row
            for cell in worksheet[header_row]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="24476A")
                cell.alignment = Alignment(horizontal="center")
            for values in _sheet_rows(sheet):
                converted = []
                for column, value in zip(sheet.columns, values):
                    column_type = sheet.column_types.get(column)
                    if column_type in ("decimal", "integer", "percentage") and isinstance(value, str):
                        try:
                            number = Decimal(value)
                        except InvalidOperation:
                            pass
                        else:
                            if number.is_finite():
                                value = int(number) if column_type == "integer" and number == number.to_integral_value() else number
                    else:
                        raw_col = sheet.raw_columns.get(column, "") if sheet.raw_columns is not None else column
                        value = localize_table_cell(value, raw_col, is_zh=is_zh)
                    converted.append(sanitize_spreadsheet_cell(value))
                worksheet.append(converted)
            worksheet.freeze_panes = f"A{header_row + 1}"
            worksheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(sheet.columns))}{worksheet.max_row}"
            for column in worksheet.columns:
                width = max(display_width(str(cell.value or "")) for cell in column)
                worksheet.column_dimensions[column[0].column_letter].width = min(60, max(12, width + 3))
                for cell in column:
                    column_type = sheet.column_types.get(sheet.columns[cell.column - 1]) if cell.row > header_row and cell.column <= len(sheet.columns) else None
                    if column_type in ("decimal", "integer", "percentage"):
                        cell.number_format = {"decimal": "#,##0.00", "integer": "#,##0", "percentage": "0.00%"}[column_type]
                    elif isinstance(cell.value, (float, Decimal)):
                        cell.number_format = "#,##0.00"
                    elif isinstance(cell.value, int) and not isinstance(cell.value, bool):
                        cell.number_format = "#,##0"
            worksheet.sheet_view.showGridLines = False
        if audit_rows:
            if is_zh:
                base_audit = "报表元数据"
                name = base_audit if base_audit.casefold() not in names else f"{base_audit}_2"
                suffix = 2
                while name.casefold() in names:
                    name = f"{base_audit}_{suffix}"
                    suffix += 1
                audit_headers = ["工作表", "字段", "内容"]
            else:
                name = "Metadata" if "metadata" not in names else "Report Metadata"
                suffix = 2
                while name.casefold() in names:
                    name = f"Report Metadata_{suffix}"
                    suffix += 1
                audit_headers = ["Sheet", "Field", "Value"]
            audit = workbook.create_sheet(name)
            audit.append(audit_headers)
            for row in audit_rows:
                audit.append([sanitize_spreadsheet_cell(value) for value in row])
            audit.freeze_panes = "A2"
            audit.auto_filter.ref = f"A1:C{audit.max_row}"
        workbook.save(stream)
    finally:
        workbook.close()


def _export_markdown(spec: CustomReportSpec) -> str:
    is_zh = _is_zh_report(spec)
    lines = [f"# {_markdown_cell(spec.title)}", "", _markdown_cell(spec.subtitle), "",
             f"**{'筛选条件' if is_zh else 'Filters'}:** {_markdown_cell(spec.filters_summary)}", "",
             f"## {'报表元数据' if is_zh else 'Report metadata'}", ""]
    lines.extend(f"- **{_markdown_cell(label)}:** {_markdown_cell(value)}" for label, value in _metadata_rows(spec.metadata))
    for sheet in spec.sheets:
        lines.extend(["", f"## {_markdown_cell(sheet.name)}", "", f"### {'关键指标' if is_zh else 'Key metrics'}", ""])
        lines.extend(f"- **{_markdown_cell(label)}:** {_markdown_cell(value)}" for label, value in _metadata_rows(sheet.metadata))
        lines.extend(f"- **{_markdown_cell(localize_metric_label(str(k), is_zh=is_zh))}:** {_markdown_cell(_display_localized(v, is_zh=is_zh))}"
                     for k, v in sheet.summary_metrics.items())
        lines.extend(["", f"### {'明细' if is_zh else 'Details'}", "",
                      "| " + " | ".join(_markdown_cell(column) for column in sheet.columns) + " |",
                      "| " + " | ".join("---" for _ in sheet.columns) + " |"])
        lines.extend(
            "| " + " | ".join(_markdown_cell(localize_table_cell(value, sheet.raw_columns.get(col, "") if sheet.raw_columns is not None else col, is_zh=is_zh))
                              for col, value in zip(sheet.columns, row)) + " |"
            for row in _sheet_rows(sheet)
        )
    return "\n".join(lines) + "\n"


def _reject_links(path: Path) -> None:
    for candidate in (path, *path.parents):
        if candidate.is_symlink() or (candidate.exists() and getattr(candidate.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("Report output paths must not contain symbolic links or reparse points.")


def export_custom_report(
    spec: CustomReportSpec, output_dir: Path, *, format: ReportFormat = ReportFormat.XLSX,
    output_filename: str | None = None,
) -> ExportedReportResult:
    """Export a validated report without overwriting existing filesystem entries.

    Args:
        spec: Report metadata, bounded sheets, and table values.
        output_dir: Destination directory without symbolic links or reparse points.
        format: XLSX, single-sheet CSV, or structured Markdown.
        output_filename: Optional basename; its extension must match the format.

    Returns:
        Created artifact path, byte size, sheet count, and data row count.

    Raises:
        ValueError: If names, paths, row widths, or format constraints are invalid.
        RuntimeError: If the optional XLSX dependency is unavailable.
        OSError: If the destination cannot be created or written.
    """
    format = ReportFormat(format)
    if format == ReportFormat.CSV and len(spec.sheets) != 1:
        raise ValueError("CSV export requires exactly one sheet.")
    is_zh = _is_zh_report(spec)
    if output_filename is not None:
        filename = output_filename
    else:
        stem = safe_title_stem(spec.title, fallback="报表" if is_zh else "report")
        filename = f"{stem}.{format.value}"
    if not filename.strip() or any(token in filename for token in ("/", "\\", "..", ":", "<", ">", '"', "|", "?", "*")) or any(ord(char) < 32 for char in filename) or Path(filename).is_absolute() or PureWindowsPath(filename).is_absolute() or is_reserved_basename(filename) or filename.endswith((".", " ")):
        raise ValueError("The report filename must be a safe basename without path components.")
    suffix = f".{format.value}"
    if not Path(filename).suffix:
        filename += suffix
    elif Path(filename).suffix.lower() != suffix:
        raise ValueError("The filename extension must match the report format.")
    for sheet in spec.sheets:
        _sheet_rows(sheet)
    directory = Path(output_dir).absolute()
    if ".." in directory.parts:
        raise ValueError("Report output directories must not contain parent traversal.")
    _reject_links(directory)
    directory.mkdir(parents=True, exist_ok=True)
    _reject_links(directory)
    path = directory / filename
    stem = path.stem
    counter = 2
    while True:
        _reject_links(path)
        if format == ReportFormat.CSV and path.with_name(path.name + ".metadata.json").exists():
            path = directory / f"{stem}_{counter}{suffix}"
            counter += 1
            continue
        try:
            stream = path.open("xb")
            break
        except FileExistsError:
            path = directory / f"{stem}_{counter}{suffix}"
            counter += 1
    metadata_path = None
    try:
        with stream:
            if format == ReportFormat.XLSX:
                _write_xlsx(spec, stream)
            elif format == ReportFormat.CSV:
                wrapper = io.TextIOWrapper(stream, encoding="utf-8-sig", newline="")
                try:
                    writer = csv.writer(wrapper)
                    sheet = spec.sheets[0]
                    writer.writerow([sanitize_spreadsheet_cell(column) for column in sheet.columns])
                    for row in _sheet_rows(sheet):
                        writer.writerow([
                            sanitize_spreadsheet_cell(
                                localize_table_cell(value, sheet.raw_columns.get(col, "") if sheet.raw_columns is not None else col, is_zh=is_zh)
                            )
                            for col, value in zip(sheet.columns, row)
                        ])
                    wrapper.flush()
                finally:
                    wrapper.detach()
                companion = path.with_name(path.name + ".metadata.json")
                _reject_links(companion)
                with companion.open("x", encoding="utf-8") as metadata_stream:
                    metadata_path = companion
                    json.dump({"title": spec.title, "summary": spec.subtitle,
                               "source": sheet.metadata, "summary_metrics": sheet.summary_metrics},
                              metadata_stream, ensure_ascii=False, default=str)
            else:
                stream.write(_export_markdown(spec).encode("utf-8"))
        byte_size = path.stat().st_size
    except BaseException:
        path.unlink(missing_ok=True)
        if metadata_path is not None:
            metadata_path.unlink(missing_ok=True)
        raise
    row_count = sum(len(sheet.rows) for sheet in spec.sheets)
    download_label = path.name.replace("[", r"\[").replace("]", r"\]")
    return ExportedReportResult(
        filename=path.name, path=str(path), format=format, sheet_count=len(spec.sheets),
        row_count=row_count, byte_size=byte_size,
        summary=(f"Exported {row_count} rows across {len(spec.sheets)} sheets as {format.value.upper()}. "
                 f"Download [{download_label}](workspace://{quote(path.name)})."
                 + (f" Source metadata: [metadata](workspace://{quote(metadata_path.name)})." if metadata_path else "")),
    )
