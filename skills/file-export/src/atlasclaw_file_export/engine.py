# -*- coding: utf-8 -*-
# Copyright 2026  Qianyun, Inc., www.cloudchef.io, All rights reserved.

"""Provider-agnostic file generation and safe workspace export engine.

Supports multi-sheet XLSX workbooks, single-sheet UTF-8 BOM CSV with companion
metadata, structured or raw Markdown, plain UTF-8 text, and strict UTF-8 JSON.
Contains no provider-specific business logic.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from enum import Enum
from pathlib import Path, PureWindowsPath
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, Field

XML_ILLEGAL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_CJK_PATTERN = re.compile(r"[\u4e00-\u9fff]")
_LATIN_WORD_PATTERN = re.compile(r"[A-Za-z]{2,}")
_FILENAME_UNSAFE = re.compile(r'[/\\:*?"<>|\x00-\x1f]+')
_CONSECUTIVE_DOTS = re.compile(r"\.{2,}")
MAX_CONTENT_BYTES = 8 * 1024 * 1024
MAX_TOTAL_CELLS = 200_000


class ExportFormat(str, Enum):
    """Supported generic export file formats."""

    XLSX = "xlsx"
    CSV = "csv"
    MD = "md"
    TXT = "txt"
    JSON = "json"


class ExportSheet(BaseModel):
    """Describe one bounded tabular sheet and optional localized presentation overrides."""

    name: str
    columns: list[str] = Field(min_length=1, max_length=50)
    column_types: dict[str, Literal["text", "integer", "decimal", "percentage"]] = Field(default_factory=dict)
    rows: list[list[Any] | dict[str, Any]] = Field(default_factory=list, max_length=10000)
    summary_metrics: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    metric_labels: dict[str, str] = Field(default_factory=dict)
    hidden_intro_metrics: list[str] = Field(default_factory=list)
    coverage_reason_override: str | None = None
    unit_override: str | None = None
    warning_override: str | None = None


class ExportSpec(BaseModel):
    """Describe a tabular or document export request without provider coupling."""

    title: str
    subtitle: str = ""
    filters_summary: str = ""
    language: Literal["en", "zh"] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    sheets: list[ExportSheet] = Field(default_factory=list, max_length=10)
    content: Any = None
    content_provided: bool = False
    compact_intro: bool = False


class ExportedFileResult(BaseModel):
    """Describe an exclusively created export artifact inside the workspace."""

    filename: str
    path: str
    format: ExportFormat
    sheet_count: int
    row_count: int
    byte_size: int
    summary: str
    metadata_filename: str | None = None


def contains_cjk(text: str | None) -> bool:
    """Return whether text contains CJK ideographs."""
    return bool(text and _CJK_PATTERN.search(text))


def detect_zh_report(title: str, column_headers: Iterable[str] = (), *, content: str | None = None) -> bool:
    """Detect whether structural labels (or raw content when no headers exist) are predominantly Chinese."""
    headers = list(column_headers)
    structural = " ".join([title, *headers])
    if not headers and content:
        structural = f"{structural} {content[:500]}"
    cjk_count = len(_CJK_PATTERN.findall(structural))
    if cjk_count == 0:
        return False
    latin_words = len(_LATIN_WORD_PATTERN.findall(structural))
    return cjk_count >= latin_words


def display_width(text: str) -> int:
    """Estimate spreadsheet column width accounting for wide CJK characters."""
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def is_reserved_basename(value: str) -> bool:
    """Return whether a basename names a Windows reserved device."""
    stem = value.split(".", 1)[0].rstrip(" ")
    return re.fullmatch(
        r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3]",
        stem,
        re.IGNORECASE,
    ) is not None


def safe_title_stem(title: str, *, fallback: str = "report", max_length: int = 60) -> str:
    """Derive a safe filesystem filename stem from a document title."""
    cleaned = XML_ILLEGAL_CHARACTERS.sub("", title or "")
    cleaned = _FILENAME_UNSAFE.sub("_", cleaned)
    cleaned = _CONSECUTIVE_DOTS.sub("_", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._")[:max_length].rstrip(" ._")
    if not cleaned or is_reserved_basename(cleaned):
        return fallback
    return cleaned


def sanitize_spreadsheet_cell(value: Any, *, max_length: int = 4000) -> Any:
    """Prepare a scalar or collection for safe spreadsheet display without enabling formulas."""
    if max_length < 1:
        raise ValueError("max_length must be positive.")
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    elif value is not None and not isinstance(value, (str, int, float, bool, Decimal)):
        value = str(value)
    if isinstance(value, str):
        value = XML_ILLEGAL_CHARACTERS.sub("", value)
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
            value = "'" + value
        value = value[:max_length]
    return value


def format_display(value: Any) -> str:
    """Render an arbitrary value into readable English-default display text."""
    if value is None:
        return "Unknown"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):
        return "; ".join(f"{humanize_label(str(key))}: {format_display(child)}" for key, child in value.items())
    if isinstance(value, (list, tuple)):
        return "; ".join(format_display(child) for child in value) or "None"
    return str(value)


def humanize_label(value: str) -> str:
    """Convert camelCase or snake_case keys into capitalized display labels."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", value).replace("_", " ").capitalize()


