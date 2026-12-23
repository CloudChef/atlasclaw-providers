# -*- coding: utf-8 -*-
# Copyright 2026  Qianyun, Inc., www.cloudchef.io, All rights reserved.

"""Executable PPTX skill handler."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from pptx import Presentation
from pptx.util import Inches, Pt

_LABEL_OVERRIDES: dict[str, str] = {
    "id": "ID",
    "approver": "Approver",
    "currentapprover": "Approver",
    "approvalid": "Approval ID",
    "name": "Name",
    "status": "Status",
    "state": "Status",
    "summary": "Description",
    "description": "Description",
    "subtitle": "Subtitle",
}
_TITLE_CANDIDATE_KEYS: tuple[str, ...] = ("title", "heading", "name", "id")
_TABLE_ROW_KEYS: tuple[str, ...] = ("rows", "records", "data", "entries")
_TABLE_HEADER_KEYS: tuple[str, ...] = ("headers", "columns")
_BULLET_KEYS: tuple[str, ...] = ("bullets", "points", "lines", "items")
_TEXT_KEYS: tuple[str, ...] = ("content", "body", "text", "details", "notes")
_LAYOUT_HINT_VALUES: frozenset[str] = frozenset(
    {"table", "bullets", "bullet", "list", "text", "content", "slide", "summary", "title", "cover", "section"}
)
_MAX_TABLE_ROWS_PER_SLIDE = 12


def _safe_filename(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "-" for ch in value.strip())
    cleaned = cleaned.strip("-") or "deck"
    if not cleaned.lower().endswith(".pptx"):
        cleaned = f"{cleaned}.pptx"
    return cleaned


def _resolve_output_dir(ctx: Any) -> Path:
    """Return the core-provided user work_dir for generated artifacts."""
    deps = getattr(ctx, "deps", None)
    extra = getattr(deps, "extra", None)
    work_dir = str((extra or {}).get("work_dir", "") if isinstance(extra, dict) else "").strip()
    if not work_dir:
        raise ValueError("AtlasClaw work_dir is required for PPTX output")
    output_dir = Path(work_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def _coerce_items(items: Any) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    if not isinstance(items, list):
        return normalized
    for item in items:
        if isinstance(item, dict):
            normalized.append(dict(item))
            continue
        if isinstance(item, str):
            text = " ".join(item.split()).strip()
            if text:
                normalized.append({"title": text})
    return normalized


def _humanize_label(key: str) -> str:
    raw = str(key or "").strip()
    if not raw:
        return ""
    override = _LABEL_OVERRIDES.get(raw.lower())
    if override:
        return override
    if not raw.isascii():
        return raw
    spaced = raw.replace("_", " ").replace("-", " ")
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", spaced)
    return " ".join(part.capitalize() for part in spaced.split())


def _stringify_scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        parts = []
        for key, val in value.items():
            text = _stringify_scalar(val)
            if text:
                label = _humanize_label(str(key))
                parts.append(f"{label}: {text}" if label else text)
        return " | ".join(parts)
    if isinstance(value, list):
        parts = [_stringify_scalar(entry) for entry in value]
        return ", ".join(part for part in parts if part)
    return str(value).strip()


def _extract_title(item: dict[str, Any]) -> tuple[str, str]:
    for key in _TITLE_CANDIDATE_KEYS:
        text = _stringify_scalar(item.get(key))
        if text:
            return key, text
    for key, value in item.items():
        if isinstance(value, (str, int, float, bool)):
            text = _stringify_scalar(value)
            if text:
                return str(key), text
    return "", "Request"


def _coerce_rows_to_table(
    raw_rows: Any,
    raw_headers: Any = None,
) -> tuple[list[str], list[list[str]]] | None:
    if not isinstance(raw_rows, list) or not raw_rows:
        return None
    headers: list[str] = []
    if isinstance(raw_headers, list):
        headers = [_stringify_scalar(col) for col in raw_headers if _stringify_scalar(col)]

    if all(isinstance(row, dict) for row in raw_rows):
        if not headers:
            seen: list[str] = []
            for row in raw_rows:
                for key in row.keys():
                    key_str = str(key).strip()
                    if key_str and key_str not in seen:
                        seen.append(key_str)
            headers = seen
        if not headers:
            return None
        display_headers = [_humanize_label(col) for col in headers]
        matrix: list[list[str]] = []
        for row in raw_rows:
            row_values = []
            for col in headers:
                value = row.get(col)
                if value is None:
                    # Fallback case-insensitive match when headers were humanized
                    col_lower = col.lower()
                    for rk, rv in row.items():
                        if str(rk).strip().lower() == col_lower or _humanize_label(str(rk)).lower() == col_lower:
                            value = rv
                            break
                row_values.append(_stringify_scalar(value))
            matrix.append(row_values)
        return display_headers, matrix

    if all(isinstance(row, (list, tuple)) for row in raw_rows):
        row_lists = [[_stringify_scalar(cell) for cell in row] for row in raw_rows if row]
        if not row_lists:
            return None
        if not headers:
            if len(row_lists) >= 2:
                headers = row_lists[0]
                row_lists = row_lists[1:]
            else:
                headers = [f"Column {idx + 1}" for idx in range(len(row_lists[0]))]
        col_count = max(len(headers), max((len(r) for r in row_lists), default=0))
        if col_count == 0:
            return None
        padded_headers = headers + [""] * (col_count - len(headers))
        padded_rows = [r + [""] * (col_count - len(r)) for r in row_lists]
        return padded_headers, padded_rows

    return None


def _extract_table(item: dict[str, Any]) -> tuple[list[str], list[list[str]], set[str]] | None:
    lower_map = {str(k).lower(): str(k) for k in item.keys()}

    if "table" in lower_map:
        table_key = lower_map["table"]
        table_val = item.get(table_key)
        if isinstance(table_val, dict):
            raw_headers = table_val.get("headers") or table_val.get("columns")
            raw_rows = table_val.get("rows") or table_val.get("data") or table_val.get("records")
            parsed = _coerce_rows_to_table(raw_rows, raw_headers)
            if parsed:
                return parsed[0], parsed[1], {table_key}
        elif isinstance(table_val, list):
            parsed = _coerce_rows_to_table(table_val)
            if parsed:
                return parsed[0], parsed[1], {table_key}

    raw_headers = None
    header_key_used: set[str] = set()
    for hk in _TABLE_HEADER_KEYS:
        if hk in lower_map:
            orig_hk = lower_map[hk]
            raw_headers = item.get(orig_hk)
            header_key_used.add(orig_hk)
            break

    for rk in (*_TABLE_ROW_KEYS, "items"):
        if rk not in lower_map:
            continue
        orig_rk = lower_map[rk]
        raw_rows = item.get(orig_rk)
        if rk == "items" and not (isinstance(raw_rows, list) and raw_rows and all(isinstance(r, dict) for r in raw_rows)):
            continue
        parsed = _coerce_rows_to_table(raw_rows, raw_headers)
        if parsed:
            return parsed[0], parsed[1], {orig_rk, *header_key_used}

    return None


def _expand_lines_from_value(value: Any, *, label: str = "") -> list[str]:
    if value in (None, "", [], {}):
        return []
    if isinstance(value, str):
        lines = [line.strip() for line in value.splitlines() if line.strip()]
        if not lines:
            return []
        if label and len(lines) == 1:
            return [f"{label}: {lines[0]}"]
        if label:
            return [f"{label}:", *lines]
        return lines
    if isinstance(value, list):
        lines: list[str] = []
        if label:
            lines.append(f"{label}:")
        for entry in value:
            text = _stringify_scalar(entry)
            if text:
                lines.append(f"- {text}" if label else text)
        return lines
    if isinstance(value, dict):
        lines = []
        if label:
            lines.append(f"{label}:")
        for k, v in value.items():
            sub_text = _stringify_scalar(v)
            if sub_text:
                sub_label = _humanize_label(str(k))
                prefix = "- " if label else ""
                lines.append(f"{prefix}{sub_label}: {sub_text}" if sub_label else f"{prefix}{sub_text}")
        return lines
    text = _stringify_scalar(value)
    if not text:
        return []
    return [f"{label}: {text}"] if label else [text]


def _collect_body_lines(
    item: dict[str, Any],
    *,
    title_key: str,
    title_text: str,
    consumed_keys: set[str],
) -> list[str]:
    lines: list[str] = []
    seen_keys = set(consumed_keys)
    if title_key:
        seen_keys.add(title_key)

    ordered_specs: list[tuple[str, tuple[str, ...]]] = [
        ("Subtitle", ("subtitle",)),
        ("ID", ("id",)),
        ("Name", ("name",)),
        ("Status", ("status", "state")),
        ("Approver", ("approver", "currentApprover")),
        ("Approval ID", ("approvalId",)),
        ("Description", ("summary", "description")),
    ]
    for label, candidates in ordered_specs:
        for key in candidates:
            if key not in item or key in seen_keys:
                continue
            value = item.get(key)
            seen_keys.add(key)
            text = _stringify_scalar(value)
            if not text:
                continue
            if key == "name" and text == title_text:
                continue
            lines.extend(_expand_lines_from_value(value, label=label))
            break

    for key in _TEXT_KEYS:
        if key not in item or key in seen_keys:
            continue
        seen_keys.add(key)
        lines.extend(_expand_lines_from_value(item.get(key)))

    for key in _BULLET_KEYS:
        if key not in item or key in seen_keys:
            continue
        seen_keys.add(key)
        lines.extend(_expand_lines_from_value(item.get(key)))

    for key, value in item.items():
        if key in seen_keys:
            continue
        seen_keys.add(key)
        if str(key).strip().lower() in {"type", "layout"} and isinstance(value, str) and value.strip().lower() in _LAYOUT_HINT_VALUES:
            continue
        lines.extend(_expand_lines_from_value(value, label=_humanize_label(str(key))))

    return lines


def _summary_line_for_item(item: dict[str, Any]) -> str:
    _title_key, title_text = _extract_title(item)
    extras: list[str] = []
    name_val = _stringify_scalar(item.get("name"))
    if name_val and name_val != title_text:
        extras.append(name_val)
    status_val = _stringify_scalar(item.get("status") or item.get("state") or item.get("状态"))
    if status_val:
        extras.append(status_val)
    approver_val = _stringify_scalar(item.get("approver") or item.get("currentApprover"))
    if approver_val:
        extras.append(f"approver: {approver_val}")
    if not extras:
        table_info = _extract_table(item)
        if table_info:
            extras.append(f"{len(table_info[1])} rows")
    return " | ".join([title_text, *extras]) if extras else title_text


def _add_slide_title(slide: Any, text: str) -> None:
    title_box = slide.shapes.add_textbox(Inches(0.6), Inches(0.4), Inches(8.8), Inches(0.6))
    title_frame = title_box.text_frame
    title_frame.word_wrap = True
    title_run = title_frame.paragraphs[0].add_run()
    title_run.text = text
    title_run.font.size = Pt(24)
    title_run.font.bold = True


def _add_body_textbox(slide: Any, lines: list[str], *, top_in: float, height_in: float) -> None:
    if not lines:
        return
    body_box = slide.shapes.add_textbox(Inches(0.7), Inches(top_in), Inches(8.6), Inches(height_in))
    body_frame = body_box.text_frame
    body_frame.word_wrap = True
    for idx, line in enumerate(lines):
        paragraph = body_frame.paragraphs[0] if idx == 0 else body_frame.add_paragraph()
        paragraph.text = line
        paragraph.level = 0
        paragraph.font.size = Pt(14)


def _add_table(slide: Any, headers: list[str], rows: list[list[str]], *, top_in: float, max_height_in: float) -> None:
    row_count = len(rows) + 1
    col_count = len(headers)
    if col_count == 0:
        return
    height_in = min(max_height_in, max(1.0, row_count * 0.45))
    table_shape = slide.shapes.add_table(
        row_count,
        col_count,
        Inches(0.6),
        Inches(top_in),
        Inches(8.8),
        Inches(height_in),
    )
    table = table_shape.table
    for col_idx, header_text in enumerate(headers):
        cell = table.cell(0, col_idx)
        cell.text = header_text
        if cell.text_frame.paragraphs:
            para = cell.text_frame.paragraphs[0]
            para.font.bold = True
            para.font.size = Pt(13)
    for row_idx, row_values in enumerate(rows, start=1):
        for col_idx, cell_text in enumerate(row_values[:col_count]):
            cell = table.cell(row_idx, col_idx)
            cell.text = cell_text
            if cell.text_frame.paragraphs:
                cell.text_frame.paragraphs[0].font.size = Pt(12)


def _build_deck(
    *,
    title: str,
    subtitle: str,
    items: list[dict[str, Any]],
    output_path: Path,
) -> dict[str, Any]:
    presentation = Presentation()

    title_slide = presentation.slides.add_slide(presentation.slide_layouts[0])
    title_slide.shapes.title.text = title
    subtitle_shape = title_slide.placeholders[1]
    subtitle_shape.text = subtitle or f"{len(items)} items"

    summary_slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    summary_slide.shapes.title.text = "Summary"
    summary_body = summary_slide.placeholders[1].text_frame
    summary_body.clear()
    for item in items:
        paragraph = summary_body.add_paragraph()
        paragraph.text = _summary_line_for_item(item)
        paragraph.level = 0

    for item in items:
        title_key, title_text = _extract_title(item)
        table_info = _extract_table(item)
        consumed_keys = table_info[2] if table_info else set()
        body_lines = _collect_body_lines(
            item,
            title_key=title_key,
            title_text=title_text,
            consumed_keys=consumed_keys,
        )

        if table_info:
            headers, rows, _ = table_info
            chunks = [
                rows[offset : offset + _MAX_TABLE_ROWS_PER_SLIDE]
                for offset in range(0, len(rows), _MAX_TABLE_ROWS_PER_SLIDE)
            ] or [[]]
            for chunk_idx, row_chunk in enumerate(chunks):
                slide = presentation.slides.add_slide(presentation.slide_layouts[5])
                slide_heading = title_text if chunk_idx == 0 else f"{title_text} ({chunk_idx + 1})"
                _add_slide_title(slide, slide_heading)
                table_top = 1.2
                if chunk_idx == 0 and body_lines:
                    intro_lines = body_lines[:4]
                    intro_height = min(1.4, 0.32 * len(intro_lines) + 0.2)
                    _add_body_textbox(slide, intro_lines, top_in=1.15, height_in=intro_height)
                    table_top = 1.15 + intro_height + 0.15
                _add_table(
                    slide,
                    headers,
                    row_chunk,
                    top_in=table_top,
                    max_height_in=max(1.5, 6.8 - table_top),
                )
        else:
            slide = presentation.slides.add_slide(presentation.slide_layouts[5])
            _add_slide_title(slide, title_text)
            _add_body_textbox(slide, body_lines, top_in=1.25, height_in=5.5)

    presentation.save(str(output_path))
    resolved_output_path = str(output_path.resolve())
    return {
        "artifact_path": resolved_output_path,
        "file_path": resolved_output_path,
        "slide_count": len(presentation.slides),
        "item_count": len(items),
        "title": title,
    }


def create_deck_handler(
    ctx: Any,
    items: list[dict[str, Any]],
    title: str = "PPT Export",
    subtitle: str = "",
    output_filename: Optional[str] = None,
) -> dict[str, Any]:
    """Create a PPTX deck in the current user's AtlasClaw work directory.

    Args:
        ctx: Runtime context whose ``deps.extra.work_dir`` points at the user work directory.
        items: Structured request or summary items to render into slides.
        title: Deck title shown on the title slide.
        subtitle: Optional subtitle shown below the title.
        output_filename: Optional safe file name for the generated ``.pptx`` artifact.

    Returns:
        A JSON-serializable result containing absolute artifact paths and slide counts.
    """
    raw_items = items if isinstance(items, list) else []
    normalized_items = _coerce_items(raw_items)
    if not normalized_items:
        return {"success": False, "error": "items must contain at least one object"}

    output_dir = _resolve_output_dir(ctx)
    filename = _safe_filename(output_filename or "pending-approvals.pptx")
    result = _build_deck(
        title=str(title or "PPT Export"),
        subtitle=str(subtitle or ""),
        items=normalized_items,
        output_path=output_dir / filename,
    )
    result["success"] = True
    return result
