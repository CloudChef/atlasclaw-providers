#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local spreadsheet (.xlsx / .xlsm) desensitization preserving lab audit whitelist columns."""
from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any, Callable

from desensitize_core import (
    DesensitizationPolicy,
    LABEL_SEPARATORS,
    load_policy,
    redact_direct_pii_in_text,
    scan_residual_risks,
    sha256_file,
)
from desensitize_visual import desensitize_image


def _norm_header(value: Any) -> str:
    return LABEL_SEPARATORS.sub("", str(value or "")).casefold()


def _is_whitelist_header(text: str, policy: DesensitizationPolicy) -> bool:
    norm = _norm_header(text)
    if not norm:
        return False
    if any(_norm_header(kw) in norm for kw in policy.exclude_keywords):
        return True
    return any(_norm_header(h) == norm or _norm_header(h) in norm for h in policy.spreadsheet_whitelist_headers)


def _is_sensitive_header(text: str, policy: DesensitizationPolicy) -> bool:
    if _is_whitelist_header(text, policy):
        return False
    norm = _norm_header(text)
    if not norm:
        return False
    return any(_norm_header(h) == norm or (_norm_header(h) in norm and len(_norm_header(h)) >= 2)
               for h in policy.spreadsheet_sensitive_headers)


def _is_sensitive_form_label(text: str, policy: DesensitizationPolicy) -> bool:
    base = str(text or "").split(":", 1)[0].split("：", 1)[0].strip()
    if not base or _is_whitelist_header(base, policy):
        return False
    norm = _norm_header(base)
    if not norm:
        return False
    return any(_norm_header(lbl) == norm for lbl in policy.sensitive_labels)


