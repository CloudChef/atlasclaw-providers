#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified multi-format local desensitization runner & bundle builder (CLI + Python SDK)."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

from desensitize_core import (
    DesensitizationPolicy,
    compute_bundle_sha256,
    load_policy,
    sha256_file,
)
from desensitize_report import desensitize_docx, desensitize_pdf
from desensitize_spreadsheet import desensitize_spreadsheet
from desensitize_text import desensitize_text_file
from desensitize_visual import desensitize_image

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".json", ".xml", ".csv"}
SPREADSHEET_EXTENSIONS = {".xlsx", ".xlsm"}
LEGACY_WORD_EXTENSIONS = {".doc", ".wps"}
LEGACY_SPREADSHEET_EXTENSIONS = {".xls", ".et"}


def _load_office_converter():
    audit_scripts = Path(__file__).resolve().parents[2] / "audit-report" / "scripts"
    if str(audit_scripts) not in sys.path:
        sys.path.insert(0, str(audit_scripts))
    from extract_report import ensure_docx_file, ensure_xlsx_file
    return ensure_docx_file, ensure_xlsx_file


def desensitize_file(
    input_path: str | Path,
    output_dir: str | Path,
    *,
    profile: str = "lab-audit-report",
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    enable_ocr: bool = True,
    ocr_model_dir: str | Path | None = None,
    ocr_cache_dir: str | Path | None = None,
    disabled_box_ids: set[str] | None = None,
    manual_boxes: list[dict[str, Any]] | None = None,
    pdf_tables: bool = True,
    ocr_runner: Callable[[Any], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Desensitize a single file of any supported format into `output_dir`."""
    src = Path(input_path).resolve()
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not src.is_file():
        raise FileNotFoundError(f"Input file not found: {src}")

    pol: DesensitizationPolicy = load_policy(profile, custom_terms=custom_terms)
    ext = src.suffix.lower()
    out_file = out_dir / f"desensitized{ext}"
    cache_path = Path(ocr_cache_dir).resolve() if ocr_cache_dir else (out_dir / ".ocr-cache")

    if ext == ".pdf":
        stats = desensitize_pdf(
            src,
            out_file,
            tables=pdf_tables,
            clear_metadata=True,
            custom_terms=pol.custom_terms,
            manual_boxes=manual_boxes,
            enable_ocr=enable_ocr,
            ocr_model_dir=ocr_model_dir,
            ocr_cache_dir=cache_path,
            ocr_disabled_boxes=disabled_box_ids,
            ocr_runner=ocr_runner,
            policy=pol,
            scan_residual=True,
        )
        stats["source_sha256"] = sha256_file(src)
        stats["desensitized_sha256"] = sha256_file(out_file)
        stats["output"] = str(out_file)
    elif ext == ".docx":
        stats = desensitize_docx(
            src,
            out_file,
            custom_terms=pol.custom_terms,
            clear_metadata=True,
        )
        stats["source_sha256"] = sha256_file(src)
        stats["desensitized_sha256"] = sha256_file(out_file)
        stats["output"] = str(out_file)
        stats.setdefault("residual_warnings", [])
    elif ext in LEGACY_WORD_EXTENSIONS:
        ensure_docx_file, _ = _load_office_converter()
        conv_stage = out_dir / ".converted-source"
        converted_docx = ensure_docx_file(src, conv_stage)
        saved_converted = out_dir / "converted_source.docx"
        if converted_docx.resolve() != saved_converted.resolve():
            shutil.copy2(converted_docx, saved_converted)
        shutil.rmtree(conv_stage, ignore_errors=True)
        out_file = out_dir / "desensitized.docx"
        stats = desensitize_docx(
            saved_converted,
            out_file,
            custom_terms=pol.custom_terms,
            clear_metadata=True,
        )
        stats["source_sha256"] = sha256_file(src)
        stats["desensitized_sha256"] = sha256_file(out_file)
        stats["output"] = str(out_file)
        stats["converted_from"] = ext
        stats["converted_source"] = str(saved_converted)
        stats.setdefault("residual_warnings", [])
    elif ext in SPREADSHEET_EXTENSIONS:
        stats = desensitize_spreadsheet(
            src,
            out_file,
            policy=pol,
            enable_ocr_images=enable_ocr,
            ocr_model_dir=ocr_model_dir,
            ocr_cache_dir=cache_path,
            image_output_dir=out_dir / "images",
            ocr_runner=ocr_runner,
        )
    elif ext in LEGACY_SPREADSHEET_EXTENSIONS:
        _, ensure_xlsx_file = _load_office_converter()
        conv_stage = out_dir / ".converted-source"
        converted_xlsx = ensure_xlsx_file(src, conv_stage)
        saved_converted = out_dir / "converted_source.xlsx"
        if converted_xlsx.resolve() != saved_converted.resolve():
            shutil.copy2(converted_xlsx, saved_converted)
        shutil.rmtree(conv_stage, ignore_errors=True)
        out_file = out_dir / "desensitized.xlsx"
        stats = desensitize_spreadsheet(
            saved_converted,
            out_file,
            policy=pol,
            enable_ocr_images=enable_ocr,
            ocr_model_dir=ocr_model_dir,
            ocr_cache_dir=cache_path,
            image_output_dir=out_dir / "images",
            ocr_runner=ocr_runner,
        )
        stats["source_sha256"] = sha256_file(src)
        stats["desensitized_sha256"] = sha256_file(out_file)
        stats["output"] = str(out_file)
        stats["converted_from"] = ext
        stats["converted_source"] = str(saved_converted)
    elif ext in TEXT_EXTENSIONS:
        stats = desensitize_text_file(src, out_file, policy=pol)
    elif ext in IMAGE_EXTENSIONS:
        # Preserve safe PNG/JPEG/WEBP output
        img_ext = ext if ext in {".png", ".jpg", ".jpeg", ".webp"} else ".png"
        out_file = out_dir / f"desensitized{img_ext}"
        stats = desensitize_image(
            src,
            out_file,
            policy=pol,
            enable_ocr=enable_ocr,
            ocr_model_dir=ocr_model_dir,
            ocr_cache_dir=cache_path,
            disabled_box_ids=disabled_box_ids,
            manual_boxes=manual_boxes,
            ocr_runner=ocr_runner,
        )
    else:
        # Unsupported binary format: copy safely with explicit warning so confirmation gate flags it
        shutil.copy2(src, out_file)
        stats = {
            "file": str(src),
            "output": str(out_file),
            "type": "unsupported_binary",
            "source_sha256": sha256_file(src),
            "desensitized_sha256": sha256_file(out_file),
            "residual_warnings": [{
                "category": "unsupported_format",
                "reason": f"暂不支持对 {ext or '未知格式'} 自动脱敏，请下载后人工核验或替换脱敏件",
                "location": src.name,
                "snippet": src.name,
            }],
        }

    stats["profile"] = pol.profile
    stats["policy_version"] = pol.policy_version
    stats["file_name"] = src.name
    return stats


def build_desensitization_bundle(
    entries: list[dict[str, Any]],
    bundle_dir: str | Path,
    *,
    profile: str = "lab-audit-report",
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    enable_ocr: bool = True,
    ocr_model_dir: str | Path | None = None,
    ocr_cache_dir: str | Path | None = None,
    ocr_runner: Callable[[Any], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Desensitize a multi-file audit bundle (report + standards + attachments) and write bundle-manifest.json.

    Each entry in `entries` has:
      - `item_id`: unique id
      - `category`: `"report" | "standard" | "attachment"`
      - `path`: source file path (or pre-desensitized path if `pre_desensitized=True`)
      - `file_name`: display file name
      - optional `pre_desensitized`: bool (for zero-wait reuse of pre-desensitized shared standards!)
      - optional `pre_desensitized_meta`: dict (cached stats/warnings from library pre-desensitization)
      - optional `excluded`: bool
      - optional `manual_boxes`: list[dict]
      - optional `disabled_box_ids`: list[str]
    """
    bdir = Path(bundle_dir).resolve()
    bdir.mkdir(parents=True, exist_ok=True)
    pol = load_policy(profile, custom_terms=custom_terms)
    cache_path = Path(ocr_cache_dir).resolve() if ocr_cache_dir else (bdir / ".ocr-cache")

    manifest_items: list[dict[str, Any]] = []
    all_sig_presence: list[dict[str, Any]] = []

    for entry in entries:
        item_id = str(entry["item_id"])
        category = str(entry.get("category") or "attachment")
        file_name = str(entry.get("file_name") or Path(entry["path"]).name)
        src = Path(entry["path"]).resolve()
        excluded = bool(entry.get("excluded", False))
        item_dir = bdir / category / item_id
        item_dir.mkdir(parents=True, exist_ok=True)

        if entry.get("pre_desensitized") and src.is_file() and not pol.custom_terms and not entry.get("manual_boxes"):
            # Zero-wait reuse of pre-desensitized shared library standard!
            dest = item_dir / f"desensitized{src.suffix.lower()}"
            shutil.copy2(src, dest)
            cached_meta = dict(entry.get("pre_desensitized_meta") or {})
            des_sha = sha256_file(dest)
            manifest_items.append({
                "item_id": item_id,
                "category": category,
                "file_name": file_name,
                "source_path": str(entry.get("original_path") or src),
                "desensitized_path": str(dest),
                "source_sha256": str(cached_meta.get("source_sha256") or ""),
                "desensitized_sha256": des_sha,
                "reused_pre_desensitized": True,
                "excluded": excluded,
                "reviewed": False,
                "stats": cached_meta.get("stats") or {},
                "residual_warnings": list(cached_meta.get("residual_warnings") or []),
                "ocr_boxes": list(cached_meta.get("ocr_boxes") or []),
                "ocr_status": str(cached_meta.get("ocr_status") or "reused"),
            })
            continue

        result = desensitize_file(
            src,
            item_dir,
            profile=pol.profile,
            custom_terms=pol.custom_terms,
            enable_ocr=enable_ocr,
            ocr_model_dir=ocr_model_dir,
            ocr_cache_dir=cache_path,
            disabled_box_ids=set(entry.get("disabled_box_ids") or ()),
            manual_boxes=entry.get("manual_boxes"),
            ocr_runner=ocr_runner,
        )
        if result.get("signature_presence"):
            all_sig_presence.extend(result["signature_presence"])
        manifest_items.append({
            "item_id": item_id,
            "category": category,
            "file_name": file_name,
            "source_path": str(src),
            "desensitized_path": result["output"],
            "source_sha256": result["source_sha256"],
            "desensitized_sha256": result["desensitized_sha256"],
            "reused_pre_desensitized": False,
            "excluded": excluded,
            "reviewed": False,
            "stats": {
                k: v for k, v in result.items()
                if k not in {"file", "output", "residual_warnings", "ocr_boxes", "boxes", "diff_preview", "extracted_images", "signature_presence"}
            },
            "residual_warnings": list(result.get("residual_warnings") or []),
            "ocr_boxes": list(result.get("ocr_boxes") or result.get("boxes") or []),
            "ocr_status": str(result.get("ocr_status") or "not_applicable"),
            "diff_preview": list(result.get("diff_preview") or []),
            "extracted_images": list(result.get("extracted_images") or []),
        })

    bundle_sha = compute_bundle_sha256(manifest_items)
    bundle = {
        "schema_version": 1,
        "policy_version": pol.policy_version,
        "profile": pol.profile,
        "custom_terms": list(pol.custom_terms),
        "bundle_sha256": bundle_sha,
        "items": manifest_items,
        "signature_presence": all_sig_presence,
        "total_residual_warnings": sum(len(i["residual_warnings"]) for i in manifest_items if not i["excluded"]),
    }
    (bdir / "bundle-manifest.json").write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    if all_sig_presence:
        (bdir / "signature-presence.json").write_text(
            json.dumps(all_sig_presence, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return bundle


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Standalone document-desensitize CLI (PDF/DOCX/XLSX/TXT/Images).")
    parser.add_argument("input", help="Input file path")
    parser.add_argument("--out", required=True, help="Output directory for desensitized artifact & manifest")
    parser.add_argument("--profile", default="lab-audit-report", choices=("lab-audit-report", "general-document"))
    parser.add_argument("--custom-terms", default="", help="Comma/newline separated custom sensitive terms")
    parser.add_argument("--ocr", action="store_true", help="Enable offline L2 OCR visual desensitization")
    parser.add_argument("--ocr-model-dir", default="", help="Optional offline PP-OCRv4 ONNX model directory")
    args = parser.parse_args()

    res = desensitize_file(
        args.input,
        args.out,
        profile=args.profile,
        custom_terms=args.custom_terms,
        enable_ocr=args.ocr,
        ocr_model_dir=args.ocr_model_dir or None,
    )
    out_manifest = Path(args.out) / "desensitization-result.json"
    out_manifest.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "output": res["output"],
        "desensitized_sha256": res["desensitized_sha256"],
        "ocr_status": res.get("ocr_status"),
        "residual_warnings": len(res.get("residual_warnings") or []),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
