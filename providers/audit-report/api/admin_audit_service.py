# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Administrator compliance ledger & all-operations audit trail backed by the `report_audit` DB table.

Storage Architecture:
  1. Database (`report_audit` table declared in `providers/audit-report/dbschema.json` & `db/models.py`):
     - Stores ALL operation audit events (`record_type="event"`) and deleted-document ledger snapshots
       (`record_type="deleted_doc"`).
     - Zero JSON/JSONL audit files (`events.jsonl` / `ledger.json`) are written to the filesystem.
     - Ordinary authenticated users (`@provider_user`) have append (`create`) permission only; reading,
       updating, or deleting rows in `report_audit` requires `audit.trail.view` (or `is_admin=True`).
  2. Compressed Post-Deletion Compliance Archive (`<tenant_report_root>/_admin_audit/archive/<doc_id>.zip`):
     - When a user deletes a document, the raw un-desensitized `original.*` is physically destroyed as before,
       while ONLY the desensitized artifacts, confirmation receipt, and generated HTML/Word audit reports
       are packed into a single compressed `<doc_id>.zip` file (`ZIP_DEFLATED`) for on-demand admin inspection.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
import mimetypes
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymupdf

_PYMUPDF_LOCK: threading.RLock = sys.__dict__.setdefault("_atlasclaw_pymupdf_rlock", threading.RLock())

from bg_executors import run_in_bg_admin
from errors import ProviderError
import desensitization_service
from library_repository import LibraryRepository
from report_page_links import link_report_pages
import standards_service
from storage import resolve_owned_document_dir, shared_data_dir, tenant_report_root

logger = logging.getLogger(__name__)

ADMIN_AUDIT_OPERATION = "audit.trail.view"
AUDIT_RESOURCE = "report_audit"
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_USER_CACHE: dict[int, tuple[float, dict[str, str]]] = {}
_DOC_INSPECT_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_ADMIN_PDF_PAGE_CACHE: dict[tuple[Any, ...], tuple[bytes, dict[str, str]]] = {}
_ADMIN_PDF_CACHE_LOCK = threading.Lock()
_SYNC_STATE_TTL_SECONDS = 3.0
_TENANT_SYNC_CACHE: dict[tuple[str, str], tuple[float, dict[str, dict[str, Any]], list[dict[str, Any]]]] = {}
_INFLIGHT_TENANT_SYNC: dict[tuple[str, str], tuple[int, asyncio.Task[tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]]]] = {}
_TENANT_CACHE_EPOCH: dict[str, int] = {}
_BACKFILL_COMPLETED_TENANTS: set[tuple[str, str]] = set()
_MAX_IN_MEMORY_AUDIT_EVENTS = 10000
_ALREADY_COMPRESSED_ARCHIVE_EXTS = frozenset({
    ".pdf", ".docx", ".xlsx", ".xlsm", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".zip",
})


def _archive_zip_compress_type(arcname: str) -> int:
    return (
        zipfile.ZIP_STORED
        if Path(arcname).suffix.lower() in _ALREADY_COMPRESSED_ARCHIVE_EXTS
        else zipfile.ZIP_DEFLATED
    )


def _stat_mtime_ns(path: Path | None) -> int:
    if path is None:
        return 0
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _tenant_cache_root_key(host: Any) -> str:
    try:
        return str(tenant_report_root(host).resolve())
    except Exception:
        return str(getattr(host, "data_dir", "default"))


def invalidate_tenant_audit_cache(host: Any) -> None:
    """Immediately invalidate cached audit state for a tenant upon any mutation."""
    root_key = _tenant_cache_root_key(host)
    _TENANT_CACHE_EPOCH[root_key] = _TENANT_CACHE_EPOCH.get(root_key, 0) + 1
    for key in list(_TENANT_SYNC_CACHE):
        if key[0] == root_key:
            _TENANT_SYNC_CACHE.pop(key, None)

CATEGORY_LABELS: dict[str, str] = {
    "document": "文档提交",
    "desensitization": "文档脱敏",
    "audit": "AI 审核",
    "update": "更新修改",
    "deletion": "删除操作",
    "authorization": "权限授权",
    "library": "标准库维护",
}

ACTION_LABELS: dict[str, str] = {
    "document.upload": "上传待审文档",
    "attachment.upload": "上传补充附件",
    "attachment.delete": "删除补充附件",
    "attachment.batch_delete": "批量删除补充附件",
    "document.materials_update": "更新审核资料选择",
    "desensitization.declare_uploaded": "声明上传已脱敏文档",
    "desensitization.prepare": "执行文档脱敏",
    "desensitization.batch_prepare": "批量执行文档脱敏",
    "desensitization.redact_update": "更新脱敏涂黑/敏感词",
    "desensitization.item_replace": "替换单份脱敏文件",
    "desensitization.item_patch": "更新脱敏核对/排除状态",
    "desensitization.confirm": "确认脱敏文档并放行",
    "desensitization.confirm_only": "确认脱敏文档（待批量送审）",
    "desensitization.cancel": "取消脱敏确认",
    "audit.start": "启动文档审核",
    "audit.batch_start": "批量提交文档审核",
    "audit.retry": "重试文档审核",
    "audit.completed": "文档审核完成",
    "audit.failed": "文档审核失败",
    "audit.report_regenerate": "重新生成审核报告",
    "document.delete": "删除待审文档",
    "document.batch_delete": "批量删除待审文档",
    "standard.upload": "上传共享标准资料",
    "standard.desensitize": "执行标准资料脱敏",
    "standard.redact_update": "更新标准脱敏规则",
    "standard.replace": "替换标准脱敏文件",
    "standard.confirm": "确认标准库级脱敏",
    "standard.backfill": "批量脱敏共享标准",
    "standard.update": "更新共享标准属性",
    "standard.tags_update": "更新共享标准标签",
    "standard.execution_plan_update": "更新规则执行计划",
    "standard.recompile": "重新编译共享标准",
    "standard.refresh": "刷新共享标准解析",
    "standard.delete": "删除共享标准资料",
    "standard.batch_delete": "批量删除共享标准",
    "standard.access_update": "变更共享资料角色授权",
    "tag.create": "创建标签",
    "tag.update": "重命名标签",
    "tag.delete": "删除标签",
    "admin.export_csv": "导出系统审计报表",
}

