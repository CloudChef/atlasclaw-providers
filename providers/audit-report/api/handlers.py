# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""HTTP handlers for the audit-report provider extension."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import html
import json
import math
import mimetypes
import os
import re
import shutil
import sys
import threading
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi.responses import Response

_API_DIR = Path(__file__).resolve().parent
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

import importlib
import bg_executors as _bg_executors_mod
import audit_service as _audit_service_mod
import admin_audit_service
import desensitization_service
from errors import ProviderError
from report_no import extract_report_no
import report_page_links as _report_page_links_mod
import standards_service
from storage import report_data_dir, resolve_owned_document_dir
import store as _store_mod


def _hot_reload_sibling_if_stale(
    mod: Any,
    *,
    preserve_dicts: tuple[str, ...] = (),
    preserve_sets: tuple[str, ...] = (),
) -> Any:
    """Reload sibling API modules when handlers.py is hot-synced without a process restart."""
    mod_file = getattr(mod, "__file__", None)
    if not mod_file:
        return mod
    try:
        resolved = Path(mod_file).resolve()
        if resolved.parent != _API_DIR or not resolved.is_file():
            return mod
        disk_mtime = resolved.stat().st_mtime_ns
    except OSError:
        return mod
    if getattr(mod, "_LOADED_MTIME_NS", None) == disk_mtime:
        return mod
    saved_dicts = {
        k: dict(getattr(mod, k))
        for k in preserve_dicts
        if isinstance(getattr(mod, k, None), dict)
    }
    saved_sets = {
        k: set(getattr(mod, k))
        for k in preserve_sets
        if isinstance(getattr(mod, k, None), set)
    }
    reloaded = importlib.reload(mod)
    for k, val in saved_dicts.items():
        target = getattr(reloaded, k, None)
        if isinstance(target, dict):
            target.update(val)
    for k, val in saved_sets.items():
        target = getattr(reloaded, k, None)
        if isinstance(target, set):
            target.update(val)
    setattr(reloaded, "_LOADED_MTIME_NS", disk_mtime)
    return reloaded


_bg_executors_mod = _hot_reload_sibling_if_stale(_bg_executors_mod)
_store_mod = _hot_reload_sibling_if_stale(_store_mod)
HostDocumentRepository = _store_mod.HostDocumentRepository
_report_page_links_mod = _hot_reload_sibling_if_stale(_report_page_links_mod)
link_report_pages = _report_page_links_mod.link_report_pages
standards_service = _hot_reload_sibling_if_stale(standards_service)
_audit_service_mod = _hot_reload_sibling_if_stale(_audit_service_mod, preserve_dicts=("_TASKS",))
admin_audit_service = _hot_reload_sibling_if_stale(admin_audit_service)
desensitization_service = _hot_reload_sibling_if_stale(
    desensitization_service,
    preserve_dicts=("_PREPARE_TASKS",),
    preserve_sets=("_BACKFILL_TASKS", "_PREWARM_TASKS", "_PREWARM_INFLIGHT_DOCS"),
)

from audit_service import (  # noqa: E402
    _llm_report_metadata, _skill_dir, is_document_audit_active, reconcile_document, start_document_audit,
    start_report_regeneration,
)
run_in_bg_desens = _bg_executors_mod.run_in_bg_desens
run_in_bg_preview = _bg_executors_mod.run_in_bg_preview

UPLOAD_CHUNK_BYTES = 1024 * 1024
MAX_UPLOAD_FILE_BYTES = max(16 * 1024 * 1024, int(os.environ.get("ATLASCLAW_MAX_UPLOAD_MB", "256")) * 1024 * 1024)
_LOCATE_PAGES_TIMEOUT_SECONDS = 120.0
ALLOWED_EXTENSIONS = frozenset(standards_service.SUPPORTED_SUFFIXES)
REPORT_ALLOWED_EXTENSIONS = frozenset({".pdf", ".docx", ".doc", ".wps"})
REPORT_UNSUPPORTED_MESSAGE = (
    "待审核主文档仅支持 PDF (.pdf)、Word (.docx / .doc) 或 WPS (.wps) 格式"
    "（其他参考资料请在资料页作为补充附件或共享标准上传）。"
)
STATUS_VALUES = frozenset({"pending", "preparing", "awaiting_confirmation", "running", "completed", "failed"})
CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".wps": "application/vnd.ms-works",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    ".xls": "application/vnd.ms-excel",
    ".et": "application/vnd.ms-excel",
}


def _store(context: Any) -> HostDocumentRepository:
    return HostDocumentRepository(context.host)


def _user_id(context: Any) -> str:
    return str(getattr(context, "user_id", "") or getattr(context.host.user, "user_id", "") or "")


def _report_stem_and_timestamp(document: dict[str, Any], report_path: Path) -> tuple[str, str]:
    """Return sanitized source stem and local YYYYMMDD_HHMMSS report timestamp."""
    source_name = str(document.get("file_name") or "report")
    stem = re.sub(r"\.[^.]*$", "", source_name)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", stem).strip(" .") or "report"
    generated = str(document.get("report_generated_at") or "")
    try:
        timestamp_dt = datetime.fromisoformat(generated.replace("Z", "+00:00"))
        if timestamp_dt.tzinfo is None:
            timestamp_dt = timestamp_dt.replace(tzinfo=timezone.utc)
        timestamp = timestamp_dt.astimezone().strftime("%Y%m%d_%H%M%S")
    except ValueError:
        timestamp = datetime.fromtimestamp(report_path.stat().st_mtime).strftime("%Y%m%d_%H%M%S")
    return stem, timestamp


def _report_download_filename(document: dict[str, Any], report_path: Path, output_path: Path) -> str:
    """Build a stable user-facing name from the source name and report file time."""
    stem, timestamp = _report_stem_and_timestamp(document, report_path)
    return f"{stem}_审核报告_{timestamp}{output_path.suffix}"


def _report_preview_title(document: dict[str, Any], report_path: Path) -> str:
    """Build the browser tab title for HTML report previews."""
    stem, timestamp = _report_stem_and_timestamp(document, report_path)
    return f"文件审核_{stem}_{timestamp}"


def _replace_html_title(data: bytes, title: str) -> bytes:
    """Replace or inject the HTML <title> tag for browser preview tabs."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    escaped = html.escape(title, quote=False)
    updated, count = re.subn(
        r"<title\b[^>]*>.*?</title>",
        lambda _m: f"<title>{escaped}</title>",
        text,
        count=1,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if count == 0:
        updated, count = re.subn(
            r"(<head\b[^>]*>)",
            lambda m: f"{m.group(1)}<title>{escaped}</title>",
            text,
            count=1,
            flags=re.IGNORECASE,
        )
    return updated.encode("utf-8") if count else data


def _document_dir(context: Any, document_id: str, document: dict[str, Any] | None = None) -> Path:
    return resolve_owned_document_dir(context.host, document, document_id)


def _attachment_response(record: dict[str, Any]) -> dict[str, Any]:
    """Return an attachment record without exposing its storage path."""
    return {
        "id": str(record.get("id") or ""),
        "file_name": str(record.get("file_name") or ""),
        "size": int(record.get("size") or 0),
        "kind": standards_service.classify_material(str(record.get("file_name") or "")),
        "status": "ready" if Path(str(record.get("file_path") or "")).is_file() else "missing",
    }


def _selection_ids(value: Any, field: str) -> list[str]:
    """Validate and normalize an explicit list of material IDs."""
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ProviderError(f"{field} must be a list of non-empty IDs.", status_code=422, code="invalid_selection")
    normalized = [item.strip() for item in value]
    if len(set(normalized)) != len(normalized):
        raise ProviderError(f"{field} contains duplicate IDs.", status_code=422, code="invalid_selection")
    return normalized


def _replacement_tag_names(value: Any) -> list[str]:
    """Validate and normalize explicit replacement tag names."""
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ProviderError("tag_names must be a list of names.", status_code=422, code="invalid_tags")
    names: list[str] = []
    seen: set[str] = set()
    for item in value:
        name = item.strip()
        if not name:
            raise ProviderError("Tag names cannot be empty.", status_code=422, code="invalid_tags")
        normalized = name.casefold()
        if normalized not in seen:
            seen.add(normalized)
            names.append(name)
    return names


def _query_int(params: Any, name: str, default: int, *, minimum: int = 1, maximum: int = 100) -> int:
    """Parse and bound a pagination parameter with a client error for malformed values."""
    try:
        value = int(params.get(name) or default)
    except (TypeError, ValueError) as exc:
        raise ProviderError(f"{name} must be an integer.", status_code=422, code="invalid_pagination") from exc
    if not minimum <= value <= maximum:
        raise ProviderError(f"{name} is outside the supported range.", status_code=422, code="invalid_pagination")
    return value


def _snapshot_manifest(context: Any, document: dict[str, Any]) -> dict[str, Any] | None:
    """Read a latest attempt manifest and strip all local filesystem paths."""
    attempt_id = str(document.get("snapshot_attempt_id") or "")
    if not attempt_id:
        report_path = Path(str(document.get("report_path") or ""))
        if report_path.name in {"audit-report.pdf", "audit-report.docx"}:
            attempt_id = report_path.parent.name
    if not attempt_id or Path(attempt_id).name != attempt_id:
        return None
    doc_dir = _document_dir(context, str(document["id"]), document)
    manifest_path = doc_dir / "runs" / attempt_id / "library" / "audit-library-snapshot.json"
    try:
        manifest_path = manifest_path.resolve()
        manifest_path.relative_to(doc_dir.resolve())
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    return {
        "materials": [
            {key: item[key] for key in (
                "reference_id", "standard_id", "attachment_id", "source", "filename", "kind", "sha256",
            ) if key in item}
            for item in payload.get("materials", []) if isinstance(item, dict)
        ],
        "rules": {
            key: value for key, value in (payload.get("rules") or {}).items()
            if key != "rules_dir"
        } if isinstance(payload.get("rules"), dict) else {},
    }


async def _audit_attachment_dto(
    context: Any,
    document: dict[str, Any],
    snapshot: dict[str, Any] | None,
    *,
    prefetched_records: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    """Return only supplementary attachments used by this audit or selected while pending."""
    if str(document.get("status") or "pending") in {"running", "completed", "failed"}:
        if snapshot is None:
            return []
        result: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in snapshot["materials"]:
            attachment_id = str(item.get("attachment_id") or "")
            if item.get("source") != "report_attachment" or not attachment_id or attachment_id in seen:
                continue
            seen.add(attachment_id)
            result.append({"id": attachment_id, "file_name": str(item.get("filename") or "")})
        return result

    if document.get("material_configured") and not document.get("attachment_ids"):
        return []
    records = (
        prefetched_records
        if prefetched_records is not None
        else await _store(context).list_attachments(str(document["id"]), _user_id(context))
    )
    records_by_id = {str(item["id"]): item for item in records}
    if document.get("material_configured"):
        selected_ids = [str(ident) for ident in document.get("attachment_ids", [])]
    else:
        selected_ids = [str(item["id"]) for item in records]
    return [
        {"id": ident, "file_name": str(records_by_id[ident].get("file_name") or "")}
        for ident in selected_ids if ident in records_by_id
    ]


def _validate_upload(path: Path, name: str) -> str:
    extension = Path(name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise ProviderError(
            "This file type is not supported.",
            status_code=422,
            code="unsupported_file",
        )
    try:
        validated_extension = standards_service.validate_upload(path, name)
    except (OSError, ValueError) as exc:
        raise ProviderError(
            "The uploaded file is empty, malformed, or does not match its extension.",
            status_code=422,
            code="invalid_document",
        ) from exc
    if validated_extension != extension:
        raise ProviderError("The uploaded file extension is invalid.", status_code=422, code="invalid_document")
    return extension


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file_obj:
        for chunk in iter(lambda: file_obj.read(UPLOAD_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _probe_document(path: Path, extension: str) -> dict[str, Any]:
    if extension == ".pdf":
        try:
            import pypdf

            reader = pypdf.PdfReader(str(path))
            pages = len(reader.pages)
            text = "\n".join(
                reader.pages[index].extract_text() or "" for index in range(min(3, pages))
            )
            return {"pages": pages, "text": text}
        except Exception:  # noqa: BLE001 - probe is best effort
            return {"pages": None, "text": ""}
    if extension not in {".docx", ".doc", ".wps"}:
        return {"pages": None, "text": ""}
    if extension in {".doc", ".wps"} and not zipfile.is_zipfile(path):
        return {"pages": None, "text": ""}
    try:
        import docx

        document = docx.Document(str(path))
        chunks: list[str] = []
        for section in document.sections[:3]:
            header = getattr(section, "header", None)
            if header is not None:
                chunks.extend(p.text.strip() for p in header.paragraphs if p.text.strip())
                for tbl in header.tables[:3]:
                    for row in tbl.rows[:6]:
                        chunks.extend(cell.text.strip() for cell in row.cells if cell.text.strip())
        chunks.extend(item.text.strip() for item in document.paragraphs[:120] if item.text.strip())
        for tbl in document.tables[:5]:
            for row in tbl.rows[:20]:
                chunks.extend(cell.text.strip() for cell in row.cells if cell.text.strip())
        return {"pages": None, "text": "\n".join(chunks)}
    except Exception:  # noqa: BLE001 - probe is best effort
        return {"pages": None, "text": ""}


def _actions(document: dict[str, Any]) -> list[str]:
    status = document.get("status")
    if status == "pending":
        actions = ["start_audit", "delete"]
    elif status == "preparing":
        actions = ["view_desensitization"]
    elif status == "awaiting_confirmation":
        actions = ["confirm_desensitization", "cancel_desensitization", "delete"]
    elif status == "running":
        actions = ["view_progress"]
    elif status == "completed":
        actions = ["view_result", "reaudit", "delete"]
        if str(document.get("report_format") or Path(str(document.get("report_path") or "")).suffix.lstrip(".")).lower() == "docx":
            actions.insert(1, "download_report")
        elif document.get("can_regenerate_word"):
            actions.insert(1, "generate_word")
    elif status == "failed":
        actions = ["retry" if document.get("has_frozen_snapshot") else "start_audit", "delete"]
    else:
        actions = []
    if document.get("desensitized_path"):
        actions.append("preview_desensitized")
    if document.get("has_confirmation_receipt"):
        actions.append("view_receipt")
    return actions


def _provider_base(context: Any) -> str:
    provider_type = quote(str(getattr(context, "provider_type", "") or "").strip(), safe="-_.")
    instance = quote(str(getattr(context, "provider_instance", "") or "").strip(), safe="-_.")
    if not provider_type or not instance:
        raise RuntimeError("Provider HTTP context is missing its routed provider instance")
    return f"/api/providers/{provider_type}/{instance}"


def _is_within_owned_roots(context: Any, path: Path, owned_dir: Path | None = None) -> bool:
    roots = [report_data_dir(context.host).resolve()]
    extra = owned_dir or getattr(context, "_owned_doc_dir", None)
    if isinstance(extra, Path):
        roots.append(extra.resolve())
    for root in roots:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _owned_file_exists(context: Any, path_value: str, *, owned_dir: Path | None = None) -> bool:
    if not path_value:
        return False
    try:
        path = Path(path_value).resolve()
        return _is_within_owned_roots(context, path, owned_dir) and path.is_file()
    except (OSError, ValueError, AttributeError):
        return False


_LIST_DTO_EXECUTOR: ThreadPoolExecutor = globals().get("_LIST_DTO_EXECUTOR") or ThreadPoolExecutor(
    max_workers=6,
    thread_name_prefix="audit-list-dto",
)
_DISK_DTO_CACHE: dict[tuple[Any, ...], dict[str, Any]] = globals().get("_DISK_DTO_CACHE") or {}
_DISK_DTO_CACHE_LOCK = threading.Lock()


def _collect_document_disk_dto_sync(context: Any, document: dict[str, Any]) -> dict[str, Any]:
    doc_status = str(document.get("status") or "pending")
    report_path = str(document.get("report_path") or "")
    desensitized_path = str(document.get("desensitized_path") or "")
    cache_key: tuple[Any, ...] | None = None
    if doc_status in {"completed", "failed"} and getattr(context, "host", None) is not None:
        data_root_str = str(getattr(context.host, "data_dir", "") or "")
        cache_key = (
            data_root_str,
            str(document.get("id") or ""),
            doc_status,
            str(document.get("updated_at") or ""),
            report_path,
            desensitized_path,
            str(document.get("snapshot_attempt_id") or ""),
        )
        with _DISK_DTO_CACHE_LOCK:
            cached = _DISK_DTO_CACHE.get(cache_key)
        if cached is not None:
            # Verify primary files have not been manually deleted from disk
            rep_ok = (not cached["report_available"]) or Path(report_path).is_file()
            des_ok = (not cached["desensitized_available"]) or Path(desensitized_path).is_file()
            if rep_ok and des_ok:
                return cached

    owned_dir = resolve_owned_document_dir(context.host, document) if getattr(context, "host", None) is not None else None
    report_available = _owned_file_exists(context, report_path, owned_dir=owned_dir)
    desensitized_available = _owned_file_exists(context, desensitized_path, owned_dir=owned_dir)
    report_format = (str(document.get("report_format") or "") or Path(report_path).suffix.lstrip(".").lower()) if report_available else ""
    snapshot = _snapshot_manifest(context, document)
    completion_status = None
    verification = None
    if doc_status == "completed" and report_path:
        verification_path = str(Path(report_path).parent / "verification.json")
        if _owned_file_exists(context, verification_path, owned_dir=owned_dir):
            try:
                verification_data, _ = _read_owned_file(context, verification_path, owned_dir=owned_dir)
                verification = json.loads(verification_data.decode("utf-8"))
            except (ProviderError, OSError, UnicodeDecodeError, ValueError):
                verification = None
            if isinstance(verification, dict) and verification.get("completion_status") in {"complete", "needs_review"}:
                completion_status = verification["completion_status"]
    audit_rule_counts = None
    raw_counts = verification.get("counts") if isinstance(verification, dict) else None
    if isinstance(raw_counts, dict):
        count_keys = ("PASS", "FAIL", "REVIEW", "NA")
        values = [raw_counts.get(key) for key in count_keys]
        if all(isinstance(value, (int, float)) and not isinstance(value, bool)
               and math.isfinite(value) and value >= 0 for value in values):
            audit_rule_counts = dict(zip(count_keys, values))
    desens_meta = desensitization_service.load_document_desensitization_meta(context.host, document) if getattr(context, "host", None) is not None else {
        "desensitization_status": "",
        "confirmation_mode": "",
        "pending_attempt_id": "",
        "pending_residual_warning_count": 0,
        "confirmed_bundle_sha256": "",
        "confirmed_by": "",
        "confirmed_at": "",
        "confirmed_included_count": 0,
        "has_confirmation_receipt": False,
    }
    can_regenerate_word = bool(
        report_path and Path(report_path).suffix.lower() in {".pdf", ".docx"}
        and _owned_file_exists(context, str(Path(report_path).parent / "audit-raw.md"), owned_dir=owned_dir)
        and _owned_file_exists(context, str(Path(report_path).parent / "audit-main-raw.md"), owned_dir=owned_dir)
        and _owned_file_exists(context, str(document.get("desensitized_path") or ""), owned_dir=owned_dir)
    )
    dto = {
        "report_available": report_available,
        "desensitized_available": desensitized_available,
        "report_format": report_format,
        "snapshot": snapshot,
        "completion_status": completion_status,
        "audit_rule_counts": audit_rule_counts,
        "desens_meta": desens_meta,
        "can_regenerate_word": can_regenerate_word,
    }
    if cache_key is not None:
        with _DISK_DTO_CACHE_LOCK:
            if len(_DISK_DTO_CACHE) >= 1024:
                _DISK_DTO_CACHE.clear()
            _DISK_DTO_CACHE[cache_key] = dto
    return dto


def _collect_batch_disk_dtos_sync(context: Any, documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_collect_document_disk_dto_sync(context, doc) for doc in documents]


async def _document_response(
    context: Any,
    document: dict[str, Any],
    *,
    precomputed_disk_dto: dict[str, Any] | None = None,
    prefetched_attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    base = f"{_provider_base(context)}/documents/{document['id']}"
    disk_dto = (
        precomputed_disk_dto
        if precomputed_disk_dto is not None
        else await asyncio.get_running_loop().run_in_executor(_LIST_DTO_EXECUTOR, _collect_document_disk_dto_sync, context, document)
    )
    report_available = disk_dto["report_available"]
    desensitized_available = disk_dto["desensitized_available"]
    report_format = disk_dto["report_format"]
    snapshot = disk_dto["snapshot"]
    completion_status = disk_dto["completion_status"]
    audit_rule_counts = disk_dto["audit_rule_counts"]
    desens_meta = disk_dto["desens_meta"]
    response = {
        "id": document["id"],
        "file_name": document["file_name"],
        "report_no": document.get("report_no") or extract_report_no("", str(document.get("file_name") or "")),
        "pages": document.get("pages"),
        "size": document.get("size") or 0,
        "status": document.get("status") or "pending",
        "progress": int(document.get("progress") or 0),
        "progress_text": document.get("progress_text") or "",
        "findings_total": int(document.get("findings_total") or 0),
        "findings_review": int(document.get("findings_review") or 0),
        "audit_rule_counts": audit_rule_counts,
        "grade_summary": document.get("grade_summary") or {},
        "error_code": document.get("error_code") or "",
        "error_message": (
            REPORT_UNSUPPORTED_MESSAGE
            if "A readable PDF or DOCX report is required" in str(document.get("error_message") or "")
            else (document.get("error_message") or "")
        ),
        "report_available": report_available,
        "desensitized_available": desensitized_available,
        "report_format": report_format,
        "report_generated_at": document.get("report_generated_at"),
        "created_at": document.get("created_at") or "",
        "updated_at": document.get("updated_at") or "",
        "desensitization_status": desens_meta["desensitization_status"],
        "confirmation_mode": desens_meta.get("confirmation_mode", ""),
        "pending_attempt_id": desens_meta["pending_attempt_id"],
        "pending_residual_warning_count": int(desens_meta.get("pending_residual_warning_count") or 0),
        "confirmed_bundle_sha256": desens_meta["confirmed_bundle_sha256"],
        "confirmed_by": desens_meta["confirmed_by"],
        "confirmed_at": desens_meta["confirmed_at"],
        "confirmed_included_count": desens_meta["confirmed_included_count"],
        "has_confirmation_receipt": desens_meta["has_confirmation_receipt"],
        "audit_attachments": await _audit_attachment_dto(
            context, document, snapshot, prefetched_records=prefetched_attachments,
        ),
        "actions": _actions({
            **document,
            "has_confirmation_receipt": desens_meta["has_confirmation_receipt"],
            "can_regenerate_word": disk_dto["can_regenerate_word"],
            "has_frozen_snapshot": bool(snapshot),
        }),
        "urls": {
            "detail": base,
            "file": f"{base}/file",
            "report": f"{base}/report",
            "report_preview": f"{base}/report?preview=html",
            "report_download": f"{base}/report/download",
            "report_regenerate": f"{base}/report/regenerate",
            "desensitized": f"{base}/desensitized",
            "desensitization": f"{base}/desensitization",
            "desensitization_prepare": f"{base}/desensitization/prepare",
            "desensitization_confirm": f"{base}/desensitization/confirm",
            "desensitization_receipt": f"{base}/desensitization/receipt",
            "audit": f"{base}/audit",
        },
    }
    if completion_status is not None:
        response["completion_status"] = completion_status
    return response


async def _require_document(context: Any, store: HostDocumentRepository) -> dict[str, Any]:
    document_id = str(context.path_params.get("document_id") or "").strip()
    document = await store.get(document_id, _user_id(context))
    if document is None:
        raise ProviderError("Document not found", status_code=404, code="document_not_found")
    if getattr(context, "host", None) is not None:
        try:
            setattr(context, "_owned_doc_dir", resolve_owned_document_dir(context.host, document))
        except AttributeError:
            pass
    return document


def _owned_file_path(context: Any, path_value: str, *, owned_dir: Path | None = None) -> Path:
    if not str(path_value or "").strip():
        raise ProviderError("File not found", status_code=404, code="file_not_found")
    path = Path(str(path_value or "")).resolve()
    if not _is_within_owned_roots(context, path, owned_dir):
        raise ProviderError("File is outside provider storage", status_code=403, code="file_forbidden")
    if not path.is_file():
        raise ProviderError("File not found", status_code=404, code="file_not_found")
    return path


def _read_owned_file(context: Any, path_value: str, *, owned_dir: Path | None = None) -> tuple[bytes, Path]:
    path = _owned_file_path(context, path_value, owned_dir=owned_dir)
    return path.read_bytes(), path


async def list_documents(request: Any, context: Any) -> dict[str, Any]:
    """List the current user's documents with search, status and pagination."""
    store = _store(context)
    params = request.query_params
    result = await store.list(
        _user_id(context),
        query=str(params.get("q") or ""),
        status=str(params.get("status") or ""),
        page=_query_int(params, "page", 1, maximum=2**31-1),
        page_size=_query_int(params, "page_size", 20),
    )
    items = result["items"]
    for index, document in enumerate(items):
        if document.get("status") in {"running", "preparing"}:
            items[index] = await reconcile_document(store, document)
    need_att_doc_ids = [
        str(doc["id"])
        for doc in items
        if str(doc.get("status") or "pending") not in {"running", "completed", "failed"}
        and not (doc.get("material_configured") and not doc.get("attachment_ids"))
    ]
    batch_atts_fn = getattr(store, "list_attachments_for_documents", None)
    attachments_by_doc: dict[str, list[dict[str, Any]]] | None = None
    if need_att_doc_ids and callable(batch_atts_fn):
        attachments_by_doc = await batch_atts_fn(need_att_doc_ids, _user_id(context))
    disk_dtos = (
        await asyncio.get_running_loop().run_in_executor(_LIST_DTO_EXECUTOR, _collect_batch_disk_dtos_sync, context, items)
        if items else []
    )
    dto_items = list(
        await asyncio.gather(*(
            _document_response(
                context,
                document,
                precomputed_disk_dto=disk_dtos[idx],
                prefetched_attachments=(
                    attachments_by_doc.get(str(document["id"]), [])
                    if attachments_by_doc is not None and str(document["id"]) in attachments_by_doc
                    else None
                ),
            )
            for idx, document in enumerate(items)
        ))
    )
    return {
        "items": dto_items,
        "total": result["total"],
        "page": result["page"],
        "page_size": result["page_size"],
    }