def markdown_cell(value: Any) -> str:
    """Escape a cell value for safe Markdown table rendering."""
    return (
        format_display(value)
        .replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r", " ")
        .replace("\n", "<br>")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _is_zh_spec(spec: ExportSpec) -> bool:
    if spec.language is not None:
        return spec.language == "zh"
    headers = [column for sheet in spec.sheets for column in sheet.columns]
    raw_text = spec.content if isinstance(spec.content, str) else None
    return detect_zh_report(spec.title, headers, content=raw_text)


def _display_localized(value: Any, *, is_zh: bool) -> str:
    if not is_zh:
        return format_display(value)
    if value is None:
        return "未知"
    if isinstance(value, bool):
        return "是" if value else "否"
    return format_display(value)


def _format_as_of(as_of: Any, *, is_zh: bool) -> str:
    text = str(as_of or "").strip()
    if not text:
        return "未知" if is_zh else "Unknown"
    if is_zh and "T" in text:
        date_part, _, time_part = text.partition("T")
        time_clean = time_part.split(".", 1)[0].replace("+00:00", "").replace("Z", "")
        return f"{date_part} {time_clean} (UTC)"
    return text


def _metadata_rows(values: dict[str, Any], prefix: str = "") -> list[list[Any]]:
    rows = []
    for key, value in values.items():
        label = f"{prefix} / {humanize_label(str(key))}" if prefix else humanize_label(str(key))
        if isinstance(value, dict):
            rows.extend(_metadata_rows(value, label))
        else:
            rows.append([label, format_display(value)])
    return rows


def _sheet_rows(sheet: ExportSheet) -> list[list[Any]]:
    rows = []
    for row in sheet.rows:
        values = [row.get(column) for column in sheet.columns] if isinstance(row, dict) else row
        if len(values) != len(sheet.columns):
            raise ValueError(f"Row width does not match the columns in sheet '{sheet.name}'.")
        rows.append(values)
    return rows


def _intro_metrics(sheet: ExportSheet, *, is_zh: bool = False) -> dict[str, Any]:
    hidden = set(sheet.hidden_intro_metrics) if is_zh else set()
    return dict(
        list(
            (key, value)
            for key, value in sheet.summary_metrics.items()
            if not isinstance(value, (dict, list, tuple)) and key not in hidden
        )[:4]
    )


def _metric_display_label(sheet: ExportSheet, key: str, *, is_zh: bool) -> str:
    if is_zh and key in sheet.metric_labels:
        return sheet.metric_labels[key]
    if is_zh and key == "row_count":
        return "记录数"
    return humanize_label(key)


def _report_intro(spec: ExportSpec, sheet: ExportSheet, *, is_zh: bool = False) -> list[list[Any]]:
    metadata = {**spec.metadata, **sheet.metadata}
    coverage = metadata.get("coverage", {})
    fetched, total = coverage.get("fetched"), coverage.get("total")
    if is_zh:
        if coverage:
            status = "完整" if coverage.get("complete") else "部分"
            count = f"共 {fetched}/{total} 条" if total is not None else f"已获取 {fetched} 条"
            coverage_text = f"{status}（{count}）"
            reason = sheet.coverage_reason_override if sheet.coverage_reason_override is not None else str(coverage.get("reason") or "")
            if reason:
                coverage_text += " - " + reason
        else:
            coverage_text = "未提供"
        rows = [["标题", spec.title]]
        if spec.subtitle:
            rows.append(["说明", spec.subtitle])
        if not spec.compact_intro or metadata.get("as_of") or metadata.get("source_tool"):
            rows.append(["数据时间", _format_as_of(metadata.get("as_of"), is_zh=True)])
        if not spec.compact_intro or coverage:
            rows.append(["数据覆盖", coverage_text])
        unit_parts = []
        if metadata.get("currency"):
            unit_parts.append(str(metadata["currency"]))
        unit_text = sheet.unit_override if sheet.unit_override is not None else (str(metadata["unit"]) if metadata.get("unit") else "")
        if unit_text:
            unit_parts.append(unit_text)
        if unit_parts:
            rows.append(["币种 / 单位", " / ".join(unit_parts)])
        if metadata.get("warning") or (coverage and not coverage.get("complete")):
            warning_text = sheet.warning_override or str(metadata.get("warning") or "当前工作表为部分数据覆盖，请结合口径解读。")
            rows.append(["提示", warning_text])
        rows.extend([
            ["关键指标 / " + _metric_display_label(sheet, key, is_zh=True), _display_localized(value, is_zh=True)]
            for key, value in _intro_metrics(sheet, is_zh=True).items()
        ])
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
    if not spec.compact_intro or metadata.get("as_of") or metadata.get("source_tool"):
        rows.append(["Source", f"{metadata.get('source_tool', 'Unknown')} / {metadata.get('as_of', 'Unknown')}"])
    if not spec.compact_intro or coverage:
        rows.append(["Coverage", coverage_text])
    units = " / ".join(str(metadata[key]) for key in ("currency", "unit") if metadata.get(key))
    if units:
        rows.append(["Currency / Unit", units])
    if metadata.get("warning") or (coverage and not coverage.get("complete")):
        rows.append(["Warning", metadata.get("warning") or "Partial source coverage."])
    rows.extend([
        ["Key Metrics / " + humanize_label(key), format_display(value)]
        for key, value in _intro_metrics(sheet).items()
    ])
    return rows


def _audit_rows(spec: ExportSpec, sheet: ExportSheet, name: str, *, is_zh: bool = False) -> list[list[str]]:
    metadata = {**spec.metadata, **sheet.metadata}
    omitted_meta = {"as_of", "unit", "currency", "warning"} if is_zh else {"source_tool", "as_of", "unit", "currency", "warning"}
    details = {
        key: value
        for key, value in metadata.items()
        if key not in omitted_meta and value is not None and value != {}
    }
    shown = _intro_metrics(sheet, is_zh=is_zh)
    remaining = {key: value for key, value in sheet.summary_metrics.items() if key not in shown}
    if remaining:
        details["summary_metrics"] = remaining
    if spec.filters_summary:
        details["filters"] = spec.filters_summary
    rows = []
    for field, value in _metadata_rows(details):
        for offset in range(0, max(1, len(value)), 3999):
            rows.append([name, field, value[offset:offset + 3999]])
    return rows


def _write_xlsx(spec: ExportSpec, stream: Any, *, is_zh: bool) -> None:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise RuntimeError("openpyxl is required for XLSX export. Install atlasclaw-file-export[xlsx].") from exc

    workbook = Workbook()
    workbook.remove(workbook.active)
    names: set[str] = set()
    audit_rows: list[list[str]] = []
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
            if not spec.compact_intro:
                while worksheet.max_row < 6:
                    worksheet.append([""])
            worksheet.append([])
            worksheet.append(_display_headers(sheet))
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


def _export_markdown(spec: ExportSpec, *, is_zh: bool) -> str:
    if spec.content_provided:
        if not isinstance(spec.content, str):
            raise ValueError("Markdown raw content must be a string.")
        return spec.content
    lines = [
        f"# {markdown_cell(spec.title)}",
        "",
        markdown_cell(spec.subtitle),
        "",
        f"**{'筛选条件' if is_zh else 'Filters'}:** {markdown_cell(spec.filters_summary)}",
        "",
        f"## {'报表元数据' if is_zh else 'Report metadata'}",
        "",
    ]
    lines.extend(f"- **{markdown_cell(label)}:** {markdown_cell(value)}" for label, value in _metadata_rows(spec.metadata))
    for sheet in spec.sheets:
        lines.extend(["", f"## {markdown_cell(sheet.name)}", "", f"### {'关键指标' if is_zh else 'Key metrics'}", ""])
        lines.extend(f"- **{markdown_cell(label)}:** {markdown_cell(value)}" for label, value in _metadata_rows(sheet.metadata))
        lines.extend(
            f"- **{markdown_cell(_metric_display_label(sheet, str(k), is_zh=is_zh))}:** {markdown_cell(_display_localized(v, is_zh=is_zh))}"
            for k, v in sheet.summary_metrics.items()
        )
        lines.extend([
            "",
            f"### {'明细' if is_zh else 'Details'}",
            "",
            "| " + " | ".join(markdown_cell(column) for column in sheet.columns) + " |",
            "| " + " | ".join("---" for _ in sheet.columns) + " |",
        ])
        lines.extend(
            "| " + " | ".join(markdown_cell(value) for value in row) + " |"
            for row in _sheet_rows(sheet)
        )
    return "\n".join(lines) + "\n"


def _export_text(spec: ExportSpec, *, is_zh: bool) -> str:
    if spec.content_provided:
        if not isinstance(spec.content, str):
            raise ValueError("Plain text content must be a string.")
        return spec.content
    lines = [spec.title]
    if spec.subtitle:
        lines.append(spec.subtitle)
    for sheet in spec.sheets:
        lines.extend(["", f"[{sheet.name}]", "\t".join(sheet.columns)])
        for row in _sheet_rows(sheet):
            lines.append("\t".join("" if value is None else str(value) for value in row))
    return "\n".join(lines) + "\n"


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("JSON export does not allow non-finite Decimal values.")
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable.")


def _check_finite_json(value: Any) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("JSON export does not allow NaN or Infinity values.")
    if isinstance(value, Decimal) and not value.is_finite():
        raise ValueError("JSON export does not allow non-finite Decimal values.")
    if isinstance(value, dict):
        for k, v in value.items():
            _check_finite_json(k)
            _check_finite_json(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_finite_json(item)


def _export_json(spec: ExportSpec) -> str:
    if spec.content_provided:
        payload = spec.content
        if isinstance(spec.content, str):
            stripped = spec.content.strip()
            if stripped.startswith(("{", "[")):
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError:
                    pass
                else:
                    if isinstance(parsed, (dict, list)):
                        payload = parsed
    else:
        for sheet in spec.sheets:
            if len(set(sheet.columns)) != len(sheet.columns):
                raise ValueError(f"JSON export requires unique column names in sheet '{sheet.name}'.")
        payload = {
            "title": spec.title,
            "subtitle": spec.subtitle,
            "metadata": spec.metadata,
            "sheets": [
                {
                    "name": sheet.name,
                    "columns": sheet.columns,
                    "rows": [dict(zip(sheet.columns, row)) for row in _sheet_rows(sheet)],
                    "summary_metrics": sheet.summary_metrics,
                    "metadata": sheet.metadata,
                }
                for sheet in spec.sheets
            ],
        }
    _check_finite_json(payload)
    try:
        return json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False, default=_json_default) + "\n"
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid JSON export payload: {exc}") from None


def _reject_links(path: Path, *, stop_at: Path | None = None) -> None:
    boundary = stop_at if stop_at is not None else path
    path.relative_to(boundary)
    for candidate in (path, *path.parents):
        if candidate.is_symlink() or (candidate.exists() and getattr(candidate.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("Report output paths must not contain symbolic links or reparse points.")
        if candidate == boundary:
            break


def _display_headers(sheet: ExportSheet) -> list[str]:
    headers = [sanitize_spreadsheet_cell(column) for column in sheet.columns]
    if any(not header.strip() for header in headers) or len(set(headers)) != len(headers):
        raise ValueError("Display headers must be nonblank and unique after sanitization.")
    return headers


def _validate_tabular_budget(spec: ExportSpec, format: ExportFormat) -> None:
    cells = sum((len(sheet.rows) + 1) * len(sheet.columns) for sheet in spec.sheets)
    if cells > MAX_TOTAL_CELLS:
        raise ValueError(f"Export content exceeds the {MAX_TOTAL_CELLS} cell limit.")
    remaining = MAX_CONTENT_BYTES

    def consume(size: int) -> None:
        nonlocal remaining
        remaining -= size
        if remaining < 0:
            raise ValueError(f"Export content exceeds the {MAX_CONTENT_BYTES} byte limit.")

    def measure(value: Any) -> None:
        # Count serialized input incrementally, before display truncation or workbook allocation.
        if isinstance(value, dict):
            consume(2)
            for key, child in value.items():
                measure(key)
                consume(2)
                measure(child)
        elif isinstance(value, (list, tuple)):
            consume(2)
            for child in value:
                measure(child)
                consume(1)
        else:
            _check_finite_json(value)
            text = value if isinstance(value, str) else str(value)
            consume(2)
            for offset in range(0, len(text), 4096):
                consume(len(json.dumps(text[offset:offset + 4096], ensure_ascii=False).encode("utf-8", errors="surrogatepass")) - 2)

    measure([spec.title, spec.subtitle, spec.filters_summary, spec.metadata])
    for sheet in spec.sheets:
        measure([sheet.name, sheet.columns, sheet.summary_metrics, sheet.metadata,
                 sheet.metric_labels, sheet.coverage_reason_override, sheet.unit_override, sheet.warning_override])
        for row in sheet.rows:
            values = [row.get(column) for column in sheet.columns] if isinstance(row, dict) else row
            if len(values) != len(sheet.columns):
                raise ValueError(f"Row width does not match the columns in sheet '{sheet.name}'.")
            measure(values)
        if format == ExportFormat.CSV:
            measure({"title": spec.title, "summary": spec.subtitle, "source": sheet.metadata,
                     "summary_metrics": sheet.summary_metrics})
            consume(4)  # UTF-8 BOM and companion trailing overhead.


def _validate_spec_for_format(spec: ExportSpec, format: ExportFormat) -> None:
    has_sheets = bool(spec.sheets)
    has_content = spec.content_provided
    if has_sheets and has_content:
        raise ValueError("Provide either sheets or content, not both.")
    if format == ExportFormat.XLSX:
        if not has_sheets:
            raise ValueError("XLSX export requires at least one sheet.")
    elif format == ExportFormat.CSV:
        if len(spec.sheets) != 1:
            raise ValueError("CSV export requires exactly one sheet.")
    else:
        if not has_sheets and not has_content:
            raise ValueError(f"{format.value.upper()} export requires sheets or content.")


def export_file(
    spec: ExportSpec,
    output_dir: Path,
    *,
    format: ExportFormat = ExportFormat.XLSX,
    output_filename: str | None = None,
) -> ExportedFileResult:
    """Export a validated tabular or document payload without overwriting existing files.

    Args:
        spec: Export presentation metadata, sheets, and/or raw content.
        output_dir: Trusted workspace directory without symbolic links or reparse points.
        format: One of xlsx, csv, md, txt, or json.
        output_filename: Optional safe basename whose extension must match format.

    Returns:
        Created filename, path, byte size, sheet/row counts, and workspace download summary.

    Raises:
        ValueError: If inputs, format rules, filenames, paths, or content limits are invalid.
        RuntimeError: If openpyxl is unavailable for XLSX export.
        OSError: If the file cannot be created or written.
    """
    format = ExportFormat(format)
    _validate_spec_for_format(spec, format)
    if spec.sheets:
        _validate_tabular_budget(spec, format)
    is_zh = _is_zh_spec(spec)

    if output_filename is not None:
        filename = output_filename
    else:
        stem = safe_title_stem(spec.title, fallback="报表" if is_zh else "report")
        filename = f"{stem}.{format.value}"
    if (
        not filename.strip()
        or filename != filename.strip()
        or filename.startswith((".", "~"))
        or any(token in filename for token in ("/", "\\", "..", ":", "<", ">", '"', "|", "?", "*"))
        or any(ord(char) < 32 for char in filename)
        or Path(filename).is_absolute()
        or PureWindowsPath(filename).is_absolute()
        or is_reserved_basename(filename)
        or filename.endswith((".", " "))
    ):
        raise ValueError("The report filename must be a safe basename without path components.")
    suffix = f".{format.value}"
    if not Path(filename).suffix:
        filename += suffix
    elif Path(filename).suffix.lower() != suffix:
        raise ValueError("The filename extension must match the report format.")

    try:
        filename_bytes = (filename + "_999" + (".metadata.json" if format == ExportFormat.CSV else "")).encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("The report filename must be a safe basename with valid UTF-8.") from None
    if len(filename_bytes) > 255:
        raise ValueError("The report filename exceeds the 255 UTF-8 byte limit including suffix headroom.")

    if format in (ExportFormat.XLSX, ExportFormat.CSV):
        for sheet in spec.sheets:
            _display_headers(sheet)

    encoded_payload: bytes | None = None
    if format == ExportFormat.MD:
        encoded_payload = _export_markdown(spec, is_zh=is_zh).encode("utf-8")
    elif format == ExportFormat.TXT:
        encoded_payload = _export_text(spec, is_zh=is_zh).encode("utf-8")
    elif format == ExportFormat.JSON:
        encoded_payload = _export_json(spec).encode("utf-8")
    if encoded_payload is not None and len(encoded_payload) > MAX_CONTENT_BYTES:
        raise ValueError(f"Export content exceeds the {MAX_CONTENT_BYTES} byte limit.")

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
        _reject_links(path, stop_at=directory)
        if format == ExportFormat.CSV:
            _reject_links(path.with_name(path.name + ".metadata.json"), stop_at=directory)
        if format == ExportFormat.CSV and path.with_name(path.name + ".metadata.json").exists():
            path = directory / f"{stem}_{counter}{suffix}"
            counter += 1
            continue
        try:
            stream = path.open("xb")
            break
        except FileExistsError:
            path = directory / f"{stem}_{counter}{suffix}"
            counter += 1

    metadata_path: Path | None = None
    try:
        with stream:
            if format == ExportFormat.XLSX:
                _write_xlsx(spec, stream, is_zh=is_zh)
            elif format == ExportFormat.CSV:
                wrapper = io.TextIOWrapper(stream, encoding="utf-8-sig", newline="")
                try:
                    writer = csv.writer(wrapper)
                    sheet = spec.sheets[0]
                    writer.writerow(_display_headers(sheet))
                    for row in _sheet_rows(sheet):
                        writer.writerow([sanitize_spreadsheet_cell(value) for value in row])
                    wrapper.flush()
                finally:
                    wrapper.detach()
                companion = path.with_name(path.name + ".metadata.json")
                _reject_links(companion, stop_at=directory)
                with companion.open("x", encoding="utf-8") as metadata_stream:
                    metadata_path = companion
                    json.dump(
                        {
                            "title": spec.title,
                            "summary": spec.subtitle,
                            "source": sheet.metadata,
                            "summary_metrics": sheet.summary_metrics,
                        },
                        metadata_stream,
                        ensure_ascii=False,
                        default=str,
                    )
            else:
                assert encoded_payload is not None
                stream.write(encoded_payload)
        byte_size = path.stat().st_size
    except BaseException:
        path.unlink(missing_ok=True)
        if metadata_path is not None:
            metadata_path.unlink(missing_ok=True)
        raise

    row_count = sum(len(sheet.rows) for sheet in spec.sheets)
    download_label = path.name.replace("[", r"\[").replace("]", r"\]")
    if spec.sheets:
        summary = (
            f"Exported {row_count} rows across {len(spec.sheets)} sheets as {format.value.upper()}. "
            f"Download [{download_label}](workspace://{quote(path.name)})."
            + (f" Source metadata: [metadata](workspace://{quote(metadata_path.name)})." if metadata_path else "")
        )
    else:
        summary = (
            f"Exported {byte_size} bytes as {format.value.upper()}. "
            f"Download [{download_label}](workspace://{quote(path.name)})."
        )
    if is_zh:
        description = f"已导出 {len(spec.sheets)} 个工作表中的 {row_count} 行数据" if spec.sheets else f"已导出 {byte_size} 字节"
        summary = (
            f"{description}，格式为 {format.value.upper()}。"
            f"下载 [{download_label}](workspace://{quote(path.name)})。"
            + (f" 来源元数据：[元数据](workspace://{quote(metadata_path.name)})。" if metadata_path else "")
        )
    return ExportedFileResult(
        filename=path.name,
        path=str(path),
        format=format,
        sheet_count=len(spec.sheets),
        row_count=row_count,
        byte_size=byte_size,
        summary=summary,
        metadata_filename=metadata_path.name if metadata_path else None,
    )
