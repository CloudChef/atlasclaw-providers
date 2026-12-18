#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read audit reference materials without making business judgments."""

from __future__ import annotations

import argparse
from collections import OrderedDict
import copy
import hashlib
import json
import re
import sys
import mimetypes
import tempfile
import threading
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

_PARSED_MATERIAL_CACHE_LOCK = threading.Lock()
_PARSED_MATERIAL_CACHE_MAX = 64
_PARSED_MATERIAL_CACHE: OrderedDict[tuple[str, tuple[str, ...] | None], dict[str, Any]] = OrderedDict()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def classify_material(filename: str) -> str:
    """Classify a material by its filename, giving ledger names precedence."""
    if "台账" in filename:
        return "ledger"
    if "检测标准" in filename or "标准库" in filename:
        return "standard"
    return "supplement"


def material_availability(materials: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Describe supplied input kinds without deciding their business applicability."""
    kinds: set[str] = set()
    supporting: list[str] = []
    unreadable_supporting: list[str] = []
    support_terms = ("试验大纲", "测试大纲", "测试计划", "测试方案", "原始记录", "委托单", "配套材料")
    for item in materials or []:
        filename = str(item.get("filename") or "")
        source = item.get("source")
        kind = str(item.get("kind") or classify_material(filename))
        reference = str(item.get("reference_id") or "")
        if source in {"shared_standard", "report_attachment"}:
            if source == "report_attachment":
                kinds.add("materials")
                supporting.append(f"{reference} {filename}".strip())
                if item.get("read_error"):
                    unreadable_supporting.append(f"{reference} {filename}".strip())
            if kind in {"standard", "ledger", "visual", "visual-facts"}:
                kinds.add(kind)
            continue
        purpose = str(item.get("purpose") or item.get("用途") or "")
        if kind in {"standard", "ledger", "materials", "visual", "visual-facts"}:
            kinds.add(kind)
        elif purpose and (any(term in purpose for term in support_terms)
                          or any(term in purpose.lower() for term in ("r46", "support", "cross-file"))):
            kinds.add("materials")
            supporting.append(filename or purpose)
        elif any(term in filename for term in support_terms):
            kinds.add("materials")
            supporting.append(filename)
        # Generic supplement content is deliberately not treated as proof of an R46 source.
    return {"kinds": kinds, "supports_materials": "materials" in kinds,
            "supporting_files": supporting, "unreadable_supporting_files": unreadable_supporting}


def _cell_text(value: Any, number_format: str | None = None) -> str:
    if value is None:
        return ""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if (isinstance(value, (int, float)) and not isinstance(value, bool)
            and float(value).is_integer() and number_format and re.fullmatch(r"0+", number_format)):
        return f"{int(value):0{len(number_format)}d}"
    return str(value)


def _excel_context_ranges(sheet: Any, range_boundaries: Any) -> list[dict[str, Any]]:
    """Describe explicit worksheet table, filter, and print-title contexts."""
    contexts: list[dict[str, Any]] = []

    def merged_header_rows(start_row: int, end_row: int, min_col: int, max_col: int) -> tuple[int, int]:
        changed = True
        while changed:
            changed = False
            for merged in sheet.merged_cells.ranges:
                merged_min_col, merged_min_row, merged_max_col, merged_max_row = range_boundaries(str(merged))
                if (merged_min_col <= max_col and merged_max_col >= min_col
                        and merged_min_row <= end_row and merged_max_row >= start_row):
                    next_start = min(start_row, merged_min_row)
                    next_end = max(end_row, merged_max_row)
                    if (next_start, next_end) != (start_row, end_row):
                        start_row, end_row = next_start, next_end
                        changed = True
        return start_row, end_row

    for table in sheet.tables.values():
        if not table.ref:
            continue
        min_col, first_row, max_col, last_row = range_boundaries(table.ref)
        header_rows = int(table.headerRowCount if table.headerRowCount is not None else 1)
        if header_rows < 1:
            continue
        header_end = min(last_row, first_row + header_rows - 1)
        context_start, context_end = merged_header_rows(first_row, header_end, min_col, max_col)
        contexts.append({
            "source": "table_header", "row_start": context_start, "row_end": context_end,
            "region_row_start": first_row, "region_row_end": last_row,
            "region_column_start": min_col, "region_column_end": max_col,
        })

    auto_filter = getattr(sheet.auto_filter, "ref", None)
    if auto_filter:
        min_col, first_row, max_col, last_row = range_boundaries(auto_filter)
        context_start, context_end = merged_header_rows(first_row, first_row, min_col, max_col)
        contexts.append({
            "source": "auto_filter", "row_start": context_start, "row_end": context_end,
            "region_row_start": first_row, "region_row_end": last_row,
            "region_column_start": min_col, "region_column_end": max_col,
        })

    print_title_rows = getattr(sheet, "print_title_rows", None)
    match = re.fullmatch(r"\$?(\d+):\$?(\d+)", str(print_title_rows or ""))
    if match:
        first_row, last_row = map(int, match.groups())
        if first_row <= last_row:
            contexts.append({
                "source": "print_title_rows", "row_start": first_row, "row_end": last_row,
                "region_row_start": 1, "region_row_end": sheet.max_row,
                "region_column_start": 1, "region_column_end": sheet.max_column,
            })
    return contexts


def _line_slots(value: str) -> int:
    """Count text line slots, including an explicit trailing line break."""
    return len(value.splitlines()) + int(value.endswith(("\n", "\r")))


def _read_excel(
    path: Path,
    output_dir: Path | None = None,
    rule_sheets: set[str] | None = None,
) -> tuple[str, list[dict[str, Any]], str, list[dict[str, Any]]]:
    try:
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise RuntimeError("openpyxl is required to read Excel materials") from exc

    workbook = load_workbook(path, read_only=False, data_only=False)
    cached_workbook = load_workbook(path, read_only=False, data_only=True)
    blocks: list[str] = []
    positions: list[dict[str, Any]] = []
    has_values = False
    header_kinds: set[str] = set()
    embedded_images: list[dict[str, Any]] = []
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
    line_cursor = 0
    try:
        from openpyxl.utils.cell import range_boundaries
        for sheet, cached_sheet in zip(workbook.worksheets, cached_workbook.worksheets):
            if rule_sheets is not None and sheet.title not in rule_sheets:
                continue
            heading = f"## Sheet: {sheet.title}"
            blocks.append(heading)
            line_cursor += _line_slots(heading)
            sheet_rows: dict[int, dict[str, Any]] = {}
            cached_rows = cached_sheet.iter_rows()
            for row_no, (row, cached_row) in enumerate(zip(sheet.iter_rows(), cached_rows), start=1):
                values = []
                for cell, cached_cell in zip(row, cached_row):
                    if cell.data_type == "f":
                        cached_value = cached_cell.value
                        value = (_cell_text(cached_value, cell.number_format) if cached_value is not None
                                 else f"{cell.value} (cached result unavailable)")
                    else:
                        value = _cell_text(cell.value, cell.number_format)
                    values.append(value)
                if not any(values):
                    continue
                has_values = True
                row_text = "".join(values).replace(" ", "")
                if "校准有效期" in row_text and ("内部编号" in row_text or "设备编号" in row_text):
                    header_kinds.add("ledger")
                if "标准编号" in row_text and ("最新版本号" in row_text or "标准名称" in row_text):
                    header_kinds.add("standard")
                columns = [index + 1 for index, value in enumerate(values) if value]
                line = " | ".join(
                    f"{get_column_letter(index + 1)}{row_no}={values[index]}"
                    for index in range(len(values)) if values[index]
                )
                rendered = f"[{sheet.title}!A{row_no}:{get_column_letter(len(row))}{row_no}] {line}"
                line_start = line_cursor + 1
                line_end = line_start + _line_slots(rendered) - 1
                blocks.append(rendered)
                line_cursor = line_end
                row_position = {
                    "sheet": sheet.title, "row": row_no,
                    "columns": [get_column_letter(index) for index in columns],
                    "line_start": line_start, "line_end": line_end,
                }
                positions.append(row_position)
                sheet_rows[row_no] = row_position

            for context in _excel_context_ranges(sheet, range_boundaries):
                context_rows = [row for row in sheet_rows
                                if context["row_start"] <= row <= context["row_end"]]
                if not context_rows:
                    continue
                line_start = min(sheet_rows[row]["line_start"] for row in context_rows)
                line_end = max(sheet_rows[row]["line_end"] for row in context_rows)
                positions.append({
                    "sheet": sheet.title,
                    "excel_context": {
                        **context, "line_start": line_start, "line_end": line_end,
                    },
                })
            positions.append({"sheet": sheet.title, "excel_structure_present": True})
            for image_index, image in enumerate(getattr(sheet, "_images", []), start=1):
                anchor = image.anchor
                marker = getattr(anchor, "_from", None)
                row = int(getattr(marker, "row", 0)) + 1 if marker is not None else None
                column = int(getattr(marker, "col", 0)) + 1 if marker is not None else None
                cell = f"{get_column_letter(column)}{row}" if row and column else None
                extension = str(getattr(image, "format", "png") or "png").lower()
                media_type = mimetypes.types_map.get(f".{extension}", f"image/{extension}")
                record: dict[str, Any] = {
                    "sheet": sheet.title, "cell": cell, "row": row, "column": column,
                    "media_type": media_type, "filename": f"image{image_index}.{extension}",
                }
                if output_dir is not None:
                    image_bytes = image._data()
                    digest = hashlib.sha256(image_bytes).hexdigest()
                    target = output_dir / f"{digest[:16]}-{image_index}.{extension}"
                    target.write_bytes(image_bytes)
                    record.update({"path": str(target), "sha256": digest, "bytes": len(image_bytes)})
                embedded_images.append(record)
    finally:
        workbook.close()
        cached_workbook.close()
    if not has_values:
        raise ValueError("workbook contains no usable cell values")
    kind = "ledger" if "ledger" in header_kinds else "standard" if "standard" in header_kinds else "supplement"
    content = "\n".join(blocks)
    line_count = len(content.splitlines())
    for position in positions:
        if type(position.get("line_start")) is int and type(position.get("line_end")) is int:
            position["line_end"] = min(position["line_end"], line_count)
        context = position.get("excel_context")
        if isinstance(context, dict) and type(context.get("line_end")) is int:
            context["line_end"] = min(context["line_end"], line_count)
    return content, positions, kind, embedded_images


def _extractor() -> Any:
    scripts = Path(__file__).resolve().parent
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import extract_report

    return extract_report


def _read_document(path: Path, output_dir: Path | None) -> tuple[str, list[dict[str, Any]]]:
    suffix = path.suffix.lower()
    if suffix in (".txt", ".md", ".markdown", ".csv", ".json"):
        content = path.read_text(encoding="utf-8-sig")
        return content, [{"line": index} for index, _ in enumerate(content.splitlines(), start=1)]
    if suffix not in (".pdf", ".docx", ".doc", ".wps"):
        raise ValueError(f"unsupported material type: {suffix or '(no extension)'}")

    extractor = _extractor()
    if output_dir is None:
        temp = tempfile.TemporaryDirectory(prefix="audit-material-")
        outdir = Path(temp.name)
    else:
        temp = None
        outdir = output_dir
    try:
        if suffix == ".pdf":
            metadata = extractor.extract_pdf(path, outdir, render=False, extract_tables=False)
            content = (outdir / metadata["text_file"]).read_text(encoding="utf-8")
            pages = metadata.get("pages", [])
            positions = [{"page": page["page"]} for page in pages]
        else:
            effective_docx = extractor.ensure_docx_file(path, outdir) if suffix in (".doc", ".wps") else path
            extractor.extract_docx(effective_docx, outdir, render=False, convert=False)
            content = (outdir / "lines.md").read_text(encoding="utf-8")
            positions = [{"document": "DOCX paragraphs and tables; P### paragraphs and T##-R## rows"}]
        return content, positions
    finally:
        if temp is not None:
            temp.cleanup()


def read_material(
    path: str | Path,
    output_dir: str | Path | None = None,
    rule_sheets: set[str] | list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Read a material and return JSON-safe content and its source locations.

    Raises an OSError or ValueError with filename context when the file cannot be read.
    """
    source = Path(path)
    normalized_sheets = tuple(sorted(set(rule_sheets))) if rule_sheets is not None else None
    out_path = Path(output_dir) if output_dir else None
    try:
        if not source.is_file():
            raise FileNotFoundError("file does not exist")
        digest = _file_sha256(source)
        cache_key = (digest, normalized_sheets)
        cached_entry: dict[str, Any] | None = None
        with _PARSED_MATERIAL_CACHE_LOCK:
            found = _PARSED_MATERIAL_CACHE.get(cache_key)
            if found is not None:
                _PARSED_MATERIAL_CACHE.move_to_end(cache_key)
                cached_entry = found
        if cached_entry is not None:
            content = cached_entry["content"]
            positions = copy.deepcopy(cached_entry["positions"])
            excel_header_kind = cached_entry["excel_header_kind"]
            embedded_images: list[dict[str, Any]] = []
            if cached_entry["embedded_blobs"]:
                if out_path is not None:
                    out_path.mkdir(parents=True, exist_ok=True)
                for image_index, (meta, blob) in enumerate(cached_entry["embedded_blobs"], start=1):
                    record = dict(meta)
                    if out_path is not None and blob is not None:
                        img_digest = record["sha256"]
                        extension = record.get("extension") or "png"
                        target = out_path / f"{img_digest[:16]}-{image_index}.{extension}"
                        if not target.is_file():
                            target.write_bytes(blob)
                        record["path"] = str(target)
                    record.pop("extension", None)
                    embedded_images.append(record)
        else:
            if source.suffix.lower() in (".xlsx", ".xlsm", ".xls", ".et"):
                if source.suffix.lower() in (".xls", ".et"):
                    extractor = _extractor()
                    with tempfile.TemporaryDirectory(prefix="audit-xls-") as tmp_xls_dir:
                        converted_xlsx = extractor.ensure_xlsx_file(source, Path(tmp_xls_dir))
                        content, positions, excel_header_kind, embedded_images = _read_excel(
                            converted_xlsx, out_path,
                            set(normalized_sheets) if normalized_sheets is not None else None,
                        )
                else:
                    content, positions, excel_header_kind, embedded_images = _read_excel(
                        source, out_path,
                        set(normalized_sheets) if normalized_sheets is not None else None,
                    )
            else:
                content, positions = _read_document(source, out_path)
                excel_header_kind = "supplement"
                embedded_images = []
            # Cache parsed content and any extracted image bytes keyed by content SHA-256.
            embedded_blobs: list[tuple[dict[str, Any], bytes | None]] = []
            can_cache = True
            for img in embedded_images:
                img_path = Path(str(img.get("path") or "")) if img.get("path") else None
                if img_path is not None and img_path.is_file():
                    blob = img_path.read_bytes()
                    meta = {k: v for k, v in img.items() if k != "path"}
                    meta["extension"] = img_path.suffix.lstrip(".") or "png"
                    embedded_blobs.append((meta, blob))
                elif img.get("path") is None:
                    meta = dict(img)
                    embedded_blobs.append((meta, None))
                else:
                    can_cache = False
                    break
            if can_cache and (out_path is not None or not embedded_images):
                with _PARSED_MATERIAL_CACHE_LOCK:
                    _PARSED_MATERIAL_CACHE[cache_key] = {
                        "content": content,
                        "positions": copy.deepcopy(positions),
                        "excel_header_kind": excel_header_kind,
                        "embedded_blobs": embedded_blobs,
                    }
                    _PARSED_MATERIAL_CACHE.move_to_end(cache_key)
                    while len(_PARSED_MATERIAL_CACHE) > _PARSED_MATERIAL_CACHE_MAX:
                        _PARSED_MATERIAL_CACHE.popitem(last=False)
    except Exception as exc:
        raise ValueError(f"Failed to read material {source.name}: {exc}") from exc
    kind = classify_material(source.name)
    if kind == "supplement" and source.suffix.lower() in (".xlsx", ".xlsm", ".xls", ".et"):
        kind = excel_header_kind
    return {
        "filename": source.name,
        "kind": kind,
        "content": content,
        "sha256": digest,
        "source_position": positions,
        "embedded_images": embedded_images,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("materials", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, help="write JSON output to this file (default: stdout)")
    parser.add_argument("--output-dir", type=Path, help="directory for PDF/DOCX extraction artifacts")
    args = parser.parse_args()
    try:
        results = [read_material(path, args.output_dir) for path in args.materials]
        rendered = json.dumps(results, ensure_ascii=False, indent=2)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(rendered + "\n", encoding="utf-8")
        else:
            print(rendered)
        return 0
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