async def upload_document(request: Any, context: Any) -> dict[str, Any]:
    """Accept a supported report upload, probe metadata and register the document."""
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise ProviderError("A report file is required.", status_code=422, code="file_required")
    file_name = str(getattr(upload, "filename", "") or "report.pdf")
    if Path(file_name).suffix.lower() not in REPORT_ALLOWED_EXTENSIONS:
        raise ProviderError(
            REPORT_UNSUPPORTED_MESSAGE,
            status_code=422,
            code="unsupported_file",
        )
    document_id = uuid.uuid4().hex
    document_dir = _document_dir(context, document_id)
    document_dir.mkdir(parents=True, exist_ok=True)
    temp_path = document_dir / "upload.part"
    total_bytes = 0
    try:
        with temp_path.open("wb") as file_obj:
            while True:
                chunk = await upload.read(UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_FILE_BYTES:
                    raise ProviderError("上传文件大小超出限制（最大支持 256 MB）。", status_code=413, code="file_too_large")
                file_obj.write(chunk)
        extension = await run_in_bg_preview(_validate_upload, temp_path, file_name)
        file_path = document_dir / f"original{extension}"
        await run_in_bg_preview(desensitization_service._replace_file_with_retry, temp_path, file_path)
        probe = await run_in_bg_preview(_probe_document, file_path, extension)
        sha256 = await run_in_bg_preview(_sha256_file, file_path)
    except BaseException:
        await run_in_bg_preview(shutil.rmtree, document_dir, True)
        raise

    report_no = str(form.get("report_no") or "").strip() or extract_report_no(probe.get("text", ""), file_name)
    already_desensitized = str(form.get("already_desensitized") or "").strip().lower() in {"1", "true", "yes", "on"}

    store = _store(context)
    document = await store.create({
        "id": document_id,
        "user_id": _user_id(context),
        "tenant_id": str(getattr(context.host.user, "tenant_id", "") or ""),
        "file_name": Path(file_name).name,
        "file_path": str(file_path),
        "extension": extension,
        "size": total_bytes,
        "sha256": sha256,
        "pages": probe.get("pages"),
        "report_no": report_no,
        "status": "pending",
    })
    await admin_audit_service.record_event(
        context,
        request=request,
        category="document",
        action="document.upload",
        target_type="document",
        target_id=document_id,
        target_name=str(document["file_name"]),
        document_id=document_id,
        summary=f"上传待审文档「{document['file_name']}」（{probe.get('pages') or '—'} 页，{round(total_bytes / 1024, 1)} KB{'，声明为已脱敏文档' if already_desensitized else ''}）",
        details={
            "pages": probe.get("pages"),
            "size": total_bytes,
            "extension": extension,
            "report_no": report_no,
            "already_desensitized": already_desensitized,
        },
        document_snapshot=document,
    )
    if already_desensitized and getattr(context, "host", None) is not None:
        client_ip = ""
        client = getattr(request, "client", None) if request is not None else None
        if client is not None:
            client_ip = str(getattr(client, "host", "") or "")
        decl_receipt = await desensitization_service.register_uploaded_desensitized_document(
            context, store, document, client_ip=client_ip,
        )
        document = await store.get(document_id, _user_id(context)) or document
        with _DISK_DTO_CACHE_LOCK:
            _DISK_DTO_CACHE.clear()
        await admin_audit_service.record_event(
            context,
            request=request,
            category="desensitization",
            action="desensitization.declare_uploaded",
            target_type="document",
            target_id=document_id,
            target_name=str(document["file_name"]),
            document_id=document_id,
            summary=f"上传时声明文档「{document['file_name']}」为已脱敏文档（跳过本地脱敏，校验码 {str(decl_receipt.get('bundle_sha256') or '')[:12]}）",
            details={
                "confirmation_id": decl_receipt.get("confirmation_id"),
                "confirmation_mode": "uploaded_desensitized",
                "bundle_sha256": decl_receipt.get("bundle_sha256"),
            },
            document_snapshot=document,
        )
    elif getattr(context, "host", None) is not None:
        prewarm_fn = getattr(desensitization_service, "schedule_document_desensitization_prewarm", None)
        if callable(prewarm_fn):
            try:
                prewarm_fn(context.host, document)
            except Exception:
                pass
    return await _document_response(context, document)


async def get_document(request: Any, context: Any) -> dict[str, Any]:
    """Return one document, reconciling interrupted runs."""
    store = _store(context)
    document = await _require_document(context, store)
    if document.get("status") in {"running", "preparing"}:
        document = await reconcile_document(store, document)
    return await _document_response(context, document)


async def start_audit(request: Any, context: Any) -> dict[str, Any]:
    """Start a new audit with explicit materials or retry its frozen input snapshot.

    Zero-bypass gate: every request MUST carry a valid `confirmation_id` from a completed
    human desensitization confirmation receipt for this document; unconfirmed requests
    are rejected with 409 Conflict (`desensitization_confirmation_required`).
    """
    store = _store(context)
    document = await _require_document(context, store)
    if document.get("status") in {"running", "preparing"} or is_document_audit_active(store, document["id"]):
        raise ProviderError("An audit is already running for this document.", status_code=409, code="audit_already_running")
    try:
        payload = await request.json()
    except (AttributeError, ValueError, TypeError):
        payload = {}
    if not isinstance(payload, dict):
        raise ProviderError("Audit request must be a JSON object.", status_code=422, code="invalid_request")
    retry = payload.get("retry") is True
    retry_incomplete = payload.get("retry_incomplete_projects") is True
    if retry_incomplete and not retry:
        raise ProviderError("Retrying incomplete projects requires frozen inputs.", status_code=422, code="invalid_selection")
    draft_id = str(payload.get("draft_id") or "")
    if draft_id and ("standard_ids" in payload or retry):
        raise ProviderError("draft_id cannot be combined with standard_ids or retry.", status_code=422, code="invalid_selection")
    snapshot_id = ""
    draft_revision: int | None = None
    if retry:
        if payload.get("standard_ids") is not None or payload.get("attachment_ids") is not None or payload.get("draft_id") is not None:
            raise ProviderError("A retry always reuses its frozen inputs.", status_code=422, code="invalid_selection")
        snapshot_id = str(document.get("snapshot_attempt_id") or "")
        if not snapshot_id or Path(snapshot_id).name != snapshot_id or snapshot_id in {".", ".."}:
            raise ProviderError("No frozen audit inputs are available to retry.", status_code=409, code="snapshot_not_found")
        if retry_incomplete:
            previous = _document_dir(context, str(document["id"])) / "runs" / snapshot_id / "workflow.json"
            if not _can_retry_incomplete_projects(_safe_read_owned_json(context, previous), document):
                raise ProviderError("No incomplete project retry is available for this run.",
                                    status_code=409, code="incomplete_projects_not_retryable")
        # Validate frozen snapshot ACL before checking confirmation receipt so revoked access reports selection_revoked cleanly.
        prev_manifest_path = _document_dir(context, str(document["id"])) / "runs" / snapshot_id / "library" / "audit-library-snapshot.json"
        if prev_manifest_path.is_file():
            try:
                prev_manifest = json.loads(prev_manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                prev_manifest = None
            if isinstance(prev_manifest, dict):
                await standards_service.validate_frozen_rule_access(context, prev_manifest)
                prev_std_ids = list(dict.fromkeys(
                    str(item["standard_id"]) for item in prev_manifest.get("materials", [])
                    if isinstance(item, dict) and item.get("standard_id")
                ))
                if not all([await standards_service.standard_authorized_for_retry(context, ident) for ident in prev_std_ids]):
                    raise ProviderError(
                        "Shared material access changed since this audit; confirm the selected materials again.",
                        status_code=409, code="selection_revoked",
                    )
        standard_ids = list(document.get("standard_ids") or [])
        attachment_ids = list(document.get("attachment_ids") or [])
    elif draft_id:
        draft = await store.material_draft(document["id"], _user_id(context), draft_id)
        if draft is None:
            raise ProviderError("Material draft not found.", status_code=404, code="draft_not_found")
        try:
            draft_revision = int(payload.get("revision", -1))
        except (TypeError, ValueError) as exc:
            raise ProviderError("revision must be an integer.", status_code=422, code="invalid_revision") from exc
        if draft_revision != int(draft["revision"]):
            raise ProviderError("Material draft changed; reload and confirm the selection.", status_code=409, code="draft_revision_conflict")
        standard_ids = list(draft["standard_ids"])
        attachment_ids = _selection_ids(payload.get("attachment_ids"), "attachment_ids")
        await _validate_material_selection(context, store, document, standard_ids, attachment_ids)
    else:
        has_standard_ids = "standard_ids" in payload
        has_attachment_ids = "attachment_ids" in payload
        if has_standard_ids != has_attachment_ids:
            raise ProviderError("Both standard_ids and attachment_ids must be provided.", status_code=422, code="invalid_selection")
        if has_standard_ids:
            standard_ids = _selection_ids(payload["standard_ids"], "standard_ids")
            attachment_ids = _selection_ids(payload["attachment_ids"], "attachment_ids")
        elif document.get("material_configured"):
            standard_ids = list(document.get("standard_ids") or [])
            attachment_ids = list(document.get("attachment_ids") or [])
        else:
            # Legacy callers without an explicit selection get base rules only.
            standard_ids, attachment_ids = [], []
        await _validate_material_selection(context, store, document, standard_ids, attachment_ids)

    # Zero-bypass desensitization confirmation gate + verify every participating standard is desensitized
    if not retry and standard_ids:
        std_map = await standards_service.get_standards_by_ids(context.host, standard_ids)
        std_recs = [std_map[sid] for sid in standard_ids if sid in std_map]
        await run_in_bg_preview(desensitization_service.assert_standards_desensitized, context.host, std_recs)

    confirmation_receipt = desensitization_service.verify_confirmation_id_for_audit(
        context.host,
        document,
        _user_id(context),
        str(payload.get("confirmation_id") or ""),
        retry_snapshot_id=snapshot_id if retry else "",
    )

    await start_document_audit(
        context, store, document, standard_ids=standard_ids, attachment_ids=attachment_ids,
        retry_snapshot_id=snapshot_id if retry else "", draft_id=draft_id,
        draft_revision=draft_revision if draft_id else None,
        confirmation_receipt=confirmation_receipt,
        **({"retry_incomplete_projects": True} if retry_incomplete else {}),
    )
    updated = await store.get(document["id"], _user_id(context)) or document
    await admin_audit_service.record_event(
        context,
        request=request,
        category="audit",
        action="audit.retry" if retry else "audit.start",
        target_type="document",
        target_id=str(document["id"]),
        target_name=str(document.get("file_name") or ""),
        document_id=str(document["id"]),
        summary=f"{'重试' if retry else '启动'}文档 AI 审核「{document.get('file_name')}」（选用 {len(standard_ids)} 份共享标准、{len(attachment_ids)} 份附件）",
        details={"retry": retry, "standard_count": len(standard_ids), "attachment_count": len(attachment_ids)},
        document_snapshot=updated,
    )
    return await _document_response(context, updated)


async def _validate_material_selection(
    context: Any, store: HostDocumentRepository, document: dict[str, Any],
    standard_ids: list[str], attachment_ids: list[str],
) -> list[dict[str, Any]]:
    """Reject unknown or missing selected files before queueing model work."""
    rule_sources = []
    for standard_id in standard_ids:
        standard = await standards_service.get_standard(context.host, standard_id)
        if standard is None or not await standards_service.standard_accessible(context, standard_id):
            raise ProviderError(
                f"Selected shared standard is unavailable: {standard_id}",
                status_code=409, code="selected_standard_unavailable",
            )
        try:
            path = standards_service._contained_file(
                Path(str(standard.get("file_path") or "")), standards_service.standard_dir(context.host, standard_id),
            )
        except (OSError, ValueError) as exc:
            raise ProviderError(
                f"Selected shared standard is unavailable: {standard_id}",
                status_code=409, code="selected_standard_unavailable",
            ) from exc
        if not path.is_file():
            raise ProviderError(
                f"Selected shared standard is missing: {standard_id}",
                status_code=409, code="selected_standard_unavailable",
            )
        if standards_service.material_type(standard) == "audit_rules":
            rule_sources.append(standard_id)
    attachments = []
    for attachment_id in attachment_ids:
        record = await store.get_attachment(document["id"], attachment_id, _user_id(context))
        if record is None:
            raise ProviderError(
                f"Selected report attachment is unavailable: {attachment_id}",
                status_code=409, code="selected_attachment_unavailable",
            )
        path = Path(str(record.get("file_path") or "")).resolve()
        try:
            path.relative_to(_document_dir(context, str(document["id"])).resolve())
        except ValueError as exc:
            raise ProviderError(
                f"Selected report attachment is outside its document storage: {record['file_name']}",
                status_code=409, code="selected_attachment_unavailable",
            ) from exc
        if not path.is_file():
            raise ProviderError(
                f"Selected report attachment is missing: {record['file_name']}",
                status_code=409, code="selected_attachment_unavailable",
            )
        attachments.append(record)
    if not rule_sources:
        raise ProviderError("请选择审核规范；如无可用规范，请联系管理员授权。",
                            status_code=422, code="audit_rules_required")
    return attachments


async def get_document_materials(request: Any, context: Any) -> dict[str, Any]:
    """Return saved/default per-report material selection and latest safe manifest."""
    store = _store(context)
    document = await _require_document(context, store)
    attachments = await store.list_attachments(document["id"], _user_id(context))
    configured = bool(document.get("material_configured"))
    if configured:
        standard_ids = list(document.get("standard_ids") or [])
        attachment_ids = list(document.get("attachment_ids") or [])
    else:
        standard_ids = await _default_selectable_standard_ids(context)
        attachment_ids = [str(item["id"]) for item in attachments if Path(item["file_path"]).is_file()]
    return {
        "configured": configured,
        "standard_ids": standard_ids,
        "attachment_ids": attachment_ids,
        "attachments": [_attachment_response(item) for item in attachments],
        "snapshot": _snapshot_manifest(context, document),
    }


async def _desensitized_standard_ids(context: Any, candidate_ids: list[str]) -> list[str]:
    """Return the subset of candidate standard IDs that already have a valid desensitized copy."""
    if not candidate_ids or getattr(context, "host", None) is None:
        return []
    records_by_id = await standards_service.get_standards_by_ids(context.host, candidate_ids)
    if not records_by_id:
        return []
    ordered_recs = [(str(ident), records_by_id[str(ident)]) for ident in candidate_ids if str(ident) in records_by_id]

    def _filter_ready() -> list[str]:
        return [
            sid for sid, rec in ordered_recs
            if desensitization_service.is_standard_desensitized(context.host, rec)
        ]

    return await run_in_bg_preview(_filter_ready)


async def _default_selectable_standard_ids(context: Any) -> list[str]:
    """Return accessible desensitized standard IDs by default (falling back to all only when none are desensitized)."""
    all_ids = await standards_service.list_standard_ids(context.host, context=context)
    desens_ids = await _desensitized_standard_ids(context, all_ids)
    return desens_ids if desens_ids else all_ids


async def _undesensitized_selection_summary(context: Any, selected_ids: list[str]) -> dict[str, Any]:
    """Summarize any selected accessible standards across all pages that are not yet desensitized."""
    if not selected_ids or getattr(context, "host", None) is None:
        return {
            "undesensitized_selected_count": 0,
            "undesensitized_selected_ids": [],
            "undesensitized_selected_names": [],
        }
    accessible = set(await standards_service.list_standard_ids(context.host, context=context))
    target_ids = [str(ident) for ident in selected_ids if ident in accessible]
    if not target_ids:
        return {
            "undesensitized_selected_count": 0,
            "undesensitized_selected_ids": [],
            "undesensitized_selected_names": [],
        }
    records_by_id = await standards_service.get_standards_by_ids(context.host, target_ids)
    ordered_recs = [(sid, records_by_id[sid]) for sid in target_ids if sid in records_by_id]

    def _summarize_sync() -> dict[str, Any]:
        undes_ids: list[str] = []
        undes_names: list[str] = []
        for sid, rec in ordered_recs:
            if not desensitization_service.is_standard_desensitized(context.host, rec):
                undes_ids.append(sid)
                if len(undes_names) < 6:
                    undes_names.append(str(rec.get("file_name") or sid))
        return {
            "undesensitized_selected_count": len(undes_ids),
            "undesensitized_selected_ids": undes_ids,
            "undesensitized_selected_names": undes_names,
        }

    return await run_in_bg_preview(_summarize_sync)


async def _invalid_selection_ids(context: Any, selected_ids: list[str]) -> list[str]:
    """Return saved draft IDs that the current request can no longer read (deleted or revoked)."""
    if not selected_ids:
        return []
    accessible = set(await standards_service.list_standard_ids(context.host, context=context))
    return [str(ident) for ident in selected_ids if ident not in accessible]


async def _invalid_selection_count(context: Any, selected_ids: list[str]) -> int:
    """Count saved draft IDs that the current request can no longer read."""
    return len(await _invalid_selection_ids(context, selected_ids))


async def _auto_prune_deleted_draft_standards(
    context: Any,
    store: HostDocumentRepository,
    document: dict[str, Any],
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Auto-remove permanently deleted standard IDs when the caller has full library visibility."""
    if not draft.get("standard_ids"):
        return draft
    if document.get("status") in {"running", "preparing"} or is_document_audit_active(store, document["id"]):
        return draft
    if not standards_service.can_operation(context, "library.manage"):
        return draft
    deleted_ids = await _invalid_selection_ids(context, draft["standard_ids"])
    if not deleted_ids:
        return draft
    try:
        return await store.update_material_draft(
            draft["id"], document["id"], _user_id(context), int(draft["revision"]),
            remove_ids=deleted_ids,
        )
    except ProviderError:
        return draft


async def create_or_load_material_draft(request: Any, context: Any) -> dict[str, Any]:
    """Create or retrieve the current report's persistent shared-material selection."""
    store = _store(context)
    document = await _require_document(context, store)
    if document.get("material_configured"):
        defaults = [str(ident) for ident in document.get("standard_ids", [])]
    else:
        defaults = await _default_selectable_standard_ids(context)
    draft = await store.get_or_create_material_draft(document["id"], _user_id(context), defaults)
    draft = await _auto_prune_deleted_draft_standards(context, store, document, draft)
    attachments = await store.list_attachments(document["id"], _user_id(context))
    invalid_ids = await _invalid_selection_ids(context, draft["standard_ids"])
    undes_summary = await _undesensitized_selection_summary(context, draft["standard_ids"])
    reuse_fn = getattr(desensitization_service, "get_reusable_desensitization_info", None)
    reuse_info = (
        await run_in_bg_preview(
            reuse_fn,
            context.host,
            document,
            attachments,
        )
        if getattr(context, "host", None) is not None and callable(reuse_fn)
        else {"can_reuse_desensitization": False, "confirmed_attachment_ids": [], "prior_confirmed_by": "", "prior_confirmed_at": ""}
    )
    if getattr(context, "host", None) is not None and not reuse_info.get("can_reuse_desensitization"):
        prewarm_fn = getattr(desensitization_service, "schedule_document_desensitization_prewarm", None)
        if callable(prewarm_fn):
            try:
                prewarm_fn(context.host, document)
            except Exception:
                pass
    return {"draft_id": draft["id"], "revision": draft["revision"],
            "selected_count": len(draft["standard_ids"]),
            "invalid_selection_count": len(invalid_ids),
            "invalid_selection_ids": invalid_ids,
            **undes_summary,
            **reuse_info,
            "attachment_ids": [str(item["id"]) for item in attachments],
            "attachment_count": len(attachments),
            "invalid_attachment_count": sum(not Path(str(item["file_path"])).is_file() for item in attachments)}


async def list_draft_standards(request: Any, context: Any) -> dict[str, Any]:
    """Return one filtered library page marked with persistent draft selection state."""
    store = _store(context)
    document = await _require_document(context, store)
    draft_id = str(request.query_params.get("draft_id") or "")
    draft = (await store.material_draft(document["id"], _user_id(context), draft_id)
             if draft_id else await store.current_material_draft(document["id"], _user_id(context)))
    if draft is None:
        raise ProviderError("Material draft not found.", status_code=404, code="draft_not_found")
    draft = await _auto_prune_deleted_draft_standards(context, store, document, draft)
    params = request.query_params
    raw = params.getlist("tag_ids") if hasattr(params, "getlist") else str(params.get("tag_ids") or "").split(",")
    result = await standards_service.list_standards(context.host, context=context,
        page=_query_int(params, "page", 1, maximum=2**31-1), page_size=_query_int(params, "page_size", 20),
        query=str(params.get("q") or ""), tag_ids=[str(x) for x in raw if str(x)],
        untagged=str(params.get("untagged") or "").lower() in {"1", "true"}, include_total=True)
    selected = set(draft["standard_ids"])
    for item in result["items"]:
        item["selected"] = item["id"] in selected
    filtered_ids = await standards_service.list_standard_ids(context.host, context=context,
        query=str(params.get("q") or ""), tag_ids=[str(x) for x in raw if str(x)],
        untagged=str(params.get("untagged") or "").lower() in {"1", "true"})
    desens_filtered = await _desensitized_standard_ids(context, filtered_ids)
    selectable_filtered = desens_filtered if desens_filtered else filtered_ids
    invalid_ids = await _invalid_selection_ids(context, draft["standard_ids"])
    undes_summary = await _undesensitized_selection_summary(context, draft["standard_ids"])
    return {**result, "items": [_standard_response(context, item) for item in result["items"]],
            "revision": draft["revision"],
            "selected_count": len(selected),
            "invalid_selection_count": len(invalid_ids),
            "invalid_selection_ids": invalid_ids,
            "filtered_selected_count": len(selected.intersection(filtered_ids)),
            "filtered_selectable_count": len(selectable_filtered),
            "filtered_selectable_selected_count": len(selected.intersection(selectable_filtered)),
            **undes_summary}


async def update_material_draft(request: Any, context: Any) -> dict[str, Any]:
    """Apply one explicit selection mutation or freeze a current filtered result into the draft."""
    store = _store(context)
    document = await _require_document(context, store)
    payload = await request.json()
    draft_id = str(payload.get("draft_id") or "")
    try:
        revision = int(payload.get("revision", -1))
    except (TypeError, ValueError) as exc:
        raise ProviderError("revision must be an integer.", status_code=422, code="invalid_revision") from exc
    modes = (int("add_ids" in payload or "remove_ids" in payload)
             + int("replace_with_filter" in payload) + int("add_with_filter" in payload)
             + int("remove_with_filter" in payload) + int("clear" in payload))
    if modes != 1:
        raise ProviderError("Choose exactly one draft mutation.", status_code=422, code="invalid_selection")
    add = _selection_ids(payload.get("add_ids", []), "add_ids") if "add_ids" in payload else []
    remove = _selection_ids(payload.get("remove_ids", []), "remove_ids") if "remove_ids" in payload else []
    if set(add) & set(remove):
        raise ProviderError("A material cannot be both added and removed.", status_code=422, code="invalid_selection")
    replace = None
    for field, target in (("add_with_filter", add), ("remove_with_filter", remove)):
        if field not in payload:
            continue
        filt = payload[field]
        if not isinstance(filt, dict):
            raise ProviderError(f"{field} must be an object.", status_code=422, code="invalid_selection")
        query = filt.get("q", "")
        tag_ids = filt.get("tag_ids", [])
        untagged = filt.get("untagged", False)
        if (not isinstance(query, str) or not isinstance(tag_ids, list)
                or any(not isinstance(tag_id, str) or not tag_id.strip() for tag_id in tag_ids)
                or not isinstance(untagged, bool)):
            raise ProviderError(f"{field} contains an invalid filter.", status_code=422, code="invalid_selection")
        resolved_ids = await standards_service.list_standard_ids(context.host, context=context,
            query=query, tag_ids=[tag_id.strip() for tag_id in tag_ids], untagged=untagged)
        if field == "add_with_filter":
            desens_resolved = await _desensitized_standard_ids(context, resolved_ids)
            if desens_resolved:
                resolved_ids = desens_resolved
        target.extend(resolved_ids)
    if "replace_with_filter" in payload:
        filt = payload["replace_with_filter"]
        if not isinstance(filt, dict):
            raise ProviderError("replace_with_filter must be an object.", status_code=422, code="invalid_selection")
        raw_replace = await standards_service.list_standard_ids(context.host, context=context,
            query=str(filt.get("q") or ""), tag_ids=[str(x) for x in filt.get("tag_ids", [])],
            untagged=bool(filt.get("untagged")))
        desens_replace = await _desensitized_standard_ids(context, raw_replace)
        replace = desens_replace if desens_replace else raw_replace
    elif "clear" in payload:
        if payload.get("clear") is not True:
            raise ProviderError("clear must be true.", status_code=422, code="invalid_selection")
        replace = []
    for ident in add:
        if not await standards_service.standard_accessible(context, ident):
            raise ProviderError("One or more selected materials are no longer available; confirm the selection.",
                                status_code=409, code="selection_revoked")
    draft = await store.update_material_draft(draft_id, document["id"], _user_id(context), revision,
        add_ids=add, remove_ids=remove, replace_ids=replace)
    invalid_ids = await _invalid_selection_ids(context, draft["standard_ids"])
    undes_summary = await _undesensitized_selection_summary(context, draft["standard_ids"])
    await admin_audit_service.record_event(
        context,
        request=request,
        category="update",
        action="document.materials_update",
        target_type="document",
        target_id=str(document["id"]),
        target_name=str(document.get("file_name") or ""),
        document_id=str(document["id"]),
        summary=f"更新文档「{document.get('file_name')}」审核资料选择（当前已选 {len(draft['standard_ids'])} 份共享资料）",
        details={"selected_count": len(draft["standard_ids"]), "revision": draft["revision"]},
    )
    return {"draft_id": draft["id"], "revision": draft["revision"],
            "selected_count": len(draft["standard_ids"]),
            "invalid_selection_count": len(invalid_ids),
            "invalid_selection_ids": invalid_ids,
            **undes_summary}


async def upload_attachment(request: Any, context: Any) -> dict[str, Any]:
    """Upload one extra reference file owned only by the selected report."""
    store = _store(context)
    document = await _require_document(context, store)
    if document.get("status") in {"running", "preparing"} or is_document_audit_active(store, document["id"]):
        raise ProviderError("Cannot change attachments while the audit is running.", status_code=409, code="document_running")
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise ProviderError("An attachment file is required.", status_code=422, code="file_required")
    file_name = standards_service.safe_name(str(getattr(upload, "filename", "") or "attachment.txt"))
    extension = Path(file_name).suffix.lower()
    if extension not in standards_service.SUPPORTED_SUFFIXES:
        raise ProviderError("This file type is not supported.", status_code=422, code="unsupported_file")
    attachment_id = uuid.uuid4().hex
    attachment_dir = _document_dir(context, str(document["id"])) / "attachments" / attachment_id
    temp_path = attachment_dir / "upload.part"
    await run_in_bg_preview(attachment_dir.mkdir, parents=True, exist_ok=False)
    total_bytes = 0
    try:
        with temp_path.open("wb") as file_obj:
            while True:
                chunk = await upload.read(UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_FILE_BYTES:
                    raise ProviderError("上传文件大小超出限制（最大支持 256 MB）。", status_code=413, code="file_too_large")
                file_obj.write(chunk)
        extension = await run_in_bg_preview(_validate_upload, temp_path, file_name)
        file_path = attachment_dir / f"original{extension}"
        await run_in_bg_preview(desensitization_service._replace_file_with_retry, temp_path, file_path)
        sha256 = await run_in_bg_preview(_sha256_file, file_path)
        record = await store.create_attachment({
            "id": attachment_id, "document_id": document["id"], "user_id": _user_id(context),
            "file_name": file_name, "file_path": str(file_path), "extension": extension,
            "size": total_bytes, "sha256": sha256,
        })
        if document.get("status") == "awaiting_confirmation":
            await store.update(document["id"], status="pending", progress=0, progress_text="附件已变更，请重新执行文档脱敏")
    except BaseException:
        await run_in_bg_preview(shutil.rmtree, attachment_dir, True)
        raise
    await admin_audit_service.record_event(
        context,
        request=request,
        category="document",
        action="attachment.upload",
        target_type="attachment",
        target_id=attachment_id,
        target_name=file_name,
        document_id=str(document["id"]),
        summary=f"为文档「{document.get('file_name')}」上传补充附件「{file_name}」",
        details={"attachment_id": attachment_id, "size": total_bytes, "extension": extension},
    )
    return _attachment_response(record)


async def _owned_attachment(document: dict[str, Any], attachment_id: str, context: Any) -> tuple[dict[str, Any], Path]:
    record = await _store(context).get_attachment(document["id"], attachment_id, _user_id(context))
    if record is None:
        raise ProviderError("Attachment not found", status_code=404, code="attachment_not_found")
    path = _owned_file_path(context, str(record.get("file_path") or ""))
    try:
        path.relative_to(_document_dir(context, str(document["id"])).resolve())
    except ValueError as exc:
        raise ProviderError("Attachment is outside its document storage", status_code=403, code="file_forbidden") from exc
    return record, path


async def _attachment_finding_pages(document: dict[str, Any], attachment_id: str, context: Any) -> dict[str, Any]:
    """Resolve original quotations against a PDF explicitly selected for this document."""
    record, path = await _owned_attachment(document, attachment_id, context)
    if path.suffix.lower() != ".pdf":
        raise ProviderError("请选择本报告的定稿 PDF。", status_code=422, code="pdf_required")
    run_dir = Path(document["report_path"]).parent
    for name in ("audit.md", "audit-raw.md"):
        source = run_dir / name
        if _owned_file_exists(context, str(source)):
            break
    else:
        return {"file_name": record["file_name"], "page_count": None, "findings": {}}
    source_sha = await run_in_bg_preview(_sha256_file, source)
    pdf_sha = record.get("sha256") or await run_in_bg_preview(_sha256_file, path)
    cache_key = hashlib.sha256(f"{pdf_sha}:{source_sha}".encode("utf-8")).hexdigest()
    cache_path = run_dir / f"final-pdf-pages-v1-{cache_key}.json"
    cached = _safe_read_owned_json(context, cache_path)
    if cached is not None:
        return {"file_name": record["file_name"], **cached}
    # MuPDF must not share its native process state with concurrent audit or preview workers.
    script = _skill_dir() / "scripts" / "audit_delivery.py"
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-X", "utf8", str(script), "--locate-pages", str(source), str(path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=_LOCATE_PAGES_TIMEOUT_SECONDS)
    except (asyncio.CancelledError, asyncio.TimeoutError) as exc:
        if proc.returncode is None:
            proc.kill()
        await proc.communicate()
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise ProviderError("定稿 PDF 页码定位超时。", status_code=422, code="pdf_locate_timeout") from exc
    try:
        result = json.loads(stdout) if proc.returncode == 0 else None
    except (UnicodeDecodeError, ValueError):
        result = None
    if not isinstance(result, dict):
        raise ProviderError("无法读取所选定稿 PDF。", status_code=422, code="pdf_unreadable")
    try:
        await run_in_bg_preview(standards_service.write_json, cache_path, result)
    except OSError:
        pass
    return {"file_name": record["file_name"], **result}


async def download_attachment(request: Any, context: Any) -> Response:
    """Download an owned attachment, or show an explicitly requested PDF preview."""
    document = await _require_document(context, _store(context))
    attachment_id = str(context.path_params.get("attachment_id") or "").strip()
    record, path = await _owned_attachment(document, attachment_id, context)
    filename = quote(str(record.get("file_name") or path.name))
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    inline = media_type == "application/pdf" and getattr(request, "query_params", {}).get("preview") == "1"
    disposition = "inline" if inline else "attachment"
    data = await run_in_bg_preview(path.read_bytes)
    return Response(content=data, media_type=media_type, headers={
        "Content-Disposition": f"{disposition}; filename*=utf-8''{filename}",
        "X-Content-Type-Options": "nosniff",
    })


async def delete_attachment(request: Any, context: Any) -> dict[str, Any]:
    """Remove one current report attachment while preserving archived snapshots."""
    store = _store(context)
    document = await _require_document(context, store)
    if document.get("status") in {"running", "preparing"} or is_document_audit_active(store, document["id"]):
        raise ProviderError("Cannot change attachments while the audit is running.", status_code=409, code="document_running")
    attachment_id = str(context.path_params.get("attachment_id") or "").strip()
    record = await store.delete_attachment_record(document["id"], attachment_id, _user_id(context))
    if record is None:
        raise ProviderError("Attachment not found", status_code=404, code="attachment_not_found")
    current_dir = (_document_dir(context, str(document["id"])) / "attachments" / attachment_id).resolve()
    try:
        current_dir.relative_to(_document_dir(context, str(document["id"])).resolve())
    except ValueError as exc:
        raise ProviderError("Attachment is outside its document storage", status_code=403, code="file_forbidden") from exc
    await run_in_bg_preview(shutil.rmtree, current_dir, True)
    await admin_audit_service.record_event(
        context,
        request=request,
        category="deletion",
        action="attachment.delete",
        target_type="attachment",
        target_id=attachment_id,
        target_name=str(record.get("file_name") or attachment_id),
        document_id=str(document["id"]),
        summary=f"删除文档「{document.get('file_name')}」的补充附件「{record.get('file_name') or attachment_id}」",
        details={"attachment_id": attachment_id},
    )
    return {"deleted": True, "id": attachment_id}


async def list_attachments(request: Any, context: Any) -> dict[str, Any]:
    """Return one page of attachments belonging to the current user's report."""
    store = _store(context)
    document = await _require_document(context, store)
    params = request.query_params
    result = await store.list_attachments_page(document["id"], _user_id(context),
        page=_query_int(params, "page", 1, maximum=2**31-1), page_size=_query_int(params, "page_size", 20))
    return {**result, "items": [_attachment_response(item) for item in result["items"]]}


async def batch_delete_attachments(request: Any, context: Any) -> dict[str, Any]:
    """Delete explicit current-report attachments independently with ownership checks."""
    store = _store(context)
    document = await _require_document(context, store)
    payload = await request.json()
    ids = _selection_ids(payload.get("ids"), "ids")
    running = document.get("status") in {"running", "preparing"} or is_document_audit_active(store, document["id"])
    results = []
    for ident in ids:
        if running:
            results.append({"id": ident, "success": False, "error_code": "document_running", "message": "Audit is running."})
            continue
        try:
            record = await store.delete_attachment_record(document["id"], ident, _user_id(context))
        except ProviderError as exc:
            results.append({"id": ident, "success": False, "error_code": exc.code, "message": exc.detail})
            continue
        if record is None:
            results.append({"id": ident, "success": False, "error_code": "not_found", "message": "Attachment not found."})
            continue
        directory = (_document_dir(context, str(document["id"])) / "attachments" / ident).resolve()
        try:
            directory.relative_to(_document_dir(context, str(document["id"])).resolve())
        except ValueError:
            results.append({"id": ident, "success": False, "error_code": "file_forbidden", "message": "Attachment could not be removed."})
            continue
        await run_in_bg_preview(shutil.rmtree, directory, True)
        results.append({"id": ident, "success": True, "error_code": "", "message": ""})
    succeeded = sum(bool(item["success"]) for item in results)
    if succeeded:
        await admin_audit_service.record_event(
            context,
            request=request,
            category="deletion",
            action="attachment.batch_delete",
            target_type="attachment",
            target_id=",".join(r["id"] for r in results if r["success"])[:120],
            target_name=str(document.get("file_name") or ""),
            document_id=str(document["id"]),
            summary=f"批量删除文档「{document.get('file_name')}」的补充附件（成功 {succeeded} 份）",
            details={"succeeded": succeeded, "failed": len(results) - succeeded},
        )
    return {"items": results, "succeeded": succeeded, "failed": len(results) - succeeded}


async def regenerate_report(request: Any, context: Any) -> dict[str, Any]:
    """Regenerate an editable Word report from an owned document's saved model output."""
    store = _store(context)
    document = await _require_document(context, store)
    await start_report_regeneration(context, store, document)
    updated = await store.get(document["id"], _user_id(context)) or document
    return await _document_response(context, updated)


async def download_document(request: Any, context: Any) -> Response:
    """Return the original report file."""
    document = await _require_document(context, _store(context))
    data, path = await run_in_bg_preview(_read_owned_file, context, document["file_path"])
    media_type = CONTENT_TYPES.get(Path(path).suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    filename = quote(str(document["file_name"]))
    return Response(content=data, media_type=media_type, headers={
        "Content-Disposition": f"attachment; filename*=utf-8''{filename}",
        "X-Content-Type-Options": "nosniff",
    })


async def download_report(request: Any, context: Any) -> Response:
    """Return the saved HTML result preview without invoking the audit model."""
    store = _store(context)
    document = await _require_document(context, store)
    report_path = str(document.get("report_path") or "")
    if not report_path:
        raise ProviderError("Audit report is not ready", status_code=404, code="report_not_ready")
    stored_path = await run_in_bg_preview(_owned_file_path, context, report_path)
    preview_path = stored_path if stored_path.suffix.lower() == ".html" else stored_path.parent / "audit-report.html"
    data, path = await run_in_bg_preview(_read_owned_file, context, str(preview_path))
    headers = {"X-Content-Type-Options": "nosniff"}
    params = getattr(request, "query_params", {})
    verification = await run_in_bg_preview(_safe_read_owned_json, context, path.parent / "verification.json")
    attachments = None
    final_id = ""
    final_matches = {}
    error = ""
    if verification and (verification.get("findings") or verification.get("review_findings")):
        if Path(str(document.get("file_name") or "")).suffix.lower() in {".docx", ".doc", ".wps"}:
            attachments = await store.list_attachments(document["id"], _user_id(context))
            final_id = str(params.get("final_pdf") or "")
            if final_id:
                try:
                    mapping = await _attachment_finding_pages(document, final_id, context)
                    final_matches = mapping["findings"]
                except ProviderError as exc:
                    if exc.status_code not in (404, 422):
                        raise
                    error = "无法读取所选定稿 PDF，请检查附件并重新选择。"

    def _finalize_report_html_sync(raw_html: bytes) -> bytes:
        out_html = raw_html
        if verification and (verification.get("findings") or verification.get("review_findings")):
            embedded = params.get("embedded") == "1"
            delivery = _safe_read_owned_json(context, path.parent / "delivery.json") or {}
            out_html = link_report_pages(
                out_html,
                verification,
                embedded=embedded,
                audit_pdf=_owned_file_exists(context, document.get("desensitized_path")),
                captures=delivery.get("findings"),
                attachments=attachments,
                final_id=final_id,
                final_matches=final_matches,
                error=error,
            )
        return _replace_html_title(out_html, _report_preview_title(document, stored_path))

    data = await run_in_bg_preview(_finalize_report_html_sync, data)
    # Always allow user-activated popups (e.g., opening desensitized#page=N in a new tab)
    # while keeping scripts/forms/network completely disabled inside the sandboxed HTML report.
    headers["Content-Security-Policy"] = (
        "sandbox allow-popups allow-popups-to-escape-sandbox; default-src 'none'; "
        "img-src data: blob:; style-src 'unsafe-inline'; font-src data:; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    )
    filename = quote(_report_download_filename(document, stored_path, path), safe="")
    headers["Content-Disposition"] = f"inline; filename*=utf-8''{filename}"
    return Response(content=data, media_type="text/html; charset=utf-8", headers=headers)


async def download_report_file(request: Any, context: Any) -> Response:
    """Download the generated editable DOCX report."""
    document = await _require_document(context, _store(context))
    report_path = str(document.get("report_path") or "")
    if not report_path:
        raise ProviderError("Audit report is not ready", status_code=404, code="report_not_ready")
    data, path = await run_in_bg_preview(_read_owned_file, context, report_path)
    if path.suffix.lower() != ".docx":
        raise ProviderError("This historical report has no Word delivery file.", status_code=409,
                            code="word_report_unavailable")
    filename = quote(_report_download_filename(document, path, path), safe="")
    media_type = CONTENT_TYPES[".docx"]
    return Response(content=data, media_type=media_type, headers={
        "Content-Disposition": f"attachment; filename*=utf-8''{filename}",
        "X-Content-Type-Options": "nosniff",
    })


def _read_audit_telemetry(context: Any, run_dir: Path | None) -> dict[str, Any] | None:
    """Aggregate execution timings, precheck summary, and token/cost telemetry for a run."""
    if run_dir is None:
        return None
    telemetry: dict[str, Any] = {}
    wf_path = run_dir / "workflow.json"
    if _owned_file_exists(context, str(wf_path)):
        try:
            wf_data, _ = _read_owned_file(context, str(wf_path))
            wf = json.loads(wf_data.decode("utf-8"))
            if isinstance(wf, dict):
                if isinstance(wf.get("precheck"), dict):
                    telemetry["precheck"] = wf["precheck"]
                if isinstance(wf.get("index"), dict):
                    telemetry["index_mode"] = wf["index"].get("mode") or "full"
                    if wf["index"].get("fallback_reason"):
                        telemetry["index_fallback_reason"] = wf["index"]["fallback_reason"]
                if isinstance(wf.get("cross_group_plan"), dict):
                    telemetry["cross_plan_mode"] = wf["cross_group_plan"].get("mode") or "llm"
                reqs = wf.get("requests") if isinstance(wf.get("requests"), list) else []
                telemetry["llm_request_count"] = len(reqs)
                telemetry["llm_cumulative_seconds"] = round(
                    sum(float(r.get("duration_seconds") or 0.0) for r in reqs if isinstance(r, dict)), 2,
                )
        except Exception:
            pass
    usage_path = run_dir / "model-usage.json"
    if _owned_file_exists(context, str(usage_path)):
        try:
            usage_data, _ = _read_owned_file(context, str(usage_path))
            usage = json.loads(usage_data.decode("utf-8"))
            if isinstance(usage, dict):
                prompt_t = cached_t = comp_t = reason_t = 0
                cost_usd = 0.0
                for req in usage.get("requests") or []:
                    u = req.get("usage") if isinstance(req, dict) else None
                    if not isinstance(u, dict):
                        continue
                    prompt_t += int(u.get("prompt_tokens") or 0)
                    cached_t += int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
                    comp_t += int(u.get("completion_tokens") or 0)
                    reason_t += int((u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
                    cost_usd += float(u.get("cost") or 0.0)
                telemetry.update({
                    "elapsed_seconds": usage.get("elapsed_seconds"),
                    "prompt_tokens": prompt_t,
                    "cached_tokens": cached_t,
                    "cache_hit_ratio": round(cached_t / prompt_t, 4) if prompt_t else 0.0,
                    "completion_tokens": comp_t,
                    "reasoning_tokens": reason_t,
                    "total_tokens": prompt_t + comp_t,
                    "cost_usd": round(cost_usd, 5),
                })
        except Exception:
            pass
    return telemetry or None


def _parse_iso_dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _safe_read_owned_json(context: Any, path: Path) -> dict[str, Any] | None:
    if not _owned_file_exists(context, str(path)):
        return None
    try:
        raw, _ = _read_owned_file(context, str(path))
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (OSError, UnicodeDecodeError, ValueError, ProviderError):
        return None


def _resolve_document_run_dir(context: Any, document: dict[str, Any]) -> Path | None:
    """Resolve the active or latest run directory strictly inside provider report storage."""
    doc_dir = _document_dir(context, str(document["id"]), document)
    candidates: list[Path] = []
    attempt_id = str(document.get("snapshot_attempt_id") or "").strip()
    if attempt_id and Path(attempt_id).name == attempt_id:
        candidates.append(doc_dir / "runs" / attempt_id)
    raw_report_path = str(document.get("report_path") or "").strip()
    if raw_report_path:
        candidates.append(Path(raw_report_path).parent)
    for cand in candidates:
        try:
            resolved = cand.resolve()
            if _is_within_owned_roots(context, resolved, doc_dir) and resolved.is_dir():
                return resolved
        except (OSError, ValueError):
            continue
    runs_dir = doc_dir / "runs"
    try:
        resolved_runs = runs_dir.resolve()
        if _is_within_owned_roots(context, resolved_runs, doc_dir) and resolved_runs.is_dir():
            subdirs = [p for p in resolved_runs.iterdir() if p.is_dir()]
            if subdirs:
                return max(subdirs, key=lambda p: p.stat().st_mtime)
    except (OSError, ValueError):
        pass
    return None


def _normalize_stage_status(raw: Any, default: str = "pending") -> str:
    value = str(raw or "").strip().lower()
    if value in {"complete", "completed", "done", "received"}:
        return "complete"
    if value in {"running", "in_progress", "repair_pending"}:
        return "running"
    if value in {"needs_review", "partial"}:
        return "needs_review"
    if value in {"failed", "error", "cancelled", "invalid_format", "invalid_contract"}:
        return "failed"
    if value in {"skipped", "not_applicable"}:
        return "skipped"
    return default


_SAFE_DIAG_TYPES = (
    "ModelBindingError",
    "ModelRateLimitError",
    "ModelQuotaExceededError",
    "RateLimitError",
    "ProviderHttpRuntimeError",
    "APITimeoutError",
    "ReadTimeout",
    "TimeoutError",
    "ConnectError",
    "RuntimeError",
)
_SAFE_DIAG_CODE_RE = re.compile(r"\bcode=([a-z][a-z0-9_]{1,63})\b")
_SAFE_DIAG_STATUS_RE = re.compile(r"\bhttp_status=(\d{3})\b")
_SAFE_IDENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,63}$")
_RATE_LIMIT_DIAG_NAMES = frozenset({"ModelRateLimitError", "RateLimitError", "ModelQuotaExceededError"})


def _format_retry_after_human(raw_val: Any) -> str:
    if raw_val is None or isinstance(raw_val, bool):
        return ""
    try:
        secs = float(str(raw_val).strip())
    except ValueError:
        return ""
    if secs <= 65.0:
        return ""
    if secs >= 3600.0:
        hours = round(secs / 3600.0, 1)
        hours_txt = f"{int(hours)}" if hours == int(hours) else f"{hours:.1f}"
        return f"预计约 {hours_txt} 小时后恢复"
    mins = max(1, int(round(secs / 60.0)))
    return f"预计约 {mins} 分钟后恢复"


def _format_diagnostic_hint(
    diag: Any = None,
    *,
    error_type: str = "",
    error_code: str = "",
    raw_error: str = "",
    internal_error: str = "",
    is_visual: bool = False,
) -> str:
    """Turn structured stage diagnostics into a short, path-free user hint."""
    err_type = str(error_type or "").strip()
    err_code = str(error_code or "").strip()
    http_status = ""
    upstream_status = ""
    retry_after_hint = ""
    is_rate_limit = False

    def _inspect_meta(meta: Any) -> None:
        nonlocal upstream_status, retry_after_hint, is_rate_limit
        if not isinstance(meta, dict):
            return
        raw_up = meta.get("upstream_status")
        if not upstream_status and isinstance(raw_up, (int, str)):
            try:
                up_int = int(raw_up)
                if 100 <= up_int <= 599:
                    upstream_status = str(up_int)
                    if up_int == 429:
                        is_rate_limit = True
            except ValueError:
                pass
        if not retry_after_hint:
            for key in ("retry-after", "Retry-After", "retry_after"):
                hint_txt = _format_retry_after_human(meta.get(key))
                if hint_txt:
                    retry_after_hint = hint_txt
                    break

    def _inspect_chain(chain: Any) -> None:
        nonlocal err_type, is_rate_limit
        if not isinstance(chain, list):
            return
        for entry in chain:
            name = str(entry or "").strip()
            if name in _RATE_LIMIT_DIAG_NAMES:
                is_rate_limit = True
                if not err_type or err_type == "ProviderHttpRuntimeError":
                    err_type = name

    if isinstance(diag, dict):
        if not err_type:
            err_type = str(diag.get("type") or "").strip()
        if not err_code:
            err_code = str(diag.get("code") or "").strip()
        raw_status = diag.get("http_status") or diag.get("status")
        if isinstance(raw_status, int) and 100 <= raw_status <= 599:
            http_status = str(raw_status)
        _inspect_meta(diag.get("response_metadata"))
        _inspect_chain(diag.get("exception_chain"))
        causes = diag.get("causes")
        if isinstance(causes, list):
            for c_obj in causes:
                if not isinstance(c_obj, dict):
                    continue
                c_type = str(c_obj.get("type") or "").strip()
                if not err_type and c_type:
                    err_type = c_type
                if c_type in _RATE_LIMIT_DIAG_NAMES:
                    is_rate_limit = True
                    if err_type == "ProviderHttpRuntimeError" or not err_type:
                        err_type = c_type
                _inspect_meta(c_obj.get("response_metadata"))
                _inspect_chain(c_obj.get("exception_chain"))

    combined_raw = " ".join(part for part in (str(raw_error or ""), str(internal_error or "")) if part)
    if combined_raw:
        for rl_name in ("ModelRateLimitError", "ModelQuotaExceededError", "RateLimitError"):
            if rl_name in combined_raw:
                is_rate_limit = True
                if not err_type or err_type == "ProviderHttpRuntimeError":
                    err_type = rl_name
                break
        if not err_type:
            for candidate in _SAFE_DIAG_TYPES:
                if candidate in combined_raw:
                    err_type = candidate
                    break
        if not err_code:
            m_code = _SAFE_DIAG_CODE_RE.search(combined_raw)
            if m_code:
                err_code = m_code.group(1)
        if not http_status:
            m_status = _SAFE_DIAG_STATUS_RE.search(combined_raw)
            if m_status:
                http_status = m_status.group(1)

    is_payment_required = bool(
        upstream_status == "402"
        or http_status == "402"
        or (
            combined_raw
            and re.search(
                r"(?:\bHTTP\s*402\b|\bstatus[_\s=:]*402\b|402\s+Payment\s+Required|payment[_\s]+required|insufficient[_\s]+credits|more\s+credits)",
                combined_raw,
                re.IGNORECASE,
            )
        )
    )
    if is_payment_required:
        http_status = "402"
    elif is_rate_limit:
        http_status = "429"
    elif upstream_status:
        http_status = upstream_status

    if err_type and not _SAFE_IDENT_RE.fullmatch(err_type):
        err_type = ""
    if err_code and not _SAFE_IDENT_RE.fullmatch(err_code):
        err_code = ""
    if not (err_type or err_code or http_status):
        return ""
    if err_type == "ModelBindingError" or err_code == "vision_model_not_configured":
        if is_visual:
            return "ModelBindingError：未绑定已开启视觉（Vision）能力的可用模型，请在模型管理中勾选 Vision 并确认策略白名单"
        return "ModelBindingError：当前策略未绑定可用模型，请检查模型配置与策略白名单"
    head = " · ".join(p for p in (err_type, err_code, f"HTTP {http_status}" if http_status else "") if p)
    if err_type in {"TimeoutError", "ReadTimeout", "APITimeoutError"} or "timeout" in err_code.lower():
        return f"{head}（模型响应超时）"
    if err_code in {"text_model_incomplete", "visual_model_incomplete"}:
        return f"{head}（模型输出中断或上游异常）"
    if err_code in {"text_model_empty", "visual_model_empty"}:
        return f"{head}（模型返回空内容）"
    if is_payment_required or http_status == "402":
        return f"{head}（模型账户余额或可用额度不足，请充值或切换模型）"
    if is_rate_limit or err_type in _RATE_LIMIT_DIAG_NAMES or http_status == "429":
        suffix = f"，{retry_after_hint}" if retry_after_hint else ""
        return f"{head}（触发上游限流或配额已达上限{suffix}）"
    return head


def _collect_stage_error_hint(*items: Any, is_visual: bool = False) -> str:
    """Extract up to two distinct sanitized error hints from stage JSON records."""
    hints: list[str] = []
    for item in items:
        if isinstance(item, str):
            hint = _format_diagnostic_hint(raw_error=item, is_visual=is_visual)
            if hint and hint not in hints:
                hints.append(hint)
        elif isinstance(item, dict):
            hint = _format_diagnostic_hint(
                item.get("diagnostics"),
                error_type=str(item.get("error_type") or ""),
                error_code=str(item.get("error_code") or ""),
                raw_error=str(item.get("error") or ""),
                internal_error=str(item.get("internal_error") or ""),
                is_visual=is_visual,
            )
            if hint and hint not in hints:
                hints.append(hint)
            for sub_key in ("contract_errors", "errors", "attempts"):
                sub_val = item.get(sub_key)
                if isinstance(sub_val, list):
                    for sub in sub_val:
                        sub_hint = _format_diagnostic_hint(
                            sub.get("diagnostics") if isinstance(sub, dict) else None,
                            error_type=str(sub.get("error_type") or "") if isinstance(sub, dict) else "",
                            error_code=str(sub.get("error_code") or "") if isinstance(sub, dict) else "",
                            raw_error=sub if isinstance(sub, str) else str(sub.get("error") or "") if isinstance(sub, dict) else "",
                            internal_error=str(sub.get("internal_error") or "") if isinstance(sub, dict) else "",
                            is_visual=is_visual,
                        )
                        if sub_hint and sub_hint not in hints:
                            hints.append(sub_hint)
        if len(hints) >= 2:
            break
    return "；".join(hints[:2])


def _model_elapsed_seconds(requests: list[dict[str, Any]], start: datetime | None,
                           end: datetime | None, *, running: bool) -> float | None:
    """Measure the union of in-flight model request intervals within this audit attempt."""
    if end is None:
        return None
    intervals = []
    for request in requests:
        opened = _parse_iso_dt(request.get("started_at"))
        closed = _parse_iso_dt(request.get("completed_at"))
        if closed is None and running and request.get("status", "running") == "running":
            closed = end
        if opened is None or closed is None:
            continue
        lower, upper = max(opened, start) if start else opened, min(closed, end)
        if lower <= upper:
            intervals.append((lower, upper))
    if not intervals:
        return None
    elapsed = 0.0
    previous_end = None
    for lower, upper in sorted(intervals):
        if previous_end is not None:
            lower = max(lower, previous_end)
        if lower < upper:
            elapsed += (upper - lower).total_seconds()
        if previous_end is None or upper > previous_end:
            previous_end = upper
    return round(elapsed, 1)


def _can_retry_incomplete_projects(workflow: dict[str, Any] | None, document: dict[str, Any]) -> bool:
    """Offer a targeted retry when a frozen run has both completed and failed projects."""
    if document.get("status") not in {"completed", "failed"} or not document.get("snapshot_attempt_id"):
        return False
    if not workflow or workflow.get("project_replay_version") != 1:
        return False
    statuses = {p.get("status") for p in workflow.get("projects", []) if isinstance(p, dict)}
    return "complete" in statuses and bool(statuses & {"failed", "cancelled"})


def _build_document_progress_payload(context: Any, document: dict[str, Any]) -> dict[str, Any]:
    """Assemble safe, path-free stage progress from persisted run artifacts."""
    doc_id = str(document["id"])
    doc_status = str(document.get("status") or "pending")
    doc_dir = _document_dir(context, doc_id, document)
    reserving = doc_status == "running" and document.get("progress") == 1
    # Reservation precedes snapshot publication. The row can still refer to the previous run.
    run_dir = None if reserving else _resolve_document_run_dir(context, document)
    snapshot_path = run_dir / "library" / "audit-library-snapshot.json" if run_dir else None
    snapshot_data = _safe_read_owned_json(context, snapshot_path) if snapshot_path else None
    exec_plan_data = _safe_read_owned_json(context, run_dir / "library" / "rules" / "selected" / "execution_plan.json") if run_dir else None
    rules_pack_data = _safe_read_owned_json(context, run_dir / "library" / "rules" / "selected" / "pack.json") if run_dir else None
    prep_folder = Path(str(document.get("desensitized_path") or "")).parent.name
    if not re.fullmatch(r"prepared-v[0-9]+", prep_folder):
        prep_folder = "prepared-v10"  # Legacy records can lack the prepared PDF path.
    prep_data = _safe_read_owned_json(context, doc_dir / prep_folder / "preparation.json")
    if prep_data is None and run_dir is not None:
        prep_data = _safe_read_owned_json(context, run_dir / "preparation.json")
    mat_vis_data = _safe_read_owned_json(context, run_dir / "material-visual" / "material-visual.json") if run_dir else None
    vis_data = _safe_read_owned_json(context, run_dir / "visual" / "visual.json") if run_dir else None
    idx_stage_data = _safe_read_owned_json(context, run_dir / "index" / "index-stage.json") if run_dir else None
    idx_json_data = _safe_read_owned_json(context, run_dir / "index.json") if run_dir else None
    if idx_json_data is None and run_dir is not None:
        idx_json_data = _safe_read_owned_json(context, run_dir / "index" / "index.json")
    wf_data = _safe_read_owned_json(context, run_dir / "workflow.json") if run_dir else None
    model_data = _safe_read_owned_json(context, run_dir / "model-requests.json") if run_dir else None
    precheck_file_data = _safe_read_owned_json(context, run_dir / "precheck-facts.json") if run_dir else None
    delivery_data = _safe_read_owned_json(context, run_dir / "delivery.json") if run_dir else None
    completion_data = _safe_read_owned_json(context, run_dir / "completion.json") if run_dir else None
    slot_data = _safe_read_owned_json(context, run_dir / "slot-acquired.json") if run_dir else None
    telemetry = _read_audit_telemetry(context, run_dir)

    updated = _parse_iso_dt(document.get("updated_at"))
    started = _parse_iso_dt((snapshot_data or {}).get("audit_started_at"))
    regenerating = doc_status == "running" and bool(document.get("report_path"))
    if reserving or regenerating:
        # A local Word regeneration retains the old artifact while it renders.
        started = updated
    elapsed_seconds = None
    ended = None
    if doc_status in {"running", "completed", "failed"}:
        ended = datetime.now(timezone.utc) if doc_status == "running" else updated
        if doc_status == "completed":
            ended = (_parse_iso_dt((delivery_data or {}).get("report_generated_at"))
                     or _parse_iso_dt(document.get("report_generated_at")) or ended)
        if started is None and snapshot_data is not None and ended:
            # Legacy snapshots normally retain their freeze time. A restored file can be newer than the run.
            try:
                frozen = datetime.fromtimestamp(snapshot_path.stat().st_mtime, timezone.utc)
            except OSError:
                frozen = None
            started = frozen if frozen and frozen <= ended else _parse_iso_dt(document.get("created_at"))
        if started and ended:
            elapsed_seconds = round(max(0.0, (ended - started).total_seconds()), 1)

    wf = wf_data or {}
    reqs = [r for r in (wf.get("requests") or []) if isinstance(r, dict)]
    recorded_calls = (model_data or {}).get("requests")
    model_requests = reqs if not isinstance(recorded_calls, list) else [
        item for item in recorded_calls if isinstance(item, dict)
    ]
    model_seconds = None if regenerating else _model_elapsed_seconds(
        model_requests, started, ended, running=doc_status == "running",
    )
    queue_wait_seconds: float | None = None
    if not regenerating and started is not None and ended is not None:
        exec_started = _parse_iso_dt((slot_data or {}).get("execution_started_at"))
        if exec_started is None and model_requests:
            mr_starts = [
                dt for dt in (_parse_iso_dt(item.get("started_at")) for item in model_requests)
                if dt is not None and dt >= started
            ]
            if mr_starts:
                exec_started = min(mr_starts)
        if exec_started is not None and started < exec_started <= ended:
            wait_sec = round((exec_started - started).total_seconds(), 1)
            if wait_sec >= 5.0:
                queue_wait_seconds = wait_sec
        elif (
            exec_started is None
            and doc_status == "running"
            and "已进入审核队列" in str(document.get("progress_text") or "")
        ):
            wait_sec = round(max(0.0, (ended - started).total_seconds()), 1)
            if wait_sec >= 5.0:
                queue_wait_seconds = wait_sec

    # Group workflow request timings by stage prefix
    req_by_stage: dict[str, list[dict[str, Any]]] = {}
    for req in reqs:
        st_name = str(req.get("stage") or "").strip()
        if st_name:
            req_by_stage.setdefault(st_name, []).append(req)

    # 1. Snapshot & rule execution plan
    _OPERATOR_LABELS = {
        "page_continuity_check": "页码连续性核对",
        "toc_and_section_check": "目录与章节序号核对",
        "report_id_consistency": "报告编号一致性",
        "id_relation_compare": "样品与报告编号关联",
        "date_chain_check": "日期与时间链核对",
        "excel_standard_lookup": "检测标准库查表",
        "standard_consistency_check": "检测标准写法一致性",
        "excel_ledger_lookup": "仪器设备台账查表",
        "equipment_date_conflict_check": "设备有效期与日期冲突",
        "env_format_and_numeric_check": "温湿度与数值精度",
    }
    _TRACK_MAP = {
        "code_precheck_llm_review": ("precheck", "自动预检"),
        "code_direct": ("direct", "自动直判"),
        "llm_semantic": ("semantic", "内容审核"),
        "llm_visual": ("visual", "图像审核"),
    }
    plan_rules_raw = [r for r in ((exec_plan_data or {}).get("rules") or []) if isinstance(r, dict)]
    plan_by_rule: dict[str, dict[str, Any]] = {}
    op_bound_rules: dict[str, list[str]] = {}
    for pr in plan_rules_raw:
        rid = str(pr.get("rule_id") or "").strip()
        if not rid:
            continue
        plan_by_rule[rid] = pr
        for op_entry in (pr.get("operators") or []):
            op_name = str(op_entry.get("name") if isinstance(op_entry, dict) else op_entry or "").strip()
            if op_name and rid not in op_bound_rules.setdefault(op_name, []):
                op_bound_rules[op_name].append(rid)

    exec_plan_summary: dict[str, Any] | None = None
    if isinstance((wf.get("precheck") or {}).get("execution_plan_summary"), dict):
        exec_plan_summary = wf["precheck"]["execution_plan_summary"]
    elif isinstance(exec_plan_data, dict) and isinstance(exec_plan_data.get("summary"), dict):
        exec_plan_summary = exec_plan_data["summary"]
    elif plan_rules_raw:
        exec_plan_summary = {
            "total_rules": len(plan_rules_raw),
            "code_precheck_llm_review": sum(1 for r in plan_rules_raw if r.get("audit_track") == "code_precheck_llm_review"),
            "code_direct": sum(1 for r in plan_rules_raw if r.get("audit_track") == "code_direct"),
            "llm_semantic": sum(1 for r in plan_rules_raw if r.get("audit_track") == "llm_semantic"),
            "llm_visual": sum(1 for r in plan_rules_raw if r.get("audit_track") == "llm_visual"),
        }

    pack_rules_raw = [r for r in ((rules_pack_data or {}).get("rules") or []) if isinstance(r, dict)]
    parsed_rules: list[dict[str, Any]] = []
    if pack_rules_raw:
        for item in pack_rules_raw:
            rid = str(item.get("id") or "").strip()
            if not rid:
                continue
            src_fields = item.get("source_fields") if isinstance(item.get("source_fields"), dict) else {}
            module = str(src_fields.get("审核模块") or src_fields.get("模块") or item.get("module") or "").strip()
            if module == "选中文档规则":
                module = ""
            raw_title = str(item.get("source_title") or item.get("title") or rid).strip()
            clean_title = re.sub(r"[（(]来源[：:][^）)]*[）)]\s*$", "", raw_title).strip() or raw_title
            pr = plan_by_rule.get(rid, {})
            track_key, track_label = _TRACK_MAP.get(str(pr.get("audit_track") or ""), ("semantic", "内容审核"))
            parsed_rules.append({
                "id": rid,
                "module": module[:24],
                "title": clean_title[:80],
                "severity": str(item.get("severity") or "").strip().upper(),
                "track": track_key,
                "track_label": track_label,
                "source": Path(str(item.get("source_document_name") or "")).name if item.get("source_document_name") else "",
                "source_no": str(item.get("source_rule_id") or "").strip(),
            })
    elif plan_rules_raw:
        for pr in plan_rules_raw:
            rid = str(pr.get("rule_id") or "").strip()
            if not rid:
                continue
            raw_title = str(pr.get("title") or rid).strip()
            clean_title = re.sub(r"[（(]来源[：:][^）)]*[）)]\s*$", "", raw_title).strip() or raw_title
            track_key, track_label = _TRACK_MAP.get(str(pr.get("audit_track") or ""), ("semantic", "内容审核"))
            parsed_rules.append({
                "id": rid,
                "module": "",
                "title": clean_title[:80],
                "severity": "",
                "track": track_key,
                "track_label": track_label,
                "source": "",
                "source_no": "",
            })

    snap_materials = [m for m in ((snapshot_data or {}).get("materials") or []) if isinstance(m, dict)]
    snap_mats = len(snap_materials)
    rule_files: list[str] = []
    for m in snap_materials:
        if str(m.get("kind") or "") == "audit_rules":
            fname = Path(str(m.get("filename") or m.get("file_name") or "")).name
            if fname and fname not in rule_files:
                rule_files.append(fname)
    if not rule_files:
        for pr in parsed_rules:
            if pr.get("source") and pr["source"] not in rule_files:
                rule_files.append(pr["source"])
    if snapshot_data is not None:
        total_rules = int((exec_plan_summary or {}).get("total_rules") or len(parsed_rules) or len(wf.get("rule_ids") or []) or 0)
        other_mats = max(0, snap_mats - len(rule_files))
        if rule_files:
            rf_txt = "、".join(rule_files[:2]) + (f" 等 {len(rule_files)} 份" if len(rule_files) > 2 else "")
            snap_detail = f"规则文件：{rf_txt}" + (f"（解析 {total_rules} 条规则）" if total_rules else "")
            if other_mats:
                snap_detail += f" · 配套资料 {other_mats} 份"
        else:
            snap_detail = f"已确认 {snap_mats} 份资料" + (f" · {total_rules} 条审核规则" if total_rules else "")
        snap_stage: dict[str, Any] = {
            "key": "snapshot", "label": "审核资料与规则准备", "status": "complete",
            "completed": 1, "total": 1, "duration_seconds": None, "detail": snap_detail,
        }
        if rule_files:
            snap_stage["rule_files"] = rule_files
        if parsed_rules:
            snap_stage["parsed_rules"] = parsed_rules
    elif doc_status == "running":
        snap_stage = {"key": "snapshot", "label": "审核资料与规则准备", "status": "running", "completed": 0, "total": 1, "duration_seconds": None, "detail": "正在准备审核资料与规则"}
    else:
        snap_stage = {"key": "snapshot", "label": "审核资料与规则准备", "status": "pending", "completed": 0, "total": 1, "duration_seconds": None, "detail": ""}

    # 2. Desensitized PDF content parsing / preparation
    has_desens = bool(document.get("desensitized_path")) or prep_data is not None
    page_count = int(wf.get("page_count") or (prep_data or {}).get("prepared_page_count") or (prep_data or {}).get("pages") or document.get("pages") or 0)
    if has_desens:
        prep_dur = (prep_data or {}).get("duration_seconds")
        prep_stage = {
            "key": "prepare", "label": "脱敏文档内容解析", "status": "complete",
            "completed": page_count or 1, "total": page_count or 1,
            "duration_seconds": round(float(prep_dur), 2) if isinstance(prep_dur, (int, float)) else None,
            "detail": f"已完成 {page_count} 页内容解析" if page_count else "脱敏文档已解析就绪",
        }
    elif doc_status == "running" and snap_stage["status"] == "complete":
        prep_stage = {"key": "prepare", "label": "脱敏文档内容解析", "status": "running", "completed": 0, "total": page_count or 1, "duration_seconds": None, "detail": "正在解析已确认的脱敏文档内容"}
    else:
        prep_stage = {"key": "prepare", "label": "脱敏文档内容解析", "status": "pending", "completed": 0, "total": page_count or 1, "duration_seconds": None, "detail": ""}

    # 3. Material embedded image visual
    if mat_vis_data is not None:
        mv_imgs = mat_vis_data.get("images") if isinstance(mat_vis_data.get("images"), list) else []
        mv_status = _normalize_stage_status(mat_vis_data.get("status"), "running")
        mv_done = len(mv_imgs) if mv_status == "complete" else sum(
            1 for item in mv_imgs if isinstance(item, dict) and _normalize_stage_status(item.get("status")) == "complete"
        )
        mv_detail = f"已识别 {len(mv_imgs)} 张资料图片" if mv_imgs else "无参考资料图片"
        mv_stage = {
            "key": "material_visual", "label": "参考资料图片识别",
            "status": "skipped" if (mv_status == "complete" and not mv_imgs) else mv_status,
            "completed": mv_done if mv_imgs else 1, "total": len(mv_imgs) or 1,
            "duration_seconds": None, "detail": mv_detail,
        }
        if mv_status in {"failed", "needs_review"}:
            mv_hint = _collect_stage_error_hint(mat_vis_data, is_visual=True)
            if mv_hint:
                mv_stage["error_hint"] = mv_hint
    elif vis_data is not None or wf_data is not None or doc_status == "completed":
        mv_stage = {"key": "material_visual", "label": "参考资料图片识别", "status": "skipped", "completed": 0, "total": 0, "duration_seconds": None, "detail": "无参考资料图片"}
    else:
        mv_stage = {"key": "material_visual", "label": "参考资料图片识别", "status": "pending", "completed": 0, "total": 0, "duration_seconds": None, "detail": ""}

    # 4. Report page visual review
    if vis_data is not None:
        raw_vis_status = str(vis_data.get("status") or "").strip().lower()
        if raw_vis_status == "skipped":
            vis_stage = {
                "key": "visual", "label": "报告页面图像核查", "status": "skipped",
                "completed": 0, "total": 0,
                "duration_seconds": 0.0, "detail": "报告无待核查图片页，已自动跳过",
            }
        else:
            v_pages = [p for p in (vis_data.get("pages") or []) if isinstance(p, dict)]
            v_groups = [g for g in (vis_data.get("groups") or []) if isinstance(g, dict)]
            v_total = int(vis_data.get("page_count") or len(v_pages) or page_count or 0)
            v_errs = len(vis_data.get("errors") or [])
            v_status = _normalize_stage_status(vis_data.get("status"), "running")
            is_selective_vis = bool(vis_data.get("only_visual_pages")) and isinstance(vis_data.get("candidate_pages"), list)
            if is_selective_vis:
                cand_set = {int(x) for x in vis_data["candidate_pages"] if isinstance(x, int)}
                cand_total = len(cand_set)
                cand_done = sum(
                    1 for p in v_pages
                    if p.get("page") in cand_set and _normalize_stage_status(p.get("status")) == "complete"
                )
                if v_status == "complete" and cand_total and cand_done == 0:
                    cand_done = cand_total
                skipped_cnt = max(0, v_total - cand_total)
                skip_note = f"（其余 {skipped_cnt} 页纯文字已跳过）" if skipped_cnt else ""
                detail_parts = [f"已核查 {cand_done}/{cand_total} 页含图页{skip_note}"] if cand_total else []
                v_done_display, v_total_display = cand_done, cand_total
            else:
                v_done = sum(1 for p in v_pages if _normalize_stage_status(p.get("status")) == "complete")
                if v_status == "complete" and v_total and v_done == 0:
                    v_done = v_total
                detail_parts = [f"已核查 {v_done}/{v_total} 页"] if v_total else []
                v_done_display, v_total_display = v_done, v_total
            if v_errs:
                detail_parts.append(f"{v_errs} 页识别异常")
            vis_stage = {
                "key": "visual", "label": "报告页面图像核查", "status": v_status,
                "completed": v_done_display, "total": v_total_display,
                "duration_seconds": None, "detail": " · ".join(detail_parts),
            }
            if v_status in {"failed", "needs_review"} or v_errs > 0:
                v_hint = _collect_stage_error_hint(vis_data, *v_groups, is_visual=True)
                if v_hint:
                    vis_stage["error_hint"] = v_hint
    elif wf_data is not None or doc_status == "completed":
        vis_stage = {"key": "visual", "label": "报告页面图像核查", "status": "complete" if doc_status == "completed" else "skipped", "completed": page_count, "total": page_count, "duration_seconds": None, "detail": ""}
    elif doc_status == "running" and prep_stage["status"] == "complete":
        vis_stage = {"key": "visual", "label": "报告页面图像核查", "status": "running", "completed": 0, "total": page_count, "duration_seconds": None, "detail": "正在准备页面图像"}
    else:
        vis_stage = {"key": "visual", "label": "报告页面图像核查", "status": "pending", "completed": 0, "total": page_count, "duration_seconds": None, "detail": ""}

    # 5. Directory & project index
    idx_meta = (idx_stage_data.get("index") if isinstance(idx_stage_data, dict) and isinstance(idx_stage_data.get("index"), dict) else None) or (wf.get("index") if isinstance(wf.get("index"), dict) else None)
    idx_reqs = [r for r in reqs if str(r.get("stage") or "").startswith("index")]
    idx_dur = round(sum(float(r.get("duration_seconds") or 0.0) for r in idx_reqs), 1) if any(r.get("duration_seconds") for r in idx_reqs) else None
    if idx_dur is None and isinstance(idx_meta, dict) and isinstance(idx_meta.get("duration_seconds"), (int, float)):
        idx_dur = round(float(idx_meta["duration_seconds"]), 2)
    discovered_projects = [p for p in ((idx_json_data or {}).get("projects") or wf.get("projects") or []) if isinstance(p, dict)]
    if idx_meta is not None:
        chunks = [c for c in (idx_meta.get("chunks") or []) if isinstance(c, dict)]
        idx_status = _normalize_stage_status(idx_meta.get("status"), "running")
        if chunks:
            c_done = sum(1 for c in chunks if _normalize_stage_status(c.get("status")) == "complete")
            c_total = len(chunks)
        else:
            c_done, c_total = (1, 1) if idx_status == "complete" else (0, 1)
        idx_mode = str(idx_meta.get("mode") or "")
        if discovered_projects:
            idx_detail = (
                f"目录快速识别 · 已识别 {len(discovered_projects)} 个检测项目"
                if idx_mode == "local_toc_fast_path"
                else f"已识别 {len(discovered_projects)} 个检测项目"
            )
        else:
            idx_detail = "已完成目录与项目识别" if idx_status == "complete" else "正在识别目录与检测项目"
        idx_stage = {
            "key": "index", "label": "目录与检测项目识别", "status": idx_status,
            "completed": c_done, "total": c_total,
            "duration_seconds": idx_dur, "detail": idx_detail,
        }
    elif idx_reqs:
        done_ir = sum(1 for r in idx_reqs if r.get("status") == "received")
        idx_stage = {"key": "index", "label": "目录与检测项目识别", "status": "complete" if done_ir == len(idx_reqs) else "running", "completed": done_ir, "total": len(idx_reqs), "duration_seconds": idx_dur, "detail": "正在识别目录与检测项目"}
    elif doc_status == "running" and prep_stage["status"] == "complete":
        idx_stage = {"key": "index", "label": "目录与检测项目识别", "status": "running", "completed": 0, "total": 1, "duration_seconds": None, "detail": "准备识别报告目录"}
    else:
        idx_stage = {"key": "index", "label": "目录与检测项目识别", "status": "pending", "completed": 0, "total": 1, "duration_seconds": None, "detail": ""}

    # 6. Local deterministic operator precheck
    pre_ops_payload = (precheck_file_data or {}).get("operators") if isinstance(precheck_file_data, dict) else {}
    if not isinstance(pre_ops_payload, dict):
        pre_ops_payload = {}

    def _build_precheck_items(op_names: list[str], stage_status: str) -> tuple[list[dict[str, Any]], int]:
        items: list[dict[str, Any]] = []
        covered_rules: set[str] = set()
        for op_name in op_names:
            op_key = str(op_name or "").strip()
            if not op_key:
                continue
            bound = list(op_bound_rules.get(op_key) or [])
            covered_rules.update(bound)
            op_info = pre_ops_payload.get(op_key) if isinstance(pre_ops_payload.get(op_key), dict) else {}
            op_summary = str(op_info.get("summary") or "").strip()[:120]
            tip_parts = []
            if bound:
                tip_parts.append(f"对应规则：{'、'.join(bound)}")
            if op_summary:
                tip_parts.append(f"预检结果：{op_summary}")
            items.append({
                "id": _OPERATOR_LABELS.get(op_key, op_key),
                "operator": op_key,
                "status": stage_status,
                "rule_count": len(bound) if bound else None,
                "rule_ids": bound,
                "title": " | ".join(tip_parts),
            })
        return items, len(covered_rules)

    pre_meta = wf.get("precheck") if isinstance(wf.get("precheck"), dict) else None
    if pre_meta is not None:
        ops = [str(x) for x in (pre_meta.get("active_operators") or []) if str(x).strip()]
        p_status = _normalize_stage_status(pre_meta.get("status"), "complete")
        p_dur = pre_meta.get("duration_seconds")
        pre_items, covered_cnt = _build_precheck_items(ops, p_status)
        cov_txt = f"（覆盖 {covered_cnt} 条规则）" if covered_cnt else ""
        p_detail = f"已完成 {len(ops)} 类自动预检{cov_txt}" if p_status == "complete" else f"正在执行自动预检（共 {len(ops)} 类）"
        pre_stage = {
            "key": "precheck", "label": "规则自动预检", "status": p_status,
            "completed": len(ops) if p_status == "complete" else 0, "total": len(ops),
            "duration_seconds": round(float(p_dur), 3) if isinstance(p_dur, (int, float)) else None,
            "detail": p_detail, "items": pre_items,
        }
    elif pre_ops_payload:
        ops = list(pre_ops_payload.keys())
        pre_items, covered_cnt = _build_precheck_items(ops, "complete")
        cov_txt = f"（覆盖 {covered_cnt} 条规则）" if covered_cnt else ""
        pre_stage = {
            "key": "precheck", "label": "规则自动预检", "status": "complete",
            "completed": len(ops), "total": len(ops), "duration_seconds": None,
            "detail": f"已完成 {len(ops)} 类自动预检{cov_txt}", "items": pre_items,
        }
    else:
        pre_stage = {"key": "precheck", "label": "规则自动预检", "status": "pending", "completed": 0, "total": 0, "duration_seconds": None, "detail": "", "items": []}

    # 7. Per-project concurrent review
    wf_projects = [p for p in (wf.get("projects") or []) if isinstance(p, dict)]
    proj_items: list[dict[str, Any]] = []
    incomplete_projects: list[dict[str, str]] = []
    for proj in wf_projects:
        pid = str(proj.get("id") or "").strip()
        p_reqs = [r for k, lst in req_by_stage.items() if k == f"project-review:{pid}" or k.startswith(f"project-review:{pid}:") for r in lst]
        raw_st = _normalize_stage_status(proj.get("status"), "pending")
        if raw_st == "pending" and any(r.get("status") == "running" for r in p_reqs):
            raw_st = "running"
        if raw_st == "failed" and pid:
            internal_error = str(proj.get("internal_error") or "")
            proj_diag = proj.get("diagnostics") if isinstance(proj.get("diagnostics"), dict) else {}
            diag_blob = f"{internal_error} {proj.get('error') or ''} {json.dumps(proj_diag, ensure_ascii=False)}"
            if any(tok in diag_blob for tok in (
                "ModelQuotaExceededError", "ModelRateLimitError", "RateLimitError",
                "\"upstream_status\": 429", "http_status=429", "HTTP 429", "insufficient_quota",
            )):
                reason = "model_quota"
            elif "Evidence request correction exhausted" in internal_error or "evidence protocol" in internal_error:
                reason = "evidence_protocol"
            elif any(tok in diag_blob for tok in ("TimeoutError", "ReadTimeout", "APITimeoutError", "timed out")):
                reason = "timeout"
            elif proj.get("failure_kind") == "cancelled":
                reason = "cancelled"
            else:
                reason = "audit_incomplete"
            incomplete_projects.append({"id": pid, "title": str(proj.get("title") or "")[:80], "reason": reason})
        atts = [a for a in (proj.get("attempts") or []) if isinstance(a, dict)]
        repaired = len(atts) > 1 or any(a.get("status") == "invalid_contract" for a in atts)
        dur = proj.get("duration_seconds")
        if not isinstance(dur, (int, float)):
            d_sum = sum(float(r.get("duration_seconds") or 0.0) for r in p_reqs if isinstance(r.get("duration_seconds"), (int, float)))
            dur = d_sum if d_sum > 0 else None
        prov = proj.get("provenance") if isinstance(proj.get("provenance"), dict) else {}
        proj_items.append({
            "id": pid,
            "title": str(proj.get("title") or "")[:40],
            "status": raw_st,
            "provenance": _normalize_stage_status(prov.get("status"), "") if prov.get("status") else "",
            "attempts": len(atts) or len(p_reqs),
            "repaired": repaired,
            "reused": raw_st == "complete" and bool(p_reqs) and all(r.get("reused") is True for r in p_reqs),
            "evidence_rounds": int(proj.get("evidence_round_count") or 0),
            "duration_seconds": round(float(dur), 1) if isinstance(dur, (int, float)) else None,
        })
    if proj_items:
        p_done = sum(1 for x in proj_items if x["status"] in {"complete", "needs_review"})
        p_fail = sum(1 for x in proj_items if x["status"] == "failed")
        p_run = sum(1 for x in proj_items if x["status"] == "running")
        if p_done + p_fail == len(proj_items):
            p_overall = "needs_review" if (p_fail or any(x["status"] == "needs_review" for x in proj_items)) else "complete"
        elif p_run or p_done or p_fail:
            p_overall = "running"
        else:
            p_overall = "pending"
        p_durs = [x["duration_seconds"] for x in proj_items if isinstance(x["duration_seconds"], (int, float))]
        p_detail = f"已完成 {p_done}/{len(proj_items)} 个检测项目"
        if p_run:
            p_detail += f" · {p_run} 项审核中"
        if p_fail:
            p_detail += f" · {p_fail} 项未完成"
        proj_stage = {
            "key": "projects", "label": "分项检测审核", "status": p_overall,
            "completed": p_done, "total": len(proj_items),
            "duration_seconds": round(max(p_durs), 1) if (p_durs and p_overall != "pending") else None,
            "detail": p_detail, "items": proj_items,
        }
        if p_overall in {"failed", "needs_review"}:
            p_hint = _collect_stage_error_hint(
                *(p for p in wf_projects if _normalize_stage_status(p.get("status")) in {"failed", "needs_review"}),
                *(p.get("provenance") for p in wf_projects if isinstance(p.get("provenance"), dict)),
            )
            if p_hint:
                proj_stage["error_hint"] = p_hint
    elif idx_stage["status"] == "complete" and not discovered_projects and (
        str(wf.get("status") or "") in {"complete", "needs_review"}
        or str((wf.get("cross_group_plan") or {}).get("mode") or "") == "zero_projects_skip"
    ):
        proj_stage = {
            "key": "projects", "label": "分项检测审核", "status": "skipped",
            "completed": 0, "total": 0, "duration_seconds": 0.0,
            "detail": "未识别到检测项目，已直接跳过", "items": [],
        }
    else:
        proj_stage = {"key": "projects", "label": "分项检测审核", "status": "pending", "completed": 0, "total": len(discovered_projects), "duration_seconds": None, "detail": "", "items": []}

    # 8. Cross-group planning & concurrent verification
    cg_plan = wf.get("cross_group_plan") if isinstance(wf.get("cross_group_plan"), dict) else None
    wf_groups = [g for g in (wf.get("cross_groups") or []) if isinstance(g, dict)]
    cg_reqs = [r for r in reqs if str(r.get("stage") or "").startswith("cross-group-") and str(r.get("stage") or "") != "cross-group-plan"]
    plan_reqs = req_by_stage.get("cross-group-plan") or []
    plan_dur = round(sum(float(r.get("duration_seconds") or 0.0) for r in plan_reqs), 1) if any(r.get("duration_seconds") for r in plan_reqs) else None

    group_items: list[dict[str, Any]] = []
    if wf_groups:
        for idx_g, g in enumerate(wf_groups, 1):
            grp = g.get("group") if isinstance(g.get("group"), dict) else {}
            gid = str(grp.get("id") or f"G{idx_g}")
            prefix = f"cross-group-{idx_g:03d}"
            g_reqs = [r for k, lst in req_by_stage.items() if k == prefix or k.startswith(prefix + ":") for r in lst]
            g_atts = [a for a in (g.get("attempts") or []) if isinstance(a, dict)]
            g_dur_sum = sum(float(r.get("duration_seconds") or 0.0) for r in g_reqs if isinstance(r.get("duration_seconds"), (int, float)))
            group_items.append({
                "id": gid,
                "rule_count": len(grp.get("rule_ids") or []),
                "status": _normalize_stage_status(g.get("status"), "pending"),
                "attempts": len(g_atts) or len(g_reqs),
                "repaired": len(g_atts) > 1,
                "evidence_rounds": int(g.get("evidence_round_count") or 0),
                "duration_seconds": round(g_dur_sum, 1) if g_dur_sum > 0 else None,
            })
    elif cg_reqs:
        # Synthesize live running/received group chips while cross_groups list has not finalized yet
        grouped_reqs: dict[str, list[dict[str, Any]]] = {}
        for r in cg_reqs:
            base_stage = str(r.get("stage") or "").split(":", 1)[0]
            grouped_reqs.setdefault(base_stage, []).append(r)
        for base_stage in sorted(grouped_reqs):
            lst = grouped_reqs[base_stage]
            num_m = re.search(r"(\d+)$", base_stage)
            gid = f"G{int(num_m.group(1))}" if num_m else base_stage
            running_any = any(r.get("status") != "received" for r in lst)
            d_sum = sum(float(r.get("duration_seconds") or 0.0) for r in lst if isinstance(r.get("duration_seconds"), (int, float)))
            group_items.append({
                "id": gid,
                "rule_count": None,
                "status": "running" if running_any else "complete",
                "attempts": len(lst),
                "repaired": len(lst) > 1,
                "evidence_rounds": 0,
                "duration_seconds": round(d_sum, 1) if d_sum > 0 else None,
            })

    plan_mode = str((cg_plan or {}).get("mode") or "")
    cr_meta = wf.get("cross_review") if isinstance(wf.get("cross_review"), dict) else None
    if group_items:
        g_done = sum(1 for x in group_items if x["status"] in {"complete", "needs_review"})
        g_run = sum(1 for x in group_items if x["status"] == "running")
        g_warn = sum(1 for x in group_items if x["status"] in {"needs_review", "failed"})
        if wf_groups and g_run == 0 and g_done + sum(1 for x in group_items if x["status"] == "failed") == len(group_items):
            cg_status = "needs_review" if g_warn else "complete"
        else:
            cg_status = "running"
        cg_durs = [x["duration_seconds"] for x in group_items if isinstance(x["duration_seconds"], (int, float))]
        cg_parts = [p for p in (f"已完成 {g_done}/{len(group_items)} 组核查", f"{g_run} 组核查中" if g_run else "", f"{g_warn} 组待复核" if g_warn else "") if p]
        cg_stage = {
            "key": "cross_review", "label": "公共页与跨项目一致性核查", "status": cg_status,
            "completed": g_done, "total": len(group_items),
            "duration_seconds": round(max(cg_durs), 1) if cg_durs else plan_dur,
            "detail": " · ".join(cg_parts), "items": group_items,
        }
        if cg_status in {"failed", "needs_review"}:
            cg_hint = _collect_stage_error_hint(cg_plan, cr_meta, (cr_meta or {}).get("provenance"), *wf_groups)
            if cg_hint:
                cg_stage["error_hint"] = cg_hint
    elif cg_plan is not None or plan_reqs:
        raw_plan_st = str((cg_plan or {}).get("status") or "").strip().lower()
        p_st = _normalize_stage_status(raw_plan_st, "running")
        if (raw_plan_st == "skipped" or p_st in {"complete", "skipped"}) and not cg_reqs and not wf_groups:
            skip_detail = (
                "单项目报告（公共页已合并核查，无需跨项目对比）"
                if plan_mode == "single_project_skip_cross"
                else (
                    "未识别到检测项目，已直接跳过"
                    if plan_mode == "zero_projects_skip"
                    else "无需额外跨项目核查"
                )
            )
            cg_stage = {
                "key": "cross_review", "label": "公共页与跨项目一致性核查",
                "status": "skipped", "completed": 0, "total": 0, "duration_seconds": 0.0,
                "detail": skip_detail, "items": [],
            }
        else:
            cg_stage = {
                "key": "cross_review", "label": "公共页与跨项目一致性核查",
                "status": "running" if p_st != "failed" else "failed",
                "completed": 0, "total": 1, "duration_seconds": plan_dur,
                "detail": "正在梳理公共页与跨项目核查项" if p_st != "complete" else "核查项已就绪，正在核查",
                "items": [],
            }
        if p_st in {"failed", "needs_review"}:
            cg_hint = _collect_stage_error_hint(cg_plan, cr_meta, (cr_meta or {}).get("provenance"))
            if cg_hint:
                cg_stage["error_hint"] = cg_hint
    else:
        cg_stage = {"key": "cross_review", "label": "公共页与跨项目一致性核查", "status": "pending", "completed": 0, "total": 0, "duration_seconds": None, "detail": "", "items": []}

    # 9. Global summary & report delivery
    summ_meta = wf.get("summary") if isinstance(wf.get("summary"), dict) else {}
    summ_reqs = [r for r in reqs if str(r.get("stage") or "").startswith("summary")]
    summ_st = _normalize_stage_status(summ_meta.get("status"), "pending")
    if summ_st == "pending" and any(r.get("status") != "received" for r in summ_reqs):
        summ_st = "running"
    summ_dur = round(sum(float(r.get("duration_seconds") or 0.0) for r in summ_reqs if isinstance(r.get("duration_seconds"), (int, float))), 1) if any(r.get("duration_seconds") for r in summ_reqs) else None
    if summ_dur is None and isinstance(summ_meta.get("duration_seconds"), (int, float)):
        summ_dur = round(float(summ_meta["duration_seconds"]), 1)

    if doc_status == "completed" or delivery_data is not None:
        deliv_findings = len((delivery_data or {}).get("findings") or [])
        with_img = sum(1 for f in ((delivery_data or {}).get("findings") or []) if isinstance(f, dict) and f.get("image"))
        ev_errs = len((delivery_data or {}).get("evidence_errors") or [])
        summ_mode = str(summ_meta.get("mode") or "")
        dedup_cnt = int(summ_meta.get("dedup_merged_count") or 0)
        if summ_mode == "local_zero_project_fast_path":
            summ_label = "未识别到检测项目，已快速生成结论"
        elif summ_mode == "local_single_project_fast_path":
            summ_label = "单项目本地快速汇总完成"
        elif summ_mode == "local_deterministic_summary":
            summ_label = f"本地汇总去重完成（合并 {dedup_cnt} 项重复）" if dedup_cnt > 0 else "本地综合汇总完成"
        else:
            summ_label = "AI 综合复核完成"
        d_parts = [summ_label]
        if deliv_findings:
            d_parts.append(f"证据截图 {with_img}/{deliv_findings}")
        if ev_errs:
            d_parts.append("部分证据定位待人工核对")
        d_parts.append("Word / HTML 报告已生成")
        sd_status = "needs_review" if (ev_errs or (completion_data or {}).get("completion_status") == "needs_review") else "complete"
        sd_stage = {"key": "summary_delivery", "label": "综合复核与报告生成", "status": sd_status, "completed": 2, "total": 2, "duration_seconds": summ_dur, "detail": " · ".join(d_parts)}
        if sd_status in {"failed", "needs_review"}:
            sd_hint = _collect_stage_error_hint(summ_meta)
            if sd_hint:
                sd_stage["error_hint"] = sd_hint
    elif summ_st in {"complete", "needs_review"}:
        summ_mode = str(summ_meta.get("mode") or "")
        done_prefix = "本地汇总已完成" if summ_mode in {"local_single_project_fast_path", "local_deterministic_summary"} else "AI 综合复核已完成"
        sd_stage = {"key": "summary_delivery", "label": "综合复核与报告生成", "status": "running", "completed": 1, "total": 2, "duration_seconds": summ_dur, "detail": f"{done_prefix}，正在本地生成证据截图与 Word / HTML 报告"}
    elif summ_st == "running":
        sd_stage = {"key": "summary_delivery", "label": "综合复核与报告生成", "status": "running", "completed": 0, "total": 2, "duration_seconds": summ_dur, "detail": "正在进行 AI 综合复核与结论汇总"}
    else:
        sd_stage = {"key": "summary_delivery", "label": "综合复核与报告生成", "status": "pending", "completed": 0, "total": 2, "duration_seconds": None, "detail": ""}

    # Pre-audit human desensitization confirmation basis (not an execution step inside AI audit)
    receipt_raw = desensitization_service.load_document_receipt(
        context.host, document, attempt_id=run_dir.name if run_dir else "",
    ) if getattr(context, "host", None) is not None else None
    receipt_pub = desensitization_service.sanitize_receipt_for_client(receipt_raw)
    desensitization_basis: dict[str, Any] | None = None
    if receipt_pub is not None:
        desensitization_basis = {
            "confirmation_id": str(receipt_pub.get("confirmation_id") or ""),
            "confirmed_by": str(receipt_pub.get("confirmed_by") or ""),
            "confirmed_at": str(receipt_pub.get("confirmed_at") or ""),
            "included_count": int(receipt_pub.get("included_count") or 0),
            "excluded_count": int(receipt_pub.get("excluded_count") or 0),
            "bundle_sha256": str(receipt_pub.get("bundle_sha256") or ""),
            "items": list(receipt_pub.get("items") or []),
        }

    stages = [snap_stage, prep_stage, mv_stage, vis_stage, idx_stage, pre_stage, proj_stage, cg_stage, sd_stage]
    if doc_status == "failed":
        # Mark the first active stage as failed so users immediately see where it stopped
        for st in stages:
            if st["status"] == "running":
                st["status"] = "failed"
                break

    actual_requests = [r for r in reqs if not r.get("reused")]
    llm_summary: dict[str, Any] = {
        "total_calls": len(actual_requests),
        "completed_calls": sum(1 for r in actual_requests if r.get("status") == "received"),
        "running_calls": sum(1 for r in actual_requests if r.get("status") == "running"),
        "cumulative_seconds": round(sum(float(r.get("duration_seconds") or 0.0) for r in actual_requests
                                        if isinstance(r.get("duration_seconds"), (int, float))), 1),
    }
    if isinstance(telemetry, dict):
        for k in ("total_tokens", "prompt_tokens", "cached_tokens", "cache_hit_ratio", "completion_tokens", "reasoning_tokens", "cost_usd"):
            if k in telemetry:
                llm_summary[k] = telemetry[k]

    raw_warnings: list[str] = []
    completion_is_complete = (
        isinstance(completion_data, dict) and completion_data.get("completion_status") == "complete"
    )
    warning_sources = (
        (completion_data.get("warnings"),)
        if completion_is_complete
        else ((completion_data or {}).get("warnings"), wf.get("warnings"))
    )
    for src in warning_sources:
        if isinstance(src, list):
            for w in src:
                text = str(w or "").strip()
                if text and text not in raw_warnings:
                    raw_warnings.append(text[:160])

    return {
        "document_id": doc_id,
        "file_name": str(document.get("file_name") or ""),
        "status": doc_status,
        "progress": min(100, max(0, int(document.get("progress") or 0))),
        "progress_text": str(document.get("progress_text") or ""),
        "pages": page_count,
        "created_at": document.get("created_at"),
        "updated_at": document.get("updated_at"),
        "report_generated_at": document.get("report_generated_at"),
        "elapsed_seconds": elapsed_seconds,
        "queue_wait_seconds": queue_wait_seconds,
        "model_elapsed_seconds": model_seconds,
        "model_elapsed_scope": ("all" if isinstance(recorded_calls, list) else "text") if model_seconds is not None else None,
        "has_run_data": run_dir is not None,
        "error_code": str(document.get("error_code") or ""),
        "error_message": str(document.get("error_message") or "")[:300],
        "execution_plan_summary": exec_plan_summary,
        "llm_summary": llm_summary,
        "incomplete_projects": incomplete_projects,
        "can_retry_incomplete_projects": _can_retry_incomplete_projects(wf, document),
        "warnings": raw_warnings[:12],
        "desensitization_basis": desensitization_basis,
        "stages": stages,
    }


async def document_progress(request: Any, context: Any) -> dict[str, Any]:
    """Return live or historical per-stage audit progress for an owned document."""
    store = _store(context)
    document = await _require_document(context, store)
    return _build_document_progress_payload(context, document)


async def document_results(request: Any, context: Any) -> dict[str, Any]:
    """Return the per-rule verdicts for one completed document."""
    store = _store(context)
    document = await _require_document(context, store)
    if document.get("status") != "completed":
        raise ProviderError("Audit results are not ready", status_code=404, code="results_not_ready")
    raw_report_path = str(document.get("report_path") or "").strip()
    report_path = Path(raw_report_path) if raw_report_path else None
    path = report_path.parent / "verification.json" if report_path is not None else _document_dir(context, document["id"]) / "verification.json"
    try:
        data, _verification_path = _read_owned_file(context, str(path))
    except ProviderError as exc:
        if exc.code == "file_not_found":
            raise ProviderError("Audit results are not ready", status_code=404, code="results_not_ready") from exc
        raise
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProviderError(f"Audit results are unreadable: {exc}", status_code=500, code="results_unreadable") from exc
    if not isinstance(payload, dict):
        raise ProviderError("Audit results are unreadable", status_code=500, code="results_unreadable")
    published_path = report_path.parent / "audit.md" if report_path is not None else None
    raw_path = report_path.parent / "audit-raw.md" if report_path is not None else None
    metadata_path = None
    if report_path is not None and report_path.suffix.lower() in {".pdf", ".docx"}:
        if _owned_file_exists(context, str(published_path)):
            metadata_path = published_path
        elif _owned_file_exists(context, str(raw_path)):
            metadata_path = raw_path
    if metadata_path is not None:
        # Refresh display metadata from the published normalized report so
        # preserved evidence and pending reasons remain visible in the results.
        raw_data, _ = _read_owned_file(context, str(metadata_path))
        required_ids = [item["rule"] for item in payload.get("results") or [] if isinstance(item, dict) and item.get("rule")]
        refreshed, summary = _llm_report_metadata(raw_data.decode("utf-8"), required_ids, allow_incomplete=True)
        completion: dict[str, Any] | None = None
        completion_path = report_path.parent / "completion.json"
        if _owned_file_exists(context, str(completion_path)):
            try:
                completion_data, _ = _read_owned_file(context, str(completion_path))
                parsed_completion = json.loads(completion_data.decode("utf-8"))
                if isinstance(parsed_completion, dict):
                    completion = parsed_completion
            except (UnicodeDecodeError, ValueError):
                completion = None
        previous_completeness = payload.get("completeness")
        if not isinstance(previous_completeness, dict):
            previous_completeness = {}
        pipeline_status = previous_completeness.get("pipeline_status")
        pipeline_warnings = previous_completeness.get("pipeline_warnings")
        if not isinstance(pipeline_warnings, list):
            pipeline_warnings = []
        if completion is not None and completion.get("completion_status") in {"complete", "needs_review"}:
            pipeline_status = completion["completion_status"]
            completion_warnings = completion.get("warnings")
            pipeline_warnings = [item for item in completion_warnings if isinstance(item, str)] if isinstance(completion_warnings, list) else []
        if pipeline_status == "needs_review":
            refreshed["completion_status"] = "needs_review"
            refreshed["warnings"] = list(dict.fromkeys([
                *refreshed.get("warnings", []), *pipeline_warnings,
            ]))
            refreshed["completeness"] = {
                **refreshed.get("completeness", {}),
                "pipeline_status": "needs_review",
                "pipeline_warnings": pipeline_warnings,
            }
        if refreshed != payload:
            temporary = _verification_path.with_name(f"{_verification_path.name}.{uuid.uuid4().hex}.tmp")
            try:
                temporary.write_text(json.dumps(refreshed, ensure_ascii=False, indent=2), encoding="utf-8")
                desensitization_service._replace_file_with_retry(temporary, _verification_path)
            finally:
                temporary.unlink(missing_ok=True)
        # The JSON file may have been refreshed before a prior DB update failed.
        # Compare against the stored row so a retry can repair the index.
        if any(document.get(key) != value for key, value in summary.items()):
            await store.update(document["id"], **summary)
        payload = refreshed
    results = [item for item in payload.get("results") or [] if isinstance(item, dict)]
    findings = [item for item in payload.get("findings") or [] if isinstance(item, dict)]
    counts = {"PASS": 0, "FAIL": 0, "REVIEW": 0, "NA": 0}
    for item in results:
        verdict = str(item.get("verdict") or "").upper()
        if verdict in counts:
            counts[verdict] += 1
    overall_verdict = payload.get("verdict")
    if not overall_verdict:
        if report_path is not None and report_path.suffix.lower() != ".pdf" and (counts["FAIL"] or counts["REVIEW"]):
            overall_verdict = "不通过"
        else:
            overall_verdict = "待复核（模型未给出结论）"
    response = {
        "document_id": document["id"],
        "file_name": document.get("file_name") or "",
        "verdict": overall_verdict,
        "counts": counts,
        "results": results,
        "findings": findings,
        "duplicate_findings": [item for item in payload.get("duplicate_findings") or [] if isinstance(item, dict)],
        "review_findings": [item for item in payload.get("review_findings") or [] if isinstance(item, dict)],
        "report_available": _owned_file_exists(context, str(document.get("report_path") or "")),
    }
    for key in ("completion_status", "warnings", "completeness"):
        if key in payload:
            response[key] = payload[key]
    telemetry = _read_audit_telemetry(context, report_path.parent if report_path is not None else None)
    if telemetry:
        response["telemetry"] = telemetry
    if "completion_status" not in response:
        response["completion_status"] = "needs_review"
        existing_warnings = payload.get("warnings")
        response["warnings"] = list(existing_warnings) if isinstance(existing_warnings, list) else []
        if not payload.get("verdict") and "overall_verdict_missing" not in response["warnings"]:
            response["warnings"].append("overall_verdict_missing")
        if "coverage_metadata_unavailable" not in response["warnings"]:
            response["warnings"].append("coverage_metadata_unavailable")
        response["completeness"] = {
            "overall_verdict": bool(payload.get("verdict")),
            "coverage_table": None,
        }
    return response


async def document_evidence(request: Any, context: Any) -> Response:
    """Return one rendered evidence screenshot for a completed document."""
    document = await _require_document(context, _store(context))
    name = str(context.path_params.get("evidence_name") or "").strip()
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise ProviderError("Evidence image not found", status_code=404, code="evidence_not_found")
    raw_report_path = str(document.get("report_path") or "").strip()
    report_path = Path(raw_report_path) if raw_report_path else None
    evidence_dir = report_path.parent / "evidence" if report_path is not None else _document_dir(context, document["id"]) / "evidence"
    data, _path = await run_in_bg_preview(_read_owned_file, context, str(evidence_dir / name))
    return Response(content=data, media_type="image/png", headers={
        "Cache-Control": "private, max-age=3600",
        "X-Content-Type-Options": "nosniff",
    })


async def delete_document(request: Any, context: Any) -> dict[str, Any]:
    """Delete one document and its provider-owned files (archiving desensitized artifacts for admin audit)."""
    store = _store(context)
    document = await _require_document(context, store)
    if document.get("status") in {"running", "preparing"} or is_document_audit_active(store, document["id"]):
        raise ProviderError("Cannot delete a document while its audit is running.", status_code=409, code="audit_running")
    doc_dir = _document_dir(context, document["id"], document)
    await admin_audit_service.archive_document_before_delete(context, document, request=request)
    deleted = await store.delete(document["id"], _user_id(context))
    if not deleted and (await store.get(document["id"], _user_id(context)) or {}).get("status") in {"running", "preparing"}:
        raise ProviderError("Cannot delete a document while its audit is running.", status_code=409, code="audit_running")
    if deleted:
        await run_in_bg_preview(shutil.rmtree, doc_dir, True)
        await admin_audit_service.record_event(
            context,
            request=request,
            category="deletion",
            action="document.delete",
            target_type="document",
            target_id=str(document["id"]),
            target_name=str(document.get("file_name") or ""),
            document_id=str(document["id"]),
            summary=f"删除待审文档「{document.get('file_name')}」（原文件已销毁，脱敏副本与审核记录已归档留痕）",
            details={"previous_status": document.get("status"), "file_name": document.get("file_name")},
        )
    return {"deleted": bool(deleted), "id": document["id"]}


async def batch_delete_documents(request: Any, context: Any) -> dict[str, Any]:
    """Delete explicit owner-scoped reports independently and preserve running items."""
    store = _store(context)
    payload = await request.json()
    ids = _selection_ids(payload.get("ids"), "ids")
    results = []
    for ident in ids:
        document = await store.get(ident, _user_id(context))
        if document is None:
            results.append({"id": ident, "success": False, "error_code": "not_found", "message": "Document not found."})
        elif document.get("status") in {"running", "preparing"} or is_document_audit_active(store, ident):
            results.append({"id": ident, "success": False, "error_code": "document_running", "message": "Audit is running."})
        else:
            doc_dir = _document_dir(context, ident, document)
            await admin_audit_service.archive_document_before_delete(context, document, request=request)
            if await store.delete(ident, _user_id(context)):
                await run_in_bg_preview(shutil.rmtree, doc_dir, True)
                await admin_audit_service.record_event(
                    context,
                    request=request,
                    category="deletion",
                    action="document.delete",
                    target_type="document",
                    target_id=str(ident),
                    target_name=str(document.get("file_name") or ident),
                    document_id=str(ident),
                    summary=f"删除待审文档「{document.get('file_name') or ident}」（原文件已销毁，脱敏副本与审核记录已归档留痕）",
                    details={"batch": True, "previous_status": document.get("status")},
                )
                results.append({"id": ident, "success": True, "error_code": "", "message": ""})
            else:
                results.append({"id": ident, "success": False, "error_code": "document_running", "message": "Audit is running."})
    succeeded = sum(bool(item["success"]) for item in results)
    return {"items": results, "succeeded": succeeded, "failed": len(results) - succeeded}


async def _validate_shared_standard_ids_only(context: Any, standard_ids: list[str]) -> list[dict[str, Any]]:
    """Validate explicit shared standard IDs (accessible, readable, >=1 audit_rules, all desensitized)."""
    records: list[dict[str, Any]] = []
    rule_sources: list[str] = []
    for sid in standard_ids:
        rec = await standards_service.get_standard(context.host, sid)
        if rec is None or not await standards_service.standard_accessible(context, sid):
            raise ProviderError(
                f"Selected shared standard is unavailable: {sid}",
                status_code=409,
                code="selected_standard_unavailable",
            )
        try:
            path = standards_service._contained_file(
                Path(str(rec.get("file_path") or "")),
                standards_service.standard_dir(context.host, sid),
            )
        except (OSError, ValueError) as exc:
            raise ProviderError(
                f"Selected shared standard is unavailable: {sid}",
                status_code=409,
                code="selected_standard_unavailable",
            ) from exc
        if not path.is_file():
            raise ProviderError(
                f"Selected shared standard is missing: {sid}",
                status_code=409,
                code="selected_standard_unavailable",
            )
        if standards_service.material_type(rec) == "audit_rules":
            rule_sources.append(sid)
        records.append(rec)
    if not rule_sources:
        raise ProviderError("请选择审核规范；如无可用规范，请联系管理员授权。",
                            status_code=422, code="audit_rules_required")
    await run_in_bg_preview(desensitization_service.assert_standards_desensitized, context.host, records)
    return records


async def batch_desensitize_documents(request: Any, context: Any) -> dict[str, Any]:
    """Batch-queue local desensitization across multiple owner-scoped documents (0 LLM calls)."""
    store = _store(context)
    user_id = _user_id(context)
    payload = await _read_json_body(request)
    ids = _selection_ids(payload.get("ids"), "ids")
    force = payload.get("force") is True
    custom_terms = payload.get("custom_terms")
    explicit_standard_ids = (
        _selection_ids(payload["standard_ids"], "standard_ids")
        if "standard_ids" in payload and payload["standard_ids"] is not None
        else None
    )
    if explicit_standard_ids is not None:
        await _validate_shared_standard_ids_only(context, explicit_standard_ids)
        default_standard_ids = explicit_standard_ids
    else:
        default_standard_ids = await _default_selectable_standard_ids(context)

    results: list[dict[str, Any]] = []
    queued = 0
    skipped = 0
    for ident in ids:
        document = await store.get(ident, user_id)
        if document is None:
            results.append({"id": ident, "success": False, "skipped": False, "error_code": "not_found", "message": "文档不存在"})
            continue
        if (
            document.get("status") in {"running", "preparing"}
            or is_document_audit_active(store, ident)
            or desensitization_service.is_document_preparing(store, ident)
        ):
            results.append({
                "id": ident,
                "success": False,
                "skipped": False,
                "error_code": "audit_already_running",
                "message": "文档正在脱敏准备或审核中",
            })
            continue

        des_meta = await run_in_bg_preview(desensitization_service.load_document_desensitization_meta, context.host, document)
        if not force and (
            document.get("status") == "awaiting_confirmation"
            or des_meta.get("desensitization_status") in {"confirmed", "awaiting_confirmation"}
        ):
            skipped += 1
            results.append({
                "id": ident,
                "success": True,
                "skipped": True,
                "status": str(document.get("status") or "pending"),
                "desensitization_status": str(des_meta.get("desensitization_status") or ""),
                "error_code": "",
                "message": "已完成脱敏，已自动跳过",
            })
            continue

        attachments = await store.list_attachments(ident, user_id)
        valid_att_ids = [
            str(att["id"]) for att in attachments
            if Path(str(att.get("file_path") or "")).is_file()
        ]
        if explicit_standard_ids is not None:
            doc_std_ids = list(explicit_standard_ids)
        elif document.get("material_configured") and document.get("standard_ids"):
            doc_std_ids = [str(x) for x in (document.get("standard_ids") or [])]
        else:
            doc_std_ids = list(default_standard_ids)

        if document.get("material_configured"):
            valid_set = set(valid_att_ids)
            doc_att_ids = [str(x) for x in (document.get("attachment_ids") or []) if str(x) in valid_set]
        else:
            doc_att_ids = valid_att_ids

        try:
            await _validate_material_selection(context, store, document, doc_std_ids, doc_att_ids)
            prep_res = await desensitization_service.start_prepare_document_desensitization(
                context,
                store,
                document,
                standard_ids=doc_std_ids,
                attachment_ids=doc_att_ids,
                custom_terms=custom_terms,
                sync=False,
            )
            queued += 1
            results.append({
                "id": ident,
                "success": True,
                "skipped": False,
                "attempt_id": prep_res.get("attempt_id", ""),
                "status": prep_res.get("status", "preparing"),
                "error_code": "",
                "message": "",
            })
        except ProviderError as exc:
            results.append({
                "id": ident,
                "success": False,
                "skipped": False,
                "error_code": exc.code,
                "message": exc.detail,
            })

    with _DISK_DTO_CACHE_LOCK:
        _DISK_DTO_CACHE.clear()
    succeeded = sum(1 for item in results if item["success"])
    failed = len(results) - succeeded
    if queued > 0:
        await admin_audit_service.record_event(
            context,
            request=request,
            category="desensitization",
            action="desensitization.batch_prepare",
            target_type="document",
            target_id=",".join(r["id"] for r in results if r["success"] and not r.get("skipped"))[:120],
            target_name=f"批量脱敏 {queued} 份待审文档",
            summary=f"触发批量文档脱敏（入队 {queued} 份，跳过已脱敏 {skipped} 份，失败 {failed} 份）",
            details={"queued": queued, "skipped": skipped, "failed": failed, "force": force},
        )
    return {
        "items": results,
        "queued": queued,
        "skipped": skipped,
        "succeeded": succeeded,
        "failed": failed,
    }


async def batch_confirm_desensitization_documents(request: Any, context: Any) -> dict[str, Any]:
    """Confirm desensitization for multiple `awaiting_confirmation` documents without starting AI audit."""
    store = _store(context)
    user_id = _user_id(context)
    payload = await _read_json_body(request)
    ids = _selection_ids(payload.get("ids"), "ids")
    acknowledged_declaration = payload.get("acknowledged_declaration") is True
    acknowledged_residual_risks = payload.get("acknowledged_residual_risks") is True
    explicit_standard_ids = (
        _selection_ids(payload["standard_ids"], "standard_ids")
        if "standard_ids" in payload and payload["standard_ids"] is not None
        else None
    )
    if explicit_standard_ids is not None:
        await _validate_shared_standard_ids_only(context, explicit_standard_ids)

    client_ip = ""
    client = getattr(request, "client", None) if request is not None else None
    if client is not None:
        client_ip = str(getattr(client, "host", "") or "")

    results: list[dict[str, Any]] = []
    confirmed = 0
    skipped = 0
    for ident in ids:
        document = await store.get(ident, user_id)
        if document is None:
            results.append({"id": ident, "success": False, "error_code": "not_found", "message": "文档不存在"})
            continue
        if (
            document.get("status") in {"running", "preparing"}
            or is_document_audit_active(store, ident)
            or desensitization_service.is_document_preparing(store, ident)
        ):
            results.append({
                "id": ident,
                "success": False,
                "error_code": "document_busy",
                "message": "文档正在脱敏或审核中",
            })
            continue
        des_meta = await run_in_bg_preview(desensitization_service.load_document_desensitization_meta, context.host, document)
        if des_meta.get("desensitization_status") == "confirmed" and document.get("status") != "awaiting_confirmation":
            skipped += 1
            results.append({
                "id": ident,
                "success": True,
                "skipped": True,
                "status": str(document.get("status") or "pending"),
                "desensitization_status": "confirmed",
                "error_code": "",
                "message": "已完成脱敏确认",
            })
            continue
        if document.get("status") != "awaiting_confirmation":
            results.append({
                "id": ident,
                "success": False,
                "error_code": "not_awaiting_confirmation",
                "message": "文档尚未执行本地脱敏，请先执行脱敏",
            })
            continue
        try:
            receipt = await desensitization_service.batch_confirm_and_start_audit_for_awaiting(
                context,
                store,
                document,
                standard_ids=explicit_standard_ids,
                acknowledged_declaration=acknowledged_declaration,
                acknowledged_residual_risks=acknowledged_residual_risks,
                client_ip=client_ip,
                start_audit=False,
            )
            updated = await store.get(ident, user_id) or document
            sanitized = desensitization_service.sanitize_receipt_for_client(receipt) or {}
            await admin_audit_service.record_event(
                context,
                request=request,
                category="desensitization",
                action="desensitization.confirm",
                target_type="document",
                target_id=ident,
                target_name=str(document.get("file_name") or ""),
                document_id=ident,
                summary=(
                    f"确认文档完成脱敏「{document.get('file_name')}」"
                    f"（覆盖 {sanitized.get('included_count', 1)} 份材料，校验码 {str(receipt.get('bundle_sha256') or '')[:12]}）"
                ),
                details={
                    "batch": True,
                    "start_audit": False,
                    "confirmation_id": receipt.get("confirmation_id"),
                    "bundle_sha256": receipt.get("bundle_sha256"),
                    "included_count": sanitized.get("included_count"),
                },
                document_snapshot=updated,
            )
            confirmed += 1
            results.append({
                "id": ident,
                "success": True,
                "skipped": False,
                "status": "pending",
                "desensitization_status": "confirmed",
                "confirmation_id": receipt.get("confirmation_id", ""),
                "error_code": "",
                "message": "",
            })
        except ProviderError as exc:
            results.append({
                "id": ident,
                "success": False,
                "error_code": exc.code,
                "message": str(exc),
            })
        except Exception as exc:
            results.append({
                "id": ident,
                "success": False,
                "error_code": "desensitization_confirm_failed",
                "message": str(exc) or "脱敏确认失败",
            })

    succeeded = sum(1 for r in results if r["success"])
    failed = len(results) - succeeded
    return {
        "items": results,
        "confirmed": confirmed,
        "skipped": skipped,
        "succeeded": succeeded,
        "failed": failed,
    }


async def batch_audit_documents(request: Any, context: Any) -> dict[str, Any]:
    """Batch-submit confirmed / pre-desensitized (or declared awaiting_confirmation) documents for AI audit."""
    store = _store(context)
    user_id = _user_id(context)
    payload = await _read_json_body(request)
    ids = _selection_ids(payload.get("ids"), "ids")
    acknowledged_declaration = payload.get("acknowledged_declaration") is True
    acknowledged_residual_risks = payload.get("acknowledged_residual_risks") is True
    explicit_standard_ids = (
        _selection_ids(payload["standard_ids"], "standard_ids")
        if "standard_ids" in payload and payload["standard_ids"] is not None
        else None
    )
    if explicit_standard_ids is not None:
        await _validate_shared_standard_ids_only(context, explicit_standard_ids)
        default_standard_ids = explicit_standard_ids
    else:
        default_standard_ids = await _default_selectable_standard_ids(context)

    client_ip = ""
    client = getattr(request, "client", None) if request is not None else None
    if client is not None:
        client_ip = str(getattr(client, "host", "") or "")

    results: list[dict[str, Any]] = []
    started = 0
    for ident in ids:
        document = await store.get(ident, user_id)
        if document is None:
            results.append({"id": ident, "success": False, "error_code": "not_found", "message": "文档不存在"})
            continue
        if (
            document.get("status") in {"running", "preparing"}
            or is_document_audit_active(store, ident)
            or desensitization_service.is_document_preparing(store, ident)
        ):
            results.append({
                "id": ident,
                "success": False,
                "error_code": "audit_already_running",
                "message": "文档正在脱敏或审核中",
            })
            continue

        attachments = await store.list_attachments(ident, user_id)
        valid_att_ids = [
            str(att["id"]) for att in attachments
            if Path(str(att.get("file_path") or "")).is_file()
        ]
        if explicit_standard_ids is not None:
            doc_std_ids = list(explicit_standard_ids)
        elif document.get("material_configured") and document.get("standard_ids"):
            doc_std_ids = [str(x) for x in (document.get("standard_ids") or [])]
        else:
            doc_std_ids = list(default_standard_ids)

        if document.get("material_configured"):
            valid_set = set(valid_att_ids)
            doc_att_ids = [str(x) for x in (document.get("attachment_ids") or []) if str(x) in valid_set]
        else:
            doc_att_ids = valid_att_ids

        try:
            if document.get("status") == "awaiting_confirmation":
                receipt = await desensitization_service.batch_confirm_and_start_audit_for_awaiting(
                    context,
                    store,
                    document,
                    standard_ids=explicit_standard_ids,
                    acknowledged_declaration=acknowledged_declaration,
                    acknowledged_residual_risks=acknowledged_residual_risks,
                    client_ip=client_ip,
                )
                updated = await store.get(ident, user_id) or document
                sanitized = desensitization_service.sanitize_receipt_for_client(receipt) or {}
                await admin_audit_service.record_event(
                    context,
                    request=request,
                    category="desensitization",
                    action="desensitization.confirm",
                    target_type="document",
                    target_id=ident,
                    target_name=str(document.get("file_name") or ""),
                    document_id=ident,
                    summary=(
                        f"批量确认文档脱敏合规并启动 AI 审核「{document.get('file_name')}」"
                        f"（覆盖 {sanitized.get('included_count', 1)} 份送审材料，校验码 {str(receipt.get('bundle_sha256') or '')[:12]}）"
                    ),
                    details={
                        "batch": True,
                        "confirmation_id": receipt.get("confirmation_id"),
                        "bundle_sha256": receipt.get("bundle_sha256"),
                        "included_count": sanitized.get("included_count"),
                    },
                    document_snapshot=updated,
                )
                started += 1
                results.append({
                    "id": ident,
                    "success": True,
                    "status": "running",
                    "confirmation_id": receipt.get("confirmation_id", ""),
                    "error_code": "",
                    "message": "",
                })
                continue

            await _validate_material_selection(context, store, document, doc_std_ids, doc_att_ids)
            reused = await desensitization_service.try_reuse_confirmed_desensitization_and_start_audit(
                context,
                store,
                document,
                standard_ids=doc_std_ids,
                attachment_ids=doc_att_ids,
                client_ip=client_ip,
            )
            if reused is None:
                results.append({
                    "id": ident,
                    "success": False,
                    "error_code": "desensitization_required",
                    "message": "文档或新增附件尚未完成脱敏确认，请先执行脱敏",
                })
                continue

            updated = await store.get(ident, user_id) or document
            await admin_audit_service.record_event(
                context,
                request=request,
                category="audit",
                action="audit.start",
                target_type="document",
                target_id=ident,
                target_name=str(document.get("file_name") or ""),
                document_id=ident,
                summary=f"批量提交已脱敏文档启动 AI 审核「{document.get('file_name')}」（选用 {len(doc_std_ids)} 份共享标准、{len(doc_att_ids)} 份附件）",
                details={
                    "batch": True,
                    "reused_confirmation": True,
                    "confirmation_id": reused.get("confirmation_id"),
                    "standard_count": len(doc_std_ids),
                    "attachment_count": len(doc_att_ids),
                },
                document_snapshot=updated,
            )
            started += 1
            results.append({
                "id": ident,
                "success": True,
                "status": "running",
                "confirmation_id": reused.get("confirmation_id", ""),
                "error_code": "",
                "message": "",
            })
        except ProviderError as exc:
            results.append({
                "id": ident,
                "success": False,
                "error_code": exc.code,
                "message": exc.detail,
            })

    with _DISK_DTO_CACHE_LOCK:
        _DISK_DTO_CACHE.clear()
    failed = len(results) - started
    if started > 0:
        await admin_audit_service.record_event(
            context,
            request=request,
            category="audit",
            action="audit.batch_start",
            target_type="document",
            target_id=",".join(r["id"] for r in results if r["success"])[:120],
            target_name=f"批量提交审核 {started} 份文档",
            summary=f"批量提交文档启动 AI 审核（已启动 {started} 份，失败 {failed} 份）",
            details={"started": started, "failed": failed},
        )
    return {
        "items": results,
        "started": started,
        "succeeded": started,
        "failed": failed,
    }


async def download_desensitized(request: Any, context: Any) -> Response:
    """Return the prepared, desensitized PDF inline."""
    document = await _require_document(context, _store(context))
    data, path = await run_in_bg_preview(_read_owned_file, context, str(document.get("desensitized_path") or ""))
    filename = quote(str(document.get("desensitized_name") or path.name))
    return Response(content=data, media_type="application/pdf", headers={
        "Content-Disposition": f"inline; filename*=utf-8''{filename}",
        "X-Content-Type-Options": "nosniff",
    })


async def download_desensitized_file(request: Any, context: Any) -> Response:
    """Keep the legacy path authenticated but render the PDF inline for compatibility."""
    document = await _require_document(context, _store(context))
    data, path = await run_in_bg_preview(_read_owned_file, context, str(document.get("desensitized_path") or ""))
    filename = quote(str(document.get("desensitized_name") or path.name))
    return Response(content=data, media_type="application/pdf", headers={
        "Content-Disposition": f"inline; filename*=utf-8''{filename}",
        "X-Content-Type-Options": "nosniff",
    })


_STANDARD_TASKS: set[asyncio.Task] = set()


def _standard_response(context: Any, standard: dict[str, Any]) -> dict[str, Any]:
    base = f"{_provider_base(context)}/standards/{standard['id']}"
    status = str(standard.get("status") or standards_service.STATUS_COMPILING)
    manageable = standards_service.can_operation(context, "library.manage") or standards_service.access_values(context)[0]
    response = {
        "id": standard["id"],
        "file_name": standard.get("file_name") or "",
        "extension": standard.get("extension") or ".pdf",
        "size": int(standard.get("size") or 0),
        "pages": standard.get("pages"),
        "status": status,
        "kind": standard.get("kind") or "other",
        "material_type": standards_service.material_type(standard),
        "read_status": standard.get("read_status") or "",
        "desensitization_status": str(standard.get("desensitization_status") or ""),
        "desensitized_sha256": str(standard.get("desensitized_sha256") or ""),
        "desensitization_summary": standard.get("desensitization_summary") if isinstance(standard.get("desensitization_summary"), dict) else {},
        "uploaded_by": standard.get("uploaded_by") or "",
        "shared": True,
        "created_at": standard.get("created_at") or "",
        "urls": {
            "file": f"{base}/file",
            "refresh": f"{base}/refresh",
            "desensitization": f"{base}/desensitization",
            "desensitization_preview": f"{base}/desensitization/preview",
        },
        "actions": ["download", "delete"] if manageable else ["download"],
    }
    if manageable:
        response.update({"read_error": str(standard.get("read_error") or "")[:400],
                         "error_message": str(standard.get("error_message") or "")[:400],
                         "pack": standard.get("pack") or "", "rules": int(standard.get("rules") or 0),
                         "rule_sheets": standard.get("rule_sheets")})
    for key in ("tag_ids", "tags", "selected"):
        if key in standard:
            response[key] = standard[key]
    if (standards_service.access_values(context)[0]
            or standards_service.can_operation(context, "library.access.manage")):
        if "role_ids" in standard:
            response["role_ids"] = standard["role_ids"]
    return response


def _schedule_prepare(context: Any, standard_id: str) -> None:
    """Read an uploaded shared reference and persist preprocessed indexes/rule capability plans."""
    runner = getattr(context, "run_text", None)
    submit_text = None
    if callable(runner):
        import inspect as _inspect
        try:
            params = set(_inspect.signature(runner).parameters)
        except (TypeError, ValueError):
            params = set()

        async def _compile_submit(prompt: str) -> str:
            kwargs: dict[str, Any] = {"prompt": prompt, "skill_id": "audit-report"}
            if "reasoning_effort" in params:
                kwargs["reasoning_effort"] = "none"
            if "stream" in params:
                kwargs["stream"] = True
            return str(await runner(**kwargs) or "")

        submit_text = _compile_submit

    task = asyncio.create_task(
        standards_service.prepare_standard(context.host, standard_id, submit_text=submit_text)
    )
    _STANDARD_TASKS.add(task)
    task.add_done_callback(_STANDARD_TASKS.discard)


async def _require_standard(context: Any, standard_id: str) -> dict[str, Any]:
    return await standards_service.require_standard_access(context, standard_id)


async def list_standards(request: Any, context: Any) -> dict[str, Any]:
    """Return the current user's ACL-filtered, server-paginated library page."""
    params = request.query_params
    raw_tags = params.getlist("tag_ids") if hasattr(params, "getlist") else str(params.get("tag_ids") or "").split(",")
    result = await standards_service.list_standards(context.host, context=context,
        page=_query_int(params, "page", 1, maximum=2**31-1), page_size=_query_int(params, "page_size", 20),
        query=str(params.get("q") or ""), tag_ids=[str(value).strip() for value in raw_tags if str(value).strip()],
        untagged=str(params.get("untagged") or "").lower() in {"1", "true"}, include_total=True,
    )
    return {**result, "items": [_standard_response(context, item) for item in result["items"]]}


async def library_access(request: Any, context: Any) -> dict[str, Any]:
    """Return operation affordances for the current request without granting access."""
    admin, _, _ = standards_service.access_values(context)
    return {"is_admin": admin, "operations": {
        operation: admin or standards_service.can_operation(context, operation)
        for operation in ("library.manage", "library.tags.manage", "library.access.manage", "audit.trail.view")
    }}


async def list_tags(request: Any, context: Any) -> dict[str, Any]:
    """List tags attached to accessible documents, or the full directory for tag managers."""
    return {"items": await standards_service.tag_list(context, manageable=True)}


async def create_tag(request: Any, context: Any) -> dict[str, Any]:
    """Create one shared-library tag."""
    payload = await request.json()
    tag = await standards_service.mutate_tags(context, "create", name=str(payload.get("name") or ""))
    if isinstance(tag, dict):
        await admin_audit_service.record_event(
            context, request=request, category="library", action="tag.create",
            target_type="tag", target_id=str(tag.get("id") or ""), target_name=str(tag.get("name") or ""),
            summary=f"新建共享库标签「{tag.get('name')}」", details={"tag": tag},
        )
    return tag


async def update_tag(request: Any, context: Any) -> dict[str, Any]:
    """Rename one shared-library tag."""
    payload = await request.json()
    tid = str(context.path_params.get("tag_id") or "")
    tag = await standards_service.mutate_tags(context, "rename", tag_id=tid, name=str(payload.get("name") or ""))
    if isinstance(tag, dict):
        await admin_audit_service.record_event(
            context, request=request, category="update", action="tag.update",
            target_type="tag", target_id=tid, target_name=str(tag.get("name") or ""),
            summary=f"重命名共享库标签为「{tag.get('name')}」", details={"tag_id": tid, "new_name": tag.get("name")},
        )
    return tag


async def delete_tag(request: Any, context: Any) -> dict[str, Any]:
    """Delete a tag and its document associations without changing ACLs."""
    tid = str(context.path_params.get("tag_id") or "")
    deleted = await standards_service.mutate_tags(context, "delete", tag_id=tid)
    if deleted:
        await admin_audit_service.record_event(
            context, request=request, category="deletion", action="tag.delete",
            target_type="tag", target_id=tid, target_name=tid,
            summary=f"删除共享库标签（ID: {tid[:12]}）", details={"tag_id": tid},
        )
    return {"deleted": bool(deleted)}


async def batch_standard_tags(request: Any, context: Any) -> dict[str, Any]:
    """Replace tags by name or apply legacy explicit tag additions/removals."""
    standards_service._require_operation(context, "library.manage")
    payload = await request.json()
    ids = _selection_ids(payload.get("ids"), "ids")
    replace_mode = "tag_names" in payload
    incremental_mode = "add_tag_ids" in payload or "remove_tag_ids" in payload
    if replace_mode and incremental_mode:
        raise ProviderError("Replace and incremental tag updates cannot be combined.", status_code=422, code="invalid_tags")
    if replace_mode:
        names = _replacement_tag_names(payload.get("tag_names"))
        res = await standards_service.batch_update(context, ids, action="tags", replace_tag_names=names)
        await admin_audit_service.record_event(
            context, request=request, category="update", action="standard.tags_update",
            target_type="standard", target_id=",".join(ids[:5]), target_name=f"{len(ids)} 份共享标准",
            summary=f"更新 {res.get('succeeded', 0)} 份共享资料标签为：{'、'.join(names) if names else '（清空标签）'}",
            details={"ids": ids, "tag_names": names, "succeeded": res.get("succeeded")},
        )
        return res
    add = _selection_ids(payload.get("add_tag_ids", []), "add_tag_ids")
    remove = _selection_ids(payload.get("remove_tag_ids", []), "remove_tag_ids")
    if set(add) & set(remove):
        raise ProviderError("A tag cannot be both added and removed.", status_code=422, code="invalid_tags")
    res = await standards_service.batch_update(context, ids, action="tags", tag_ids=(add, remove))
    await admin_audit_service.record_event(
        context, request=request, category="update", action="standard.tags_update",
        target_type="standard", target_id=",".join(ids[:5]), target_name=f"{len(ids)} 份共享标准",
        summary=f"批量增删 {res.get('succeeded', 0)} 份共享资料标签",
        details={"ids": ids, "add_tag_ids": add, "remove_tag_ids": remove, "succeeded": res.get("succeeded")},
    )
    return res


async def batch_standard_metadata(request: Any, context: Any) -> dict[str, Any]:
    """Update selected library categories and optional tags under manager permissions."""
    standards_service._require_operation(context, "library.manage")
    payload = await request.json()
    if not isinstance(payload, dict):
        raise ProviderError("Metadata must be an object.", status_code=422, code="invalid_metadata")
    ids = _selection_ids(payload.get("ids"), "ids")
    category = standards_service.validate_material_type(payload["material_type"]) if "material_type" in payload else None
    rule_sheets = payload.get("rule_sheets") if "rule_sheets" in payload else None
    names = _replacement_tag_names(payload["tag_names"]) if "tag_names" in payload else None
    if category is None and names is None and rule_sheets is None:
        raise ProviderError("Choose a category or tags to update.", status_code=422, code="invalid_metadata")
    result = await standards_service.batch_update( context, ids, action="metadata",
                                     category=category, replace_tag_names=names, rule_sheets=rule_sheets)
    if category is not None or rule_sheets is not None:
        for item in result["items"]:
            if item["success"]:
                _schedule_prepare(context, item["id"])
    cat_lbl = admin_audit_service.MATERIAL_TYPE_LABELS.get(category or "", category or "")
    await admin_audit_service.record_event(
        context, request=request, category="update", action="standard.update",
        target_type="standard", target_id=",".join(ids[:5]), target_name=f"{len(ids)} 份共享标准",
        summary=f"更新 {result.get('succeeded', 0)} 份共享资料属性" + (f"（类别：{cat_lbl}）" if cat_lbl else ""),
        details={"ids": ids, "category": category, "tag_names": names, "rule_sheets": rule_sheets},
    )
    return result


async def update_standard(request: Any, context: Any) -> dict[str, Any]:
    """Update metadata for one shared document using explicit tag add/remove sets."""
    standards_service._require_operation(context, "library.manage")
    ident = str(context.path_params.get("standard_id") or "")
    std_before = await standards_service.require_standard_access(context, ident)
    payload = await request.json()
    if "rule_sheets" in payload:
        result = await standards_service.batch_update(context, [ident], action="metadata",
            rule_sheets=payload.get("rule_sheets"),
        )
        if result["failed"]:
            raise ProviderError("The document worksheet selection could not be updated.", status_code=409,
                                code="update_failed")
        _schedule_prepare(context, ident)
        await admin_audit_service.record_event(
            context, request=request, category="update", action="standard.update",
            target_type="standard", target_id=ident, target_name=str(std_before.get("file_name") or ident),
            summary=f"更新共享规范「{std_before.get('file_name')}」规则工作表选择",
            details={"rule_sheets": payload.get("rule_sheets")},
        )
        return _standard_response(context, await standards_service.require_standard_access(context, ident))
    add = _selection_ids(payload.get("add_tag_ids", []), "add_tag_ids")
    remove = _selection_ids(payload.get("remove_tag_ids", []), "remove_tag_ids")
    if set(add) & set(remove):
        raise ProviderError("A tag cannot be both added and removed.", status_code=422, code="invalid_tags")
    result = await standards_service.batch_update( context, [ident], action="tags", tag_ids=(add, remove))
    if result["failed"]:
        raise ProviderError("The document metadata could not be updated.", status_code=409, code="update_failed")
    await admin_audit_service.record_event(
        context, request=request, category="update", action="standard.tags_update",
        target_type="standard", target_id=ident, target_name=str(std_before.get("file_name") or ident),
        summary=f"更新共享资料「{std_before.get('file_name')}」标签关联",
        details={"add_tag_ids": add, "remove_tag_ids": remove},
    )
    return _standard_response(context, await standards_service.require_standard_access(context, ident))


async def batch_standard_access(request: Any, context: Any) -> dict[str, Any]:
    """Grant or revoke document access after validating stable role IDs with Core."""
    standards_service._require_operation(context, "library.access.manage")
    payload = await request.json()
    ids = _selection_ids(payload.get("ids"), "ids")
    replace_mode = "role_ids" in payload
    incremental_mode = "add_role_ids" in payload or "remove_role_ids" in payload
    if replace_mode and incremental_mode:
        raise ProviderError("Replace and incremental role updates cannot be combined.", status_code=422, code="invalid_roles")
    replace_ids = _selection_ids(payload.get("role_ids"), "role_ids") if replace_mode else None
    add_ids = _selection_ids(payload.get("add_role_ids", []), "add_role_ids")
    remove_ids = _selection_ids(payload.get("remove_role_ids", []), "remove_role_ids")
    if set(add_ids) & set(remove_ids):
        raise ProviderError("A role cannot be both added and removed.", status_code=422, code="invalid_roles")
    listing = getattr(context.host, "list_roles", None)
    if not callable(listing):
        raise ProviderError("Role directory is unavailable.", status_code=503, code="role_directory_unavailable")
    directory = await listing()
    role_by_id = {str(item.get("id")): {"id": str(item.get("id")), "scope": str(item.get("scope") or ""), "name": str(item.get("name") or item.get("id") or "")}
                  for item in directory if isinstance(item, dict)}
    requested_ids = replace_ids if replace_mode else add_ids + remove_ids
    if set(requested_ids or []) - set(role_by_id):
        raise ProviderError("One or more roles are unavailable.", status_code=422, code="invalid_roles")
    std_names: list[str] = []
    for sid in ids[:6]:
        rec = await standards_service.get_standard(context.host, sid)
        if rec and rec.get("file_name"):
            std_names.append(str(rec["file_name"]))
    target_disp = "、".join(std_names[:3]) + (f" 等 {len(ids)} 份资料" if len(ids) > 3 else "")
    if replace_mode:
        entries = [{"id": role_by_id[item]["id"], "scope": role_by_id[item]["scope"]} for item in replace_ids or []]
        res = await standards_service.batch_update(context, ids, action="access", replace_role_ids=entries)
        r_names = [role_by_id[r]["name"] for r in (replace_ids or [])]
        await admin_audit_service.record_event(
            context, request=request, category="authorization", action="standard.access_update",
            target_type="standard", target_id=",".join(ids[:5]), target_name=target_disp or f"{len(ids)} 份资料",
            summary=(
                f"更新「{target_disp or f'{len(ids)} 份资料'}」授权角色为：{'、'.join(r_names)}"
                if r_names else f"撤销「{target_disp or f'{len(ids)} 份资料'}」的全部角色可见授权"
            ),
            details={"ids": ids, "mode": "replace", "roles": r_names, "succeeded": res.get("succeeded")},
        )
        return res
    entries = [{"id": role_by_id[item]["id"], "scope": role_by_id[item]["scope"], "add": True} for item in add_ids] + [
        {"id": role_by_id[item]["id"], "scope": role_by_id[item]["scope"], "add": False} for item in remove_ids]
    res = await standards_service.batch_update(context, ids, action="access", role_ids=entries)
    add_names = [role_by_id[r]["name"] for r in add_ids]
    rem_names = [role_by_id[r]["name"] for r in remove_ids]
    parts = []
    if add_names:
        parts.append(f"新增授权角色：{'、'.join(add_names)}")
    if rem_names:
        parts.append(f"移除授权角色：{'、'.join(rem_names)}")
    await admin_audit_service.record_event(
        context, request=request, category="authorization", action="standard.access_update",
        target_type="standard", target_id=",".join(ids[:5]), target_name=target_disp or f"{len(ids)} 份资料",
        summary=f"变更「{target_disp or f'{len(ids)} 份资料'}」权限（{'；'.join(parts)}）",
        details={"ids": ids, "mode": "incremental", "added_roles": add_names, "removed_roles": rem_names, "succeeded": res.get("succeeded")},
    )
    return res


async def access_roles(request: Any, context: Any) -> dict[str, Any]:
    """Return stable Core role summaries to an authorized shared-access manager."""
    standards_service._require_operation(context, "library.access.manage")
    listing = getattr(context.host, "list_roles", None)
    if not callable(listing):
        raise ProviderError("Role directory is unavailable.", status_code=503, code="role_directory_unavailable")
    roles = await listing()
    return {"items": [{"id": str(role.get("id") or ""), "name": str(role.get("name") or ""),
                       "scope": str(role.get("scope") or "")}
                      for role in roles if isinstance(role, dict)]}


async def role_standards(request: Any, context: Any) -> dict[str, Any]:
    """Return a paginated assignment catalog for one stable Core role ID."""
    standards_service._require_operation(context, "library.access.manage")
    role_id = str(context.path_params.get("role_id") or "")
    listing = getattr(context.host, "list_roles", None)
    directory = await listing() if callable(listing) else []
    role = next((item for item in directory if str(item.get("id")) == role_id), None)
    if role is None:
        raise ProviderError("Role not found.", status_code=404, code="role_not_found")
    params = request.query_params
    raw_tags = params.getlist("tag_ids") if hasattr(params, "getlist") else str(params.get("tag_ids") or "").split(",")
    result = await standards_service.list_role_catalog( context.host, role_id,
        page=_query_int(params, "page", 1, maximum=2**31-1), page_size=_query_int(params, "page_size", 20),
        query=str(params.get("q") or ""), tag_ids=[str(x) for x in raw_tags if str(x)],
        assigned=str(params.get("assigned") or "all").lower(),
        untagged=str(params.get("untagged") or "").lower() in {"1", "true"})
    return {**result, "role": {"id": role_id, "name": str(role.get("name") or ""), "scope": str(role.get("scope") or "")}}


def _form_id_list(form: Any, name: str) -> list[str]:
    """Read a multipart ID field supplied as JSON or repeated form keys."""
    value = form.getlist(name) if hasattr(form, "getlist") else form.get(name)
    if value is None:
        return []
    if isinstance(value, list):
        if len(value) == 1 and isinstance(value[0], str) and value[0].lstrip().startswith("["):
            try:
                value = json.loads(value[0])
            except ValueError as exc:
                raise ProviderError(f"{name} must be a JSON array.", status_code=422, code="invalid_selection") from exc
    elif isinstance(value, str):
        if not value.strip():
            return []
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise ProviderError(f"{name} must be a JSON array.", status_code=422, code="invalid_selection") from exc
    return _selection_ids(value, name)


def _form_rule_sheets(form: Any) -> list[str] | None:
    """Read optional worksheet names from multipart metadata."""
    value = form.get("rule_sheets") if hasattr(form, "get") else None
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise ProviderError("rule_sheets must be a JSON array.", status_code=422,
                                code="invalid_rule_sheets") from exc
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ProviderError("rule_sheets must be a list of worksheet names.", status_code=422,
                            code="invalid_rule_sheets")
    return list(dict.fromkeys(item.strip() for item in value))


async def upload_standard(request: Any, context: Any) -> dict[str, Any]:
    """Accept one shared audit reference and read it in the background."""
    standards_service._require_operation(context, "library.manage")
    form = await request.form()
    tag_ids = _form_id_list(form, "tag_ids")
    category = standards_service.validate_material_type(form.get("material_type", "reference"))
    rule_sheets = _form_rule_sheets(form)
    role_ids = _form_id_list(form, "role_ids")
    if tag_ids:
        found = await context.host.db.query("library_tags", {"id": {"in": tag_ids}}, page=1,
                                           page_size=max(1, len(tag_ids)))
        found_tags = {str(row["id"]) for row in found.get("items", [])}
        if found_tags != set(tag_ids):
            raise ProviderError("One or more tags are unavailable.", status_code=422, code="invalid_tags")
    role_entries = []
    if role_ids:
        standards_service._require_operation(context, "library.access.manage")
        listing = getattr(context.host, "list_roles", None)
        if not callable(listing):
            raise ProviderError("Role directory is unavailable.", status_code=503, code="role_directory_unavailable")
        directory = await listing()
        role_by_id = {str(item.get("id")): {"id": str(item.get("id")), "scope": str(item.get("scope") or ""), "add": True}
                      for item in directory if isinstance(item, dict)}
        if set(role_ids) - set(role_by_id):
            raise ProviderError("One or more roles are unavailable.", status_code=422, code="invalid_roles")
        role_entries = [role_by_id[ident] for ident in role_ids]
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise ProviderError("A standard file is required.", status_code=422, code="file_required")
    file_name = standards_service.safe_name(str(getattr(upload, "filename", "") or "standard.pdf"))
    extension = Path(file_name).suffix.lower()
    if extension not in standards_service.SUPPORTED_SUFFIXES:
        raise ProviderError(
            "Only supported reference files are accepted.",
            status_code=422,
            code="unsupported_file",
        )
    standard_id = uuid.uuid4().hex
    standard_dir = await run_in_bg_preview(standards_service.standard_dir, context.host, standard_id)
    await run_in_bg_preview(lambda: standard_dir.mkdir(parents=True, exist_ok=True))
    temp_path = standard_dir / "upload.part"
    total_bytes = 0
    try:
        with temp_path.open("wb") as file_obj:
            while True:
                chunk = await upload.read(UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_FILE_BYTES:
                    raise ProviderError("上传文件大小超出限制（最大支持 256 MB）。", status_code=413, code="file_too_large")
                file_obj.write(chunk)
        extension = await run_in_bg_preview(_validate_upload, temp_path, file_name)
        file_path = standard_dir / f"original{extension}"
        await run_in_bg_preview(desensitization_service._replace_file_with_retry, temp_path, file_path)
        sha256 = await run_in_bg_preview(_sha256_file, file_path)
    except BaseException:
        await run_in_bg_preview(shutil.rmtree, standard_dir, True)
        raise

    standard = await standards_service.create_standard(
        context.host,
        standard_id=standard_id,
        file_name=file_name,
        file_path=file_path,
        extension=extension,
        size=total_bytes,
        sha256=sha256,
        pages=None,
        uploader=_user_id(context),
        material_type=category,
        rule_sheets=rule_sheets,
    )
    if tag_ids:
        await standards_service.batch_update( context, [standard_id], action="tags", tag_ids=(tag_ids, []))
    if role_entries:
        await standards_service.batch_update( context, [standard_id], action="access", role_ids=role_entries)
    _schedule_prepare(context, standard_id)
    cat_lbl = admin_audit_service.MATERIAL_TYPE_LABELS.get(category, category)
    await admin_audit_service.record_event(
        context, request=request, category="library", action="standard.upload",
        target_type="standard", target_id=standard_id, target_name=file_name,
        summary=f"上传共享标准资料「{file_name}」（类别：{cat_lbl}，大小：{round(total_bytes / 1024, 1)} KB）",
        details={"material_type": category, "size": total_bytes, "tag_ids": tag_ids, "role_ids": role_ids},
    )
    return _standard_response(context, standard)


async def list_standard_rule_sheets(request: Any, context: Any) -> dict[str, Any]:
    """List worksheet names and local rule recognizability for an Excel source."""
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    standard = await _require_standard(context, standard_id)
    path = standards_service._contained_file(
        Path(str(standard.get("file_path") or "")), standards_service.standard_dir(context.host, standard_id),
    )
    scripts = standards_service.skill_root() / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from selected_rules import list_rule_sheets
    return {"items": await run_in_bg_preview(list_rule_sheets, path),
            "selected": standard.get("rule_sheets")}


async def get_standard_execution_plan(request: Any, context: Any) -> dict[str, Any]:
    """Return the dynamic rule capability analysis plan for an audit_rules standard."""
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    standard = await _require_standard(context, standard_id)
    if standards_service.material_type(standard) != "audit_rules":
        raise ProviderError("Execution plan is only available for audit_rules standards.",
                            status_code=400, code="not_audit_rules")
    plan = await standards_service.get_rule_execution_plan(context.host, standard_id)
    if plan is None:
        raise ProviderError("Execution plan could not be loaded.", status_code=404, code="plan_not_found")
    can_manage = standards_service.can_operation(context, "library.manage")
    return {"standard_id": standard_id, "can_manage": can_manage, "plan": plan}


async def update_standard_execution_plan(request: Any, context: Any) -> dict[str, Any]:
    """Admin-gated update of which operator-backed rules are approved for `code_direct`."""
    standards_service._require_operation(context, "library.manage")
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    standard = await _require_standard(context, standard_id)
    if standards_service.material_type(standard) != "audit_rules":
        raise ProviderError("Execution plan is only available for audit_rules standards.",
                            status_code=400, code="not_audit_rules")
    body = await _json_body(request)
    direct_ids = body.get("direct_rule_ids")
    if not isinstance(direct_ids, list) or not all(isinstance(item, str) for item in direct_ids):
        raise ProviderError("direct_rule_ids must be a list of rule ID strings.",
                            status_code=400, code="invalid_direct_rule_ids")
    plan = await standards_service.update_rule_execution_plan_approvals(
        context.host, standard_id, direct_ids,
    )
    if plan is None:
        raise ProviderError("Execution plan could not be updated.", status_code=404, code="plan_not_found")
    await admin_audit_service.record_event(
        context, request=request, category="update", action="standard.execution_plan_update",
        target_type="standard", target_id=standard_id, target_name=str(standard.get("file_name") or standard_id),
        summary=f"更新审核规范「{standard.get('file_name')}」规则执行计划（启用 {len(direct_ids)} 条算子直审规则）",
        details={"direct_rule_ids": direct_ids},
    )
    return {"standard_id": standard_id, "can_manage": True, "plan": plan}


async def refresh_standard(request: Any, context: Any) -> dict[str, Any]:
    """Refresh the local text extraction state for one shared reference."""
    standards_service._require_operation(context, "library.manage")
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    standard = await _require_standard(context, standard_id)
    _schedule_prepare(context, standard_id)
    standard["read_status"] = standards_service.READ_READING
    standard["read_error"] = ""
    await admin_audit_service.record_event(
        context, request=request, category="library", action="standard.refresh",
        target_type="standard", target_id=standard_id, target_name=str(standard.get("file_name") or standard_id),
        summary=f"刷新共享资料「{standard.get('file_name')}」解析与脱敏索引",
    )
    return _standard_response(context, standard)


async def recompile_standard(request: Any, context: Any) -> dict[str, Any]:
    """Re-run compilation for one standard after the source document changed."""
    standards_service._require_operation(context, "library.manage")
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    standard = await _require_standard(context, standard_id)
    if standard.get("status") == standards_service.STATUS_COMPILING:
        raise ProviderError("This standard is already compiling.", status_code=409, code="compiling")
    await standards_service.update_standard(
        context.host, standard_id, status=standards_service.STATUS_COMPILING, error_message="",
    )
    task = asyncio.create_task(standards_service.compile_standard(context.host, standard_id))
    _STANDARD_TASKS.add(task)
    task.add_done_callback(_STANDARD_TASKS.discard)
    await admin_audit_service.record_event(
        context, request=request, category="library", action="standard.recompile",
        target_type="standard", target_id=standard_id, target_name=str(standard.get("file_name") or standard_id),
        summary=f"重新编译共享规则包「{standard.get('file_name')}」",
    )
    return _standard_response(context, standard)


async def download_standard(request: Any, context: Any) -> Response:
    """Return one shared audit standard file (serving strictly desensitized copy to non-managers)."""
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    standard = await _require_standard(context, standard_id)
    record_dir = standards_service.standard_dir(context.host, standard_id)
    try:
        raw_path = standards_service._contained_file(
            Path(str(standard.get("file_path") or "")), record_dir,
        )
    except (OSError, ValueError) as exc:
        raise ProviderError("Standard file is outside provider storage", status_code=403, code="file_forbidden") from exc
    if not raw_path.is_file():
        raise ProviderError("Standard file is missing", status_code=404, code="file_not_found")

    can_manage = (
        standards_service.can_operation(context, "library.manage")
        or standards_service.access_values(context)[0]
    )
    serve_path = raw_path
    display_name = str(standard.get("file_name") or raw_path.name)
    if not can_manage:
        raw_sha = str(standard.get("sha256") or "").strip()
        valid_des = await run_in_bg_preview(
            desensitization_service.load_valid_standard_desensitization,
            record_dir,
            raw_sha,
        )
        if valid_des is not None and valid_des.get("desensitized_path"):
            serve_path = standards_service._contained_file(
                Path(str(valid_des["desensitized_path"])), record_dir,
            )
        else:
            des_status = str(standard.get("desensitization_status") or "").strip()
            has_des_dir = (record_dir / "preprocessed" / "desensitized").exists()
            if des_status in {"preparing", "failed"} or (des_status and not has_des_dir):
                raise ProviderError(
                    "该共享标准尚未完成脱敏，暂不可下载，请稍后重试或联系管理员。",
                    status_code=409,
                    code="standard_not_desensitized",
                )
            if len(raw_sha) == 64:
                manifest = await run_in_bg_desens(
                    desensitization_service.pre_desensitize_standard_sync,
                    record_dir,
                    raw_path,
                    display_name,
                    ocr_cache_dir=desensitization_service._ocr_cache_root(context.host),
                )
                await desensitization_service._persist_standard_desensitization_metadata(
                    context.host, standard_id, manifest,
                )
                serve_path = standards_service._contained_file(
                    Path(str(manifest["desensitized_path"])), record_dir,
                )
            elif has_des_dir:
                raise ProviderError(
                    "该共享标准尚未完成脱敏，暂不可下载，请稍后重试或联系管理员。",
                    status_code=409,
                    code="standard_not_desensitized",
                )
        if serve_path.suffix.lower() != Path(display_name).suffix.lower():
            display_name = f"{Path(display_name).stem}{serve_path.suffix.lower()}"

    data = await run_in_bg_preview(serve_path.read_bytes)
    media_type = CONTENT_TYPES.get(serve_path.suffix.lower()) or mimetypes.guess_type(serve_path.name)[0] or "application/octet-stream"
    filename = quote(display_name)
    return Response(content=data, media_type=media_type, headers={
        "Content-Disposition": f"attachment; filename*=utf-8''{filename}",
        "X-Content-Type-Options": "nosniff",
    })


async def delete_standard(request: Any, context: Any) -> dict[str, Any]:
    """Delete one standard, its compiled rule pack and its config entry."""
    standards_service._require_operation(context, "library.manage")
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    std_rec = await _require_standard(context, standard_id)
    deleted = await standards_service.delete_standard(context.host, standard_id)
    if deleted:
        await admin_audit_service.record_event(
            context, request=request, category="deletion", action="standard.delete",
            target_type="standard", target_id=standard_id, target_name=str(std_rec.get("file_name") or standard_id),
            summary=f"删除共享标准资料「{std_rec.get('file_name')}」",
            details={"material_type": standards_service.material_type(std_rec)},
        )
    return {"deleted": bool(deleted), "id": standard_id}


async def batch_delete_standards(request: Any, context: Any) -> dict[str, Any]:
    """Logically delete explicit shared-library IDs with per-item results."""
    standards_service._require_operation(context, "library.manage")
    payload = await request.json()
    ids = _selection_ids(payload.get("ids"), "ids")
    results = []
    for ident in ids:
        try:
            std_rec = await standards_service.require_standard_access(context, ident)
            deleted = await standards_service.delete_standard(context.host, ident)
            if deleted:
                await admin_audit_service.record_event(
                    context, request=request, category="deletion", action="standard.delete",
                    target_type="standard", target_id=ident, target_name=str(std_rec.get("file_name") or ident),
                    summary=f"删除共享标准资料「{std_rec.get('file_name')}」",
                    details={"batch": True, "material_type": standards_service.material_type(std_rec)},
                )
            results.append({"id": ident, "success": bool(deleted), "error_code": "" if deleted else "not_found",
                            "message": "" if deleted else "Document not found."})
        except ProviderError as exc:
            results.append({"id": ident, "success": False, "error_code": exc.code, "message": exc.detail})
    succeeded = sum(1 for item in results if item["success"])
    return {"items": results, "succeeded": succeeded, "failed": len(results) - succeeded}


# ---------------------------------------------------------------------------
# Desensitization & Human-in-the-Loop Confirmation Gate Handlers (PR-2 & PR-3)
# ---------------------------------------------------------------------------


async def _read_json_body(request: Any) -> dict[str, Any]:
    if request is None:
        return {}
    try:
        data = await request.json()
    except (AttributeError, ValueError, TypeError):
        return {}
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ProviderError("Request body must be a JSON object.", status_code=422, code="invalid_request")
    return data


def _preview_http_response(kind: str, body: Any, headers: dict[str, str]) -> Response:
    if kind == "binary":
        media_type = headers.pop("Content-Type", "application/octet-stream")
        return Response(content=body, media_type=media_type, headers=headers)
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    return Response(
        content=payload,
        media_type="application/json; charset=utf-8",
        headers={"X-Content-Type-Options": "nosniff", **headers},
    )


async def _read_single_upload_bytes(request: Any) -> tuple[bytes, str]:
    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise ProviderError("A replacement file is required.", status_code=422, code="file_required")
    file_name = str(getattr(upload, "filename", "") or "")
    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await upload.read(UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_UPLOAD_FILE_BYTES:
            raise ProviderError("上传文件大小超出限制（最大支持 256 MB）。", status_code=413, code="file_too_large")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise ProviderError("Uploaded file is empty.", status_code=422, code="invalid_document")
    return data, file_name


async def get_standard_desensitization(request: Any, context: Any) -> dict[str, Any]:
    """Return pre-desensitization manifest, stats, residual warnings, and confirmation state for one standard."""
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    params = getattr(request, "query_params", {}) if request is not None else {}
    auto_prepare = str(params.get("prepare") or "").lower() in {"1", "true"}
    return await desensitization_service.get_standard_desensitization(
        context, standard_id, auto_prepare=auto_prepare,
    )


async def preview_standard_desensitization(request: Any, context: Any) -> Response:
    """Preview a pre-desensitized standard page (PNG), embedded image, or Excel/text diff (JSON)."""
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    params = getattr(request, "query_params", {}) if request is not None else {}
    mode = str(params.get("mode") or "desensitized").strip().lower()
    if mode not in {"desensitized", "original"}:
        mode = "desensitized"
    page = _query_int(params, "page", 1, minimum=1, maximum=10000)
    dpi = _query_int(params, "dpi", 130, minimum=72, maximum=220)
    image_id = str(params.get("image_id") or "").strip()
    kind, body, headers = await desensitization_service.preview_standard_desensitization(
        context, standard_id, mode=mode, page=page, image_id=image_id, dpi=dpi,
    )
    return _preview_http_response(kind, body, headers)


async def apply_standard_redactions(request: Any, context: Any) -> dict[str, Any]:
    """Update custom sensitive terms, OCR box overrides, or manual redaction boxes for one shared standard."""
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    payload = await _read_json_body(request)
    res = await desensitization_service.apply_standard_redactions(context, standard_id, payload)
    await admin_audit_service.record_event(
        context, request=request, category="desensitization", action="standard.redact_update",
        target_type="standard", target_id=standard_id, target_name=str(res.get("file_name") or standard_id),
        summary=f"更新共享资料「{res.get('file_name')}」脱敏规则（脱敏 {res.get('redaction_count', 0)} 处）",
        details={"redaction_count": res.get("redaction_count")},
    )
    return res


async def replace_standard_desensitized(request: Any, context: Any) -> dict[str, Any]:
    """Replace one shared standard's pre-desensitized artifact with an admin-refined file."""
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    data, file_name = await _read_single_upload_bytes(request)
    res = await desensitization_service.replace_standard_desensitized_file(
        context, standard_id, data, file_name,
    )
    await admin_audit_service.record_event(
        context, request=request, category="desensitization", action="standard.replace",
        target_type="standard", target_id=standard_id, target_name=str(res.get("file_name") or file_name),
        summary=f"上传替换共享资料「{res.get('file_name') or file_name}」的脱敏副本",
        details={"uploaded_name": file_name, "desensitized_sha256": res.get("desensitized_sha256")},
    )
    return res


async def confirm_standard_desensitization(request: Any, context: Any) -> dict[str, Any]:
    """Mark a shared standard's pre-desensitized version as library-confirmed by an admin."""
    standard_id = str(context.path_params.get("standard_id") or "").strip()
    payload = await _read_json_body(request)
    res = await desensitization_service.confirm_standard_desensitization(context, standard_id, payload)
    await admin_audit_service.record_event(
        context, request=request, category="desensitization", action="standard.confirm",
        target_type="standard", target_id=standard_id, target_name=str(res.get("file_name") or standard_id),
        summary=f"确认共享资料「{res.get('file_name')}」库级脱敏合规",
        details={"desensitized_sha256": res.get("desensitized_sha256")},
    )
    return res


async def backfill_standards_desensitization(request: Any, context: Any) -> dict[str, Any]:
    """Trigger background desensitization + compilation strictly for un-desensitized standards."""
    payload = await _read_json_body(request)
    force = payload.get("force") is True
    sync = payload.get("sync") is True
    raw_ids = payload.get("standard_ids")
    standard_ids = _selection_ids(raw_ids, "standard_ids") if raw_ids is not None else None
    res = await desensitization_service.backfill_standards_desensitization(
        context, standard_ids=standard_ids, force=force, sync=sync,
    )
    await admin_audit_service.record_event(
        context, request=request, category="desensitization", action="standard.backfill",
        target_type="standard", target_id=",".join((standard_ids or [])[:5]),
        target_name=f"{res.get('queued', 0)} 份未脱敏共享资料",
        summary=f"触发共享标准库脱敏任务（入队 {res.get('queued', 0)} 份，跳过已脱敏 {res.get('skipped_already_desensitized', 0)} 份）",
        details={"queued": res.get("queued"), "force": force},
    )
    return res


async def prepare_document_desensitization(request: Any, context: Any) -> dict[str, Any]:
    """Freeze selected materials and generate a full local desensitization bundle (0 LLM calls)."""
    store = _store(context)
    document = await _require_document(context, store)
    payload = await _read_json_body(request)
    draft_id = str(payload.get("draft_id") or "")
    draft_revision: int | None = None
    if draft_id:
        draft = await store.material_draft(document["id"], _user_id(context), draft_id)
        if draft is None:
            raise ProviderError("Material draft not found.", status_code=404, code="draft_not_found")
        try:
            draft_revision = int(payload.get("revision", -1))
        except (TypeError, ValueError) as exc:
            raise ProviderError("revision must be an integer.", status_code=422, code="invalid_revision") from exc
        if draft_revision != int(draft["revision"]):
            raise ProviderError("Material draft changed; reload and confirm the selection.",
                                status_code=409, code="draft_revision_conflict")
        standard_ids = list(draft["standard_ids"])
        attachment_ids = _selection_ids(payload.get("attachment_ids", []), "attachment_ids")
    elif "standard_ids" in payload or "attachment_ids" in payload:
        standard_ids = _selection_ids(payload.get("standard_ids", []), "standard_ids")
        attachment_ids = _selection_ids(payload.get("attachment_ids", []), "attachment_ids")
    elif document.get("material_configured"):
        standard_ids = list(document.get("standard_ids") or [])
        attachment_ids = list(document.get("attachment_ids") or [])
    else:
        standard_ids = await _default_selectable_standard_ids(context)
        attachments = await store.list_attachments(document["id"], _user_id(context))
        attachment_ids = [str(item["id"]) for item in attachments if Path(str(item.get("file_path") or "")).is_file()]

    await _validate_material_selection(context, store, document, standard_ids, attachment_ids)
    custom_terms = payload.get("custom_terms")
    sync = payload.get("sync") is True
    auto_start_if_confirmed = (
        payload.get("auto_start_if_confirmed") is True
        and payload.get("force_desensitize") is not True
        and not custom_terms
    )
    reuse_audit_fn = getattr(desensitization_service, "try_reuse_confirmed_desensitization_and_start_audit", None)
    if auto_start_if_confirmed and getattr(context, "host", None) is not None and callable(reuse_audit_fn):
        client_ip = ""
        if getattr(request, "client", None) is not None:
            client_ip = str(getattr(request.client, "host", "") or "")
        reused = await reuse_audit_fn(
            context,
            store,
            document,
            standard_ids=standard_ids,
            attachment_ids=attachment_ids,
            draft_id=draft_id,
            draft_revision=draft_revision,
            client_ip=client_ip,
        )
        if reused is not None:
            updated = await store.get(document["id"], _user_id(context)) or document
            await admin_audit_service.record_event(
                context,
                request=request,
                category="audit",
                action="audit.start",
                target_type="document",
                target_id=str(document["id"]),
                target_name=str(document.get("file_name") or ""),
                document_id=str(document["id"]),
                summary=f"复用已确认脱敏件启动文档重新审核「{document.get('file_name')}」（选用 {len(standard_ids)} 份共享标准、{len(attachment_ids)} 份附件）",
                details={
                    "reused_confirmation": True,
                    "confirmation_id": reused.get("confirmation_id"),
                    "standard_count": len(standard_ids),
                    "attachment_count": len(attachment_ids),
                },
                document_snapshot=updated,
            )
            return {**(await _document_response(context, updated)), **reused}

    result = await desensitization_service.start_prepare_document_desensitization(
        context, store, document,
        standard_ids=standard_ids,
        attachment_ids=attachment_ids,
        custom_terms=custom_terms,
        draft_id=draft_id,
        draft_revision=draft_revision,
        sync=sync,
    )
    updated = await store.get(document["id"], _user_id(context)) or document
    return {**(await _document_response(context, updated)), **result}


async def get_document_desensitization(request: Any, context: Any) -> dict[str, Any]:
    """Return local desensitization progress or complete bundle manifest for confirmation workbench."""
    store = _store(context)
    document = await _require_document(context, store)
    if document.get("status") == "preparing":
        document = await reconcile_document(store, document)
    base_url = f"{_provider_base(context)}/documents/{document['id']}/desensitization"
    return await desensitization_service.get_document_desensitization(context, store, document, base_url)


async def preview_document_desensitization_item(request: Any, context: Any) -> Response:
    """Return on-demand PDF page PNG, image bytes, or Excel/text preview JSON for one bundle item."""
    store = _store(context)
    document = await _require_document(context, store)
    item_id = str(context.path_params.get("item_id") or "").strip()
    params = getattr(request, "query_params", {}) if request is not None else {}
    mode = str(params.get("mode") or "desensitized").strip().lower()
    if mode not in {"desensitized", "original"}:
        mode = "desensitized"
    page = _query_int(params, "page", 1, minimum=1, maximum=10000)
    dpi = _query_int(params, "dpi", 130, minimum=72, maximum=220)
    kind, body, headers = await desensitization_service.preview_document_desensitization_item(
        context, document, item_id, mode=mode, page=page, dpi=dpi,
    )
    return _preview_http_response(kind, body, headers)


async def download_document_desensitization_item(request: Any, context: Any) -> Response:
    """Download one individual desensitized file from the active confirmation bundle."""
    store = _store(context)
    document = await _require_document(context, store)
    item_id = str(context.path_params.get("item_id") or "").strip()
    data, file_name, media_type = await desensitization_service.download_document_desensitization_item(
        context, document, item_id,
    )
    return Response(content=data, media_type=media_type, headers={
        "Content-Disposition": f"attachment; filename*=utf-8''{quote(file_name, safe='')}",
        "X-Content-Type-Options": "nosniff",
    })


async def download_document_desensitization_zip(request: Any, context: Any) -> Response:
    """Download a ZIP archive containing all included desensitized files in the bundle."""
    store = _store(context)
    document = await _require_document(context, store)
    zip_bytes, zip_name = await desensitization_service.download_document_desensitization_zip(context, document)
    return Response(content=zip_bytes, media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename*=utf-8''{quote(zip_name, safe='')}",
        "X-Content-Type-Options": "nosniff",
    })


async def apply_document_redactions(request: Any, context: Any) -> dict[str, Any]:
    """Apply custom terms, OCR box undo, or manual redaction boxes and refresh bundle_sha256."""
    store = _store(context)
    document = await _require_document(context, store)
    payload = await _read_json_body(request)
    base_url = f"{_provider_base(context)}/documents/{document['id']}/desensitization"
    res = await desensitization_service.apply_document_redactions(context, store, document, payload, base_url)
    await admin_audit_service.record_event(
        context, request=request, category="desensitization", action="desensitization.redact_update",
        target_type="document", target_id=str(document["id"]), target_name=str(document.get("file_name") or ""),
        document_id=str(document["id"]),
        summary=f"调整文档「{document.get('file_name')}」脱敏涂黑框或自定义敏感词（最新校验码 {str(res.get('bundle_sha256') or '')[:12]}）",
        details={"item_id": payload.get("item_id"), "bundle_sha256": res.get("bundle_sha256")},
        document_snapshot=document,
    )
    return res


async def replace_document_desensitization_item(request: Any, context: Any) -> dict[str, Any]:
    """Upload a manually refined desensitized file for one bundle item and refresh bundle_sha256."""
    store = _store(context)
    document = await _require_document(context, store)
    item_id = str(context.path_params.get("item_id") or "").strip()
    data, file_name = await _read_single_upload_bytes(request)
    base_url = f"{_provider_base(context)}/documents/{document['id']}/desensitization"
    res = await desensitization_service.replace_document_desensitization_item(
        context, store, document, item_id, data, file_name, base_url,
    )
    await admin_audit_service.record_event(
        context, request=request, category="desensitization", action="desensitization.item_replace",
        target_type="document", target_id=str(document["id"]), target_name=str(document.get("file_name") or ""),
        document_id=str(document["id"]),
        summary=f"替换文档「{document.get('file_name')}」送审包中的脱敏件（条目：{item_id}，新文件：{file_name}）",
        details={"item_id": item_id, "uploaded_name": file_name, "bundle_sha256": res.get("bundle_sha256")},
        document_snapshot=document,
    )
    return res


async def patch_document_desensitization_item(request: Any, context: Any) -> dict[str, Any]:
    """Mark one bundle item as reviewed/unreviewed or excluded/included."""
    store = _store(context)
    document = await _require_document(context, store)
    item_id = str(context.path_params.get("item_id") or "").strip()
    payload = await _read_json_body(request)
    base_url = f"{_provider_base(context)}/documents/{document['id']}/desensitization"
    res = await desensitization_service.patch_document_desensitization_item(
        context, document, item_id, payload, base_url,
    )
    if "excluded" in payload:
        await admin_audit_service.record_event(
            context, request=request, category="desensitization", action="desensitization.item_patch",
            target_type="document", target_id=str(document["id"]), target_name=str(document.get("file_name") or ""),
            document_id=str(document["id"]),
            summary=f"{'排除' if payload.get('excluded') else '恢复纳入'}文档「{document.get('file_name')}」送审材料（条目：{item_id}）",
            details={"item_id": item_id, "excluded": bool(payload.get("excluded")), "bundle_sha256": res.get("bundle_sha256")},
            document_snapshot=document,
        )
    return res


async def confirm_document_desensitization(request: Any, context: Any) -> dict[str, Any]:
    """Verify full bundle_sha256, persist immutable receipt, and release confirmed bundle to LLM."""
    store = _store(context)
    document = await _require_document(context, store)
    payload = await _read_json_body(request)
    client_ip = ""
    client = getattr(request, "client", None) if request is not None else None
    if client is not None:
        client_ip = str(getattr(client, "host", "") or "")
    receipt = await desensitization_service.confirm_document_desensitization(
        context, store, document, payload, client_ip=client_ip,
    )
    with _DISK_DTO_CACHE_LOCK:
        _DISK_DTO_CACHE.clear()
    updated = await store.get(document["id"], _user_id(context)) or document
    sanitized = desensitization_service.sanitize_receipt_for_client(receipt) or {}
    audit_started = receipt.get("audit_started") is not False
    await admin_audit_service.record_event(
        context,
        request=request,
        category="desensitization",
        action="desensitization.confirm" if audit_started else "desensitization.confirm_only",
        target_type="document",
        target_id=str(document["id"]),
        target_name=str(document.get("file_name") or ""),
        document_id=str(document["id"]),
        summary=(
            f"确认文档脱敏合规{'并启动 AI 审核' if audit_started else '（暂不启动审核，待批量提交）'}「{document.get('file_name')}」"
            f"（覆盖 {sanitized.get('included_count', 1)} 份送审材料，校验码 {str(receipt.get('bundle_sha256') or '')[:12]}）"
        ),
        details={
            "confirmation_id": receipt.get("confirmation_id"),
            "bundle_sha256": receipt.get("bundle_sha256"),
            "included_count": sanitized.get("included_count"),
            "residual_warning_count": receipt.get("residual_warning_count"),
            "audit_started": audit_started,
        },
        document_snapshot=updated,
    )
    return {
        **(await _document_response(context, updated)),
        "confirmation": sanitized,
        "audit_started": audit_started,
    }


async def cancel_document_desensitization(request: Any, context: Any) -> dict[str, Any]:
    """Cancel a pending desensitization confirmation bundle and return to pending configuration."""
    store = _store(context)
    document = await _require_document(context, store)
    res = await desensitization_service.cancel_document_desensitization(context, store, document)
    updated = await store.get(document["id"], _user_id(context)) or document
    await admin_audit_service.record_event(
        context, request=request, category="desensitization", action="desensitization.cancel",
        target_type="document", target_id=str(document["id"]), target_name=str(document.get("file_name") or ""),
        document_id=str(document["id"]),
        summary=f"取消文档「{document.get('file_name')}」的脱敏确认会话并返回资料选择",
        document_snapshot=updated,
    )
    return res


async def get_desensitization_policy(request: Any, context: Any) -> dict[str, Any]:
    """Return desensitization specification metadata for the UI specification modal."""
    return desensitization_service.get_policy_info()


async def get_document_desensitization_receipt(request: Any, context: Any) -> dict[str, Any]:
    """Return the sanitized human desensitization confirmation receipt for this document."""
    store = _store(context)
    document = await _require_document(context, store)
    params = getattr(request, "query_params", {}) if request is not None else {}
    attempt_id = str(params.get("attempt_id") or "").strip()
    receipt = desensitization_service.load_document_receipt(context.host, document, attempt_id=attempt_id)
    if receipt is None:
        raise ProviderError("该文档暂无脱敏确认凭证。", status_code=404, code="receipt_not_found")
    return {"receipt": desensitization_service.sanitize_receipt_for_client(receipt)}


# ---------------------------------------------------------------------------
# Administrator Compliance & Operations Audit Center Handlers
# ---------------------------------------------------------------------------


async def admin_audit_overview(request: Any, context: Any) -> dict[str, Any]:
    """Return KPI overview counts, distinct actors, and category breakdown for admin audit center."""
    return await admin_audit_service.get_audit_overview(context, _provider_base(context))


async def admin_list_audit_documents(request: Any, context: Any) -> dict[str, Any]:
    """Return paginated tenant-wide document submission, desensitization, and AI audit ledger."""
    params = getattr(request, "query_params", {}) if request is not None else {}
    return await admin_audit_service.list_audit_documents(
        context,
        _provider_base(context),
        q=str(params.get("q") or ""),
        owner=str(params.get("owner") or ""),
        desens_status=str(params.get("desens_status") or ""),
        audit_status=str(params.get("audit_status") or ""),
        lifecycle=str(params.get("lifecycle") or ""),
        date_from=str(params.get("date_from") or ""),
        date_to=str(params.get("date_to") or ""),
        page=_query_int(params, "page", 1, minimum=1, maximum=100000),
        page_size=_query_int(params, "page_size", 20, minimum=1, maximum=200),
    )


async def admin_get_audit_document_detail(request: Any, context: Any) -> dict[str, Any]:
    """Return full lifecycle detail, desensitized bundle items, and event timeline for one document."""
    doc_id = str(context.path_params.get("document_id") or "").strip()
    return await admin_audit_service.get_audit_document_detail(context, doc_id, _provider_base(context))


async def admin_preview_desensitized_pdf(request: Any, context: Any) -> Response:
    """Return the desensitized main report PDF inline for admin compliance inspection."""
    doc_id = str(context.path_params.get("document_id") or "").strip()
    data, file_name = await admin_audit_service.preview_admin_desensitized_pdf(context, doc_id)
    return Response(content=data, media_type="application/pdf", headers={
        "Content-Disposition": f"inline; filename*=utf-8''{quote(file_name, safe='')}",
        "X-Content-Type-Options": "nosniff",
    })


async def admin_preview_desensitized_item(request: Any, context: Any) -> Response:
    """Preview strictly the desensitized version of one bundle item (PDF page PNG, image, Excel, text)."""
    doc_id = str(context.path_params.get("document_id") or "").strip()
    item_id = str(context.path_params.get("item_id") or "").strip()
    params = getattr(request, "query_params", {}) if request is not None else {}
    page = _query_int(params, "page", 1, minimum=1, maximum=10000)
    dpi = _query_int(params, "dpi", 130, minimum=72, maximum=220)
    kind, body, headers = await admin_audit_service.preview_admin_desensitized_item(
        context, doc_id, item_id, page=page, dpi=dpi,
    )
    return _preview_http_response(kind, body, headers)


async def admin_download_desensitized_item(request: Any, context: Any) -> Response:
    """Download one desensitized item from a live or archived document bundle."""
    doc_id = str(context.path_params.get("document_id") or "").strip()
    item_id = str(context.path_params.get("item_id") or "").strip()
    data, file_name, media_type = await admin_audit_service.download_admin_desensitized_item(
        context, doc_id, item_id,
    )
    return Response(content=data, media_type=media_type, headers={
        "Content-Disposition": f"attachment; filename*=utf-8''{quote(file_name, safe='')}",
        "X-Content-Type-Options": "nosniff",
    })


async def admin_download_desensitized_zip(request: Any, context: Any) -> Response:
    """Download the full desensitized bundle ZIP for admin compliance review."""
    doc_id = str(context.path_params.get("document_id") or "").strip()
    zip_bytes, zip_name = await admin_audit_service.download_admin_desensitized_zip(context, doc_id)
    return Response(content=zip_bytes, media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename*=utf-8''{quote(zip_name, safe='')}",
        "X-Content-Type-Options": "nosniff",
    })


async def admin_preview_audit_report(request: Any, context: Any) -> Response:
    """Preview the generated HTML audit report for a live or archived document."""
    doc_id = str(context.path_params.get("document_id") or "").strip()
    params = getattr(request, "query_params", {}) if request is not None else {}
    embedded = params.get("embedded") == "1"
    data, file_name = await admin_audit_service.get_admin_audit_report_html(context, doc_id, embedded=embedded)
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f"inline; filename*=utf-8''{quote(file_name, safe='')}",
        "Content-Security-Policy": (
            "sandbox allow-popups allow-popups-to-escape-sandbox; default-src 'none'; "
            "img-src data: blob:; style-src 'unsafe-inline'; font-src data:; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
        ),
    }
    return Response(content=data, media_type="text/html; charset=utf-8", headers=headers)


async def admin_download_audit_report(request: Any, context: Any) -> Response:
    """Download the generated Word (.docx) audit report for a live or archived document."""
    doc_id = str(context.path_params.get("document_id") or "").strip()
    data, file_name = await admin_audit_service.get_admin_audit_report_docx(context, doc_id)
    return Response(content=data, media_type=CONTENT_TYPES[".docx"], headers={
        "Content-Disposition": f"attachment; filename*=utf-8''{quote(file_name, safe='')}",
        "X-Content-Type-Options": "nosniff",
    })


async def admin_list_audit_events(request: Any, context: Any) -> dict[str, Any]:
    """Return paginated, filterable operation audit events across all categories."""
    params = getattr(request, "query_params", {}) if request is not None else {}
    return await admin_audit_service.list_audit_events(
        context,
        q=str(params.get("q") or ""),
        actor=str(params.get("actor") or ""),
        category=str(params.get("category") or ""),
        action=str(params.get("action") or ""),
        document_id=str(params.get("document_id") or ""),
        status=str(params.get("status") or ""),
        date_from=str(params.get("date_from") or ""),
        date_to=str(params.get("date_to") or ""),
        page=_query_int(params, "page", 1, minimum=1, maximum=100000),
        page_size=_query_int(params, "page_size", 30, minimum=1, maximum=200),
    )


async def admin_export_audit_csv(request: Any, context: Any) -> Response:
    """Export filtered document compliance ledger or operation events as UTF-8 BOM CSV."""
    params = getattr(request, "query_params", {}) if request is not None else {}
    kind = "documents" if str(params.get("kind") or "").strip().lower() == "documents" else "events"
    csv_bytes, file_name = await admin_audit_service.export_audit_csv(
        context,
        request,
        kind=kind,
        q=str(params.get("q") or ""),
        actor=str(params.get("actor") or params.get("owner") or ""),
        category=str(params.get("category") or ""),
        desens_status=str(params.get("desens_status") or ""),
        audit_status=str(params.get("audit_status") or ""),
        lifecycle=str(params.get("lifecycle") or ""),
        date_from=str(params.get("date_from") or ""),
        date_to=str(params.get("date_to") or ""),
    )
    return Response(content=csv_bytes, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f"attachment; filename*=utf-8''{quote(file_name, safe='')}",
        "X-Content-Type-Options": "nosniff",
    })
