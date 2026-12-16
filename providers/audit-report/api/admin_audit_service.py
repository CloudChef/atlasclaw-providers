# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Administrator compliance & operations audit trail service for audit-report.

Provides:
1. Tamper-evident append-only event logging (`events.jsonl`) across all user & admin operations:
   document upload, attachment upload/delete, material selection updates, desensitization preparation,
   redaction box/term edits, desensitization confirmation/cancellation, AI audit start/retry/complete/fail,
   report regeneration, document deletion, shared standard upload/desensitize/update/delete, role access
   authorization changes, and tag create/rename/delete.
2. Tenant-wide Document Compliance & Audit Ledger (`ledger.json`) tracking every submitted document
   (including user-deleted documents), who submitted it, whether it was desensitized, desensitized
   artifact content preview & download, when it was audited, and the audit verdict & findings summary.
3. Pre-deletion compliance archiving (`archive/<doc_id>/`) that retains ONLY desensitized artifacts,
   confirmation receipts, and audit reports while allowing raw un-desensitized user uploads to be
   physically destroyed on deletion.
4. Automatic historical backfill of pre-existing documents, desensitization receipts, shared standards,
   and `library_changes` records on existing deployments.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import mimetypes
import re
import shutil
import sys
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_API_DIR = Path(__file__).resolve().parent
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from errors import ProviderError
import desensitization_service
from library_repository import LibraryRepository
from report_page_links import link_report_pages
import standards_service
from storage import resolve_owned_document_dir, tenant_report_root

logger = logging.getLogger(__name__)

ADMIN_AUDIT_OPERATION = "audit.trail.view"
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_WRITE_LOCK = threading.RLock()
_USER_CACHE: dict[int, tuple[float, dict[str, str]]] = {}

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
    "desensitization.prepare": "执行文档脱敏",
    "desensitization.redact_update": "更新脱敏涂黑/敏感词",
    "desensitization.item_replace": "替换单份脱敏文件",
    "desensitization.item_patch": "更新脱敏核对/排除状态",
    "desensitization.confirm": "确认脱敏文档并放行",
    "desensitization.cancel": "取消脱敏确认",
    "audit.start": "启动文档审核",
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


def can_view_admin_audit(context: Any) -> bool:
    return standards_service.can_operation(context, ADMIN_AUDIT_OPERATION)


def require_admin_audit_access(context: Any) -> None:
    if not can_view_admin_audit(context):
        raise ProviderError("仅系统管理员可访问系统审计记录。", status_code=403, code="operation_forbidden")


def admin_audit_dir(host: Any) -> Path:
    return tenant_report_root(host) / "_admin_audit"


def _events_path(host: Any) -> Path:
    return admin_audit_dir(host) / "events.jsonl"


def _ledger_path(host: Any) -> Path:
    return admin_audit_dir(host) / "ledger.json"


def _archive_doc_dir(host: Any, document_id: str) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", str(document_id or ""))
    if not safe_id:
        raise ProviderError("无效的文档 ID。", status_code=400, code="invalid_document_id")
    return admin_audit_dir(host) / "archive" / safe_id