MATERIAL_TYPE_LABELS: dict[str, str] = {
    "audit_rules": "审核规范",
    "test_standard": "检测标准",
    "equipment_ledger": "设备台账",
    "reference": "其他参考资料",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _deterministic_bf_id(backfill_key: str) -> str:
    """Build a bounded, URL/SQL-safe primary key <= 96 chars for idempotent backfill rows."""
    clean = re.sub(r"[^A-Za-z0-9_:-]", "_", backfill_key)
    if len(clean) <= 88:
        return clean
    digest = hashlib.sha256(backfill_key.encode("utf-8")).hexdigest()[:16]
    return f"{clean[:68]}_{digest}"


def can_view_admin_audit(context: Any) -> bool:
    return standards_service.can_operation(context, ADMIN_AUDIT_OPERATION)


def require_admin_audit_access(context: Any) -> None:
    if not can_view_admin_audit(context):
        raise ProviderError("仅系统管理员可访问系统审计记录。", status_code=403, code="operation_forbidden")


def admin_audit_dir(host: Any) -> Path:
    return tenant_report_root(host) / "_admin_audit"


def archive_zip_path(host: Any, doc_id: str) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", str(doc_id or "")) or "unknown"
    return admin_audit_dir(host) / "archive" / f"{safe_id}.zip"


def _is_contained(target: Path, root: Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _is_allowed_desensitized_path(target: Path, host: Any) -> bool:
    if _is_contained(target, tenant_report_root(host)):
        return True
    try:
        return _is_contained(target, shared_data_dir(host))
    except Exception:
        return False


def _read_json_file(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _parse_json_obj(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient", ""})


def _extract_client_ip(request: Any) -> str:
    if request is None:
        return ""
    client = getattr(request, "client", None)
    client_host = str(getattr(client, "host", "") or "").strip() if client is not None else ""
    trust_proxy = (
        client_host.lower() in _LOOPBACK_HOSTS
        or os.environ.get("ATLASCLAW_TRUST_PROXY_HEADERS", "").strip() == "1"
    )
    if trust_proxy:
        headers = getattr(request, "headers", None)
        if headers and hasattr(headers, "get"):
            xff = str(headers.get("x-forwarded-for") or "").strip()
            if xff:
                return xff.split(",")[0].strip()[:64]
            xri = str(headers.get("x-real-ip") or "").strip()
            if xri:
                return xri[:64]
    return client_host[:64]


async def _load_core_user_names(host: Any) -> dict[str, str]:
    """Best-effort lookup of UUID -> username/display_name from Core `users` table."""
    db = getattr(host, "db", None)
    manager = getattr(db, "manager", None)
    engine = getattr(manager, "engine", None)
    if engine is None:
        return {}
    cache_key = id(engine)
    now_ts = time.monotonic()
    cached = _USER_CACHE.get(cache_key)
    if cached and (now_ts - cached[0]) < 45.0:
        return cached[1]
    mapping: dict[str, str] = {}
    try:
        from sqlalchemy import text
        async with engine.connect() as conn:
            res = await conn.execute(text("SELECT id, username, display_name FROM users"))
            for row in res.mappings().all():
                uid = str(row.get("id") or "").strip()
                uname = str(row.get("username") or "").strip()
                dname = str(row.get("display_name") or "").strip()
                label = dname or uname
                if uid and label:
                    mapping[uid] = label
                    mapping[uid.lower()] = label
                if uname and dname:
                    mapping[uname] = dname
    except Exception:
        pass
    _USER_CACHE[cache_key] = (now_ts, mapping)
    return mapping


def _clean_user_label(raw_value: Any, user_map: dict[str, str], fallback: str = "") -> str:
    val = str(raw_value or "").strip()
    if not val:
        val = str(fallback or "").strip()
    if not val:
        return "系统"
    if val in user_map:
        return user_map[val]
    if val.lower() in user_map:
        return user_map[val.lower()]
    if _UUID_RE.match(val):
        return f"用户({val[:8]})"
    return val


def actor_identity(context: Any, request: Any = None, user_map: dict[str, str] | None = None) -> dict[str, str]:
    umap = user_map or {}
    host = getattr(context, "host", context)
    user = getattr(host, "user", None)
    uid = str(
        getattr(user, "user_id", None)
        or getattr(context, "user_id", None)
        or getattr(user, "storage_user_id", None)
        or ""
    ).strip()
    storage_uid = str(getattr(user, "storage_user_id", None) or "").strip()
    display = str(getattr(user, "display_name", None) or "").strip()
    if display and not _UUID_RE.match(display):
        name = display
    elif storage_uid and storage_uid in umap:
        name = umap[storage_uid]
    elif uid and uid in umap:
        name = umap[uid]
    else:
        name = _clean_user_label(uid, umap, storage_uid)
    return {
        "actor_id": uid or storage_uid or "system",
        "actor_name": name,
        "client_ip": _extract_client_ip(request),
    }


def _extract_model_call_stats(ver_dir: Path | None, workflow: dict[str, Any]) -> dict[str, int]:
    """Compute per-document model call counts (total, text, visual, failed) from run artifacts."""
    text_calls = 0
    visual_calls = 0
    failed_calls = 0
    model_req_data = _read_json_file(ver_dir / "model-requests.json") if ver_dir else {}
    raw_reqs = model_req_data.get("requests")
    if isinstance(raw_reqs, list) and raw_reqs:
        for item in raw_reqs:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind") or "text").strip().lower()
            if kind == "visual":
                visual_calls += 1
            else:
                text_calls += 1
            if item.get("error_status") or item.get("failed"):
                failed_calls += 1
        return {
            "total": text_calls + visual_calls,
            "text": text_calls,
            "visual": visual_calls,
            "failed": failed_calls,
        }

    wf_reqs = workflow.get("requests")
    if isinstance(wf_reqs, list):
        for item in wf_reqs:
            if not isinstance(item, dict):
                continue
            text_calls += 1
            if str(item.get("status") or "").lower() == "failed":
                failed_calls += 1
    if ver_dir:
        vis_json = _read_json_file(ver_dir / "visual" / "visual.json")
        for grp in vis_json.get("groups") or []:
            if isinstance(grp, dict) and not grp.get("reused"):
                visual_calls += 1
        mvis_json = _read_json_file(ver_dir / "material-visual" / "material-visual.json")
        if mvis_json and not mvis_json.get("cache_hit"):
            uncached = [
                img for img in (mvis_json.get("images") or [])
                if isinstance(img, dict) and not img.get("cached")
            ]
            if uncached:
                group_sz = max(1, int(mvis_json.get("group_size") or 4))
                visual_calls += (len(uncached) + group_sz - 1) // group_sz
    return {
        "total": text_calls + visual_calls,
        "text": text_calls,
        "visual": visual_calls,
        "failed": failed_calls,
    }


def _inspect_doc_artifacts_sync(
    doc_dir: Path,
    doc_record: dict[str, Any],
    user_map: dict[str, str],
) -> dict[str, Any]:
    """Inspect a document's DB record + desensitization/report files on disk to build a ledger summary."""
    doc_id = str(doc_record.get("id") or doc_record.get("document_id") or doc_dir.name)
    attempt_id = str(
        doc_record.get("snapshot_attempt_id")
        or doc_record.get("latest_attempt_id")
        or doc_record.get("attempt_id")
        or ""
    ).strip()

    runs_dir = doc_dir / "runs"
    run_dir: Path | None = None
    if attempt_id and (runs_dir / attempt_id).is_dir():
        run_dir = runs_dir / attempt_id
    elif runs_dir.is_dir():
        candidates = sorted(
            [p for p in runs_dir.iterdir() if p.is_dir()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if candidates:
            run_dir = candidates[0]
            attempt_id = run_dir.name

    raw_owner_hint = str(doc_record.get("owner_id") or doc_record.get("user_id") or "").strip()
    if not raw_owner_hint and doc_dir.parent.name == "documents":
        raw_owner_hint = doc_dir.parent.parent.name
    inspect_cache_key = (
        str(doc_dir),
        doc_id,
        str(doc_record.get("status") or ""),
        str(doc_record.get("updated_at") or ""),
        str(doc_record.get("report_generated_at") or ""),
        str(doc_record.get("desensitized_path") or ""),
        str(doc_record.get("report_path") or ""),
        int(doc_record.get("findings_total") or 0),
        int(doc_record.get("findings_review") or 0),
        str(run_dir or ""),
        _stat_mtime_ns(doc_dir),
        _stat_mtime_ns(run_dir / "desensitization" / "confirmation-receipt.json") if run_dir else 0,
        _stat_mtime_ns(run_dir / "desensitization" / "bundle-manifest.json") if run_dir else 0,
        _stat_mtime_ns(run_dir / "verification.json") if run_dir else 0,
        _stat_mtime_ns(run_dir / "workflow.json") if run_dir else 0,
        _stat_mtime_ns(run_dir / "model-requests.json") if run_dir else 0,
        _stat_mtime_ns(run_dir / "audit-report.html") if run_dir else 0,
        _stat_mtime_ns(run_dir / "audit-report.docx") if run_dir else 0,
        str(user_map.get(raw_owner_hint) or user_map.get(raw_owner_hint.lower()) or ""),
    )
    cached_inspected = _DOC_INSPECT_CACHE.get(inspect_cache_key)
    if cached_inspected is not None:
        return dict(cached_inspected)

    receipt: dict[str, Any] = {}
    bundle_manifest: dict[str, Any] = {}
    if run_dir is not None:
        receipt = _read_json_file(run_dir / "desensitization" / "confirmation-receipt.json")
        bundle_manifest = _read_json_file(run_dir / "desensitization" / "bundle-manifest.json")
    if not receipt and runs_dir.is_dir():
        for cand in sorted([p for p in runs_dir.iterdir() if p.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True):
            r = _read_json_file(cand / "desensitization" / "confirmation-receipt.json")
            if r.get("confirmation_id"):
                receipt = r
                if not bundle_manifest:
                    bundle_manifest = _read_json_file(cand / "desensitization" / "bundle-manifest.json")
                break

    des_pdf_str = str(doc_record.get("desensitized_path") or receipt.get("report_desensitized_path") or "").strip()
    des_pdf = Path(des_pdf_str) if des_pdf_str else None
    if (des_pdf is None or not des_pdf.is_file()) and doc_dir.is_dir():
        for cand_pdf in sorted(doc_dir.glob("prepared-v*/desensitized.pdf"), reverse=True):
            if cand_pdf.is_file():
                des_pdf = cand_pdf
                break
        if (des_pdf is None or not des_pdf.is_file()) and run_dir is not None:
            cand_main = run_dir / "desensitization" / "report" / "report_main" / "prepared-v10" / "desensitized.pdf"
            if cand_main.is_file():
                des_pdf = cand_main

    has_des_pdf = bool(des_pdf and des_pdf.is_file())
    has_receipt = bool(receipt.get("confirmation_id"))
    has_bundle = bool(bundle_manifest.get("items"))
    raw_status = str(doc_record.get("status") or "pending")

    if has_receipt:
        desens_status = "confirmed"
    elif raw_status == "awaiting_confirmation" or has_bundle:
        desens_status = "awaiting_confirmation"
    elif raw_status == "preparing":
        desens_status = "preparing"
    elif has_des_pdf and raw_status in {"running", "completed", "failed"}:
        desens_status = "confirmed"
    else:
        desens_status = "none"

    items_src = [
        i for i in (receipt.get("items") or bundle_manifest.get("items") or [])
        if not desensitization_service._is_standard_embedded_image(i)
    ]
    active_items = [i for i in items_src if isinstance(i, dict) and not i.get("excluded")]
    redaction_total = sum(int(i.get("redaction_count") or 0) for i in active_items)
    warning_total = int(
        receipt.get("residual_warning_count")
        if receipt.get("residual_warning_count") is not None
        else sum(len(i.get("residual_warnings") or []) for i in active_items)
    )

    report_path_str = str(doc_record.get("report_path") or "").strip()
    report_path = Path(report_path_str) if report_path_str else None
    if (report_path is None or not report_path.exists()) and run_dir is not None:
        if (run_dir / "audit-report.docx").is_file():
            report_path = run_dir / "audit-report.docx"
        elif (run_dir / "audit-report.html").is_file():
            report_path = run_dir / "audit-report.html"

    ver_dir = report_path.parent if (report_path and report_path.exists()) else run_dir
    verification = _read_json_file(ver_dir / "verification.json") if ver_dir else {}
    workflow = _read_json_file(ver_dir / "workflow.json") if ver_dir else {}
    lib_snap = _read_json_file(ver_dir / "library" / "audit-library-snapshot.json") if ver_dir else {}
    call_stats = _extract_model_call_stats(ver_dir, workflow)

    materials_used: list[str] = []
    for mat in lib_snap.get("materials") or []:
        if isinstance(mat, dict) and mat.get("filename"):
            materials_used.append(str(mat["filename"]))

    audit_started_at = str(
        lib_snap.get("audit_started_at")
        or workflow.get("started_at")
        or receipt.get("confirmed_at")
        or ""
    )
    audit_completed_at = str(
        doc_record.get("report_generated_at")
        or workflow.get("completed_at")
        or (doc_record.get("updated_at") if raw_status in {"completed", "failed"} else "")
        or ""
    )
    audit_duration = workflow.get("elapsed_seconds")
    if not isinstance(audit_duration, (int, float)) and audit_started_at and audit_completed_at:
        try:
            t0 = datetime.fromisoformat(audit_started_at.replace("Z", "+00:00"))
            t1 = datetime.fromisoformat(audit_completed_at.replace("Z", "+00:00"))
            diff = (t1 - t0).total_seconds()
            if 0 <= diff < 86400 * 7:
                audit_duration = round(diff, 1)
        except ValueError:
            audit_duration = None

    grade_summary = doc_record.get("grade_summary")
    if isinstance(grade_summary, str):
        try:
            grade_summary = json.loads(grade_summary)
        except ValueError:
            grade_summary = {}
    if not isinstance(grade_summary, dict):
        grade_summary = {}

    findings_total = int(doc_record.get("findings_total") or len(verification.get("findings") or []) or 0)
    findings_review = int(doc_record.get("findings_review") or len(verification.get("review_findings") or []) or 0)
    verdict = str(verification.get("verdict") or ("不通过" if findings_total > 0 else ("通过" if raw_status == "completed" else "")))
    audit_status = "pending" if raw_status in {"pending", "preparing", "awaiting_confirmation"} else raw_status

    raw_owner = str(doc_record.get("owner_id") or doc_record.get("user_id") or "").strip()
    if not raw_owner and doc_dir.parent.name == "documents":
        raw_owner = doc_dir.parent.parent.name
    owner_name = _clean_user_label(doc_record.get("owner_name") or raw_owner, user_map, raw_owner)
    confirmed_by_raw = str(receipt.get("confirmed_by") or "").strip()
    confirmed_by = _clean_user_label(confirmed_by_raw, user_map, confirmed_by_raw) if confirmed_by_raw else ""

    html_exists = bool(
        (report_path and report_path.suffix.lower() == ".html" and report_path.is_file())
        or (report_path and (report_path.parent / "audit-report.html").is_file())
        or (ver_dir and (ver_dir / "audit-report.html").is_file())
    )
    docx_exists = bool(
        (report_path and report_path.suffix.lower() == ".docx" and report_path.is_file())
        or (ver_dir and (ver_dir / "audit-report.docx").is_file())
    )

    inspected_result = {
        "document_id": doc_id,
        "file_name": str(doc_record.get("file_name") or (bundle_manifest.get("items") or [{}])[0].get("file_name") or doc_id),
        "extension": str(doc_record.get("extension") or Path(str(doc_record.get("file_name") or "")).suffix.lower() or ""),
        "size": int(doc_record.get("size") or 0),
        "pages": int(doc_record.get("pages") or workflow.get("page_count") or 0) or None,
        "report_no": str(doc_record.get("report_no") or ""),
        "sha256": str(doc_record.get("sha256") or ""),
        "owner_id": raw_owner,
        "owner_name": owner_name,
        "submitted_at": str(doc_record.get("created_at") or bundle_manifest.get("created_at") or ""),
        "updated_at": str(doc_record.get("updated_at") or bundle_manifest.get("updated_at") or ""),
        "deleted": False,
        "deleted_at": "",
        "deleted_by": "",
        "desensitized": desens_status in {"confirmed", "awaiting_confirmation"},
        "desensitization_status": desens_status,
        "desensitized_at": str(bundle_manifest.get("updated_at") or receipt.get("confirmed_at") or ""),
        "confirmed_by": confirmed_by,
        "confirmed_at": str(receipt.get("confirmed_at") or ""),
        "confirmation_id": str(receipt.get("confirmation_id") or ""),
        "bundle_sha256": str(receipt.get("bundle_sha256") or bundle_manifest.get("bundle_sha256") or ""),
        "redaction_count": redaction_total,
        "residual_warning_count": warning_total,
        "included_item_count": len(active_items) or (1 if has_des_pdf else 0),
        "audit_status": audit_status,
        "audit_started_at": audit_started_at,
        "audit_completed_at": audit_completed_at,
        "audit_duration_seconds": round(float(audit_duration), 1) if isinstance(audit_duration, (int, float)) else None,
        "model_calls_total": call_stats["total"],
        "model_calls_text": call_stats["text"],
        "model_calls_visual": call_stats["visual"],
        "model_calls_failed": call_stats["failed"],
        "verdict": verdict,
        "findings_total": findings_total,
        "findings_review": findings_review,
        "grade_summary": {
            "A": int(grade_summary.get("A") or 0),
            "B": int(grade_summary.get("B") or 0),
            "C": int(grade_summary.get("C") or 0),
        },
        "materials_used": materials_used,
        "error_code": str(doc_record.get("error_code") or ""),
        "error_message": str(doc_record.get("error_message") or ""),
        "attempt_id": attempt_id,
        "has_desensitized_pdf": has_des_pdf,
        "has_desensitized_bundle": has_bundle or has_receipt or has_des_pdf,
        "has_report_html": html_exists,
        "has_report_docx": docx_exists,
        "_doc_dir": str(doc_dir.resolve()) if doc_dir.exists() else "",
    }
    if len(_DOC_INSPECT_CACHE) >= 2048:
        _DOC_INSPECT_CACHE.pop(next(iter(_DOC_INSPECT_CACHE)), None)
    _DOC_INSPECT_CACHE[inspect_cache_key] = dict(inspected_result)
    return inspected_result


def _db_row_to_event(row: dict[str, Any]) -> dict[str, Any]:
    payload_obj = _parse_json_obj(row.get("payload"))
    cat = str(row.get("category") or "")
    act = str(row.get("action") or "")
    ts = str(row.get("created_at") or payload_obj.get("timestamp") or payload_obj.get("created_at") or "")
    return {
        "event_id": str(row.get("id") or ""),
        "timestamp": ts,
        "created_at": ts,
        "actor_id": str(row.get("actor_id") or ""),
        "actor_name": str(row.get("actor_name") or ""),
        "client_ip": str(row.get("client_ip") or ""),
        "category": cat,
        "category_label": CATEGORY_LABELS.get(cat, cat),
        "action": act,
        "action_label": ACTION_LABELS.get(act, act),
        "target_type": str(row.get("target_type") or ""),
        "target_id": str(row.get("target_id") or ""),
        "target_name": str(row.get("target_name") or ""),
        "document_id": str(row.get("document_id") or ""),
        "status": str(row.get("status") or "success"),
        "summary": str(row.get("summary") or ""),
        "details": payload_obj.get("details") if isinstance(payload_obj.get("details"), dict) else {},
    }


async def record_event(
    context: Any,
    *,
    category: str,
    action: str,
    target_type: str,
    target_id: str,
    target_name: str,
    summary: str,
    request: Any = None,
    document_id: str = "",
    status: str = "success",
    details: dict[str, Any] | None = None,
    document_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Insert an immutable audit event directly into the `report_audit` DB table."""
    try:
        host = getattr(context, "host", context)
        db = getattr(host, "db", None)
        if db is None:
            return None
        user_map = await _load_core_user_names(host)
        actor = actor_identity(context, request=request, user_map=user_map)
        eff_map = dict(user_map)
        if actor["actor_id"] and actor["actor_name"] and not actor["actor_name"].startswith("用户("):
            eff_map[actor["actor_id"]] = actor["actor_name"]

        payload_body: dict[str, Any] = {"details": details or {}}
        if document_snapshot is not None and document_snapshot.get("id"):
            did = str(document_snapshot["id"])
            doc_dir = resolve_owned_document_dir(host, document_snapshot, did)
            inspected = await run_in_bg_admin(_inspect_doc_artifacts_sync, doc_dir, document_snapshot, eff_map)
            payload_body["ledger_snapshot"] = {k: v for k, v in inspected.items() if not k.startswith("_")}

        event_id = uuid.uuid4().hex
        now_iso = _now()
        payload_body["timestamp"] = now_iso
        doc_id_val = str(document_id or (target_id if target_type == "document" else ""))[:128]
        row = await db.create(
            AUDIT_RESOURCE,
            {
                "id": event_id,
                "record_type": "event",
                "actor_id": str(actor["actor_id"])[:128],
                "actor_name": str(actor["actor_name"])[:256],
                "client_ip": str(actor["client_ip"])[:64],
                "category": str(category or "")[:64],
                "action": str(action or "")[:128],
                "target_type": str(target_type or "")[:64],
                "target_id": str(target_id or "")[:128],
                "target_name": str(target_name or "")[:512],
                "document_id": doc_id_val,
                "status": str(status or "success")[:32],
                "summary": str(summary or ""),
                "payload": json.dumps(payload_body, ensure_ascii=False),
                "created_at": now_iso,
            },
        )
        invalidate_tenant_audit_cache(host)
        return _db_row_to_event(row)
    except Exception:
        logger.warning("Failed to insert report_audit event action=%s target=%s", action, target_id, exc_info=True)
        return None


def _pack_deleted_doc_zip_sync(host: Any, doc_dir: Path, document: dict[str, Any], entry: dict[str, Any]) -> tuple[Path | None, dict[str, bool]]:
    """Pack ONLY desensitized copies, receipt, and generated audit reports into a single `<doc_id>.zip`."""
    doc_id = str(document["id"])
    zip_dest = archive_zip_path(host, doc_id)
    zip_dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = zip_dest.with_name(f".{zip_dest.name}.{uuid.uuid4().hex[:8]}.tmp")

    flags = {
        "has_desensitized_pdf": False,
        "has_desensitized_bundle": False,
        "has_report_html": False,
        "has_report_docx": False,
    }
    written_entries = 0

    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            # 1. Desensitized main report PDF (NEVER copy original.<ext>!)
            des_pdf_candidates: list[Path] = []
            if document.get("desensitized_path"):
                des_pdf_candidates.append(Path(str(document["desensitized_path"])))
            if entry.get("attempt_id"):
                des_pdf_candidates.append(
                    doc_dir / "runs" / str(entry["attempt_id"]) / "desensitization"
                    / "report" / "report_main" / "prepared-v10" / "desensitized.pdf"
                )
            if doc_dir.is_dir():
                des_pdf_candidates.extend(sorted(doc_dir.glob("prepared-v*/desensitized.pdf"), reverse=True))
            for cand in des_pdf_candidates:
                if cand.is_file() and _is_allowed_desensitized_path(cand, host):
                    zf.write(cand, "desensitized.pdf", compress_type=_archive_zip_compress_type("desensitized.pdf"))
                    flags["has_desensitized_pdf"] = True
                    flags["has_desensitized_bundle"] = True
                    written_entries += 1
                    break

            # 2. Desensitized bundle items & confirmation receipt (strip all raw original paths!)
            runs_dir = doc_dir / "runs"
            target_run: Path | None = None
            if entry.get("attempt_id") and (runs_dir / str(entry["attempt_id"])).is_dir():
                target_run = runs_dir / str(entry["attempt_id"])
            elif runs_dir.is_dir():
                cands = sorted([p for p in runs_dir.iterdir() if p.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True)
                if cands:
                    target_run = cands[0]

            if target_run is not None:
                des_src = target_run / "desensitization"
                if des_src.is_dir():
                    rec_file = des_src / "confirmation-receipt.json"
                    if rec_file.is_file():
                        rec_obj = _read_json_file(rec_file)
                        rec_obj.pop("report_desensitized_path", None)
                        rec_obj.pop("preparation_dir", None)
                        rec_obj.pop("signature_presence_path", None)
                        rec_obj.pop("confirmed_file_hashes", None)
                        zf.writestr("desensitization/confirmation-receipt.json", json.dumps(rec_obj, ensure_ascii=False, indent=2))
                        written_entries += 1

                    bm_file = des_src / "bundle-manifest.json"
                    if bm_file.is_file():
                        bm = _read_json_file(bm_file)
                        rebased_items: list[dict[str, Any]] = []
                        for it in bm.get("items") or []:
                            if not isinstance(it, dict):
                                continue
                            it_copy = dict(it)
                            it_copy["source_path"] = ""
                            it_copy["source_pdf_path"] = ""
                            it_copy["desensitized_path"] = ""
                            it_copy["diff_preview"] = [
                                {k: v for k, v in d.items() if k != "before"}
                                for d in (it.get("diff_preview") or [])
                                if isinstance(d, dict)
                            ]
                            dp_raw = str(it.get("desensitized_path") or "").strip()
                            dp = Path(dp_raw) if dp_raw else None
                            if not it.get("excluded") and dp and dp.is_file() and _is_allowed_desensitized_path(dp, host):
                                ext = dp.suffix.lower() or str(it.get("extension") or ".bin")
                                safe_iid = re.sub(r"[^A-Za-z0-9_.-]", "_", str(it.get("item_id") or "item"))
                                arcname = f"desensitization/items/{safe_iid}{ext}"
                                zf.write(dp, arcname, compress_type=_archive_zip_compress_type(arcname))
                                it_copy["archive_arcname"] = arcname
                                flags["has_desensitized_bundle"] = True
                                written_entries += 1
                            else:
                                it_copy["archive_arcname"] = ""
                            rebased_items.append(it_copy)
                        bm["items"] = rebased_items
                        zf.writestr("desensitization/bundle-manifest.json", json.dumps(bm, ensure_ascii=False, indent=2))
                        written_entries += 1

                # 3. Generated HTML/Word audit report & verification metadata
                for fname in ("audit-report.html", "audit-report.docx", "verification.json", "delivery.json", "workflow.json", "model-requests.json"):
                    src_f = target_run / fname
                    if src_f.is_file():
                        arc_rep = f"report/{fname}"
                        zf.write(src_f, arc_rep, compress_type=_archive_zip_compress_type(arc_rep))
                        written_entries += 1
                        if fname == "audit-report.html":
                            flags["has_report_html"] = True
                        elif fname == "audit-report.docx":
                            flags["has_report_docx"] = True
                snap_f = target_run / "library" / "audit-library-snapshot.json"
                if snap_f.is_file():
                    zf.write(snap_f, "report/audit-library-snapshot.json", compress_type=zipfile.ZIP_DEFLATED)
                    written_entries += 1

        if written_entries > 0:
            desensitization_service._replace_file_with_retry(tmp_zip, zip_dest)
            return zip_dest, flags
        tmp_zip.unlink(missing_ok=True)
        return None, flags
    except Exception:
        tmp_zip.unlink(missing_ok=True)
        raise


async def archive_document_before_delete(
    context: Any,
    document: dict[str, Any],
    *,
    request: Any = None,
) -> None:
    """Compress desensitized artifacts into `<doc_id>.zip` and record deleted ledger snapshot in `report_audit`."""
    try:
        host = getattr(context, "host", context)
        db = getattr(host, "db", None)
        if db is None:
            return
        user_map = await _load_core_user_names(host)
        actor = actor_identity(context, request=request, user_map=user_map)
        eff_map = dict(user_map)
        if actor["actor_id"] and actor["actor_name"] and not actor["actor_name"].startswith("用户("):
            eff_map[actor["actor_id"]] = actor["actor_name"]

        doc_id = str(document["id"])
        doc_dir = resolve_owned_document_dir(host, document, doc_id)

        def _build_archive() -> tuple[dict[str, Any], int]:
            entry = _inspect_doc_artifacts_sync(doc_dir, document, eff_map)
            zip_file, flags = _pack_deleted_doc_zip_sync(host, doc_dir, document, entry)
            now_iso = _now()
            clean_ledger = {k: v for k, v in entry.items() if not k.startswith("_")}
            clean_ledger.update({
                "deleted": True,
                "deleted_at": now_iso,
                "deleted_by": actor["actor_name"],
                "deleted_by_id": actor["actor_id"],
                **flags,
            })
            z_size = zip_file.stat().st_size if (zip_file and zip_file.is_file()) else 0
            return clean_ledger, z_size

        deleted_ledger, zip_size = await run_in_bg_admin(_build_archive)
        now_iso = deleted_ledger["deleted_at"]
        await db.create(
            AUDIT_RESOURCE,
            {
                "id": f"del_{doc_id[:48]}_{uuid.uuid4().hex[:12]}",
                "record_type": "deleted_doc",
                "actor_id": str(actor["actor_id"])[:128],
                "actor_name": str(actor["actor_name"])[:256],
                "client_ip": str(actor["client_ip"])[:64],
                "category": "deletion",
                "action": "document.archive",
                "target_type": "document",
                "target_id": doc_id[:128],
                "target_name": str(deleted_ledger.get("file_name") or doc_id)[:512],
                "document_id": doc_id[:128],
                "status": "success",
                "summary": f"已归档删除文档「{deleted_ledger.get('file_name') or doc_id}」的脱敏副本包",
                "payload": json.dumps({"ledger": deleted_ledger, "archive_zip_bytes": zip_size}, ensure_ascii=False),
                "created_at": now_iso,
            },
        )
        invalidate_tenant_audit_cache(host)
    except Exception:
        logger.warning("Failed to archive desensitized ZIP before deleting %s", document.get("id"), exc_info=True)


async def _migrate_legacy_disk_audit_files_once(host: Any) -> None:
    """One-time cleanup/import if legacy `_admin_audit/events.jsonl`, `ledger.json`, or unpacked `archive/<id>/` exist."""
    base = admin_audit_dir(host)
    if not base.is_dir():
        return
    legacy_events_file = base / "events.jsonl"
    legacy_ledger_file = base / "ledger.json"
    arch_root = base / "archive"
    preview_cache = base / "preview-cache"

    has_unpacked_dirs = arch_root.is_dir() and any(p.is_dir() for p in arch_root.iterdir())
    if not legacy_events_file.is_file() and not legacy_ledger_file.is_file() and not has_unpacked_dirs and not preview_cache.is_dir():
        return

    db = getattr(host, "db", None)
    if db is None:
        return

    rows_to_import: list[dict[str, Any]] = []

    def _collect_and_compress_sync() -> None:
        if preview_cache.is_dir():
            shutil.rmtree(preview_cache, ignore_errors=True)
        # Compress any unpacked legacy archive/<doc_id>/ directories into archive/<doc_id>.zip
        if arch_root.is_dir():
            for child in list(arch_root.iterdir()):
                if not child.is_dir():
                    continue
                zdest = arch_root / f"{child.name}.zip"
                if not zdest.is_file():
                    with zipfile.ZipFile(zdest, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                        bm_path = child / "desensitization" / "bundle-manifest.json"
                        bm = _read_json_file(bm_path) if bm_path.is_file() else {}
                        for p in sorted(child.rglob("*")):
                            if not p.is_file():
                                continue
                            rel = p.relative_to(child).as_posix()
                            if rel == "desensitization/bundle-manifest.json" and bm:
                                for it in bm.get("items") or []:
                                    if isinstance(it, dict):
                                        dp = Path(str(it.get("desensitized_path") or ""))
                                        if dp.name and (child / "desensitization" / "items" / dp.name).is_file():
                                            it["archive_arcname"] = f"desensitization/items/{dp.name}"
                                        it["desensitized_path"] = ""
                                        it["source_path"] = ""
                                        it["source_pdf_path"] = ""
                                zf.writestr(rel, json.dumps(bm, ensure_ascii=False, indent=2))
                            else:
                                zf.write(p, rel)
                shutil.rmtree(child, ignore_errors=True)

        if legacy_events_file.is_file():
            try:
                for line in legacy_events_file.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    e = json.loads(line)
                    if not isinstance(e, dict) or e.get("backfill_key"):
                        continue
                    eid = str(e.get("event_id") or uuid.uuid4().hex)[:128]
                    rows_to_import.append({
                        "id": eid,
                        "record_type": "event",
                        "actor_id": str(e.get("actor_id") or "")[:128],
                        "actor_name": str(e.get("actor_name") or "")[:256],
                        "client_ip": str(e.get("client_ip") or "")[:64],
                        "category": str(e.get("category") or "")[:64],
                        "action": str(e.get("action") or "")[:128],
                        "target_type": str(e.get("target_type") or "")[:64],
                        "target_id": str(e.get("target_id") or "")[:128],
                        "target_name": str(e.get("target_name") or "")[:512],
                        "document_id": str(e.get("document_id") or "")[:128],
                        "status": str(e.get("status") or "success")[:32],
                        "summary": str(e.get("summary") or ""),
                        "payload": json.dumps({"details": e.get("details") or {}}, ensure_ascii=False),
                        "created_at": str(e.get("timestamp") or _now()),
                    })
            except Exception:
                pass

        if legacy_ledger_file.is_file():
            leg = _read_json_file(legacy_ledger_file)
            for did, dentry in leg.items():
                if isinstance(dentry, dict) and dentry.get("deleted"):
                    clean = {k: v for k, v in dentry.items() if not k.startswith("_")}
                    rows_to_import.append({
                        "id": f"del_migrated_{str(did)[:64]}",
                        "record_type": "deleted_doc",
                        "actor_id": str(dentry.get("deleted_by_id") or "")[:128],
                        "actor_name": str(dentry.get("deleted_by") or "")[:256],
                        "client_ip": "",
                        "category": "deletion",
                        "action": "document.archive",
                        "target_type": "document",
                        "target_id": str(did)[:128],
                        "target_name": str(dentry.get("file_name") or did)[:512],
                        "document_id": str(did)[:128],
                        "status": "success",
                        "summary": f"迁移归档文档「{dentry.get('file_name') or did}」",
                        "payload": json.dumps({"ledger": clean}, ensure_ascii=False),
                        "created_at": str(dentry.get("deleted_at") or _now()),
                    })

    await run_in_bg_admin(_collect_and_compress_sync)
    for row in rows_to_import:
        try:
            await db.create_if_absent(AUDIT_RESOURCE, row)
        except Exception:
            pass

    def _remove_legacy_json_sync() -> None:
        legacy_events_file.unlink(missing_ok=True)
        legacy_ledger_file.unlink(missing_ok=True)
        # Remove _admin_audit directory completely if archive/ is empty
        if arch_root.is_dir() and not any(arch_root.iterdir()):
            try:
                arch_root.rmdir()
            except OSError:
                pass
        if base.is_dir() and not any(base.iterdir()):
            try:
                base.rmdir()
            except OSError:
                pass

    await run_in_bg_admin(_remove_legacy_json_sync)


async def _fetch_all_report_audit_rows(
    host: Any,
    *,
    max_event_rows: int = _MAX_IN_MEMORY_AUDIT_EVENTS,
) -> list[dict[str, Any]]:
    """Query tenant rows in `report_audit` (all `deleted_doc` rows + bounded recent `event` rows)."""
    db = getattr(host, "db", None)
    if db is None:
        return []
    deleted_rows: list[dict[str, Any]] = []
    page = 1
    while True:
        res = await db.query(
            AUDIT_RESOURCE,
            filters={"record_type": {"eq": "deleted_doc"}},
            order_by=[("created_at", "asc"), ("id", "asc")],
            page=page,
            page_size=500,
        )
        batch = res.get("items") or []
        deleted_rows.extend(batch)
        if len(deleted_rows) >= int(res.get("total", 0)) or not batch:
            break
        page += 1

    event_rows: list[dict[str, Any]] = []
    page = 1
    while len(event_rows) < max_event_rows:
        res = await db.query(
            AUDIT_RESOURCE,
            filters={"record_type": {"eq": "event"}},
            order_by=[("created_at", "desc"), ("id", "desc")],
            page=page,
            page_size=min(500, max_event_rows - len(event_rows)),
        )
        batch = res.get("items") or []
        event_rows.extend(batch)
        if len(event_rows) >= int(res.get("total", 0)) or not batch:
            break
        page += 1
    event_rows.reverse()
    return deleted_rows + event_rows


async def _fetch_all_tenant_db_documents(host: Any) -> list[dict[str, Any]]:
    """Read all rows in the physical `documents` table for the current tenant across all owners."""
    db = getattr(host, "db", None)
    if db is None:
        return []
    raw_db = await db._get() if hasattr(db, "_get") and callable(db._get) else db
    manager = getattr(raw_db, "manager", None)
    tables = getattr(raw_db, "_tables", None)
    if manager is not None and isinstance(tables, dict):
        if "documents" not in tables and hasattr(raw_db, "initialize"):
            try:
                await raw_db.initialize(read_only=True)
            except Exception:
                pass
        doc_table = tables.get("documents")
        engine = getattr(manager, "engine", None)
        if doc_table is not None and engine is not None:
            from sqlalchemy import and_, select
            ns = raw_db.namespace_for("documents")
            tenant_id = str(getattr(raw_db, "tenant_id", None) or getattr(getattr(host, "user", None), "tenant_id", None) or "default")
            clauses = []
            if "instance_namespace" in doc_table.c:
                clauses.append(doc_table.c.instance_namespace == ns)
            if "tenant_id" in doc_table.c:
                clauses.append(doc_table.c.tenant_id == tenant_id)
            stmt = select(doc_table)
            if clauses:
                stmt = stmt.where(and_(*clauses))
            async with engine.connect() as conn:
                rows = (await conn.execute(stmt)).mappings().all()
                return [dict(r) for r in rows]

    try:
        res = await db.query("documents", page=1, page_size=500)
        return list(res.get("items") or [])
    except Exception:
        return []


def _clone_audit_state(
    ledger: dict[str, dict[str, Any]],
    events: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    return {k: dict(v) for k, v in ledger.items()}, [dict(e) for e in events]


async def sync_tenant_audit_state(context: Any) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Coalesce concurrent tenant audit queries via singleflight + short TTL cache."""
    host = getattr(context, "host", context)
    root_key = _tenant_cache_root_key(host)
    can_lib_chg = "1" if standards_service.can_operation(context, "library.access.manage") else "0"
    cache_key = (root_key, can_lib_chg)

    now_ts = time.monotonic()
    cached = _TENANT_SYNC_CACHE.get(cache_key)
    if cached is not None and (now_ts - cached[0]) < _SYNC_STATE_TTL_SECONDS:
        return _clone_audit_state(cached[1], cached[2])

    epoch_before = _TENANT_CACHE_EPOCH.get(root_key, 0)
    inflight = _INFLIGHT_TENANT_SYNC.get(cache_key)
    if inflight is not None and inflight[0] == epoch_before and not inflight[1].done():
        ledger_res, events_res = await asyncio.shield(inflight[1])
        return _clone_audit_state(ledger_res, events_res)

    task = asyncio.create_task(_sync_tenant_audit_state_uncached(context))
    _INFLIGHT_TENANT_SYNC[cache_key] = (epoch_before, task)
    try:
        ledger_res, events_res = await asyncio.shield(task)
        if _TENANT_CACHE_EPOCH.get(root_key, 0) == epoch_before:
            _TENANT_SYNC_CACHE[cache_key] = (time.monotonic(), ledger_res, events_res)
        return _clone_audit_state(ledger_res, events_res)
    finally:
        cur_inflight = _INFLIGHT_TENANT_SYNC.get(cache_key)
        if cur_inflight is not None and cur_inflight[1] is task:
            _INFLIGHT_TENANT_SYNC.pop(cache_key, None)


async def _sync_tenant_audit_state_uncached(context: Any) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Synchronize live documents + `report_audit` DB rows + one-time idempotent historical backfill."""
    host = getattr(context, "host", context)
    db = getattr(host, "db", None)
    root_key = _tenant_cache_root_key(host)
    can_lib_chg = "1" if standards_service.can_operation(context, "library.access.manage") else "0"
    bf_scope_key = (root_key, can_lib_chg)
    need_historical_backfill = bf_scope_key not in _BACKFILL_COMPLETED_TENANTS

    if need_historical_backfill:
        await _migrate_legacy_disk_audit_files_once(host)

    user_map = await _load_core_user_names(host)
    audit_rows = await _fetch_all_report_audit_rows(host)
    db_docs = await _fetch_all_tenant_db_documents(host)

    std_rows: list[dict[str, Any]] = []
    lib_changes: list[dict[str, Any]] = []
    if need_historical_backfill:
        try:
            repo = LibraryRepository(host)
            std_page = 1
            while True:
                std_res = await repo.list(page=std_page, page_size=500, filters={})
                std_batch = list(std_res.get("items") or [])
                std_rows.extend(std_batch)
                if len(std_rows) >= int(std_res.get("total", 0)) or not std_batch:
                    break
                std_page += 1
        except Exception:
            pass
        try:
            if standards_service.can_operation(context, "library.access.manage") and db is not None:
                chg_page = 1
                while True:
                    chg_res = await db.query(
                        "library_changes",
                        order_by=[("created_at", "asc")],
                        page=chg_page,
                        page_size=500,
                    )
                    chg_batch = list(chg_res.get("items") or [])
                    lib_changes.extend(chg_batch)
                    if len(lib_changes) >= int(chg_res.get("total", 0)) or not chg_batch:
                        break
                    chg_page += 1
        except Exception:
            pass

    eff_user_map = dict(user_map)
    existing_ids: set[str] = set()
    existing_doc_actions: set[tuple[str, str]] = set()
    existing_std_actions: set[tuple[str, str]] = set()
    events: list[dict[str, Any]] = []
    snapshots_by_doc: dict[str, dict[str, Any]] = {}
    deleted_by_doc: dict[str, dict[str, Any]] = {}

    for row in audit_rows:
        rid = str(row.get("id") or "")
        existing_ids.add(rid)
        aid = str(row.get("actor_id") or "").strip()
        aname = str(row.get("actor_name") or "").strip()
        if aid and aname and not aname.startswith("用户(") and (aid not in eff_user_map or eff_user_map[aid] == aid):
            eff_user_map[aid] = aname

        rtype = str(row.get("record_type") or "event")
        p_obj = _parse_json_obj(row.get("payload"))
        if rtype == "deleted_doc":
            did = str(row.get("document_id") or row.get("target_id") or "")
            led = p_obj.get("ledger")
            if did and isinstance(led, dict):
                deleted_by_doc[did] = dict(led)
            continue

        ev = _db_row_to_event(row)
        events.append(ev)
        did = str(row.get("document_id") or (row.get("target_id") if row.get("target_type") == "document" else "") or "")
        act = str(row.get("action") or "")
        if did and act:
            existing_doc_actions.add((did, act))
        tid = str(row.get("target_id") or "")
        if tid and act:
            existing_std_actions.add((tid, act))
        snap = p_obj.get("ledger_snapshot")
        if did and isinstance(snap, dict):
            snapshots_by_doc[did] = dict(snap)

    def _build_ledger_and_backfill_sync() -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        live_by_id: dict[str, dict[str, Any]] = {str(r["id"]): r for r in db_docs if r.get("id")}
        t_root = tenant_report_root(host)
        if t_root.is_dir():
            doc_dirs: list[Path] = []
            if (t_root / "documents").is_dir():
                doc_dirs.extend(p for p in (t_root / "documents").iterdir() if p.is_dir())
            for child in t_root.iterdir():
                if child.is_dir() and child.name != "_admin_audit" and (child / "documents").is_dir():
                    doc_dirs.extend(p for p in (child / "documents").iterdir() if p.is_dir())
            for ddir in doc_dirs:
                if ddir.name not in live_by_id:
                    origs = list(ddir.glob("original.*"))
                    if origs or (ddir / "runs").is_dir():
                        live_by_id[ddir.name] = {
                            "id": ddir.name,
                            "file_name": origs[0].name if origs else ddir.name,
                            "file_path": str(origs[0]) if origs else str(ddir / "original.pdf"),
                            "owner_id": ddir.parent.parent.name if ddir.parent.name == "documents" else "",
                        }

        ledger: dict[str, dict[str, Any]] = {}
        backfill_rows: list[dict[str, Any]] = []

        # 1. Deleted documents from `report_audit` (`record_type == "deleted_doc"`)
        for did, del_led in deleted_by_doc.items():
            if did in live_by_id:
                continue
            prev_snap = snapshots_by_doc.get(did) or {}
            merged_del = {**prev_snap, **del_led, "deleted": True}
            if prev_snap.get("owner_name") and not str(prev_snap["owner_name"]).startswith("用户(") and (
                str(merged_del.get("owner_name") or "").startswith("用户(")
                or merged_del.get("owner_name") in {"", merged_del.get("owner_id")}
            ):
                merged_del["owner_name"] = prev_snap["owner_name"]
            zpath = archive_zip_path(host, did)
            if not zpath.is_file():
                merged_del["has_desensitized_pdf"] = False
                merged_del["has_desensitized_bundle"] = False
                merged_del["has_report_html"] = False
                merged_del["has_report_docx"] = False
            ledger[did] = merged_del

        # 2. Live documents + historical document backfill rows
        for did, drec in live_by_id.items():
            ddir = resolve_owned_document_dir(host, drec, did)
            inspected = _inspect_doc_artifacts_sync(ddir, drec, eff_user_map)
            prev_snap = snapshots_by_doc.get(did) or {}
            if prev_snap.get("owner_name") and not str(prev_snap["owner_name"]).startswith("用户(") and (
                inspected["owner_name"].startswith("用户(") or inspected["owner_name"] in {"", inspected.get("owner_id")}
            ):
                inspected["owner_name"] = prev_snap["owner_name"]
            ledger[did] = {**prev_snap, **inspected, "deleted": False}
            if not need_historical_backfill:
                continue
            merged = ledger[did]

            bf_up = _deterministic_bf_id(f"bf:doc_upload:{did}")
            if bf_up not in existing_ids and (did, "document.upload") not in existing_doc_actions and merged.get("submitted_at"):
                existing_ids.add(bf_up)
                backfill_rows.append({
                    "id": bf_up,
                    "record_type": "event",
                    "actor_id": str(merged["owner_id"])[:128],
                    "actor_name": str(merged["owner_name"])[:256],
                    "client_ip": "",
                    "category": "document",
                    "action": "document.upload",
                    "target_type": "document",
                    "target_id": did[:128],
                    "target_name": str(merged["file_name"])[:512],
                    "document_id": did[:128],
                    "status": "success",
                    "summary": f"上传待审文档「{merged['file_name']}」",
                    "payload": json.dumps({"details": {"pages": merged.get("pages"), "size": merged.get("size"), "backfilled": True}}, ensure_ascii=False),
                    "created_at": str(merged["submitted_at"]),
                })

            bf_conf = _deterministic_bf_id(f"bf:doc_confirm:{did}:{merged.get('confirmation_id') or 'legacy'}")
            if (merged.get("desensitization_status") == "confirmed"
                    and bf_conf not in existing_ids
                    and (did, "desensitization.confirm") not in existing_doc_actions):
                existing_ids.add(bf_conf)
                ts = str(merged.get("confirmed_at") or merged.get("desensitized_at") or merged.get("submitted_at") or _now())
                c_actor = str(merged.get("confirmed_by") or merged["owner_name"])
                backfill_rows.append({
                    "id": bf_conf,
                    "record_type": "event",
                    "actor_id": str(merged["owner_id"])[:128],
                    "actor_name": c_actor[:256],
                    "client_ip": "",
                    "category": "desensitization",
                    "action": "desensitization.confirm",
                    "target_type": "document",
                    "target_id": did[:128],
                    "target_name": str(merged["file_name"])[:512],
                    "document_id": did[:128],
                    "status": "success",
                    "summary": (
                        f"完成文档脱敏确认「{merged['file_name']}」"
                        f"（送审 {merged.get('included_item_count', 1)} 份，脱敏 {merged.get('redaction_count', 0)} 处）"
                    ),
                    "payload": json.dumps({"details": {
                        "confirmation_id": merged.get("confirmation_id"),
                        "bundle_sha256": (merged.get("bundle_sha256") or "")[:16],
                        "redaction_count": merged.get("redaction_count", 0),
                        "backfilled": True,
                    }}, ensure_ascii=False),
                    "created_at": ts,
                })

            if merged.get("audit_status") in {"completed", "failed"}:
                act_code = "audit.completed" if merged["audit_status"] == "completed" else "audit.failed"
                bf_aud = _deterministic_bf_id(f"bf:doc_audit:{did}:{merged.get('attempt_id') or merged.get('audit_completed_at') or act_code}")
                if bf_aud not in existing_ids and (did, act_code) not in existing_doc_actions:
                    existing_ids.add(bf_aud)
                    ts_a = str(merged.get("audit_completed_at") or merged.get("updated_at") or _now())
                    if act_code == "audit.completed":
                        gs = merged.get("grade_summary") or {}
                        mc_tot = int(merged.get("model_calls_total") or 0)
                        mc_txt = int(merged.get("model_calls_text") or 0)
                        mc_vis = int(merged.get("model_calls_visual") or 0)
                        mc_tail = f"，模型调用 {mc_tot} 次（文本 {mc_txt} / 图像 {mc_vis}）" if mc_tot > 0 else ""
                        sum_text = (
                            f"审核完成「{merged['file_name']}」：总评 {merged.get('verdict') or '完成'}，"
                            f"发现问题 {merged.get('findings_total', 0)} 项（A:{gs.get('A', 0)} / B:{gs.get('B', 0)} / C:{gs.get('C', 0)}）{mc_tail}"
                        )
                    else:
                        sum_text = f"审核失败「{merged['file_name']}」：{merged.get('error_message') or merged.get('error_code') or '执行中断'}"
                    backfill_rows.append({
                        "id": bf_aud,
                        "record_type": "event",
                        "actor_id": str(merged["owner_id"])[:128],
                        "actor_name": str(merged["owner_name"])[:256],
                        "client_ip": "",
                        "category": "audit",
                        "action": act_code,
                        "target_type": "document",
                        "target_id": did[:128],
                        "target_name": str(merged["file_name"])[:512],
                        "document_id": did[:128],
                        "status": "success" if act_code == "audit.completed" else "failed",
                        "summary": sum_text,
                        "payload": json.dumps({"details": {
                            "verdict": merged.get("verdict"),
                            "findings_total": merged.get("findings_total", 0),
                            "duration_seconds": merged.get("audit_duration_seconds"),
                            "model_calls_total": int(merged.get("model_calls_total") or 0),
                            "model_calls_text": int(merged.get("model_calls_text") or 0),
                            "model_calls_visual": int(merged.get("model_calls_visual") or 0),
                            "backfilled": True,
                        }}, ensure_ascii=False),
                        "created_at": ts_a,
                    })

        # 3. Historical shared standards & library_changes backfill
        std_name_by_id: dict[str, str] = {}
        for srec in std_rows:
            sid = str(srec.get("id") or "")
            if not sid:
                continue
            sname = str(srec.get("file_name") or sid)
            std_name_by_id[sid] = sname
            up_by_raw = str(srec.get("uploaded_by") or srec.get("uploaded_by_id") or "")
            up_by = _clean_user_label(up_by_raw, eff_user_map, up_by_raw)
            mtype = MATERIAL_TYPE_LABELS.get(standards_service.material_type(srec), "其他参考资料")
            bf_sup = _deterministic_bf_id(f"bf:std_upload:{sid}")
            if bf_sup not in existing_ids and (sid, "standard.upload") not in existing_std_actions and srec.get("created_at"):
                existing_ids.add(bf_sup)
                backfill_rows.append({
                    "id": bf_sup,
                    "record_type": "event",
                    "actor_id": str(srec.get("uploaded_by_id") or up_by_raw)[:128],
                    "actor_name": up_by[:256],
                    "client_ip": "",
                    "category": "library",
                    "action": "standard.upload",
                    "target_type": "standard",
                    "target_id": sid[:128],
                    "target_name": sname[:512],
                    "document_id": "",
                    "status": "success",
                    "summary": f"上传共享标准资料「{sname}」（类别：{mtype}）",
                    "payload": json.dumps({"details": {"material_type": mtype, "desensitization_status": srec.get("desensitization_status"), "backfilled": True}}, ensure_ascii=False),
                    "created_at": str(srec["created_at"]),
                })
            if srec.get("deleted_at"):
                bf_sdel = _deterministic_bf_id(f"bf:std_delete:{sid}")
                if bf_sdel not in existing_ids and (sid, "standard.delete") not in existing_std_actions:
                    existing_ids.add(bf_sdel)
                    backfill_rows.append({
                        "id": bf_sdel,
                        "record_type": "event",
                        "actor_id": str(srec.get("uploaded_by_id") or up_by_raw)[:128],
                        "actor_name": up_by[:256],
                        "client_ip": "",
                        "category": "deletion",
                        "action": "standard.delete",
                        "target_type": "standard",
                        "target_id": sid[:128],
                        "target_name": sname[:512],
                        "document_id": "",
                        "status": "success",
                        "summary": f"删除共享标准资料「{sname}」",
                        "payload": json.dumps({"details": {"material_type": mtype, "backfilled": True}}, ensure_ascii=False),
                        "created_at": str(srec["deleted_at"]),
                    })

        for chg in lib_changes:
            cid = str(chg.get("id") or "")
            bf_chg = _deterministic_bf_id(f"bf:lib_change:{cid}")
            if not cid or bf_chg in existing_ids:
                continue
            existing_ids.add(bf_chg)
            raw_act = str(chg.get("action") or "")
            aff_raw = chg.get("affected_ids")
            try:
                aff_ids = json.loads(aff_raw) if isinstance(aff_raw, str) else list(aff_raw or [])
            except ValueError:
                aff_ids = []
            aff_names = [std_name_by_id.get(str(i), str(i)[:8]) for i in aff_ids]
            names_preview = "、".join(aff_names[:3]) + (f" 等 {len(aff_names)} 份资料" if len(aff_names) > 3 else "")
            actor_raw = str(chg.get("actor_id") or "")
            actor_lbl = _clean_user_label(actor_raw, eff_user_map, actor_raw)
            if "access" in raw_act:
                cat, act_code = "authorization", "standard.access_update"
                sum_msg = f"调整共享资料可见角色授权：{names_preview or '共享标准'}"
            elif "tag" in raw_act:
                cat, act_code = "update", "standard.tags_update"
                sum_msg = f"更新共享资料标签：{names_preview or '共享标准'}"
            else:
                cat, act_code = "update", "standard.update"
                sum_msg = f"更新共享资料属性：{names_preview or '共享标准'}"
            backfill_rows.append({
                "id": bf_chg,
                "record_type": "event",
                "actor_id": actor_raw[:128],
                "actor_name": actor_lbl[:256],
                "client_ip": "",
                "category": cat,
                "action": act_code,
                "target_type": "standard",
                "target_id": ",".join(str(x) for x in aff_ids[:5])[:128],
                "target_name": (names_preview or "共享标准")[:512],
                "document_id": "",
                "status": "success",
                "summary": sum_msg,
                "payload": json.dumps({"details": {"affected_ids": aff_ids, "raw_action": raw_act, "backfilled": True}}, ensure_ascii=False),
                "created_at": str(chg.get("created_at") or _now()),
            })

        return ledger, backfill_rows

    ledger, backfill_rows = await run_in_bg_admin(_build_ledger_and_backfill_sync)
    if backfill_rows and db is not None:
        for bf_row in backfill_rows:
            try:
                saved = await db.create_if_absent(AUDIT_RESOURCE, bf_row)
                events.append(_db_row_to_event(saved))
            except Exception:
                logger.debug("Skipping duplicate/failed backfill row %s", bf_row.get("id"), exc_info=True)
    if need_historical_backfill and db is not None:
        _BACKFILL_COMPLETED_TENANTS.add(bf_scope_key)

    return ledger, events


def _public_ledger_item(entry: dict[str, Any], base_api: str) -> dict[str, Any]:
    doc_id = str(entry.get("document_id") or "")
    doc_base = f"{base_api}/admin/audit/documents/{doc_id}"
    out = {k: v for k, v in entry.items() if not k.startswith("_")}
    out["urls"] = {
        "detail": doc_base,
        "desensitized_pdf": f"{doc_base}/desensitized" if entry.get("has_desensitized_pdf") else "",
        "desensitized_zip": f"{doc_base}/download-zip" if entry.get("has_desensitized_bundle") else "",
        "report_html": f"{doc_base}/report?preview=html" if entry.get("has_report_html") else "",
        "report_docx": f"{doc_base}/report/download" if entry.get("has_report_docx") else "",
    }
    return out


def _in_date_range(iso_ts: str, date_from: str, date_to: str) -> bool:
    if not date_from and not date_to:
        return True
    if not iso_ts:
        return False
    day_part = iso_ts[:10]
    if date_from and day_part < date_from[:10]:
        return False
    if date_to and day_part > date_to[:10]:
        return False
    return True


async def get_audit_overview(context: Any, base_api: str) -> dict[str, Any]:
    require_admin_audit_access(context)
    ledger, events = await sync_tenant_audit_state(context)
    docs = list(ledger.values())
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    actors = sorted({
        str(e.get("actor_name") or "").strip()
        for e in events
        if str(e.get("actor_name") or "").strip()
    } | {
        str(d.get("owner_name") or "").strip()
        for d in docs
        if str(d.get("owner_name") or "").strip()
    })

    cat_counts: dict[str, int] = {k: 0 for k in CATEGORY_LABELS}
    for e in events:
        c = str(e.get("category") or "")
        cat_counts[c] = cat_counts.get(c, 0) + 1

    return {
        "summary": {
            "total_documents": len(docs),
            "active_documents": sum(1 for d in docs if not d.get("deleted")),
            "deleted_documents": sum(1 for d in docs if d.get("deleted")),
            "desensitized_confirmed": sum(1 for d in docs if d.get("desensitization_status") == "confirmed"),
            "desensitized_pending": sum(1 for d in docs if d.get("desensitization_status") in {"awaiting_confirmation", "preparing"}),
            "undesensitized": sum(1 for d in docs if d.get("desensitization_status") == "none"),
            "audited_completed": sum(1 for d in docs if d.get("audit_status") == "completed"),
            "audited_pass": sum(1 for d in docs if d.get("audit_status") == "completed" and d.get("verdict") == "通过" and not d.get("findings_total")),
            "audited_issues": sum(1 for d in docs if d.get("audit_status") == "completed" and (d.get("findings_total", 0) > 0 or d.get("verdict") != "通过")),
            "audited_failed": sum(1 for d in docs if d.get("audit_status") == "failed"),
            "model_calls_total": sum(int(d.get("model_calls_total") or 0) for d in docs),
            "model_calls_text": sum(int(d.get("model_calls_text") or 0) for d in docs),
            "model_calls_visual": sum(int(d.get("model_calls_visual") or 0) for d in docs),
            "total_events": len(events),
            "today_events": sum(1 for e in events if str(e.get("timestamp") or "").startswith(today_str)),
            "sensitive_ops_count": sum(1 for e in events if e.get("category") in {"deletion", "authorization"}),
        },
        "actors": actors,
        "categories": [{"id": k, "label": v, "count": cat_counts.get(k, 0)} for k, v in CATEGORY_LABELS.items()],
        "export_urls": {
            "documents_csv": f"{base_api}/admin/audit/export?kind=documents",
            "events_csv": f"{base_api}/admin/audit/export?kind=events",
        },
    }


def _filter_ledger_docs(
    docs: list[dict[str, Any]],
    *,
    q: str = "",
    owner: str = "",
    desens_status: str = "",
    audit_status: str = "",
    lifecycle: str = "",
    date_from: str = "",
    date_to: str = "",
) -> list[dict[str, Any]]:
    qn = q.strip().casefold()
    own = owner.strip().casefold()
    out: list[dict[str, Any]] = []
    for d in docs:
        if lifecycle == "active" and d.get("deleted"):
            continue
        if lifecycle == "deleted" and not d.get("deleted"):
            continue
        if desens_status and str(d.get("desensitization_status") or "") != desens_status:
            continue
        if audit_status and str(d.get("audit_status") or "") != audit_status:
            continue
        if own and own not in str(d.get("owner_name") or "").casefold() and own not in str(d.get("confirmed_by") or "").casefold():
            continue
        ts = str(d.get("submitted_at") or d.get("updated_at") or "")
        if not _in_date_range(ts, date_from, date_to):
            continue
        if qn:
            hay = " ".join([
                str(d.get("file_name") or ""),
                str(d.get("report_no") or ""),
                str(d.get("owner_name") or ""),
                str(d.get("confirmed_by") or ""),
                str(d.get("bundle_sha256") or ""),
                str(d.get("verdict") or ""),
                " ".join(d.get("materials_used") or []),
            ]).casefold()
            if qn not in hay:
                continue
        out.append(d)
    out.sort(key=lambda x: (str(x.get("submitted_at") or x.get("updated_at") or ""), str(x.get("document_id") or "")), reverse=True)
    return out


def _filter_events(
    events: list[dict[str, Any]],
    *,
    q: str = "",
    actor: str = "",
    category: str = "",
    action: str = "",
    document_id: str = "",
    status: str = "",
    date_from: str = "",
    date_to: str = "",
) -> list[dict[str, Any]]:
    qn = q.strip().casefold()
    act_user = actor.strip().casefold()
    out: list[dict[str, Any]] = []
    for e in events:
        if category and str(e.get("category") or "") != category:
            continue
        if action and str(e.get("action") or "") != action:
            continue
        if document_id and str(e.get("document_id") or "") != document_id and str(e.get("target_id") or "") != document_id:
            continue
        if status and str(e.get("status") or "") != status:
            continue
        if act_user and act_user not in str(e.get("actor_name") or "").casefold() and act_user not in str(e.get("actor_id") or "").casefold():
            continue
        if not _in_date_range(str(e.get("timestamp") or ""), date_from, date_to):
            continue
        if qn:
            hay = " ".join([
                str(e.get("target_name") or ""),
                str(e.get("summary") or ""),
                str(e.get("actor_name") or ""),
                str(e.get("action_label") or ""),
                str(e.get("category_label") or ""),
                json.dumps(e.get("details") or {}, ensure_ascii=False),
            ]).casefold()
            if qn not in hay:
                continue
        out.append(e)
    out.sort(key=lambda x: (str(x.get("timestamp") or ""), str(x.get("event_id") or "")), reverse=True)
    return out


async def list_audit_documents(
    context: Any,
    base_api: str,
    *,
    q: str = "",
    owner: str = "",
    desens_status: str = "",
    audit_status: str = "",
    lifecycle: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    require_admin_audit_access(context)
    ledger, _ = await sync_tenant_audit_state(context)
    filtered = _filter_ledger_docs(
        list(ledger.values()),
        q=q, owner=owner, desens_status=desens_status,
        audit_status=audit_status, lifecycle=lifecycle,
        date_from=date_from, date_to=date_to,
    )
    total = len(filtered)
    p = max(1, int(page or 1))
    ps = max(1, min(int(page_size or 20), 200))
    start = (p - 1) * ps
    page_items = [_public_ledger_item(d, base_api) for d in filtered[start:start + ps]]
    return {"items": page_items, "total": total, "page": p, "page_size": ps}


async def list_audit_events(
    context: Any,
    *,
    q: str = "",
    actor: str = "",
    category: str = "",
    action: str = "",
    document_id: str = "",
    status: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    page_size: int = 30,
) -> dict[str, Any]:
    require_admin_audit_access(context)
    _, events = await sync_tenant_audit_state(context)
    p = max(1, int(page or 1))
    ps = max(1, min(int(page_size or 30), 200))

    # Fast SQL pushdown when no free-text / multi-column OR filter is active
    host = getattr(context, "host", context)
    db = getattr(host, "db", None)
    if (
        db is not None
        and not q.strip()
        and not actor.strip()
        and not document_id.strip()
        and not date_from.strip()
        and not date_to.strip()
    ):
        sql_filters: dict[str, Any] = {"record_type": {"eq": "event"}}
        if category.strip():
            sql_filters["category"] = {"eq": category.strip()}
        if action.strip():
            sql_filters["action"] = {"eq": action.strip()}
        if status.strip():
            sql_filters["status"] = {"eq": status.strip()}
        res = await db.query(
            AUDIT_RESOURCE,
            filters=sql_filters,
            order_by=[("created_at", "desc"), ("id", "desc")],
            page=p,
            page_size=ps,
        )
        items = [_db_row_to_event(r) for r in (res.get("items") or [])]
        return {"items": items, "total": int(res.get("total", len(items))), "page": p, "page_size": ps}

    filtered = _filter_events(
        events,
        q=q, actor=actor, category=category, action=action,
        document_id=document_id, status=status,
        date_from=date_from, date_to=date_to,
    )
    total = len(filtered)
    start = (p - 1) * ps
    return {"items": filtered[start:start + ps], "total": total, "page": p, "page_size": ps}


def _resolve_doc_sources_sync(host: Any, entry: dict[str, Any]) -> dict[str, Any]:
    """Locate desensitized PDF, bundle-manifest items, and report artifacts from live dir OR `<doc_id>.zip`."""
    t_root = tenant_report_root(host)
    doc_id = str(entry.get("document_id") or "")
    zpath = archive_zip_path(host, doc_id)
    live_dir_str = str(entry.get("_doc_dir") or "").strip()
    live_dir = Path(live_dir_str) if live_dir_str else None
    if live_dir is not None and (not live_dir.is_dir() or not _is_contained(live_dir, t_root)):
        live_dir = None

    if live_dir is not None:
        des_pdf: Path | None = None
        bundle_manifest: dict[str, Any] = {}
        receipt: dict[str, Any] = {}
        report_html: Path | None = None
        report_docx: Path | None = None
        ver_dir: Path | None = None

        runs_dir = live_dir / "runs"
        attempt_id = str(entry.get("attempt_id") or "")
        run_dir: Path | None = (runs_dir / attempt_id) if (attempt_id and (runs_dir / attempt_id).is_dir()) else None
        if run_dir is None and runs_dir.is_dir():
            cands = sorted([p for p in runs_dir.iterdir() if p.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True)
            if cands:
                run_dir = cands[0]
        if run_dir is not None:
            if (run_dir / "desensitization" / "bundle-manifest.json").is_file():
                bundle_manifest = _read_json_file(run_dir / "desensitization" / "bundle-manifest.json")
                receipt = _read_json_file(run_dir / "desensitization" / "confirmation-receipt.json")
            for it in bundle_manifest.get("items") or []:
                if isinstance(it, dict) and it.get("category") == "report":
                    dp_s = str(it.get("desensitized_path") or "").strip()
                    if dp_s and Path(dp_s).suffix.lower() == ".pdf" and Path(dp_s).is_file() and _is_allowed_desensitized_path(Path(dp_s), host):
                        des_pdf = Path(dp_s)
                        break
            if des_pdf is None:
                direct_pdf = run_dir / "desensitization" / "report" / "report_main" / "desensitized.pdf"
                if direct_pdf.is_file():
                    des_pdf = direct_pdf
                else:
                    for cand_pdf in sorted(
                        (run_dir / "desensitization" / "report" / "report_main").glob("prepared-v*/desensitized.pdf"),
                        reverse=True,
                    ):
                        if cand_pdf.is_file():
                            des_pdf = cand_pdf
                            break
            if (run_dir / "audit-report.html").is_file():
                report_html = run_dir / "audit-report.html"
                ver_dir = run_dir
            if (run_dir / "audit-report.docx").is_file():
                report_docx = run_dir / "audit-report.docx"
                ver_dir = run_dir
        if des_pdf is None:
            for p in sorted(live_dir.glob("prepared-v*/desensitized.pdf"), reverse=True):
                if p.is_file():
                    des_pdf = p
                    break
        return {
            "mode": "live",
            "zip_path": None,
            "zip_names": set(),
            "des_pdf": des_pdf,
            "bundle_manifest": bundle_manifest,
            "receipt": receipt,
            "report_html": report_html,
            "report_docx": report_docx,
            "ver_dir": ver_dir,
        }

    if zpath.is_file() and _is_contained(zpath, t_root):
        with zipfile.ZipFile(zpath, "r") as zf:
            names = set(zf.namelist())
            bm = _parse_json_obj(zf.read("desensitization/bundle-manifest.json").decode("utf-8")) if "desensitization/bundle-manifest.json" in names else {}
            rec = _parse_json_obj(zf.read("desensitization/confirmation-receipt.json").decode("utf-8")) if "desensitization/confirmation-receipt.json" in names else {}
            return {
                "mode": "zip",
                "zip_path": zpath,
                "zip_names": names,
                "des_pdf": None,
                "bundle_manifest": bm,
                "receipt": rec,
                "report_html": None,
                "report_docx": None,
                "ver_dir": None,
            }

    return {
        "mode": "none",
        "zip_path": None,
        "zip_names": set(),
        "des_pdf": None,
        "bundle_manifest": {},
        "receipt": {},
        "report_html": None,
        "report_docx": None,
        "ver_dir": None,
    }


def _read_item_bytes_from_resolved_sync(
    host: Any, entry: dict[str, Any], resolved: dict[str, Any], item_id: str,
) -> tuple[bytes, str, str, list[dict[str, Any]]]:
    """Return `(raw_desensitized_bytes, original_file_name, suffix, diff_preview)` from live disk or `<doc_id>.zip`."""
    mode = resolved["mode"]
    bm_items = resolved["bundle_manifest"].get("items") or []

    if mode == "live":
        target_path: Path | None = None
        raw_name = item_id
        diff_preview: list[dict[str, Any]] = []
        for it in bm_items:
            if isinstance(it, dict) and str(it.get("item_id") or "") == item_id:
                dp_str = str(it.get("desensitized_path") or "").strip()
                if dp_str:
                    target_path = Path(dp_str)
                raw_name = str(it.get("file_name") or item_id)
                diff_preview = [
                    {k: v for k, v in d.items() if k != "before"}
                    for d in (it.get("diff_preview") or [])
                    if isinstance(d, dict)
                ]
                break
        if target_path is None and item_id == "report_main" and resolved["des_pdf"] is not None:
            target_path = resolved["des_pdf"]
            raw_name = str(entry.get("file_name") or "report.pdf")
        if target_path is None or not target_path.is_file() or not _is_allowed_desensitized_path(target_path, host):
            raise ProviderError("未找到该脱敏材料副本。", status_code=404, code="desensitized_item_not_found")
        return target_path.read_bytes(), raw_name, target_path.suffix.lower(), diff_preview

    if mode == "zip" and resolved["zip_path"] is not None:
        names: set[str] = resolved["zip_names"]
        arcname = ""
        raw_name = item_id
        ext = ""
        diff_preview = []
        for it in bm_items:
            if isinstance(it, dict) and str(it.get("item_id") or "") == item_id:
                arcname = str(it.get("archive_arcname") or "").strip()
                raw_name = str(it.get("file_name") or item_id)
                ext = str(it.get("extension") or Path(arcname).suffix or "").lower()
                diff_preview = [
                    {k: v for k, v in d.items() if k != "before"}
                    for d in (it.get("diff_preview") or [])
                    if isinstance(d, dict)
                ]
                break
        if (not arcname or arcname not in names) and item_id == "report_main" and "desensitized.pdf" in names:
            arcname = "desensitized.pdf"
            raw_name = str(entry.get("file_name") or "report.pdf")
            ext = ".pdf"
        if not arcname or arcname not in names:
            raise ProviderError("未找到该脱敏材料归档副本。", status_code=404, code="desensitized_item_not_found")
        with zipfile.ZipFile(resolved["zip_path"], "r") as zf:
            return zf.read(arcname), raw_name, Path(arcname).suffix.lower() or ext or ".bin", diff_preview

    raise ProviderError("未找到该脱敏材料副本。", status_code=404, code="desensitized_item_not_found")


async def get_audit_document_detail(context: Any, document_id: str, base_api: str) -> dict[str, Any]:
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, events = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档的审计台账记录。", status_code=404, code="document_not_found")

    resolved = await run_in_bg_admin(_resolve_doc_sources_sync, host, entry)
    mode = resolved["mode"]
    znames: set[str] = resolved["zip_names"]
    doc_base = f"{base_api}/admin/audit/documents/{document_id}"
    bm_items = resolved["bundle_manifest"].get("items") or []
    items_public: list[dict[str, Any]] = []

    for it in bm_items:
        if not isinstance(it, dict) or desensitization_service._is_standard_embedded_image(it):
            continue
        iid = str(it.get("item_id") or "")
        if mode == "live":
            dp_str = str(it.get("desensitized_path") or "").strip()
            dp = Path(dp_str) if dp_str else None
            avail = bool(dp and dp.is_file() and _is_allowed_desensitized_path(dp, host))
            ext = str(it.get("extension") or (dp.suffix.lower() if dp else "") or "").lower()
        elif mode == "zip":
            arc = str(it.get("archive_arcname") or "").strip()
            avail = bool(arc and arc in znames)
            ext = str(it.get("extension") or (Path(arc).suffix.lower() if arc else "") or "").lower()
        else:
            avail = False
            ext = str(it.get("extension") or "").lower()

        p_kind = "pdf" if ext == ".pdf" else (
            "image" if ext in desensitization_service.IMAGE_EXTENSIONS else (
                "spreadsheet" if ext in desensitization_service.SPREADSHEET_EXTENSIONS else "text"
            )
        )
        items_public.append({
            "item_id": iid,
            "category": it.get("category"),
            "file_name": it.get("file_name"),
            "extension": ext,
            "page_count": it.get("page_count"),
            "excluded": bool(it.get("excluded")),
            "reviewed": bool(it.get("reviewed")),
            "reused_pre_desensitized": bool(it.get("reused_pre_desensitized")),
            "replaced_by_user": bool(it.get("replaced_by_user")),
            "redaction_count": int(it.get("redaction_count") or 0),
            "residual_warning_count": len(it.get("residual_warnings") or []),
            "desensitized_sha256": str(it.get("desensitized_sha256") or ""),
            "available": avail,
            "preview_kind": p_kind,
            "preview_url": f"{doc_base}/items/{iid}/preview" if avail else "",
            "download_url": f"{doc_base}/items/{iid}/download" if avail else "",
        })

    has_pdf = (mode == "live" and resolved["des_pdf"] is not None) or (mode == "zip" and "desensitized.pdf" in znames)
    has_html = (mode == "live" and resolved["report_html"] is not None) or (mode == "zip" and "report/audit-report.html" in znames)
    has_docx = (mode == "live" and resolved["report_docx"] is not None) or (mode == "zip" and "report/audit-report.docx" in znames)

    if not items_public and has_pdf:
        items_public.append({
            "item_id": "report_main",
            "category": "report",
            "file_name": entry.get("file_name") or "desensitized.pdf",
            "extension": ".pdf",
            "page_count": entry.get("pages") or 1,
            "excluded": False,
            "reviewed": True,
            "reused_pre_desensitized": False,
            "replaced_by_user": False,
            "redaction_count": int(entry.get("redaction_count") or 0),
            "residual_warning_count": 0,
            "desensitized_sha256": "",
            "available": True,
            "preview_kind": "pdf",
            "preview_url": f"{doc_base}/items/report_main/preview",
            "download_url": f"{doc_base}/desensitized",
        })

    doc_events = _filter_events(events, document_id=str(document_id))
    pub = _public_ledger_item(entry, base_api)
    pub["urls"]["desensitized_pdf"] = f"{doc_base}/desensitized" if has_pdf else ""
    pub["urls"]["desensitized_zip"] = f"{doc_base}/download-zip" if (any(i["available"] for i in items_public) or has_pdf) else ""
    pub["urls"]["report_html"] = f"{doc_base}/report?preview=html" if has_html else ""
    pub["urls"]["report_docx"] = f"{doc_base}/report/download" if has_docx else ""

    return {
        "document": pub,
        "desensitized_items": items_public,
        "events": doc_events,
    }


async def preview_admin_desensitized_pdf(context: Any, document_id: str) -> tuple[bytes, str]:
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, _ = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档记录。", status_code=404, code="document_not_found")
    resolved = await run_in_bg_admin(_resolve_doc_sources_sync, host, entry)

    def _read_pdf() -> bytes:
        if resolved["mode"] == "live" and resolved["des_pdf"] is not None and resolved["des_pdf"].is_file():
            return resolved["des_pdf"].read_bytes()
        if resolved["mode"] == "zip" and resolved["zip_path"] is not None and "desensitized.pdf" in resolved["zip_names"]:
            with zipfile.ZipFile(resolved["zip_path"], "r") as zf:
                return zf.read("desensitized.pdf")
        raise ProviderError("该文档暂无可调阅的脱敏 PDF 副本。", status_code=404, code="desensitized_not_found")

    data = await run_in_bg_admin(_read_pdf)
    stem = Path(str(entry.get("file_name") or "report")).stem
    return data, f"{stem}_脱敏.pdf"


async def preview_admin_desensitized_item(
    context: Any, document_id: str, item_id: str, *, page: int = 1, dpi: int = 130,
) -> tuple[str, Any, dict[str, str]]:
    """Preview strictly the DESENSITIZED version of one bundle item (in memory, zero persistent temp files)."""
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, _ = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档记录。", status_code=404, code="document_not_found")
    cache_ver = str(entry.get("bundle_sha256") or entry.get("updated_at") or entry.get("deleted_at") or "")
    pdf_cache_key = (
        _tenant_cache_root_key(host),
        str(document_id),
        str(item_id),
        int(page or 1),
        int(dpi or 130),
        cache_ver,
    )
    with _ADMIN_PDF_CACHE_LOCK:
        cached_pdf_page = _ADMIN_PDF_PAGE_CACHE.get(pdf_cache_key)
    if cached_pdf_page is not None:
        return "binary", cached_pdf_page[0], dict(cached_pdf_page[1])

    resolved = await run_in_bg_admin(_resolve_doc_sources_sync, host, entry)

    def _render_sync() -> tuple[str, Any, dict[str, str]]:
        from PIL import Image

        raw_bytes, raw_name, ext, diff_preview = _read_item_bytes_from_resolved_sync(host, entry, resolved, item_id)
        if ext == ".pdf":
            with _PYMUPDF_LOCK:
                with pymupdf.open(stream=raw_bytes, filetype="pdf") as pdf_doc:
                    total = max(1, len(pdf_doc))
                    clamped = max(1, min(int(page or 1), total))
                    pix = pdf_doc[clamped - 1].get_pixmap(dpi=dpi, alpha=False)
                    pix_w, pix_h = pix.width, pix.height
                    raw_samples = bytes(pix.samples)
            out_buf = io.BytesIO()
            Image.frombytes("RGB", (pix_w, pix_h), raw_samples).save(out_buf, format="PNG", compress_level=3)
            png_bytes = out_buf.getvalue()
            headers = {
                "Content-Type": "image/png",
                "X-Page-Count": str(total),
                "X-Current-Page": str(clamped),
                "Cache-Control": "private, max-age=300",
                "X-Content-Type-Options": "nosniff",
            }
            with _ADMIN_PDF_CACHE_LOCK:
                if len(_ADMIN_PDF_PAGE_CACHE) >= 64:
                    _ADMIN_PDF_PAGE_CACHE.pop(next(iter(_ADMIN_PDF_PAGE_CACHE)), None)
                _ADMIN_PDF_PAGE_CACHE[pdf_cache_key] = (png_bytes, dict(headers))
            return "binary", png_bytes, headers
        if ext in desensitization_service.IMAGE_EXTENSIONS:
            mt = mimetypes.guess_type(f"item{ext}")[0] or "image/png"
            return "binary", raw_bytes, {
                "Content-Type": mt,
                "X-Content-Type-Options": "nosniff",
            }
        with tempfile.TemporaryDirectory(prefix="adm_prev_") as tmp_d:
            tmp_p = Path(tmp_d) / f"{Path(raw_name).stem or 'item'}{ext}"
            tmp_p.write_bytes(raw_bytes)
            if ext in desensitization_service.SPREADSHEET_EXTENSIONS:
                data = desensitization_service._build_spreadsheet_preview(
                    tmp_p, None, mode="desensitized", diff_preview=diff_preview,
                )
                return "json", data, {}
            if ext == ".docx":
                data = desensitization_service._build_docx_preview(
                    tmp_p, None, mode="desensitized", diff_preview=diff_preview,
                )
                return "json", data, {}
            data = desensitization_service._build_text_preview(
                tmp_p, None, mode="desensitized", diff_preview=diff_preview,
            )
            return "json", data, {}

    return await run_in_bg_admin(_render_sync)


async def download_admin_desensitized_item(
    context: Any, document_id: str, item_id: str,
) -> tuple[bytes, str, str]:
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, _ = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档记录。", status_code=404, code="document_not_found")
    resolved = await run_in_bg_admin(_resolve_doc_sources_sync, host, entry)
    raw_bytes, raw_name, ext, _ = await run_in_bg_admin(
        _read_item_bytes_from_resolved_sync, host, entry, resolved, item_id,
    )
    dl_name = f"{Path(raw_name).stem}_脱敏{ext}"
    mt = mimetypes.guess_type(dl_name)[0] or "application/octet-stream"
    return raw_bytes, dl_name, mt


async def download_admin_desensitized_zip(context: Any, document_id: str) -> tuple[bytes, str]:
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, _ = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档记录。", status_code=404, code="document_not_found")
    resolved = await run_in_bg_admin(_resolve_doc_sources_sync, host, entry)

    def _build() -> bytes:
        buf = io.BytesIO()
        written = 0
        mode = resolved["mode"]
        znames: set[str] = resolved["zip_names"]
        src_zf = zipfile.ZipFile(resolved["zip_path"], "r") if (mode == "zip" and resolved["zip_path"] is not None) else None
        try:
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                if resolved["receipt"]:
                    zf.writestr(
                        "confirmation-receipt.json",
                        json.dumps(desensitization_service.sanitize_receipt_for_client(resolved["receipt"]), ensure_ascii=False, indent=2),
                    )
                used: set[str] = set()
                for it in resolved["bundle_manifest"].get("items") or []:
                    if not isinstance(it, dict) or it.get("excluded") or desensitization_service._is_standard_embedded_image(it):
                        continue
                    item_bytes: bytes | None = None
                    ext = ""
                    if mode == "live":
                        dp_str = str(it.get("desensitized_path") or "").strip()
                        dp = Path(dp_str) if dp_str else None
                        if dp is not None and dp.is_file() and _is_allowed_desensitized_path(dp, host):
                            item_bytes = dp.read_bytes()
                            ext = dp.suffix.lower()
                    elif src_zf is not None:
                        arc_in = str(it.get("archive_arcname") or "").strip()
                        if arc_in and arc_in in znames:
                            item_bytes = src_zf.read(arc_in)
                            ext = Path(arc_in).suffix.lower()
                    if item_bytes is None:
                        continue
                    cat_dir = {
                        "report": "01_主报告",
                        "attachment": "02_补充附件",
                        "image": "03_文档嵌图",
                        "standard": "04_共享标准",
                    }.get(str(it.get("category") or ""), "99_其他")
                    safe = standards_service.safe_name(f"{Path(str(it.get('file_name') or 'item')).stem}_脱敏{ext}")
                    arc = f"{cat_dir}/{safe}"
                    if arc in used:
                        arc = f"{cat_dir}/{it.get('item_id')}_{safe}"
                    used.add(arc)
                    zf.writestr(arc, item_bytes)
                    written += 1

                if written == 0:
                    if mode == "live" and resolved["des_pdf"] is not None and resolved["des_pdf"].is_file():
                        safe = standards_service.safe_name(f"{Path(str(entry.get('file_name') or 'report')).stem}_脱敏.pdf")
                        zf.write(resolved["des_pdf"], f"01_主报告/{safe}")
                        written += 1
                    elif src_zf is not None and "desensitized.pdf" in znames:
                        safe = standards_service.safe_name(f"{Path(str(entry.get('file_name') or 'report')).stem}_脱敏.pdf")
                        zf.writestr(f"01_主报告/{safe}", src_zf.read("desensitized.pdf"))
                        written += 1
        finally:
            if src_zf is not None:
                src_zf.close()

        if written == 0:
            raise ProviderError("该文档暂无可打包下载的脱敏副本。", status_code=404, code="desensitized_not_found")
        return buf.getvalue()

    zip_bytes = await run_in_bg_admin(_build)
    stem = standards_service.safe_name(Path(str(entry.get("file_name") or "report")).stem)
    return zip_bytes, f"{stem}_审计调阅脱敏包.zip"


async def get_admin_audit_report_html(
    context: Any, document_id: str, *, embedded: bool = False,
) -> tuple[bytes, str]:
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, _ = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档记录。", status_code=404, code="document_not_found")
    resolved = await run_in_bg_admin(_resolve_doc_sources_sync, host, entry)

    def _load_html() -> bytes:
        mode = resolved["mode"]
        if mode == "live" and resolved["report_html"] is not None and resolved["report_html"].is_file():
            data = resolved["report_html"].read_bytes()
            ver_dir = resolved["ver_dir"]
            verification = _read_json_file(ver_dir / "verification.json") if ver_dir else {}
            delivery = _read_json_file(ver_dir / "delivery.json") if ver_dir else {}
            has_pdf = resolved["des_pdf"] is not None
        elif mode == "zip" and resolved["zip_path"] is not None and "report/audit-report.html" in resolved["zip_names"]:
            znames = resolved["zip_names"]
            with zipfile.ZipFile(resolved["zip_path"], "r") as zf:
                data = zf.read("report/audit-report.html")
                verification = _parse_json_obj(zf.read("report/verification.json").decode("utf-8")) if "report/verification.json" in znames else {}
                delivery = _parse_json_obj(zf.read("report/delivery.json").decode("utf-8")) if "report/delivery.json" in znames else {}
                has_pdf = "desensitized.pdf" in znames
        else:
            raise ProviderError("该文档尚未生成审核报告。", status_code=404, code="report_not_ready")

        if verification and (verification.get("findings") or verification.get("review_findings")):
            data = link_report_pages(
                data,
                verification,
                embedded=embedded,
                audit_pdf=has_pdf,
                captures=delivery.get("findings"),
            )
        return data

    data = await run_in_bg_admin(_load_html)
    stem = Path(str(entry.get("file_name") or "report")).stem
    return data, f"文件审核_{stem}_审计调阅.html"


async def get_admin_audit_report_docx(context: Any, document_id: str) -> tuple[bytes, str]:
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, _ = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档记录。", status_code=404, code="document_not_found")
    resolved = await run_in_bg_admin(_resolve_doc_sources_sync, host, entry)

    def _load_docx() -> bytes:
        if resolved["mode"] == "live" and resolved["report_docx"] is not None and resolved["report_docx"].is_file():
            return resolved["report_docx"].read_bytes()
        if resolved["mode"] == "zip" and resolved["zip_path"] is not None and "report/audit-report.docx" in resolved["zip_names"]:
            with zipfile.ZipFile(resolved["zip_path"], "r") as zf:
                return zf.read("report/audit-report.docx")
        raise ProviderError("该文档暂无 Word 审核报告。", status_code=404, code="word_report_unavailable")

    data = await run_in_bg_admin(_load_docx)
    stem = Path(str(entry.get("file_name") or "report")).stem
    return data, f"文件审核_{stem}_审核报告.docx"


def _fmt_cn_time(iso_str: Any) -> str:
    s = str(iso_str or "").strip()
    if not s:
        return ""
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone()
        return dt.strftime("%Y年%m月%d日 %H:%M:%S")
    except ValueError:
        return s


_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe_cell(val: Any) -> Any:
    """Neutralize spreadsheet formula injection (`=`, `+`, `-`, `@`, `\\t`, `\\r`) in exported CSV cells."""
    if not isinstance(val, str) or not val:
        return val
    stripped = val.lstrip(" ")
    if val.startswith(_CSV_FORMULA_PREFIXES) or (stripped and stripped[0] in ("=", "+", "-", "@")):
        return f"'{val}"
    return val


def _csv_safe_row(cells: list[Any]) -> list[Any]:
    return [_csv_safe_cell(c) for c in cells]


async def export_audit_csv(
    context: Any,
    request: Any,
    *,
    kind: str = "events",
    q: str = "",
    actor: str = "",
    category: str = "",
    desens_status: str = "",
    audit_status: str = "",
    lifecycle: str = "",
    date_from: str = "",
    date_to: str = "",
) -> tuple[bytes, str]:
    require_admin_audit_access(context)
    ledger, events = await sync_tenant_audit_state(context)
    buf = io.StringIO()
    writer = csv.writer(buf)
    ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")

    if kind == "documents":
        rows = _filter_ledger_docs(
            list(ledger.values()),
            q=q, owner=actor, desens_status=desens_status,
            audit_status=audit_status, lifecycle=lifecycle,
            date_from=date_from, date_to=date_to,
        )
        writer.writerow([
            "文档ID", "文档名称", "提交人", "提交时间", "存续状态", "删除人", "删除时间",
            "是否已脱敏", "脱敏状态", "脱敏确认人", "脱敏确认时间", "脱敏处数", "送审材料份数", "全包校验码(SHA256)",
            "审核状态", "审核开始时间", "审核完成时间", "审核耗时(秒)",
            "模型调用总次数", "文本调用次数", "图像调用次数",
            "审核结论", "问题总数", "A级问题", "B级问题", "C级问题", "使用资料清单",
        ])
        des_map = {"confirmed": "已脱敏", "awaiting_confirmation": "待确认脱敏", "preparing": "脱敏处理中", "none": "未脱敏"}
        aud_map = {"completed": "审核完成", "running": "审核中", "failed": "审核失败", "pending": "待审核"}
        for d in rows:
            gs = d.get("grade_summary") or {}
            writer.writerow(_csv_safe_row([
                d.get("document_id"),
                d.get("file_name"),
                d.get("owner_name"),
                _fmt_cn_time(d.get("submitted_at")),
                "已删除" if d.get("deleted") else "正常",
                d.get("deleted_by") or "",
                _fmt_cn_time(d.get("deleted_at")),
                "是" if d.get("desensitized") else "否",
                des_map.get(str(d.get("desensitization_status") or ""), d.get("desensitization_status")),
                d.get("confirmed_by") or "",
                _fmt_cn_time(d.get("confirmed_at")),
                d.get("redaction_count") or 0,
                d.get("included_item_count") or 0,
                d.get("bundle_sha256") or "",
                aud_map.get(str(d.get("audit_status") or ""), d.get("audit_status")),
                _fmt_cn_time(d.get("audit_started_at")),
                _fmt_cn_time(d.get("audit_completed_at")),
                d.get("audit_duration_seconds") if d.get("audit_duration_seconds") is not None else "",
                int(d.get("model_calls_total") or 0),
                int(d.get("model_calls_text") or 0),
                int(d.get("model_calls_visual") or 0),
                d.get("verdict") or "",
                d.get("findings_total") or 0,
                gs.get("A", 0),
                gs.get("B", 0),
                gs.get("C", 0),
                "；".join(d.get("materials_used") or []),
            ]))
        fname = f"系统审计_文档脱敏与审核台账_{ts_tag}.csv"
        exported_count = len(rows)
    else:
        rows_ev = _filter_events(
            events,
            q=q, actor=actor, category=category,
            date_from=date_from, date_to=date_to,
        )
        writer.writerow([
            "事件ID", "操作时间", "操作人", "账号标识", "客户端IP",
            "操作分类", "操作动作", "对象类型", "操作对象名称", "对象ID", "执行状态", "操作详情摘要",
        ])
        for e in rows_ev:
            writer.writerow(_csv_safe_row([
                e.get("event_id"),
                _fmt_cn_time(e.get("timestamp")),
                e.get("actor_name"),
                e.get("actor_id"),
                e.get("client_ip") or "",
                e.get("category_label") or e.get("category"),
                e.get("action_label") or e.get("action"),
                e.get("target_type"),
                e.get("target_name"),
                e.get("target_id"),
                "成功" if e.get("status") == "success" else ("失败" if e.get("status") == "failed" else e.get("status")),
                e.get("summary"),
            ]))
        fname = f"系统审计_全量操作日志_{ts_tag}.csv"
        exported_count = len(rows_ev)

    await record_event(
        context,
        request=request,
        category="authorization",
        action="admin.export_csv",
        target_type="audit_export",
        target_id=kind,
        target_name=fname,
        summary=f"导出系统审计 CSV 报表（类型：{'文档台账' if kind == 'documents' else '操作日志'}，共 {exported_count} 条记录）",
        details={"kind": kind, "exported_count": exported_count, "q": q, "category": category},
    )
    return ("\ufeff" + buf.getvalue()).encode("utf-8"), fname