def desensitize_spreadsheet(
    input_path: Path,
    output_path: Path,
    *,
    policy: DesensitizationPolicy | None = None,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    enable_ocr_images: bool = True,
    ocr_model_dir: str | Path | None = None,
    ocr_cache_dir: Path | None = None,
    image_output_dir: Path | None = None,
    ocr_runner: Callable[[Any], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Desensitize an Excel workbook (.xlsx/.xlsm) in-place onto `output_path`."""
    import openpyxl

    pol = policy or load_policy("lab-audit-report", custom_terms=custom_terms)
    source_sha = sha256_file(input_path)
    wb = openpyxl.load_workbook(str(input_path))
    rep = pol.replacement_token

    diff_preview: list[dict[str, Any]] = []
    residual_warnings: list[dict[str, Any]] = []
    extracted_images: list[dict[str, Any]] = []
    stats: dict[str, Any] = {
        "file": str(input_path),
        "output": str(output_path),
        "type": "spreadsheet",
        "sheets": len(wb.sheetnames),
        "redacted_columns": 0,
        "redacted_cells": 0,
        "redacted_form_pairs": 0,
        "redacted_inline_pii": 0,
        "embedded_images": 0,
        "metadata_cleared": False,
    }

    for ws in wb.worksheets:
        max_row = ws.max_row or 0
        max_col = ws.max_column or 0
        if max_row == 0 or max_col == 0:
            continue

        # 1. Detect header row (first 5 rows) and sensitive columns
        sensitive_cols: dict[int, str] = {}
        header_row_idx = 0
        for r_idx in range(1, min(6, max_row + 1)):
            row_vals = [ws.cell(r_idx, c).value for c in range(1, max_col + 1)]
            matched_in_row: dict[int, str] = {}
            non_empty = sum(1 for v in row_vals if v is not None and str(v).strip())
            if non_empty < 2:
                continue
            for c_idx, val in enumerate(row_vals, 1):
                if val is not None and _is_sensitive_header(str(val), pol):
                    matched_in_row[c_idx] = str(val).strip()
            if matched_in_row:
                header_row_idx = r_idx
                sensitive_cols = matched_in_row
                stats["redacted_columns"] += len(sensitive_cols)
                break

        sheet_remaining_lines: list[str] = []
        for r_idx in range(1, max_row + 1):
            for c_idx in range(1, max_col + 1):
                cell = ws.cell(r_idx, c_idx)
                # Strip comment author
                if cell.comment is not None:
                    cell.comment.author = ""
                val = cell.value
                if val is None:
                    continue
                if isinstance(val, (int, float, bool)):
                    continue
                text = str(val)
                if not text.strip() or text.strip() in {"N/A", rep, "/"}:
                    continue

                # Case A: Under a sensitive header column
                if header_row_idx and r_idx > header_row_idx and c_idx in sensitive_cols:
                    cell.value = rep
                    stats["redacted_cells"] += 1
                    if len(diff_preview) < 80:
                        diff_preview.append({
                            "sheet": ws.title,
                            "cell": cell.coordinate,
                            "field": sensitive_cols[c_idx],
                            "before": text.strip()[:120],
                            "reason": f"敏感列「{sensitive_cols[c_idx]}」",
                            "before_len": len(text),
                            "after": rep,
                        })
                    continue

                # Case B: Form-style label cell -> redact right neighbor cell
                if c_idx < max_col and _is_sensitive_form_label(text, pol):
                    right_cell = ws.cell(r_idx, c_idx + 1)
                    rv = right_cell.value
                    if rv is not None and str(rv).strip() not in {"", "N/A", rep, "/"}:
                        if not _is_sensitive_form_label(str(rv), pol) and not _is_whitelist_header(str(rv), pol):
                            right_cell.value = rep
                            stats["redacted_form_pairs"] += 1
                            stats["redacted_cells"] += 1
                            if len(diff_preview) < 80:
                                diff_preview.append({
                                    "sheet": ws.title,
                                    "cell": right_cell.coordinate,
                                    "field": text.strip()[:30],
                                    "before": str(rv).strip()[:120],
                                    "reason": f"敏感表单字段「{text.strip()[:20]}」",
                                    "before_len": len(str(rv)),
                                    "after": rep,
                                })

                # Case C: Inline key:value inside cell or direct PII / custom terms
                new_text = text
                changed = False
                if ":" in text or "：" in text:
                    left, right = re.split(r"[:：]", text, maxsplit=1)
                    if _is_sensitive_form_label(left, pol) and right.strip() not in {"", "N/A", rep, "/"}:
                        sep = "：" if "：" in text else ":"
                        new_text = f"{left}{sep} {rep}"
                        changed = True
                redacted_text, pii_hits = redact_direct_pii_in_text(new_text, pol, replacement=rep)
                if pii_hits > 0:
                    new_text = redacted_text
                    stats["redacted_inline_pii"] += pii_hits
                    changed = True

                if changed and new_text != text:
                    cell.value = new_text
                    stats["redacted_cells"] += 1
                    if len(diff_preview) < 80:
                        diff_preview.append({
                            "sheet": ws.title,
                            "cell": cell.coordinate,
                            "before": text.strip()[:120],
                            "reason": "命中直接敏感信息/自定义词",
                            "before_len": len(text),
                            "after": new_text[:80],
                        })
                else:
                    sheet_remaining_lines.append(text)

        if sheet_remaining_lines:
            residual_warnings.extend(
                scan_residual_risks(
                    "\n".join(sheet_remaining_lines),
                    pol,
                    location=f"工作表 {ws.title}",
                    max_warnings=20,
                )
            )

        # Extract embedded images from worksheet (if openpyxl exposes _images)
        ws_images = getattr(ws, "_images", None) or []
        if ws_images and image_output_dir is not None:
            image_output_dir.mkdir(parents=True, exist_ok=True)
            for img_idx, xl_img in enumerate(ws_images, 1):
                try:
                    raw_bytes = xl_img._data() if callable(getattr(xl_img, "_data", None)) else None
                except Exception:
                    raw_bytes = None
                if not raw_bytes:
                    continue
                raw_path = image_output_dir / f"{ws.title}_img_{img_idx:02d}_orig.png"
                des_path = image_output_dir / f"{ws.title}_img_{img_idx:02d}_desens.png"
                raw_path.write_bytes(raw_bytes)
                img_res = desensitize_image(
                    raw_path,
                    des_path,
                    policy=pol,
                    enable_ocr=enable_ocr_images,
                    ocr_model_dir=ocr_model_dir,
                    ocr_cache_dir=ocr_cache_dir,
                    ocr_runner=ocr_runner,
                )
                # Replace embedded image bytes inside workbook with desensitized image bytes
                try:
                    xl_img.ref = io.BytesIO(des_path.read_bytes())
                except Exception:
                    pass
                stats["embedded_images"] += 1
                extracted_images.append({
                    "sheet": ws.title,
                    "original_path": str(raw_path),
                    "desensitized_path": str(des_path),
                    **img_res,
                })

    # Clear workbook metadata
    props = wb.properties
    for attr in ("creator", "lastModifiedBy", "title", "subject", "keywords", "description", "category"):
        try:
            setattr(props, attr, "")
        except Exception:
            pass
    stats["metadata_cleared"] = True

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    wb.close()

    stats["source_sha256"] = source_sha
    stats["desensitized_sha256"] = sha256_file(output_path)
    stats["diff_preview"] = diff_preview
    stats["extracted_images"] = extracted_images
    stats["residual_warnings"] = residual_warnings[:50]
    return stats