def _is_contained(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _extract_client_ip(request: Any) -> str:
    if request is None:
        return ""
    headers = getattr(request, "headers", None)
    if headers and hasattr(headers, "get"):
        xff = str(headers.get("x-forwarded-for") or "").strip()
        if xff:
            return xff.split(",")[0].strip()[:64]
        xri = str(headers.get("x-real-ip") or "").strip()
        if xri:
            return xri[:64]
    client = getattr(request, "client", None)
    if client is not None:
        return str(getattr(client, "host", "") or "")[:64]
    return ""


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
    if cached and now_ts - cached[0] < 45.0:
        return cached[1]
    mapping: dict[str, str] = {}
    try:
        from sqlalchemy import text

        async with engine.connect() as conn:
            res = await conn.execute(text("SELECT id, username, display_name FROM users"))
            for row in res.mappings().all():
                uid = str(row.get("id") or "").strip()
                uname = str(row.get("display_name") or row.get("username") or "").strip()
                if uid and uname:
                    mapping[uid] = uname
                    mapping[uid.lower()] = uname
    except Exception:
        pass
    _USER_CACHE[cache_key] = (now_ts, mapping)
    return mapping


def _clean_user_label(raw: Any, user_map: dict[str, str] | None = None, fallback_id: str = "") -> str:
    val = str(raw or "").strip()
    umap = user_map or {}
    if val and val in umap:
        return umap[val]
    if val and val.lower() in umap:
        return umap[val.lower()]
    if val and not _UUID_RE.match(val):
        return val
    fid = str(fallback_id or val or "").strip()
    if fid and (fid in umap or fid.lower() in umap):
        return umap.get(fid) or umap.get(fid.lower()) or fid
    if fid and not _UUID_RE.match(fid):
        return fid
    if fid and _UUID_RE.match(fid):
        return f"用户({fid[:8]})"
    return "未知用户"


def actor_identity(context: Any, request: Any = None, user_map: dict[str, str] | None = None) -> dict[str, str]:
    host = getattr(context, "host", context)
    host_user = getattr(host, "user", None)
    actor_id = str(
        getattr(host_user, "storage_user_id", "")
        or getattr(host_user, "user_id", "")
        or getattr(context, "user_id", "")
        or ""
    ).strip()
    display = ""
    for obj in (context, host_user):
        if obj is None:
            continue
        for attr in ("display_name", "username", "user_name"):
            cand = str(getattr(obj, attr, "") or "").strip()
            if cand and not _UUID_RE.match(cand):
                display = cand
                break
        if display:
            break
    actor_name = display or _clean_user_label(actor_id, user_map, actor_id)
    return {
        "actor_id": actor_id or actor_name,
        "actor_name": actor_name,
        "client_ip": _extract_client_ip(request),
    }


def _load_ledger_sync(host: Any) -> dict[str, dict[str, Any]]:
    raw = _read_json(_ledger_path(host))
    docs = raw.get("documents")
    return dict(docs) if isinstance(docs, dict) else {}


def _save_ledger_sync(host: Any, docs: dict[str, dict[str, Any]]) -> None:
    _write_json_atomic(_ledger_path(host), {
        "schema_version": 1,
        "updated_at": _now(),
        "documents": docs,
    })


def _append_events_sync(host: Any, events: list[dict[str, Any]]) -> None:
    if not events:
        return
    ep = _events_path(host)
    ep.parent.mkdir(parents=True, exist_ok=True)
    with _WRITE_LOCK:
        with ep.open("a", encoding="utf-8") as stream:
            for ev in events:
                stream.write(json.dumps(ev, ensure_ascii=False) + "\n")


def _read_all_events_sync(host: Any) -> list[dict[str, Any]]:
    ep = _events_path(host)
    if not ep.is_file():
        return []
    items: list[dict[str, Any]] = []
    with _WRITE_LOCK:
        try:
            lines = ep.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if isinstance(obj, dict):
            items.append(obj)
    return items


def _inspect_doc_artifacts_sync(
    doc_dir: Path,
    doc_record: dict[str, Any],
    user_map: dict[str, str],
) -> dict[str, Any]:
    """Extract desensitization, confirmation, materials, and audit result metadata from disk + DB row."""
    doc_id = str(doc_record.get("id") or doc_dir.name)
    attempt_id = str(doc_record.get("snapshot_attempt_id") or "").strip()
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

    receipt: dict[str, Any] = {}
    bundle_manifest: dict[str, Any] = {}
    if run_dir is not None:
        receipt = _read_json(run_dir / "desensitization" / "confirmation-receipt.json")
        bundle_manifest = _read_json(run_dir / "desensitization" / "bundle-manifest.json")
    if not receipt and runs_dir.is_dir():
        for cand in sorted([p for p in runs_dir.iterdir() if p.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True):
            r = _read_json(cand / "desensitization" / "confirmation-receipt.json")
            if r.get("confirmation_id"):
                receipt = r
                if not bundle_manifest:
                    bundle_manifest = _read_json(cand / "desensitization" / "bundle-manifest.json")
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

    items_src = receipt.get("items") or bundle_manifest.get("items") or []
    active_items = [i for i in items_src if isinstance(i, dict) and not i.get("excluded")]
    redaction_total = sum(int(i.get("redaction_count") or 0) for i in active_items)
    warning_total = int(
        receipt.get("residual_warning_count")
        if receipt.get("residual_warning_count") is not None
        else sum(len(i.get("residual_warnings") or []) for i in active_items)
    )

    # Audit result metadata
    report_path_str = str(doc_record.get("report_path") or "").strip()
    report_path = Path(report_path_str) if report_path_str else None
    if (report_path is None or not report_path.exists()) and run_dir is not None:
        if (run_dir / "audit-report.docx").is_file():
            report_path = run_dir / "audit-report.docx"
        elif (run_dir / "audit-report.html").is_file():
            report_path = run_dir / "audit-report.html"

    ver_dir = report_path.parent if (report_path and report_path.exists()) else run_dir
    verification = _read_json(ver_dir / "verification.json") if ver_dir else {}
    workflow = _read_json(ver_dir / "workflow.json") if ver_dir else {}
    lib_snap = _read_json(ver_dir / "library" / "audit-library-snapshot.json") if ver_dir else {}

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
    audit_duration = workflow.get("duration_seconds")
    if not isinstance(audit_duration, (int, float)) and audit_started_at and audit_completed_at:
        try:
            t1 = datetime.fromisoformat(audit_started_at.replace("Z", "+00:00"))
            t2 = datetime.fromisoformat(audit_completed_at.replace("Z", "+00:00"))
            diff = (t2 - t1).total_seconds()
            if 0 < diff < 86400 * 7:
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

    return {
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
    """Append an immutable audit event and optionally refresh the document ledger entry."""
    try:
        host = getattr(context, "host", context)
        user_map = await _load_core_user_names(host)
        actor = actor_identity(context, request=request, user_map=user_map)
        ev = {
            "event_id": uuid.uuid4().hex,
            "timestamp": _now(),
            "actor_id": actor["actor_id"],
            "actor_name": actor["actor_name"],
            "client_ip": actor["client_ip"],
            "category": category,
            "category_label": CATEGORY_LABELS.get(category, category),
            "action": action,
            "action_label": ACTION_LABELS.get(action, action),
            "target_type": target_type,
            "target_id": str(target_id or ""),
            "target_name": str(target_name or ""),
            "document_id": str(document_id or (target_id if target_type == "document" else "")),
            "status": status,
            "summary": summary,
            "details": details or {},
        }

        def _persist() -> None:
            _append_events_sync(host, [ev])
            if document_snapshot is not None and document_snapshot.get("id"):
                with _WRITE_LOCK:
                    ledger = _load_ledger_sync(host)
                    did = str(document_snapshot["id"])
                    doc_dir = resolve_owned_document_dir(host, document_snapshot, did)
                    eff_map = dict(user_map)
                    if actor["actor_id"] and actor["actor_name"] and not actor["actor_name"].startswith("用户("):
                        eff_map[actor["actor_id"]] = actor["actor_name"]
                    entry = _inspect_doc_artifacts_sync(doc_dir, document_snapshot, eff_map)
                    existing = ledger.get(did) or {}
                    if existing.get("owner_name") and not existing["owner_name"].startswith("用户(") and (
                        entry["owner_name"].startswith("用户(") or entry["owner_name"] in {"", entry["owner_id"]}
                    ):
                        entry["owner_name"] = existing["owner_name"]
                    if not entry["owner_id"] and existing.get("owner_id"):
                        entry["owner_id"] = existing["owner_id"]
                    ledger[did] = {**existing, **entry}
                    _save_ledger_sync(host, ledger)

        await asyncio.to_thread(_persist)
        return ev
    except Exception:
        logger.warning("Failed to write admin audit event action=%s target=%s", action, target_id, exc_info=True)
        return None


async def archive_document_before_delete(
    context: Any,
    document: dict[str, Any],
    *,
    request: Any = None,
) -> None:
    """Retain ONLY desensitized artifacts & audit reports under _admin_audit/archive/<doc_id>/ before user delete."""
    try:
        host = getattr(context, "host", context)
        user_map = await _load_core_user_names(host)
        actor = actor_identity(context, request=request, user_map=user_map)
        doc_id = str(document["id"])
        doc_dir = resolve_owned_document_dir(host, document, doc_id)

        def _archive_sync() -> dict[str, Any]:
            entry = _inspect_doc_artifacts_sync(doc_dir, document, user_map)
            arch_dir = _archive_doc_dir(host, doc_id)
            if arch_dir.exists():
                shutil.rmtree(arch_dir, ignore_errors=True)
            arch_dir.mkdir(parents=True, exist_ok=True)

            # 1. Archive desensitized main report PDF (NEVER copy original.<ext>!)
            archived_pdf = False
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
                if cand.is_file() and _is_contained(cand, tenant_report_root(host)):
                    shutil.copy2(cand, arch_dir / "desensitized.pdf")
                    archived_pdf = True
                    break

            # 2. Archive desensitized bundle items & confirmation receipt (strip original source paths!)
            archived_bundle = False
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
                    arch_des = arch_dir / "desensitization"
                    items_out_dir = arch_des / "items"
                    items_out_dir.mkdir(parents=True, exist_ok=True)
                    rec_file = des_src / "confirmation-receipt.json"
                    if rec_file.is_file():
                        shutil.copy2(rec_file, arch_des / "confirmation-receipt.json")
                    bm_file = des_src / "bundle-manifest.json"
                    if bm_file.is_file():
                        bm = _read_json(bm_file)
                        rebased_items: list[dict[str, Any]] = []
                        for it in bm.get("items") or []:
                            if not isinstance(it, dict):
                                continue
                            it_copy = dict(it)
                            it_copy["source_path"] = ""
                            it_copy["source_pdf_path"] = ""
                            dp = Path(str(it.get("desensitized_path") or ""))
                            if not it.get("excluded") and dp.is_file() and _is_contained(dp, tenant_report_root(host)):
                                ext = dp.suffix.lower() or str(it.get("extension") or ".bin")
                                safe_iid = re.sub(r"[^A-Za-z0-9_.-]", "_", str(it.get("item_id") or "item"))
                                dest_it = items_out_dir / f"{safe_iid}{ext}"
                                shutil.copy2(dp, dest_it)
                                it_copy["desensitized_path"] = str(dest_it.resolve())
                                archived_bundle = True
                            else:
                                it_copy["desensitized_path"] = ""
                            rebased_items.append(it_copy)
                        bm["items"] = rebased_items
                        _write_json_atomic(arch_des / "bundle-manifest.json", bm)

                # 3. Archive generated HTML/Word audit report & verification metadata
                arch_rep = arch_dir / "report"
                for fname in ("audit-report.html", "audit-report.docx", "verification.json", "delivery.json", "workflow.json"):
                    src_f = target_run / fname
                    if src_f.is_file():
                        arch_rep.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_f, arch_rep / fname)
                snap_f = target_run / "library" / "audit-library-snapshot.json"
                if snap_f.is_file():
                    arch_rep.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(snap_f, arch_rep / "audit-library-snapshot.json")

            now_iso = _now()
            with _WRITE_LOCK:
                ledger = _load_ledger_sync(host)
                prev = ledger.get(doc_id) or {}
                merged = {
                    **prev,
                    **entry,
                    "deleted": True,
                    "deleted_at": now_iso,
                    "deleted_by": actor["actor_name"],
                    "deleted_by_id": actor["actor_id"],
                    "has_desensitized_pdf": archived_pdf or (arch_dir / "desensitized.pdf").is_file(),
                    "has_desensitized_bundle": archived_bundle or archived_pdf,
                    "has_report_html": (arch_dir / "report" / "audit-report.html").is_file(),
                    "has_report_docx": (arch_dir / "report" / "audit-report.docx").is_file(),
                    "_doc_dir": "",
                    "_archive_dir": str(arch_dir.resolve()),
                }
                if prev.get("owner_name") and not prev["owner_name"].startswith("用户(") and (
                    merged["owner_name"].startswith("用户(") or merged["owner_name"] in {"", merged.get("owner_id")}
                ):
                    merged["owner_name"] = prev["owner_name"]
                ledger[doc_id] = merged
                _save_ledger_sync(host, ledger)
            return merged

        await asyncio.to_thread(_archive_sync)
    except Exception:
        logger.warning("Failed to archive desensitized snapshot before deleting %s", document.get("id"), exc_info=True)


async def _fetch_all_tenant_db_documents(host: Any) -> list[dict[str, Any]]:
    """Read all rows in the physical `documents` table for the current tenant across all owners."""
    db = getattr(host, "db", None)
    if db is None:
        return []
    # Path A: Real Core ProviderDatabase with SQLAlchemy engine & _tables
    manager = getattr(db, "manager", None)
    tables = getattr(db, "_tables", None)
    if manager is not None and isinstance(tables, dict):
        if "documents" not in tables and hasattr(db, "initialize"):
            try:
                await db.initialize(read_only=True)
            except Exception:
                pass
            tables = getattr(db, "_tables", None) or {}
        doc_table = tables.get("documents")
        engine = getattr(manager, "engine", None)
        if doc_table is not None and engine is not None:
            try:
                from sqlalchemy import select

                tenant_id = str(getattr(db, "tenant_id", "") or getattr(getattr(host, "user", None), "tenant_id", "") or "default")
                ns = db.namespace_for("documents")
                clauses = []
                if "tenant_id" in doc_table.c:
                    clauses.append(doc_table.c.tenant_id == tenant_id)
                if "instance_namespace" in doc_table.c:
                    clauses.append(doc_table.c.instance_namespace == ns)
                async with engine.connect() as conn:
                    rows = (await conn.execute(select(doc_table).where(*clauses))).mappings().all()
                    return [dict(r) for r in rows]
            except Exception:
                logger.debug("Direct SQLAlchemy tenant documents scan fell back", exc_info=True)

    # Path B: Test double / LazyCoreDB fallback
    getter = getattr(db, "_get", None)
    if callable(getter):
        try:
            real_db = await getter()
            tables2 = getattr(real_db, "_tables", None) or {}
            if "documents" not in tables2 and hasattr(real_db, "initialize"):
                await real_db.initialize()
                tables2 = getattr(real_db, "_tables", None) or {}
            doc_table2 = tables2.get("documents")
            eng2 = getattr(getattr(real_db, "manager", None), "engine", None)
            if doc_table2 is not None and eng2 is not None:
                from sqlalchemy import select

                tenant_id = str(getattr(real_db, "tenant_id", "") or "default")
                ns = real_db.namespace_for("documents")
                async with eng2.connect() as conn:
                    rows = (await conn.execute(
                        select(doc_table2).where(
                            doc_table2.c.tenant_id == tenant_id,
                            doc_table2.c.instance_namespace == ns,
                        )
                    )).mappings().all()
                    return [dict(r) for r in rows]
        except Exception:
            pass
    try:
        res = await db.query("documents", page=1, page_size=500)
        return [dict(r) for r in (res.get("items") or [])]
    except Exception:
        return []


async def sync_tenant_audit_state(context: Any) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Synchronize live DB + disk documents and backfill historical events once without duplicating."""
    host = getattr(context, "host", context)
    user_map = await _load_core_user_names(host)
    db_docs = await _fetch_all_tenant_db_documents(host)

    # Also collect all shared standards (including deleted tombstones) & library_changes for backfill
    std_rows: list[dict[str, Any]] = []
    lib_changes: list[dict[str, Any]] = []
    try:
        repo = LibraryRepository(host)
        std_res = await repo.list(page=1, page_size=500, filters={})
        std_rows = list(std_res.get("items") or [])
    except Exception:
        pass
    try:
        if standards_service.can_operation(context, "library.access.manage"):
            chg_res = await host.db.query("library_changes", order_by=[("created_at", "asc")], page=1, page_size=500)
            lib_changes = list(chg_res.get("items") or [])
    except Exception:
        pass

    def _sync_disk() -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        with _WRITE_LOCK:
            ledger = _load_ledger_sync(host)
            events = _read_all_events_sync(host)
            eff_user_map = dict(user_map)
            for ev_item in events:
                aid = str(ev_item.get("actor_id") or "").strip()
                aname = str(ev_item.get("actor_name") or "").strip()
                if aid and aname and not aname.startswith("用户(") and (aid not in eff_user_map or eff_user_map[aid] == aid):
                    eff_user_map[aid] = aname
            seen_backfill_keys: set[str] = {
                str(e.get("backfill_key") or "")
                for e in events
                if e.get("backfill_key")
            }
            existing_doc_actions: set[tuple[str, str]] = {
                (str(e.get("document_id") or e.get("target_id") or ""), str(e.get("action") or ""))
                for e in events
            }
            existing_std_actions: set[tuple[str, str]] = {
                (str(e.get("target_id") or ""), str(e.get("action") or ""))
                for e in events
            }
            new_events: list[dict[str, Any]] = []

            live_by_id: dict[str, dict[str, Any]] = {str(r["id"]): r for r in db_docs if r.get("id")}
            # Also discover any orphaned document directories under tenant_report_root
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

            ledger_changed = False
            for did, drec in live_by_id.items():
                ddir = resolve_owned_document_dir(host, drec, did)
                inspected = _inspect_doc_artifacts_sync(ddir, drec, eff_user_map)
                prev = ledger.get(did) or {}
                if prev.get("deleted") and not Path(str(drec.get("file_path") or "")).is_file():
                    continue
                if prev.get("owner_name") and not prev["owner_name"].startswith("用户(") and (
                    inspected["owner_name"].startswith("用户(") or inspected["owner_name"] in {"", inspected.get("owner_id")}
                ):
                    inspected["owner_name"] = prev["owner_name"]
                merged = {**prev, **inspected, "deleted": False}
                if merged != prev:
                    ledger[did] = merged
                    ledger_changed = True

                # Synthesize backfill events for pre-existing historical documents
                bf_up = f"bf:doc_upload:{did}"
                if bf_up not in seen_backfill_keys and (did, "document.upload") not in existing_doc_actions and merged.get("submitted_at"):
                    seen_backfill_keys.add(bf_up)
                    new_events.append({
                        "event_id": uuid.uuid4().hex,
                        "backfill_key": bf_up,
                        "timestamp": merged["submitted_at"],
                        "actor_id": merged["owner_id"],
                        "actor_name": merged["owner_name"],
                        "client_ip": "",
                        "category": "document",
                        "category_label": CATEGORY_LABELS["document"],
                        "action": "document.upload",
                        "action_label": ACTION_LABELS["document.upload"],
                        "target_type": "document",
                        "target_id": did,
                        "target_name": merged["file_name"],
                        "document_id": did,
                        "status": "success",
                        "summary": f"上传待审文档「{merged['file_name']}」",
                        "details": {"pages": merged.get("pages"), "size": merged.get("size"), "backfilled": True},
                    })
                bf_conf = f"bf:doc_confirm:{did}:{merged.get('confirmation_id') or 'legacy'}"
                if (merged.get("desensitization_status") == "confirmed"
                        and bf_conf not in seen_backfill_keys
                        and (did, "desensitization.confirm") not in existing_doc_actions):
                    ts = merged.get("confirmed_at") or merged.get("desensitized_at") or merged.get("submitted_at") or _now()
                    seen_backfill_keys.add(bf_conf)
                    c_actor = merged.get("confirmed_by") or merged["owner_name"]
                    new_events.append({
                        "event_id": uuid.uuid4().hex,
                        "backfill_key": bf_conf,
                        "timestamp": ts,
                        "actor_id": merged["owner_id"],
                        "actor_name": c_actor,
                        "client_ip": "",
                        "category": "desensitization",
                        "category_label": CATEGORY_LABELS["desensitization"],
                        "action": "desensitization.confirm",
                        "action_label": ACTION_LABELS["desensitization.confirm"],
                        "target_type": "document",
                        "target_id": did,
                        "target_name": merged["file_name"],
                        "document_id": did,
                        "status": "success",
                        "summary": f"完成文档脱敏确认「{merged['file_name']}」（送审 {merged.get('included_item_count') or 1} 份，脱敏 {merged.get('redaction_count') or 0} 处）",
                        "details": {
                            "bundle_sha256": merged.get("bundle_sha256"),
                            "redaction_count": merged.get("redaction_count"),
                            "included_item_count": merged.get("included_item_count"),
                            "backfilled": True,
                        },
                    })
                if merged.get("audit_status") in {"completed", "failed"}:
                    act = "audit.completed" if merged["audit_status"] == "completed" else "audit.failed"
                    bf_aud = f"bf:{act}:{did}:{merged.get('attempt_id') or '0'}"
                    if bf_aud not in seen_backfill_keys and (did, act) not in existing_doc_actions:
                        seen_backfill_keys.add(bf_aud)
                        ts = merged.get("audit_completed_at") or merged.get("updated_at") or _now()
                        gs = merged.get("grade_summary") or {}
                        sum_txt = (
                            f"审核完成「{merged['file_name']}」：总评 {merged.get('verdict') or '已完成'}，发现问题 {merged.get('findings_total') or 0} 项（A:{gs.get('A', 0)} / B:{gs.get('B', 0)} / C:{gs.get('C', 0)}）"
                            if act == "audit.completed"
                            else f"审核失败「{merged['file_name']}」：{merged.get('error_message') or merged.get('error_code') or '执行异常'}"
                        )
                        new_events.append({
                            "event_id": uuid.uuid4().hex,
                            "backfill_key": bf_aud,
                            "timestamp": ts,
                            "actor_id": merged["owner_id"],
                            "actor_name": merged["owner_name"],
                            "client_ip": "",
                            "category": "audit",
                            "category_label": CATEGORY_LABELS["audit"],
                            "action": act,
                            "action_label": ACTION_LABELS[act],
                            "target_type": "document",
                            "target_id": did,
                            "target_name": merged["file_name"],
                            "document_id": did,
                            "status": "success" if act == "audit.completed" else "failed",
                            "summary": sum_txt,
                            "details": {
                                "verdict": merged.get("verdict"),
                                "findings_total": merged.get("findings_total"),
                                "grade_summary": gs,
                                "materials_used": merged.get("materials_used"),
                                "backfilled": True,
                            },
                        })

            # Backfill historical shared standards & library_changes
            std_name_by_id: dict[str, str] = {}
            for srec in std_rows:
                sid = str(srec.get("id") or "")
                if not sid:
                    continue
                sname = str(srec.get("file_name") or sid)
                std_name_by_id[sid] = sname
                up_by_raw = str(srec.get("uploaded_by") or srec.get("uploaded_by_id") or "")
                up_by = _clean_user_label(up_by_raw, user_map, up_by_raw)
                mtype = MATERIAL_TYPE_LABELS.get(standards_service.material_type(srec), "参考资料")
                bf_sup = f"bf:std_upload:{sid}"
                if bf_sup not in seen_backfill_keys and (sid, "standard.upload") not in existing_std_actions and srec.get("created_at"):
                    seen_backfill_keys.add(bf_sup)
                    new_events.append({
                        "event_id": uuid.uuid4().hex,
                        "backfill_key": bf_sup,
                        "timestamp": str(srec["created_at"]),
                        "actor_id": str(srec.get("uploaded_by_id") or up_by_raw),
                        "actor_name": up_by,
                        "client_ip": "",
                        "category": "library",
                        "category_label": CATEGORY_LABELS["library"],
                        "action": "standard.upload",
                        "action_label": ACTION_LABELS["standard.upload"],
                        "target_type": "standard",
                        "target_id": sid,
                        "target_name": sname,
                        "document_id": "",
                        "status": "success",
                        "summary": f"上传共享标准资料「{sname}」（类别：{mtype}）",
                        "details": {"material_type": mtype, "desensitization_status": srec.get("desensitization_status"), "backfilled": True},
                    })
                if srec.get("deleted_at"):
                    bf_sdel = f"bf:std_delete:{sid}"
                    if bf_sdel not in seen_backfill_keys and (sid, "standard.delete") not in existing_std_actions:
                        seen_backfill_keys.add(bf_sdel)
                        new_events.append({
                            "event_id": uuid.uuid4().hex,
                            "backfill_key": bf_sdel,
                            "timestamp": str(srec["deleted_at"]),
                            "actor_id": str(srec.get("uploaded_by_id") or up_by_raw),
                            "actor_name": up_by,
                            "client_ip": "",
                            "category": "deletion",
                            "category_label": CATEGORY_LABELS["deletion"],
                            "action": "standard.delete",
                            "action_label": ACTION_LABELS["standard.delete"],
                            "target_type": "standard",
                            "target_id": sid,
                            "target_name": sname,
                            "document_id": "",
                            "status": "success",
                            "summary": f"删除共享标准资料「{sname}」",
                            "details": {"material_type": mtype, "backfilled": True},
                        })

            for chg in lib_changes:
                cid = str(chg.get("id") or "")
                bf_chg = f"bf:lib_change:{cid}"
                if not cid or bf_chg in seen_backfill_keys:
                    continue
                seen_backfill_keys.add(bf_chg)
                raw_act = str(chg.get("action") or "")
                aff_raw = chg.get("affected_ids")
                try:
                    aff_ids = json.loads(aff_raw) if isinstance(aff_raw, str) else list(aff_raw or [])
                except ValueError:
                    aff_ids = []
                aff_names = [std_name_by_id.get(str(i), str(i)[:8]) for i in aff_ids]
                names_preview = "、".join(aff_names[:3]) + (f" 等 {len(aff_names)} 份资料" if len(aff_names) > 3 else "")
                actor_raw = str(chg.get("actor_id") or "")
                actor_lbl = _clean_user_label(actor_raw, user_map, actor_raw)
                if "access" in raw_act:
                    cat, act_code = "authorization", "standard.access_update"
                    sum_msg = f"调整共享资料可见角色授权：{names_preview or '共享标准'}"
                elif "tag" in raw_act:
                    cat, act_code = "update", "standard.tags_update"
                    sum_msg = f"更新共享资料标签：{names_preview or '共享标准'}"
                else:
                    cat, act_code = "update", "standard.update"
                    sum_msg = f"更新共享资料属性：{names_preview or '共享标准'}"
                new_events.append({
                    "event_id": uuid.uuid4().hex,
                    "backfill_key": bf_chg,
                    "timestamp": str(chg.get("created_at") or _now()),
                    "actor_id": actor_raw,
                    "actor_name": actor_lbl,
                    "client_ip": "",
                    "category": cat,
                    "category_label": CATEGORY_LABELS[cat],
                    "action": act_code,
                    "action_label": ACTION_LABELS[act_code],
                    "target_type": "standard",
                    "target_id": ",".join(str(x) for x in aff_ids[:5]),
                    "target_name": names_preview or "共享标准",
                    "document_id": "",
                    "status": "success",
                    "summary": sum_msg,
                    "details": {"affected_ids": aff_ids, "raw_action": raw_act, "backfilled": True},
                })

            if ledger_changed:
                _save_ledger_sync(host, ledger)
            if new_events:
                _append_events_sync(host, new_events)
                events.extend(new_events)
            return ledger, events

    return await asyncio.to_thread(_sync_disk)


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
    filtered = _filter_events(
        events,
        q=q, actor=actor, category=category, action=action,
        document_id=document_id, status=status,
        date_from=date_from, date_to=date_to,
    )
    total = len(filtered)
    p = max(1, int(page or 1))
    ps = max(1, min(int(page_size or 30), 200))
    start = (p - 1) * ps
    clean_items = [{k: v for k, v in e.items() if k != "backfill_key"} for e in filtered[start:start + ps]]
    return {"items": clean_items, "total": total, "page": p, "page_size": ps}


def _resolve_doc_bundle_and_files_sync(host: Any, entry: dict[str, Any]) -> dict[str, Any]:
    """Locate desensitized PDF, bundle-manifest items, and report paths from either live dir or deleted archive."""
    t_root = tenant_report_root(host)
    doc_id = str(entry.get("document_id") or "")
    arch_dir = _archive_doc_dir(host, doc_id)
    live_dir_str = str(entry.get("_doc_dir") or "").strip()
    live_dir = Path(live_dir_str) if live_dir_str else None
    if live_dir is not None and (not live_dir.is_dir() or not _is_contained(live_dir, t_root)):
        live_dir = None

    des_pdf: Path | None = None
    des_root: Path | None = None
    bundle_manifest: dict[str, Any] = {}
    receipt: dict[str, Any] = {}
    report_html: Path | None = None
    report_docx: Path | None = None
    ver_dir: Path | None = None

    if live_dir is not None:
        runs_dir = live_dir / "runs"
        attempt_id = str(entry.get("attempt_id") or "")
        run_dir: Path | None = (runs_dir / attempt_id) if (attempt_id and (runs_dir / attempt_id).is_dir()) else None
        if run_dir is None and runs_dir.is_dir():
            cands = sorted([p for p in runs_dir.iterdir() if p.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True)
            if cands:
                run_dir = cands[0]
        if run_dir is not None:
            if (run_dir / "desensitization" / "bundle-manifest.json").is_file():
                des_root = run_dir / "desensitization"
                bundle_manifest = _read_json(des_root / "bundle-manifest.json")
                receipt = _read_json(des_root / "confirmation-receipt.json")
            cand_pdf = run_dir / "desensitization" / "report" / "report_main" / "prepared-v10" / "desensitized.pdf"
            if cand_pdf.is_file():
                des_pdf = cand_pdf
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

    # Fall back to retained compliance archive (e.g. after user deleted the document)
    if arch_dir.is_dir():
        if des_pdf is None and (arch_dir / "desensitized.pdf").is_file():
            des_pdf = arch_dir / "desensitized.pdf"
        if not bundle_manifest and (arch_dir / "desensitization" / "bundle-manifest.json").is_file():
            des_root = arch_dir / "desensitization"
            bundle_manifest = _read_json(des_root / "bundle-manifest.json")
            if not receipt:
                receipt = _read_json(des_root / "confirmation-receipt.json")
        if report_html is None and (arch_dir / "report" / "audit-report.html").is_file():
            report_html = arch_dir / "report" / "audit-report.html"
            ver_dir = arch_dir / "report"
        if report_docx is None and (arch_dir / "report" / "audit-report.docx").is_file():
            report_docx = arch_dir / "report" / "audit-report.docx"
            ver_dir = arch_dir / "report"

    return {
        "des_pdf": des_pdf,
        "des_root": des_root,
        "bundle_manifest": bundle_manifest,
        "receipt": receipt,
        "report_html": report_html,
        "report_docx": report_docx,
        "ver_dir": ver_dir,
        "allowed_root": t_root,
    }


async def get_audit_document_detail(context: Any, document_id: str, base_api: str) -> dict[str, Any]:
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, events = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档的审计台账记录。", status_code=404, code="document_not_found")

    resolved = await asyncio.to_thread(_resolve_doc_bundle_and_files_sync, host, entry)
    doc_base = f"{base_api}/admin/audit/documents/{document_id}"
    bm_items = resolved["bundle_manifest"].get("items") or []
    items_public: list[dict[str, Any]] = []
    for it in bm_items:
        if not isinstance(it, dict):
            continue
        iid = str(it.get("item_id") or "")
        dp_str = str(it.get("desensitized_path") or "").strip()
        dp = Path(dp_str) if dp_str else None
        avail = bool(dp and dp.is_file() and _is_contained(dp, resolved["allowed_root"]))
        ext = str(it.get("extension") or (dp.suffix.lower() if dp else "") or "").lower()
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

    # Fallback single-item entry if historical document only has desensitized.pdf without bundle-manifest.json
    if not items_public and resolved["des_pdf"] is not None:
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
    pub["urls"]["desensitized_pdf"] = f"{doc_base}/desensitized" if resolved["des_pdf"] is not None else ""
    pub["urls"]["desensitized_zip"] = f"{doc_base}/download-zip" if (items_public or resolved["des_pdf"] is not None) else ""
    pub["urls"]["report_html"] = f"{doc_base}/report?preview=html" if resolved["report_html"] is not None else ""
    pub["urls"]["report_docx"] = f"{doc_base}/report/download" if resolved["report_docx"] is not None else ""

    return {
        "document": pub,
        "desensitized_items": items_public,
        "events": [{k: v for k, v in e.items() if k != "backfill_key"} for e in doc_events],
    }


async def preview_admin_desensitized_pdf(context: Any, document_id: str) -> tuple[bytes, str]:
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, _ = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档记录。", status_code=404, code="document_not_found")
    resolved = await asyncio.to_thread(_resolve_doc_bundle_and_files_sync, host, entry)
    pdf_p = resolved["des_pdf"]
    if pdf_p is None or not pdf_p.is_file() or not _is_contained(pdf_p, resolved["allowed_root"]):
        raise ProviderError("该文档暂无可调阅的脱敏 PDF 副本。", status_code=404, code="desensitized_not_found")
    stem = Path(str(entry.get("file_name") or "report")).stem
    return await asyncio.to_thread(pdf_p.read_bytes), f"{stem}_脱敏.pdf"


async def preview_admin_desensitized_item(
    context: Any, document_id: str, item_id: str, *, page: int = 1, dpi: int = 130,
) -> tuple[str, Any, dict[str, str]]:
    """Preview strictly the DESENSITIZED version of one bundle item (never original!)."""
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, _ = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档记录。", status_code=404, code="document_not_found")
    resolved = await asyncio.to_thread(_resolve_doc_bundle_and_files_sync, host, entry)

    target_path: Path | None = None
    diff_preview: list[dict[str, Any]] = []
    for it in resolved["bundle_manifest"].get("items") or []:
        if isinstance(it, dict) and str(it.get("item_id") or "") == item_id:
            dp_str = str(it.get("desensitized_path") or "").strip()
            if dp_str:
                target_path = Path(dp_str)
            diff_preview = list(it.get("diff_preview") or [])
            break
    if target_path is None and item_id == "report_main" and resolved["des_pdf"] is not None:
        target_path = resolved["des_pdf"]
    if target_path is None or not target_path.is_file() or not _is_contained(target_path, resolved["allowed_root"]):
        raise ProviderError("未找到该脱敏材料副本。", status_code=404, code="desensitized_item_not_found")

    ext = target_path.suffix.lower()
    cache_dir = admin_audit_dir(host) / "preview-cache"
    if ext == ".pdf":
        ck = f"adm_{document_id}_{item_id}_{target_path.stat().st_mtime_ns}"
        png_bytes, headers = await asyncio.to_thread(
            desensitization_service._render_pdf_page_preview, target_path, cache_dir, ck, page, dpi,
        )
        headers["Content-Type"] = "image/png"
        return "binary", png_bytes, headers
    if ext in desensitization_service.IMAGE_EXTENSIONS:
        mt = mimetypes.guess_type(target_path.name)[0] or "image/png"
        return "binary", await asyncio.to_thread(target_path.read_bytes), {
            "Content-Type": mt,
            "X-Content-Type-Options": "nosniff",
        }
    if ext in desensitization_service.SPREADSHEET_EXTENSIONS:
        data = await asyncio.to_thread(
            desensitization_service._build_spreadsheet_preview,
            target_path, None, mode="desensitized", diff_preview=diff_preview,
        )
        return "json", data, {}
    if ext == ".docx":
        data = await asyncio.to_thread(
            desensitization_service._build_docx_preview, target_path, None, mode="desensitized",
        )
        return "json", data, {}
    data = await asyncio.to_thread(
        desensitization_service._build_text_preview,
        target_path, None, mode="desensitized", diff_preview=diff_preview,
    )
    return "json", data, {}


async def download_admin_desensitized_item(
    context: Any, document_id: str, item_id: str,
) -> tuple[bytes, str, str]:
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, _ = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档记录。", status_code=404, code="document_not_found")
    resolved = await asyncio.to_thread(_resolve_doc_bundle_and_files_sync, host, entry)

    target_path: Path | None = None
    raw_name = item_id
    for it in resolved["bundle_manifest"].get("items") or []:
        if isinstance(it, dict) and str(it.get("item_id") or "") == item_id:
            dp_str = str(it.get("desensitized_path") or "").strip()
            if dp_str:
                target_path = Path(dp_str)
            raw_name = str(it.get("file_name") or item_id)
            break
    if target_path is None and item_id == "report_main" and resolved["des_pdf"] is not None:
        target_path = resolved["des_pdf"]
        raw_name = str(entry.get("file_name") or "report.pdf")
    if target_path is None or not target_path.is_file() or not _is_contained(target_path, resolved["allowed_root"]):
        raise ProviderError("未找到该脱敏材料副本。", status_code=404, code="desensitized_item_not_found")

    dl_name = f"{Path(raw_name).stem}_脱敏{target_path.suffix.lower()}"
    mt = mimetypes.guess_type(dl_name)[0] or "application/octet-stream"
    return await asyncio.to_thread(target_path.read_bytes), dl_name, mt


async def download_admin_desensitized_zip(context: Any, document_id: str) -> tuple[bytes, str]:
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, _ = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档记录。", status_code=404, code="document_not_found")
    resolved = await asyncio.to_thread(_resolve_doc_bundle_and_files_sync, host, entry)

    def _build() -> bytes:
        buf = io.BytesIO()
        written = 0
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if resolved["receipt"]:
                zf.writestr(
                    "confirmation-receipt.json",
                    json.dumps(desensitization_service.sanitize_receipt_for_client(resolved["receipt"]), ensure_ascii=False, indent=2),
                )
            used: set[str] = set()
            for it in resolved["bundle_manifest"].get("items") or []:
                if not isinstance(it, dict) or it.get("excluded"):
                    continue
                dp_str = str(it.get("desensitized_path") or "").strip()
                dp = Path(dp_str) if dp_str else None
                if dp is None or not dp.is_file() or not _is_contained(dp, resolved["allowed_root"]):
                    continue
                cat_dir = {
                    "report": "01_主报告",
                    "attachment": "02_补充附件",
                    "image": "03_文档嵌图",
                    "standard": "04_共享标准",
                }.get(str(it.get("category") or ""), "99_其他")
                safe = standards_service.safe_name(f"{Path(str(it.get('file_name') or 'item')).stem}_脱敏{dp.suffix.lower()}")
                arc = f"{cat_dir}/{safe}"
                if arc in used:
                    arc = f"{cat_dir}/{it.get('item_id')}_{safe}"
                used.add(arc)
                zf.write(dp, arc)
                written += 1
            if written == 0 and resolved["des_pdf"] is not None and resolved["des_pdf"].is_file():
                safe = standards_service.safe_name(f"{Path(str(entry.get('file_name') or 'report')).stem}_脱敏.pdf")
                zf.write(resolved["des_pdf"], f"01_主报告/{safe}")
                written += 1
        if written == 0:
            raise ProviderError("该文档暂无可打包下载的脱敏副本。", status_code=404, code="desensitized_not_found")
        return buf.getvalue()

    zip_bytes = await asyncio.to_thread(_build)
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
    resolved = await asyncio.to_thread(_resolve_doc_bundle_and_files_sync, host, entry)
    html_p = resolved["report_html"]
    if html_p is None or not html_p.is_file() or not _is_contained(html_p, resolved["allowed_root"]):
        raise ProviderError("该文档尚未生成审核报告。", status_code=404, code="report_not_ready")

    def _load_html() -> bytes:
        data = html_p.read_bytes()
        ver_dir = resolved["ver_dir"]
        verification = _read_json(ver_dir / "verification.json") if ver_dir else {}
        delivery = _read_json(ver_dir / "delivery.json") if ver_dir else {}
        if verification and (verification.get("findings") or verification.get("review_findings")):
            data = link_report_pages(
                data,
                verification,
                embedded=embedded,
                audit_pdf=resolved["des_pdf"] is not None,
                captures=delivery.get("findings"),
            )
        return data

    data = await asyncio.to_thread(_load_html)
    stem = Path(str(entry.get("file_name") or "report")).stem
    return data, f"文件审核_{stem}_审计调阅.html"


async def get_admin_audit_report_docx(context: Any, document_id: str) -> tuple[bytes, str]:
    require_admin_audit_access(context)
    host = getattr(context, "host", context)
    ledger, _ = await sync_tenant_audit_state(context)
    entry = ledger.get(str(document_id))
    if entry is None:
        raise ProviderError("未找到该文档记录。", status_code=404, code="document_not_found")
    resolved = await asyncio.to_thread(_resolve_doc_bundle_and_files_sync, host, entry)
    docx_p = resolved["report_docx"]
    if docx_p is None or not docx_p.is_file() or not _is_contained(docx_p, resolved["allowed_root"]):
        raise ProviderError("该文档暂无 Word 审核报告。", status_code=404, code="word_report_unavailable")
    stem = Path(str(entry.get("file_name") or "report")).stem
    return await asyncio.to_thread(docx_p.read_bytes), f"文件审核_{stem}_审核报告.docx"


def _fmt_cn_time(iso_str: Any) -> str:
    s = str(iso_str or "").strip()
    if not s:
        return ""
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone()
        return dt.strftime("%Y年%m月%d日 %H:%M:%S")
    except ValueError:
        return s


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
            "审核状态", "审核开始时间", "审核完成时间", "审核耗时(秒)", "审核结论",
            "问题总数", "A级问题", "B级问题", "C级问题", "使用资料清单",
        ])
        des_map = {"confirmed": "已脱敏", "awaiting_confirmation": "待确认脱敏", "preparing": "脱敏处理中", "none": "未脱敏"}
        aud_map = {"completed": "审核完成", "running": "审核中", "failed": "审核失败", "pending": "待审核"}
        for d in rows:
            gs = d.get("grade_summary") or {}
            writer.writerow([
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
                d.get("verdict") or "",
                d.get("findings_total") or 0,
                gs.get("A", 0),
                gs.get("B", 0),
                gs.get("C", 0),
                "；".join(d.get("materials_used") or []),
            ])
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
            writer.writerow([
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
            ])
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
