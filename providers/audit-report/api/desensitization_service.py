# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Local pre-desensitization and human-in-the-loop confirmation gate service.

Coordinates two complementary workflows through the reusable `document-desensitize` skill:
1. Track A — Shared Standards Library upload-time pre-desensitization (zero-wait reuse < 50ms).
2. Track B — Per-document real-time full desensitization (main report + supplementary attachments
   + embedded/standalone images) and mandatory human confirmation locked by `bundle_sha256`
   before any byte is transmitted to an external LLM.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import html
import io
import json
import logging
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import weakref
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

_API_DIR = Path(__file__).resolve().parent
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from bg_executors import run_in_bg_desens, run_in_bg_preview
from errors import ProviderError
import standards_service
from storage import report_data_dir, resolve_owned_document_dir
from store import HostDocumentRepository
from upload_types import (
    REPORT_DOCUMENT_SUFFIXES,
    SUPPORTED_SUFFIXES,
    validate_upload,
)

logger = logging.getLogger(__name__)

DECLARATION_VERSION = "v1.0"
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"})
TEXT_EXTENSIONS = frozenset({".txt", ".md", ".markdown", ".json", ".xml", ".csv"})
SPREADSHEET_EXTENSIONS = frozenset({".xlsx", ".xlsm"})

_PREPARE_TASKS: dict[tuple[str, str], tuple[str, asyncio.Task]] = globals().get("_PREPARE_TASKS") or {}
_BACKFILL_TASKS: set[asyncio.Task] = globals().get("_BACKFILL_TASKS") or set()
_PREWARM_TASKS: set[asyncio.Task] = globals().get("_PREWARM_TASKS") or set()
_PREWARM_INFLIGHT_DOCS: set[str] = globals().get("_PREWARM_INFLIGHT_DOCS") or set()
_LOADED_MTIME_NS = Path(__file__).stat().st_mtime_ns if Path(__file__).is_file() else 0
_PYMUPDF_LOCK: threading.RLock = sys.__dict__.setdefault("_atlasclaw_pymupdf_rlock", threading.RLock())
_REPORT_CACHE_LOCKS_GUARD = threading.Lock()
_REPORT_CACHE_LOCKS: dict[str, threading.Lock] = {}
_LOOP_PREWARM_SEMS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()
_LOOP_PREPARE_SEMS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, tuple[int, asyncio.Semaphore]] = weakref.WeakKeyDictionary()
_PREPARE_WAITING_COUNT = 0
_PREPARE_ACTIVE_COUNT = 0


def _get_prewarm_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _LOOP_PREWARM_SEMS.get(loop)
    if sem is None:
        limit = max(1, int(os.environ.get("ATLASCLAW_PREWARM_CONCURRENCY", "1")))
        sem = asyncio.Semaphore(limit)
        _LOOP_PREWARM_SEMS[loop] = sem
    return sem


def _max_desens_prepare_concurrency() -> int:
    return max(1, int(os.environ.get("ATLASCLAW_DESENS_MAX_CONCURRENCY", "3")))


def _get_prepare_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    limit = _max_desens_prepare_concurrency()
    cached = _LOOP_PREPARE_SEMS.get(loop)
    if cached is None or cached[0] != limit:
        sem = asyncio.Semaphore(limit)
        _LOOP_PREPARE_SEMS[loop] = (limit, sem)
        return sem
    return cached[1]


def _get_report_cache_lock(cache_dir: Path) -> threading.Lock:
    key = str(cache_dir.resolve())
    with _REPORT_CACHE_LOCKS_GUARD:
        lock = _REPORT_CACHE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _REPORT_CACHE_LOCKS[key] = lock
        return lock


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _replace_file_with_retry(
    src: Path, dst: Path, *, retries: int = 12, fallback_copy: bool = True,
) -> None:
    """Replace `dst` with `src`, retrying transient Windows sharing/AV locks (WinError 5 / 32)."""
    last_exc: OSError | None = None
    for attempt in range(max(1, retries)):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.02 * (attempt + 1))
        except OSError as exc:
            if getattr(exc, "winerror", None) in (5, 32) or exc.errno in (errno.EACCES, errno.EBUSY):
                last_exc = exc
                time.sleep(0.02 * (attempt + 1))
            else:
                raise
    if fallback_copy and src.is_file():
        try:
            if dst.exists() and dst.stat().st_nlink > 1:
                dst.unlink()
            dst.write_bytes(src.read_bytes())
            src.unlink(missing_ok=True)
            return
        except OSError:
            pass
    if last_exc is not None:
        raise last_exc


_HOST_PATH_RE = re.compile(r"(?:[A-Za-z]:\\(?:[^'\"\r\n]+)|/(?:opt|var|tmp|home|root|Users)/[^'\"\s\r\n]+)")


def _friendly_desensitization_error(exc: BaseException | str) -> str:
    """Convert raw OS/runtime exceptions into safe, customer-friendly Chinese without host paths."""
    if isinstance(exc, ProviderError):
        msg = str(exc)
    else:
        raw = str(exc or "")
        if "A readable PDF or DOCX report is required" in raw:
            return "待审核主文档仅支持 PDF (.pdf)、Word (.docx / .doc) 或 WPS (.wps) 格式（其他参考资料请在资料页作为补充附件或共享标准上传）。"
        if (
            "Local desensitization failed; no model request was made" in raw
            or "Isolated desensitize_report subprocess exited" in raw
        ):
            return "本地文档脱敏处理异常（未向外部大模型发送任何数据），请点击「重新执行文档脱敏」重试。"
        win_err = getattr(exc, "winerror", None)
        if (
            isinstance(exc, PermissionError)
            or win_err in (5, 32)
            or "WinError 5" in raw
            or "WinError 32" in raw
            or "拒绝访问" in raw
            or "Permission denied" in raw
        ):
            return "文档脱敏写入时遇到临时文件占用冲突，请点击「重新执行文档脱敏」重试。"
        msg = raw
    cleaned = _HOST_PATH_RE.sub("", msg)
    cleaned = re.sub(r"\[(?:WinError|Errno)\s*\d+\]\s*", "", cleaned)
    cleaned = re.sub(r"[:：]\s*['\"]?\s*['\"]?\s*$", "", cleaned.strip())
    if not cleaned or len(cleaned) < 4:
        return "文档脱敏处理异常，请点击「重新执行文档脱敏」重试。"
    return cleaned[:240]


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _replace_file_with_retry(tmp, path, fallback_copy=True)
    finally:
        tmp.unlink(missing_ok=True)


def _link_or_copy(source: Path, destination: Path) -> None:
    """Copy `source` into `destination` atomically without NTFS hardlinks.

    Avoiding `os.link` guarantees independent file handles (`st_nlink == 1`) so
    concurrent Windows opens on per-attempt bundles never lock `_shared` standards
    or mutate shared inodes across users.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copy2(source, tmp)
        _replace_file_with_retry(tmp, destination, fallback_copy=True)
    finally:
        tmp.unlink(missing_ok=True)


def _skill_scripts_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts"


_SKILL_CACHE: dict[str, dict[str, Any]] = {}
_POLICY_VERSION_CACHE: dict[tuple[str, int], str] = {}


def _load_desensitize_skill() -> dict[str, Any]:
    """Load `document-desensitize` modules via the deterministic 4-tier skill loader (cached per skill_dir)."""
    scripts = _skill_scripts_dir()
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import desensitize_skill_loader

    skill_dir = desensitize_skill_loader.resolve_desensitize_skill_dir()
    key = str(Path(skill_dir).resolve())
    cached = _SKILL_CACHE.get(key)
    if cached is not None:
        return cached
    loaded = {
        "skill_dir": skill_dir,
        "core": desensitize_skill_loader.load_desensitize_module("desensitize_core"),
        "bundle": desensitize_skill_loader.load_desensitize_module("desensitize_bundle"),
        "visual": desensitize_skill_loader.load_desensitize_module("desensitize_visual"),
        "report": desensitize_skill_loader.load_desensitize_module("desensitize_report"),
        "spreadsheet": desensitize_skill_loader.load_desensitize_module("desensitize_spreadsheet"),
        "text": desensitize_skill_loader.load_desensitize_module("desensitize_text"),
    }
    _SKILL_CACHE[key] = loaded
    return loaded


def _current_lab_policy_version() -> str:
    skill = _load_desensitize_skill()
    policy_path = Path(skill["skill_dir"]) / "references" / "desensitization-policy.json"
    try:
        mtime_ns = policy_path.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    cache_key = (str(policy_path), mtime_ns)
    ver = _POLICY_VERSION_CACHE.get(cache_key)
    if ver is None:
        ver = str(skill["core"].load_policy("lab-audit-report").policy_version)
        _POLICY_VERSION_CACHE[cache_key] = ver
    return ver


def get_policy_info() -> dict[str, Any]:
    """Return desensitization specification metadata for UI quick-reference drawer."""
    skill = _load_desensitize_skill()
    policy_path = Path(skill["skill_dir"]) / "references" / "desensitization-policy.json"
    raw = _read_json(policy_path)
    pol = skill["core"].load_policy("lab-audit-report")
    return {
        "policy_version": pol.policy_version,
        "profile": pol.profile,
        "declaration_version": DECLARATION_VERSION,
        "forced_categories": [
            {"id": "client_identity", "title": "1. 企业与机构身份", "examples": "委托单位、生产单位、试验/检测单位、客户名称、受检方等"},
            {"id": "supplier_identity", "title": "2. 供应链与供应商身份", "examples": "材质/材料/表面处理/一级供应商等"},
            {"id": "contact_and_address", "title": "3. 联系信息与详细地址", "examples": "委托方地址、试验/实验室/中心地址、联系人、手机、座机、传真、邮箱等"},
            {"id": "oem_and_vehicle", "title": "4. 主机厂与保密车型/项目", "examples": "车厂、OEM、车型、整车项目、项目名称、保密代号等"},
            {"id": "sample_description", "title": "5. 样品/零件保密名称与描述", "examples": "样品名称、规格、零件名称、被测件名称等"},
            {"id": "personal_and_signature", "title": "6. 个人身份与手写签名", "examples": "编制/审核/批准人姓名与手写签名、身份证号、工号等"},
            {"id": "visual_elements", "title": "7. 图片与视觉敏感元素", "examples": "机构/客户 Logo、手写签名图、扫描件/照片敏感文字与车标、EXIF 路径"},
            {"id": "document_metadata", "title": "8. 文档隐藏元数据与批注", "examples": "作者/公司属性、批注/修订者姓名、源本地路径"},
        ],
        "retained_whitelist": [
            {"title": "编号与版本标识", "examples": "报告编号、委托单号、合同号、软硬件版本号"},
            {"title": "样品与零件编码", "examples": "样品编号、零件号（Part No.）、批次号、样品数量"},
            {"title": "标准与测试技术内容", "examples": "检测项目、标准号与版本、方法、评判要求、工艺"},
            {"title": "设备与日期时间链", "examples": "设备名称/内部编号、校准有效期、收样/检测/签发日期"},
            {"title": "实测数据、印章与照片主体", "examples": "实测数值/单位/结论、检测章、照片中样品标签与缺陷主体"},
        ],
        "raw_policy_version": raw.get("policy_version") or pol.policy_version,
    }


def _ocr_cache_root(host: Any) -> Path:
    """Shared OCR cache directory strictly for shared library standards."""
    return standards_service.shared_root(host) / ".ocr-cache"


def _doc_ocr_cache_dir(doc_root: Path) -> Path:
    """Per-document isolated OCR cache directory (destroyed when user deletes the document)."""
    return doc_root / ".ocr-cache"


def _can_view_raw_standard(context: Any) -> bool:
    """Return True iff caller has library management privileges to inspect un-desensitized shared standards."""
    if context is None:
        return True
    return bool(
        standards_service.can_operation(context, "library.manage")
        or standards_service.access_values(context)[0]
    )


def _strip_diff_before(diffs: Any) -> list[dict[str, Any]]:
    """Strip raw pre-redaction `before` strings from shared standard diffs for non-manager callers."""
    if not isinstance(diffs, list):
        return []
    sanitized: list[dict[str, Any]] = []
    for entry in diffs:
        if not isinstance(entry, dict):
            continue
        clean = {k: v for k, v in entry.items() if k != "before"}
        raw_before = entry.get("before")
        if isinstance(raw_before, str) and raw_before and "before_len" not in clean:
            clean["before_len"] = len(raw_before)
        sanitized.append(clean)
    return sanitized


def _doc_dir(host: Any, document_id: str, document: dict[str, Any] | None = None) -> Path:
    return resolve_owned_document_dir(host, document, str(document_id))


def _user_id(context: Any) -> str:
    return str(getattr(context, "user_id", "") or getattr(getattr(context, "host", context), "user", None) and getattr(context.host.user, "user_id", "") or "")


def _user_display_name(context: Any) -> str:
    host_user = getattr(getattr(context, "host", None), "user", None)
    for obj in (context, host_user):
        if obj is None:
            continue
        for attr in ("display_name", "username", "user_name"):
            val = str(getattr(obj, attr, "") or "").strip()
            if val:
                return val
    return _user_id(context)


def _normalize_custom_terms(value: Any) -> list[str]:
    if value is None:
        return []
    raw_items: list[str] = []
    if isinstance(value, str):
        for sep in ("\r\n", "\n", "；", ";", "，", ",", "、"):
            value = value.replace(sep, "\n")
        raw_items = value.splitlines()
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            if isinstance(item, str):
                raw_items.append(item)
    cleaned: list[str] = []
    seen: set[str] = set()
    for term in raw_items:
        t = term.strip()
        if (len(t) >= 2 or (len(t) == 1 and ord(t) > 127)) and t.casefold() not in seen:
            seen.add(t.casefold())
            cleaned.append(t)
    return cleaned


def _file_contains_any_term_fast(file_path: Path, terms: list[str]) -> bool:
    """Fast (<5ms) text check on an already-desensitized standard/attachment to skip no-op re-desensitization."""
    if not terms or not file_path.is_file():
        return False
    skill = _load_desensitize_skill()
    patterns = [skill["report"]._compile_custom_word_pattern(t) for t in terms if t]
    if not patterns:
        return False
    ext = file_path.suffix.lower()
    try:
        if ext == ".pdf":
            import pymupdf
            with _PYMUPDF_LOCK:
                with pymupdf.open(str(file_path)) as pdf_doc:
                    for pg in pdf_doc:
                        txt = pg.get_text("text") or ""
                        if not txt:
                            continue
                        compact = txt.replace("\n", "").replace("\r", "")
                        if any(p.search(txt) or p.search(compact) for p in patterns):
                            return True
            return False
        if ext == ".docx":
            with zipfile.ZipFile(file_path, "r") as zf:
                for nm in zf.namelist():
                    if nm.startswith("word/") and nm.endswith(".xml"):
                        raw_xml = zf.read(nm).decode("utf-8", errors="ignore")
                        plain = html.unescape(re.sub(r"<[^>]+>", "", raw_xml))
                        if any(p.search(plain) for p in patterns):
                            return True
            return False
        if ext in SPREADSHEET_EXTENSIONS:
            with zipfile.ZipFile(file_path, "r") as zf:
                for nm in zf.namelist():
                    if (nm == "xl/sharedStrings.xml" or (nm.startswith("xl/worksheets/") and nm.endswith(".xml"))):
                        raw_xml = zf.read(nm).decode("utf-8", errors="ignore")
                        plain = html.unescape(re.sub(r"<[^>]+>", " ", raw_xml))
                        if any(p.search(plain) for p in patterns):
                            return True
            return False
        if ext in IMAGE_EXTENSIONS:
            return True
        raw_txt = file_path.read_text(encoding="utf-8", errors="ignore")
        return any(p.search(raw_txt) for p in patterns)
    except Exception:
        return True


def _normalize_manual_boxes(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for idx, entry in enumerate(value):
        if not isinstance(entry, dict):
            continue
        bbox = entry.get("bbox")
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            continue
        try:
            x0, y0, x1, y1 = [float(v) for v in bbox]
        except (TypeError, ValueError):
            continue
        if x1 < x0:
            x0, x1 = x1, x0
        if y1 < y0:
            y0, y1 = y1, y0
        x0, y0 = max(0.0, min(1.0, x0)), max(0.0, min(1.0, y0))
        x1, y1 = max(0.0, min(1.0, x1)), max(0.0, min(1.0, y1))
        if (x1 - x0) < 0.002 or (y1 - y0) < 0.002:
            continue
        page_raw = entry.get("page")
        page = int(page_raw) if isinstance(page_raw, int) and page_raw >= 1 else 1
        box_id = str(entry.get("box_id") or f"man-{idx + 1}-{uuid.uuid4().hex[:8]}")
        result.append({
            "box_id": box_id,
            "page": page,
            "bbox": [round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5)],
            "reason": str(entry.get("reason") or "人工框选涂黑")[:80],
            "enabled": bool(entry.get("enabled", True)),
            "source": "manual",
        })
    return result


def _count_redactions(stats: dict[str, Any]) -> int:
    if not isinstance(stats, dict):
        return 0
    # PDF reports from desensitize_pdf: redacted_regions already sums text + signatures + header images + OCR + manual boxes
    if isinstance(stats.get("redacted_regions"), int):
        return max(0, int(stats.get("redacted_regions") or 0)) + max(0, int(stats.get("removed_signature_widgets") or 0))
    # Images from desensitize_image: applied_boxes already equals ocr_masked_boxes + manual_boxes
    if isinstance(stats.get("applied_boxes"), int):
        return max(0, int(stats.get("applied_boxes") or 0))
    # Spreadsheets from desensitize_spreadsheet: redacted_cells counts every modified cell (including inline PII cells)
    if stats.get("type") == "spreadsheet" or ("sheets" in stats and isinstance(stats.get("redacted_cells"), int)):
        return max(0, int(stats.get("redacted_cells") or 0))
    total = 0
    for key in (
        "redacted_fields", "redacted_table_cells", "redacted_images", "redacted_custom_terms",
        "redacted_manual_boxes", "redacted_ocr_boxes", "redacted_cells", "redacted_lines",
        "redacted_paragraphs", "redacted_partial_words", "removed_images",
        "ocr_masked_boxes", "manual_boxes", "redacted_inline_pii", "redacted_form_pairs",
    ):
        val = stats.get(key)
        if isinstance(val, int) and val > 0:
            total += val
    return total


def _is_contained(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def is_document_preparing(store: HostDocumentRepository, document_id: str) -> bool:
    active = _PREPARE_TASKS.get((store.task_scope, str(document_id)))
    return active is not None and not active[1].done()


# ---------------------------------------------------------------------------
# Preview helpers (on-demand PDF page render, Excel diff, Text diff, Image)
# ---------------------------------------------------------------------------


def _render_pdf_page_preview(
    pdf_path: Path,
    cache_dir: Path,
    cache_key: str,
    page: int = 1,
    dpi: int = 130,
) -> tuple[bytes, dict[str, str]]:
    import io
    from PIL import Image
    import pymupdf

    if not pdf_path.is_file():
        raise ProviderError("PDF preview file not found.", status_code=404, code="file_not_found")
    dpi = max(72, min(int(dpi or 130), 220))
    cache_dir.mkdir(parents=True, exist_ok=True)
    req_page = max(1, int(page or 1))
    cache_key = hashlib.sha256(cache_key.encode()).hexdigest()[:32]
    fast_png = cache_dir / f"{cache_key}_p{req_page}_d{dpi}.png"
    fast_meta = cache_dir / f"{cache_key}_p{req_page}_d{dpi}.json"
    if fast_png.is_file() and fast_meta.is_file():
        try:
            cached_headers = json.loads(fast_meta.read_text(encoding="utf-8"))
            if isinstance(cached_headers, dict) and cached_headers.get("X-Page-Count"):
                return fast_png.read_bytes(), {str(k): str(v) for k, v in cached_headers.items()}
        except (OSError, ValueError):
            pass

    raw_samples: bytes | None = None
    pix_w = 0
    pix_h = 0
    with _PYMUPDF_LOCK:
        with pymupdf.open(str(pdf_path)) as doc:
            page_count = int(doc.page_count)
            if page_count < 1:
                raise ProviderError("PDF has no pages.", status_code=422, code="invalid_pdf")
            page_idx = max(1, min(req_page, page_count)) - 1
            p = doc[page_idx]
            rect = p.rect
            headers = {
                "X-Page-Count": str(page_count),
                "X-Page-Number": str(page_idx + 1),
                "X-Page-Width": str(round(float(rect.width), 2)),
                "X-Page-Height": str(round(float(rect.height), 2)),
                "Cache-Control": "private, max-age=300",
                "X-Content-Type-Options": "nosniff",
            }
            cache_file = cache_dir / f"{cache_key}_p{page_idx + 1}_d{dpi}.png"
            meta_file = cache_dir / f"{cache_key}_p{page_idx + 1}_d{dpi}.json"
            if cache_file.is_file():
                cached_bytes = cache_file.read_bytes()
            else:
                cached_bytes = None
                pix = p.get_pixmap(dpi=dpi, alpha=False)
                pix_w, pix_h = pix.width, pix.height
                raw_samples = bytes(pix.samples)

    if cached_bytes is not None:
        try:
            if not meta_file.is_file():
                meta_file.write_text(json.dumps(headers, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return cached_bytes, headers

    buf = io.BytesIO()
    Image.frombytes("RGB", (pix_w, pix_h), raw_samples or b"").save(buf, format="PNG", compress_level=3)
    png_bytes = buf.getvalue()
    tmp = cache_dir / f".{os.urandom(12).hex()}.tmp"
    try:
        tmp.write_bytes(png_bytes)
        _replace_file_with_retry(tmp, cache_file, retries=6, fallback_copy=False)
        meta_file.write_text(json.dumps(headers, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
    return png_bytes, headers


def _resolve_converted_preview_source(
    desensitized_path: Path,
    original_path: Path | None,
    *,
    kind: str,
) -> tuple[Path | None, tempfile.TemporaryDirectory[str] | None]:
    """Return an OOXML `.docx` or `.xlsx` counterpart for legacy `.doc`/`.wps`/`.xls`/`.et` preview."""
    if original_path is None or not original_path.is_file():
        return None, None
    ext = original_path.suffix.lower()
    if kind == "docx":
        if ext == ".docx" and zipfile.is_zipfile(original_path):
            return original_path, None
        sibling = desensitized_path.parent / "converted_source.docx"
        if sibling.is_file() and zipfile.is_zipfile(sibling):
            return sibling, None
        scripts = _skill_scripts_dir()
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        from extract_report import ensure_docx_file
        tmp = tempfile.TemporaryDirectory(prefix="preview-docx-")
        return ensure_docx_file(original_path, Path(tmp.name)), tmp
    if ext in {".xlsx", ".xlsm"} and zipfile.is_zipfile(original_path):
        return original_path, None
    sibling_x = desensitized_path.parent / "converted_source.xlsx"
    if sibling_x.is_file() and zipfile.is_zipfile(sibling_x):
        return sibling_x, None
    scripts = _skill_scripts_dir()
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from extract_report import ensure_xlsx_file
    tmp = tempfile.TemporaryDirectory(prefix="preview-xlsx-")
    return ensure_xlsx_file(original_path, Path(tmp.name)), tmp


def _build_spreadsheet_preview(
    desensitized_path: Path,
    original_path: Path | None,
    *,
    mode: str = "desensitized",
    max_rows: int = 120,
    max_cols: int = 24,
    diff_preview: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    import openpyxl

    tmp_dir: tempfile.TemporaryDirectory[str] | None = None
    try:
        resolved_orig = None
        if mode == "original" and original_path and original_path.is_file():
            resolved_orig, tmp_dir = _resolve_converted_preview_source(
                desensitized_path, original_path, kind="xlsx",
            )
        target = resolved_orig if (mode == "original" and resolved_orig and resolved_orig.is_file()) else desensitized_path
        if not target.is_file():
            raise ProviderError("Spreadsheet file not found.", status_code=404, code="file_not_found")
        wb = openpyxl.load_workbook(str(target), read_only=True, data_only=True)
        sheets_out: list[dict[str, Any]] = []
        try:
            for ws in wb.worksheets[:12]:
                rows_out: list[list[str]] = []
                total_rows = ws.max_row or 0
                for r_idx, row in enumerate(ws.iter_rows(min_row=1, max_row=max_rows, max_col=max_cols, values_only=True), 1):
                    cells = ["" if v is None else str(v)[:200] for v in row]
                    if any(c.strip() for c in cells) or r_idx <= 5:
                        rows_out.append(cells)
                sheets_out.append({
                    "name": ws.title,
                    "total_rows": total_rows,
                    "truncated": total_rows > max_rows,
                    "rows": rows_out,
                })
        finally:
            wb.close()
        return {
            "preview_type": "spreadsheet",
            "mode": mode,
            "sheets": sheets_out,
            "diff_preview": list(diff_preview or [])[:100],
        }
    finally:
        if tmp_dir is not None:
            tmp_dir.cleanup()


def _build_text_preview(
    desensitized_path: Path,
    original_path: Path | None,
    *,
    mode: str = "desensitized",
    max_chars: int = 60000,
    diff_preview: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    target = original_path if (mode == "original" and original_path and original_path.is_file()) else desensitized_path
    if not target.is_file():
        raise ProviderError("Text file not found.", status_code=404, code="file_not_found")
    raw = target.read_text(encoding="utf-8", errors="replace")
    return {
        "preview_type": "text",
        "mode": mode,
        "content": raw[:max_chars],
        "truncated": len(raw) > max_chars,
        "total_chars": len(raw),
        "diff_preview": list(diff_preview or [])[:100],
    }


def _extract_docx_table_struct(tbl_el: Any, depth: int = 0) -> dict[str, Any]:
    """Parse a Word `<w:tbl>` into rows with exact `colspan` (`gridSpan`), `rowspan` (`vMerge`), and nested sub-tables."""
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    raw_rows: list[list[dict[str, Any]]] = []
    for tr in tbl_el.findall(f"{w_ns}tr")[:120]:
        row_cells: list[dict[str, Any]] = []
        col_cursor = 0
        for tc in tr.findall(f"{w_ns}tc")[:32]:
            colspan = 1
            vmerge_state = ""  # "", "restart", "continue"
            tc_pr = tc.find(f"{w_ns}tcPr")
            if tc_pr is not None:
                gs = tc_pr.find(f"{w_ns}gridSpan")
                if gs is not None:
                    try:
                        colspan = max(1, int(gs.get(f"{w_ns}val") or 1))
                    except (TypeError, ValueError):
                        colspan = 1
                vm = tc_pr.find(f"{w_ns}vMerge")
                if vm is not None:
                    vm_val = str(vm.get(f"{w_ns}val") or "").strip().lower()
                    vmerge_state = "restart" if vm_val == "restart" else "continue"

            para_lines: list[str] = []
            sub_tables: list[dict[str, Any]] = []
            has_drawing = False
            for child in tc:
                tag = str(child.tag)
                if tag == f"{w_ns}p":
                    if any(str(n.tag).endswith(("}drawing", "}pict")) for n in child.iter()):
                        has_drawing = True
                    p_txt = "".join(t.text or "" for t in child.iter(f"{w_ns}t")).strip()
                    if p_txt:
                        para_lines.append(p_txt)
                elif tag == f"{w_ns}tbl" and depth < 2:
                    sub_tables.append(_extract_docx_table_struct(child, depth + 1))

            cell_text = "\n".join(para_lines)
            row_cells.append({
                "col": col_cursor,
                "colspan": colspan,
                "rowspan": 1,
                "vmerge": vmerge_state,
                "text": cell_text[:2000],
                "has_image": has_drawing,
                "subtables": sub_tables,
                "skip": False,
            })
            col_cursor += colspan
        if row_cells:
            raw_rows.append(row_cells)

    # Resolve vertical merges (`vMerge="continue"` OR WPS-style consecutive `vMerge="restart"` with identical text)
    active_by_col: dict[tuple[int, int], dict[str, Any]] = {}
    for row in raw_rows:
        next_active: dict[tuple[int, int], dict[str, Any]] = {}
        for cell in row:
            key = (cell["col"], cell["colspan"])
            vm = cell["vmerge"]
            prev = active_by_col.get(key)
            if vm == "continue" and prev is not None:
                prev["rowspan"] += 1
                cell["skip"] = True
                next_active[key] = prev
            elif (
                vm == "restart"
                and prev is not None
                and not cell["subtables"]
                and not prev["subtables"]
                and cell["text"] == prev["text"]
            ):
                prev["rowspan"] += 1
                cell["skip"] = True
                next_active[key] = prev
            elif vm == "restart":
                next_active[key] = cell
        active_by_col = next_active

    clean_rows: list[list[dict[str, Any]]] = []
    for row in raw_rows:
        visible = [
            {
                "text": c["text"],
                "colspan": c["colspan"],
                "rowspan": c["rowspan"],
                **({"has_image": True} if c["has_image"] else {}),
                **({"subtables": c["subtables"]} if c["subtables"] else {}),
            }
            for c in row
            if not c["skip"]
        ]
        if visible:
            clean_rows.append(visible)
    return {"rows": clean_rows}


def _mark_changed_docx_table_cells(des_tbl: dict[str, Any], orig_tbl: dict[str, Any]) -> None:
    des_rows = des_tbl.get("rows") or []
    orig_rows = orig_tbl.get("rows") or []
    for r_idx, d_row in enumerate(des_rows):
        o_row = orig_rows[r_idx] if r_idx < len(orig_rows) else []
        for c_idx, d_cell in enumerate(d_row):
            o_cell = o_row[c_idx] if c_idx < len(o_row) else None
            if o_cell is not None:
                if d_cell.get("text") != o_cell.get("text") or bool(d_cell.get("has_image")) != bool(o_cell.get("has_image")):
                    d_cell["masked"] = True
                d_subs = d_cell.get("subtables") or []
                o_subs = o_cell.get("subtables") or []
                for s_idx, d_sub in enumerate(d_subs):
                    if s_idx < len(o_subs):
                        _mark_changed_docx_table_cells(d_sub, o_subs[s_idx])


def _build_docx_preview(
    desensitized_path: Path,
    original_path: Path | None,
    *,
    mode: str = "desensitized",
    max_chars: int = 60000,
    diff_preview: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    import docx

    has_orig = bool(original_path and original_path.is_file())
    resolved_orig: Path | None = None
    tmp_dir: tempfile.TemporaryDirectory[str] | None = None
    if has_orig:
        try:
            resolved_orig, tmp_dir = _resolve_converted_preview_source(
                desensitized_path, original_path, kind="docx",
            )
        except Exception:
            resolved_orig = None
    try:
        target = resolved_orig if (mode == "original" and resolved_orig and resolved_orig.is_file()) else desensitized_path
        if not target.is_file():
            raise ProviderError("DOCX file not found.", status_code=404, code="file_not_found")
        document = docx.Document(str(target))
        orig_doc = (
            docx.Document(str(resolved_orig))
            if (mode != "original" and resolved_orig is not None and resolved_orig.is_file() and resolved_orig.resolve() != target.resolve())
            else None
        )
    finally:
        if tmp_dir is not None:
            tmp_dir.cleanup()
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    headers_out: list[dict[str, Any]] = []
    seen_hdr_texts: set[str] = set()
    for sec in document.sections[:3]:
        hdr = sec.header
        if hdr is None:
            continue
        for child in hdr._element:
            tag = str(child.tag)
            if tag == f"{w_ns}tbl":
                t_struct = _extract_docx_table_struct(child, 0)
                sig = json.dumps(t_struct, ensure_ascii=False)
                if t_struct["rows"] and sig not in seen_hdr_texts:
                    seen_hdr_texts.add(sig)
                    headers_out.append({"type": "table", **t_struct})
            elif tag == f"{w_ns}p":
                p_txt = "".join(t.text or "" for t in child.iter(f"{w_ns}t")).strip()
                has_img = any(str(n.tag).endswith(("}drawing", "}pict")) for n in child.iter())
                if (p_txt or has_img) and p_txt not in seen_hdr_texts:
                    if p_txt:
                        seen_hdr_texts.add(p_txt)
                    headers_out.append({"type": "paragraph", "text": p_txt, **({"has_image": True} if has_img else {})})

    orig_body_tables = (
        [ch for ch in orig_doc.element.body if str(ch.tag) == f"{w_ns}tbl"]
        if orig_doc is not None
        else []
    )
    blocks_out: list[dict[str, Any]] = []
    fallback_lines: list[str] = []
    table_counter = 0
    for child in document.element.body:
        tag = str(child.tag)
        if tag == f"{w_ns}p":
            p_txt = "".join(t.text or "" for t in child.iter(f"{w_ns}t")).strip()
            if p_txt:
                blocks_out.append({"type": "paragraph", "text": p_txt[:4000]})
                fallback_lines.append(p_txt)
        elif tag == f"{w_ns}tbl":
            table_counter += 1
            if table_counter <= 40:
                t_struct = _extract_docx_table_struct(child, 0)
                if orig_doc is not None and (table_counter - 1) < len(orig_body_tables):
                    orig_struct = _extract_docx_table_struct(orig_body_tables[table_counter - 1], 0)
                    _mark_changed_docx_table_cells(t_struct, orig_struct)
                if t_struct["rows"]:
                    blocks_out.append({"type": "table", **t_struct})
                    for r in t_struct["rows"]:
                        line_txt = " | ".join(c["text"].replace("\n", " ") for c in r if c.get("text"))
                        if line_txt:
                            fallback_lines.append(line_txt)

    text = "\n".join(fallback_lines)
    return {
        "preview_type": "docx",
        "mode": mode,
        "exact_cell_mask": orig_doc is not None,
        "headers": headers_out,
        "blocks": blocks_out,
        "content": text[:max_chars],
        "truncated": len(text) > max_chars,
        "total_chars": len(text),
        "diff_preview": list(diff_preview or [])[:100],
    }


def _sync_embedded_image_into_workbook(
    workbook_path: Path,
    *,
    sheet_name: str,
    image_index: int,
    new_image_path: Path | None,
    remove_image: bool = False,
) -> str:
    """Update or remove a specific embedded image in a desensitized Excel workbook and return its new SHA-256."""
    import openpyxl

    wb = openpyxl.load_workbook(str(workbook_path))
    try:
        if sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            ws_images = getattr(ws, "_images", None)
            if isinstance(ws_images, list) and 1 <= image_index <= len(ws_images):
                if remove_image:
                    # Replace with a tiny transparent/solid placeholder OR drop from list
                    ws_images.pop(image_index - 1)
                elif new_image_path is not None and new_image_path.is_file():
                    ws_images[image_index - 1].ref = io.BytesIO(new_image_path.read_bytes())
        tmp = workbook_path.with_name(f".{workbook_path.name}.{uuid.uuid4().hex}.tmp")
        wb.save(str(tmp))
        _replace_file_with_retry(tmp, workbook_path, fallback_copy=True)
    finally:
        wb.close()
    return _sha256_file(workbook_path)


# ---------------------------------------------------------------------------
# Track A: Shared Standards Library Pre-Desensitization (PR-2)
# ---------------------------------------------------------------------------


def standard_desensitized_dir(record_dir: Path) -> Path:
    return record_dir / "preprocessed" / "desensitized"


def load_valid_standard_desensitization(record_dir: Path, expected_source_sha: str) -> dict[str, Any] | None:
    """Return a valid pre-desensitized manifest for a shared standard in < 50ms when cache hits."""
    des_dir = standard_desensitized_dir(record_dir)
    manifest_path = des_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    manifest = _read_json(manifest_path)
    if not manifest:
        return None
    if expected_source_sha and str(manifest.get("source_sha256") or "").lower() != expected_source_sha.lower():
        return None
    current_pol_ver = _current_lab_policy_version()
    if not manifest.get("replaced_by_user") and str(manifest.get("policy_version") or "") != current_pol_ver:
        return None
    des_file = Path(str(manifest.get("desensitized_file") or ""))
    if not des_file.is_absolute():
        des_file = des_dir / des_file
    if not _is_contained(des_file, record_dir) or not des_file.is_file():
        return None
    manifest["desensitized_path"] = str(des_file.resolve())
    return manifest


def _standard_db_summary(manifest: dict[str, Any]) -> dict[str, Any]:
    warnings = manifest.get("residual_warnings") or []
    return {
        "policy_version": str(manifest.get("policy_version") or ""),
        "redaction_count": int(manifest.get("redaction_count") or 0),
        "residual_warning_count": len(warnings),
        "ocr_status": str(manifest.get("ocr_status") or "not_applicable"),
        "embedded_image_count": len(manifest.get("extracted_images") or []),
        "custom_terms_count": len(manifest.get("custom_terms") or []),
        "manual_box_count": len(manifest.get("manual_boxes") or []),
        "replaced_by_user": bool(manifest.get("replaced_by_user")),
        "library_confirmed": bool(manifest.get("library_confirmed")),
        "confirmed_by": str(manifest.get("confirmed_by") or ""),
        "confirmed_at": str(manifest.get("confirmed_at") or ""),
        "updated_at": str(manifest.get("updated_at") or ""),
    }


def pre_desensitize_standard_sync(
    record_dir: Path,
    source_path: Path,
    file_name: str,
    *,
    custom_terms: list[str] | None = None,
    disabled_box_ids: list[str] | None = None,
    manual_boxes: list[dict[str, Any]] | None = None,
    enable_ocr: bool = True,
    ocr_cache_dir: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Run local pre-desensitization for one shared standard and persist manifest under preprocessed/desensitized/."""
    source_path = source_path.resolve()
    source_sha = _sha256_file(source_path)
    norm_terms = _normalize_custom_terms(custom_terms)
    norm_disabled = sorted({str(x).strip() for x in (disabled_box_ids or []) if str(x).strip()})
    norm_manual = _normalize_manual_boxes(manual_boxes)
    has_overrides = bool(norm_terms or norm_disabled or norm_manual)

    if not force and not has_overrides:
        cached = load_valid_standard_desensitization(record_dir, source_sha)
        if cached is not None:
            return {**cached, "reused": True}

    des_dir = standard_desensitized_dir(record_dir)
    des_dir.mkdir(parents=True, exist_ok=True)
    # Clear old preview cache since output will change
    shutil.rmtree(des_dir / "preview-cache", ignore_errors=True)
    skill = _load_desensitize_skill()
    result = skill["bundle"].desensitize_file(
        source_path,
        des_dir,
        profile="lab-audit-report",
        custom_terms=norm_terms or None,
        enable_ocr=enable_ocr,
        ocr_cache_dir=ocr_cache_dir or (record_dir.parents[1] / ".ocr-cache"),
        disabled_box_ids=set(norm_disabled) if norm_disabled else None,
        manual_boxes=norm_manual or None,
    )
    out_file = Path(str(result["output"])).resolve()
    warnings = list(result.get("residual_warnings") or [])
    stats = {
        k: v for k, v in result.items()
        if k not in {
            "file", "output", "residual_warnings", "ocr_boxes", "boxes",
            "diff_preview", "extracted_images", "signature_presence",
        }
    }
    page_count = stats.get("pages")
    if page_count is None and out_file.suffix.lower() == ".pdf":
        try:
            import pymupdf
            with _PYMUPDF_LOCK:
                with pymupdf.open(str(out_file)) as pdf_doc:
                    page_count = int(pdf_doc.page_count)
        except Exception:
            page_count = None
    des_status = "pending_review" if warnings else "ready"
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "source_sha256": source_sha,
        "policy_version": str(result.get("policy_version") or ""),
        "profile": str(result.get("profile") or "lab-audit-report"),
        "file_name": file_name,
        "extension": out_file.suffix.lower(),
        "desensitized_file": out_file.name,
        "desensitized_path": str(out_file),
        "desensitized_sha256": str(result.get("desensitized_sha256") or _sha256_file(out_file)),
        "desensitization_status": des_status,
        "page_count": page_count,
        "redaction_count": _count_redactions(stats),
        "stats": stats,
        "residual_warnings": warnings,
        "ocr_boxes": list(result.get("ocr_boxes") or result.get("boxes") or []),
        "ocr_status": str(result.get("ocr_status") or "not_applicable"),
        "diff_preview": list(result.get("diff_preview") or []),
        "extracted_images": list(result.get("extracted_images") or []),
        "custom_terms": norm_terms,
        "disabled_box_ids": norm_disabled,
        "manual_boxes": norm_manual,
        "replaced_by_user": False,
        "library_confirmed": False,
        "confirmed_by": "",
        "confirmed_at": "",
        "updated_at": _now(),
    }
    _write_json(des_dir / "manifest.json", manifest)
    return {**manifest, "reused": False}


async def _persist_standard_desensitization_metadata(
    host: Any, standard_id: str, manifest: dict[str, Any],
) -> dict[str, Any] | None:
    return await standards_service.update_standard(
        host,
        standard_id,
        desensitization_status=str(manifest.get("desensitization_status") or "ready"),
        desensitized_sha256=str(manifest.get("desensitized_sha256") or ""),
        desensitization_summary=_standard_db_summary(manifest),
    )


async def _rebuild_standard_indexes_from_desensitized(
    host: Any, record: dict[str, Any], manifest: dict[str, Any],
) -> None:
    """Re-extract preprocessed indexes/rule plans from the updated desensitized standard file."""
    standard_id = str(record["id"])
    record_dir = standards_service.standard_dir(host, standard_id)
    des_path = Path(str(manifest["desensitized_path"])).resolve()
    source_sha = str(manifest.get("source_sha256") or record.get("sha256") or "")
    des_sha = str(manifest.get("desensitized_sha256") or "")
    category = standards_service.material_type(record)
    scripts = _skill_scripts_dir()
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    if category == "audit_rules":
        from selected_rules import read_rule_document
        rules = await run_in_bg_desens(
            read_rule_document, des_path, document_id=standard_id,
            file_name=record["file_name"], rule_sheets=record.get("rule_sheets"),
        )
        existing_plan = await run_in_bg_desens(
            standards_service._load_valid_execution_plan, record_dir, source_sha, record.get("rule_sheets"),
        )
        existing_direct = {
            str(r.get("rule_id")) for r in (existing_plan or {}).get("rules", [])
            if isinstance(r, dict) and r.get("admin_approved_direct")
        }
        await run_in_bg_desens(
            standards_service._write_preprocessed_artifact, record_dir, category, source_sha,
            rules=rules, rule_sheets=record.get("rule_sheets"), existing_direct_ids=existing_direct,
            desensitized_sha256=des_sha,
        )
        # Invalidate cached rule_pack.json so next audit parses updated desensitized rules
        (standards_service._preprocessed_dir(record_dir) / "rule_pack.json").unlink(missing_ok=True)
    else:
        from audit_materials import read_material
        material = await run_in_bg_desens(read_material, des_path)
        material_indexed = {**material, "sha256": source_sha, "desensitized_sha256": des_sha}
        await run_in_bg_desens(
            standards_service._write_preprocessed_artifact, record_dir, category, source_sha,
            material=material_indexed, desensitized_sha256=des_sha,
        )


def _public_standard_desensitization(
    context: Any, standard: dict[str, Any], manifest: dict[str, Any] | None,
) -> dict[str, Any]:
    can_manage = standards_service.can_operation(context, "library.manage") or standards_service.access_values(context)[0]
    if manifest is None:
        return {
            "standard_id": standard["id"],
            "file_name": standard.get("file_name") or "",
            "material_type": standards_service.material_type(standard),
            "desensitization_status": str(standard.get("desensitization_status") or "not_prepared"),
            "prepared": False,
            "can_manage": can_manage,
            "policy_info": get_policy_info(),
        }
    images_public = []
    for idx, img in enumerate(manifest.get("extracted_images") or [], 1):
        if not isinstance(img, dict):
            continue
        images_public.append({
            "image_id": f"img_{idx}",
            "sheet": str(img.get("sheet") or ""),
            "ocr_status": str(img.get("ocr_status") or "not_applicable"),
            "boxes": list(img.get("boxes") or []),
            "residual_warnings": list(img.get("residual_warnings") or []),
            "desensitized_sha256": str(img.get("desensitized_sha256") or ""),
        })
    return {
        "standard_id": standard["id"],
        "file_name": standard.get("file_name") or "",
        "extension": str(manifest.get("extension") or standard.get("extension") or ""),
        "material_type": standards_service.material_type(standard),
        "prepared": True,
        "desensitization_status": str(manifest.get("desensitization_status") or "ready"),
        "source_sha256": str(manifest.get("source_sha256") or ""),
        "desensitized_sha256": str(manifest.get("desensitized_sha256") or ""),
        "policy_version": str(manifest.get("policy_version") or ""),
        "page_count": manifest.get("page_count"),
        "redaction_count": int(manifest.get("redaction_count") or 0),
        "stats": manifest.get("stats") or {},
        "residual_warnings": list(manifest.get("residual_warnings") or []),
        "ocr_boxes": list(manifest.get("ocr_boxes") or []),
        "ocr_status": str(manifest.get("ocr_status") or "not_applicable"),
        "diff_preview": (
            list(manifest.get("diff_preview") or [])
            if can_manage
            else _strip_diff_before(manifest.get("diff_preview"))
        ),
        "extracted_images": images_public,
        "custom_terms": list(manifest.get("custom_terms") or []),
        "disabled_box_ids": list(manifest.get("disabled_box_ids") or []),
        "manual_boxes": list(manifest.get("manual_boxes") or []),
        "replaced_by_user": bool(manifest.get("replaced_by_user")),
        "library_confirmed": bool(manifest.get("library_confirmed")),
        "confirmed_by": str(manifest.get("confirmed_by") or ""),
        "confirmed_at": str(manifest.get("confirmed_at") or ""),
        "updated_at": str(manifest.get("updated_at") or ""),
        "can_manage": can_manage,
        "policy_info": get_policy_info(),
    }


async def get_standard_desensitization(
    context: Any, standard_id: str, *, auto_prepare: bool = False,
) -> dict[str, Any]:
    standard = await standards_service.require_standard_access(context, standard_id)
    record_dir = standards_service.standard_dir(context.host, standard_id)
    source_sha = str(standard.get("sha256") or "")
    manifest = await run_in_bg_preview(load_valid_standard_desensitization, record_dir, source_sha)
    if manifest is None and auto_prepare:
        source_path = standards_service._contained_file(
            Path(str(standard.get("file_path") or "")), record_dir,
        )
        manifest = await run_in_bg_desens(
            pre_desensitize_standard_sync,
            record_dir, source_path, str(standard.get("file_name") or source_path.name),
            ocr_cache_dir=_ocr_cache_root(context.host),
        )
        await _persist_standard_desensitization_metadata(context.host, standard_id, manifest)
    return _public_standard_desensitization(context, standard, manifest)


async def preview_standard_desensitization(
    context: Any, standard_id: str, *, mode: str = "desensitized", page: int = 1,
    image_id: str = "", dpi: int = 130,
) -> tuple[str, Any, dict[str, str]]:
    """Return ('binary', bytes, headers) or ('json', payload, headers) for a standard's preview."""
    standard = await standards_service.require_standard_access(context, standard_id)
    can_manage = _can_view_raw_standard(context)
    if not can_manage:
        mode = "desensitized"
    record_dir = standards_service.standard_dir(context.host, standard_id)
    source_path = standards_service._contained_file(
        Path(str(standard.get("file_path") or "")), record_dir,
    )
    source_sha = str(standard.get("sha256") or "") or await run_in_bg_preview(_sha256_file, source_path)
    manifest = await run_in_bg_preview(load_valid_standard_desensitization, record_dir, source_sha)
    if manifest is None:
        manifest = await run_in_bg_desens(
            pre_desensitize_standard_sync, record_dir, source_path,
            str(standard.get("file_name") or source_path.name),
            ocr_cache_dir=_ocr_cache_root(context.host),
        )
        await _persist_standard_desensitization_metadata(context.host, standard_id, manifest)

    des_dir = standard_desensitized_dir(record_dir)
    des_path = Path(str(manifest["desensitized_path"])).resolve()
    orig_for_preview = source_path if can_manage else None
    diffs_for_preview = (
        manifest.get("diff_preview")
        if can_manage
        else _strip_diff_before(manifest.get("diff_preview"))
    )
    if image_id:
        imgs = manifest.get("extracted_images") or []
        idx = int(image_id.replace("img_", "")) - 1 if image_id.startswith("img_") and image_id[4:].isdigit() else -1
        if not (0 <= idx < len(imgs)):
            raise ProviderError("Embedded image not found.", status_code=404, code="image_not_found")
        entry = imgs[idx]
        img_path = Path(str(entry.get("original_path") if (mode == "original" and can_manage) else entry.get("desensitized_path") or ""))
        if not _is_contained(img_path, record_dir) or not img_path.is_file():
            raise ProviderError("Embedded image file missing.", status_code=404, code="image_not_found")
        media_type = mimetypes.guess_type(img_path.name)[0] or "image/png"
        return "binary", await run_in_bg_preview(img_path.read_bytes), {
            "Content-Type": media_type,
            "X-Content-Type-Options": "nosniff",
        }

    ext = des_path.suffix.lower()
    if ext == ".pdf":
        target = source_path if (mode == "original" and can_manage) else des_path
        cache_key = f"std_{standard_id}_{str(manifest.get('desensitized_sha256') or '')[:10]}_{mode}"
        png_bytes, headers = await run_in_bg_preview(
            _render_pdf_page_preview, target, des_dir / "preview-cache", cache_key, page, dpi,
        )
        headers["Content-Type"] = "image/png"
        return "binary", png_bytes, headers
    if ext in IMAGE_EXTENSIONS:
        target = source_path if (mode == "original" and can_manage) else des_path
        media_type = mimetypes.guess_type(target.name)[0] or "image/png"
        return "binary", await run_in_bg_preview(target.read_bytes), {
            "Content-Type": media_type,
            "X-Content-Type-Options": "nosniff",
        }
    if ext in SPREADSHEET_EXTENSIONS:
        data = await run_in_bg_preview(
            _build_spreadsheet_preview, des_path, orig_for_preview, mode=mode,
            diff_preview=diffs_for_preview,
        )
        return "json", data, {}
    if ext == ".docx":
        data = await run_in_bg_preview(
            _build_docx_preview, des_path, orig_for_preview, mode=mode, diff_preview=diffs_for_preview,
        )
        return "json", data, {}
    data = await run_in_bg_preview(
        _build_text_preview, des_path, orig_for_preview, mode=mode,
        diff_preview=diffs_for_preview,
    )
    return "json", data, {}


async def apply_standard_redactions(
    context: Any, standard_id: str, payload: dict[str, Any],
) -> dict[str, Any]:
    standards_service._require_operation(context, "library.manage")
    standard = await standards_service.require_standard_access(context, standard_id)
    record_dir = standards_service.standard_dir(context.host, standard_id)
    source_path = standards_service._contained_file(
        Path(str(standard.get("file_path") or "")), record_dir,
    )
    existing = await run_in_bg_desens(
        load_valid_standard_desensitization, record_dir, str(standard.get("sha256") or ""),
    ) or {}
    custom_terms = (
        _normalize_custom_terms(payload["custom_terms"])
        if "custom_terms" in payload else list(existing.get("custom_terms") or [])
    )
    disabled_box_ids = (
        [str(x).strip() for x in (payload.get("disabled_box_ids") or []) if str(x).strip()]
        if "disabled_box_ids" in payload else list(existing.get("disabled_box_ids") or [])
    )
    manual_boxes = (
        _normalize_manual_boxes(payload["manual_boxes"])
        if "manual_boxes" in payload else list(existing.get("manual_boxes") or [])
    )
    manifest = await run_in_bg_desens(
        pre_desensitize_standard_sync,
        record_dir, source_path, str(standard.get("file_name") or source_path.name),
        custom_terms=custom_terms,
        disabled_box_ids=disabled_box_ids,
        manual_boxes=manual_boxes,
        ocr_cache_dir=_ocr_cache_root(context.host),
        force=True,
    )
    await _persist_standard_desensitization_metadata(context.host, standard_id, manifest)
    try:
        await _rebuild_standard_indexes_from_desensitized(context.host, standard, manifest)
    except Exception:
        logger.warning("Could not rebuild preprocessed indexes for standard %s after redaction", standard_id, exc_info=True)
    return _public_standard_desensitization(context, standard, manifest)


async def replace_standard_desensitized_file(
    context: Any, standard_id: str, file_bytes: bytes, uploaded_name: str,
) -> dict[str, Any]:
    standards_service._require_operation(context, "library.manage")
    standard = await standards_service.require_standard_access(context, standard_id)
    record_dir = standards_service.standard_dir(context.host, standard_id)
    raw_ext = str(standard.get("extension") or Path(str(standard.get("file_name") or "")).suffix).lower()
    canonical_ext = ".docx" if raw_ext in {".doc", ".wps"} else (".xlsx" if raw_ext in {".xls", ".et"} else raw_ext)
    allowed_exts = {e for e in (raw_ext, canonical_ext) if e}
    uploaded_ext = Path(uploaded_name or "").suffix.lower()
    if allowed_exts and uploaded_ext not in allowed_exts:
        expected_label = " / ".join(sorted(allowed_exts))
        raise ProviderError(
            f"替换文件格式须与原标准一致（期望 {expected_label}，实际 {uploaded_ext or '无后缀'}）。",
            status_code=422, code="extension_mismatch",
        )
    des_dir = standard_desensitized_dir(record_dir)
    des_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = des_dir / f".replace-{uuid.uuid4().hex}{uploaded_ext}"
    final_ext = canonical_ext or uploaded_ext
    try:
        await run_in_bg_desens(tmp_path.write_bytes, file_bytes)
        await run_in_bg_desens(validate_upload, tmp_path, uploaded_name or f"desensitized{uploaded_ext}")
        dest_path = des_dir / f"desensitized{final_ext}"
        if uploaded_ext in {".doc", ".wps"}:
            scripts = _skill_scripts_dir()
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            from extract_report import ensure_docx_file
            conv = await run_in_bg_desens(ensure_docx_file, tmp_path, des_dir / ".replace-conv")
            await run_in_bg_desens(_replace_file_with_retry, conv, dest_path)
            shutil.rmtree(des_dir / ".replace-conv", ignore_errors=True)
        elif uploaded_ext in {".xls", ".et"}:
            scripts = _skill_scripts_dir()
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            from extract_report import ensure_xlsx_file
            conv = await run_in_bg_desens(ensure_xlsx_file, tmp_path, des_dir / ".replace-conv")
            await run_in_bg_desens(_replace_file_with_retry, conv, dest_path)
            shutil.rmtree(des_dir / ".replace-conv", ignore_errors=True)
        else:
            await run_in_bg_desens(_replace_file_with_retry, tmp_path, dest_path)
        uploaded_ext = final_ext
    finally:
        tmp_path.unlink(missing_ok=True)

    shutil.rmtree(des_dir / "preview-cache", ignore_errors=True)
    warnings = await run_in_bg_desens(_scan_file_residual_warnings_sync, dest_path)
    des_sha = await run_in_bg_desens(_sha256_file, dest_path)
    source_path = standards_service._contained_file(Path(str(standard.get("file_path") or "")), record_dir)
    source_sha = str(standard.get("sha256") or "") or await run_in_bg_desens(_sha256_file, source_path)
    skill = _load_desensitize_skill()
    pol = skill["core"].load_policy("lab-audit-report")
    page_count = None
    if uploaded_ext == ".pdf":
        try:
            import pymupdf
            with _PYMUPDF_LOCK:
                with pymupdf.open(str(dest_path)) as doc:
                    page_count = int(doc.page_count)
        except Exception:
            page_count = None
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "source_sha256": source_sha,
        "policy_version": pol.policy_version,
        "profile": pol.profile,
        "file_name": str(standard.get("file_name") or dest_path.name),
        "extension": uploaded_ext,
        "desensitized_file": dest_path.name,
        "desensitized_path": str(dest_path.resolve()),
        "desensitized_sha256": des_sha,
        "desensitization_status": "pending_review" if warnings else "ready",
        "page_count": page_count,
        "redaction_count": 0,
        "stats": {"replaced_by_user": True},
        "residual_warnings": warnings,
        "ocr_boxes": [],
        "ocr_status": "replaced_by_user",
        "diff_preview": [],
        "extracted_images": [],
        "custom_terms": [],
        "disabled_box_ids": [],
        "manual_boxes": [],
        "replaced_by_user": True,
        "library_confirmed": False,
        "confirmed_by": "",
        "confirmed_at": "",
        "updated_at": _now(),
    }
    await run_in_bg_desens(_write_json, des_dir / "manifest.json", manifest)
    await _persist_standard_desensitization_metadata(context.host, standard_id, manifest)
    try:
        await _rebuild_standard_indexes_from_desensitized(context.host, standard, manifest)
    except Exception:
        logger.warning("Could not rebuild indexes for replaced standard %s", standard_id, exc_info=True)
    return _public_standard_desensitization(context, standard, manifest)


async def confirm_standard_desensitization(
    context: Any, standard_id: str, payload: dict[str, Any],
) -> dict[str, Any]:
    standards_service._require_operation(context, "library.manage")
    standard = await standards_service.require_standard_access(context, standard_id)
    record_dir = standards_service.standard_dir(context.host, standard_id)
    source_sha = str(standard.get("sha256") or "")
    manifest = await run_in_bg_desens(load_valid_standard_desensitization, record_dir, source_sha)
    if manifest is None:
        raise ProviderError("该标准尚未完成预脱敏，请先刷新或预脱敏后再确认。", status_code=409, code="standard_not_desensitized")
    des_path = Path(str(manifest["desensitized_path"])).resolve()
    live_sha = await run_in_bg_desens(_sha256_file, des_path)
    expected_sha = str(payload.get("desensitized_sha256") or "").strip().lower()
    if expected_sha and expected_sha != live_sha.lower():
        raise ProviderError("预脱敏文件已变更，请刷新预览后重新确认。", status_code=409, code="desensitized_hash_mismatch")
    warnings = manifest.get("residual_warnings") or []
    if warnings and not payload.get("acknowledged_residual_risks"):
        raise ProviderError(
            f"该标准仍有 {len(warnings)} 处疑似敏感残留告警，请勾选确认核实后放行。",
            status_code=422, code="residual_risks_unacknowledged",
        )
    manifest["desensitized_sha256"] = live_sha
    manifest["desensitization_status"] = "ready"
    manifest["library_confirmed"] = True
    manifest["confirmed_by"] = _user_display_name(context)
    manifest["confirmed_at"] = _now()
    manifest["updated_at"] = _now()
    await run_in_bg_desens(_write_json, standard_desensitized_dir(record_dir) / "manifest.json", manifest)
    await _persist_standard_desensitization_metadata(context.host, standard_id, manifest)
    return _public_standard_desensitization(context, standard, manifest)


_STD_DESENS_READY_CACHE: dict[tuple[Any, ...], bool] = {}
_STD_DESENS_READY_LOCK = threading.Lock()


def is_standard_desensitized(host: Any, standard_record: dict[str, Any]) -> bool:
    """Return True iff the shared standard has a valid on-disk desensitized copy distinct from source."""
    sid = str(standard_record.get("id") or "").strip()
    if not sid:
        return False
    status = str(standard_record.get("desensitization_status") or "").strip()
    if status not in {"ready", "pending_review"}:
        return False
    record_dir = standards_service.standard_dir(host, sid)
    manifest_path = standard_desensitized_dir(record_dir) / "manifest.json"
    try:
        manifest_mtime_ns = manifest_path.stat().st_mtime_ns if manifest_path.is_file() else 0
    except OSError:
        manifest_mtime_ns = 0
    if manifest_mtime_ns == 0:
        return False
    cache_key = (
        str(record_dir),
        sid,
        status,
        str(standard_record.get("sha256") or ""),
        str(standard_record.get("desensitized_sha256") or ""),
        manifest_mtime_ns,
        _current_lab_policy_version(),
    )
    with _STD_DESENS_READY_LOCK:
        cached = _STD_DESENS_READY_CACHE.get(cache_key)
    if cached is not None:
        return cached

    try:
        src = standards_service._contained_file(Path(str(standard_record.get("file_path") or "")), record_dir)
    except (OSError, ValueError):
        return False
    if not src.is_file():
        return False
    source_sha = str(standard_record.get("sha256") or "").strip() or _sha256_file(src)
    valid = load_valid_standard_desensitization(record_dir, source_sha)
    if valid is None:
        ok = False
    else:
        des_path = Path(str(valid.get("desensitized_path") or "")).resolve()
        ok = des_path.is_file() and des_path != src.resolve()
    with _STD_DESENS_READY_LOCK:
        if len(_STD_DESENS_READY_CACHE) >= 2048:
            _STD_DESENS_READY_CACHE.clear()
        _STD_DESENS_READY_CACHE[cache_key] = ok
    return ok


def assert_standards_desensitized(host: Any, standard_records: list[dict[str, Any]]) -> None:
    """Reject audit launch if any selected shared standard has not been desensitized."""
    undesensitized: list[str] = []
    for rec in standard_records:
        if not is_standard_desensitized(host, rec):
            undesensitized.append(str(rec.get("file_name") or rec.get("id") or "未知文档"))
    if undesensitized:
        names = "、".join(undesensitized[:6])
        if len(undesensitized) > 6:
            names += f" 等 {len(undesensitized)} 份文档"
        raise ProviderError(
            f"审核前校验未通过：以下共享检测标准文档尚未完成脱敏，无法开始审核：{names}。"
            "请先前往「共享检测标准库」点击「脱敏」完成脱敏与编译后再审核。",
            status_code=409,
            code="undesensitized_documents",
        )


async def backfill_standards_desensitization(
    context: Any,
    *,
    standard_ids: list[str] | None = None,
    force: bool = False,
    sync: bool = False,
) -> dict[str, Any]:
    """Desensitize (and then compile/parse) ONLY un-desensitized shared standards."""
    standards_service._require_operation(context, "library.manage")
    all_ids = await standards_service.list_standard_ids(context.host, context=context)
    if standard_ids is not None:
        allowed_set = set(all_ids)
        candidate_ids = [str(i) for i in standard_ids if str(i) in allowed_set]
    else:
        candidate_ids = list(all_ids)

    targets: list[str] = []
    skipped_already = 0
    for ident in candidate_ids:
        rec = await standards_service.get_standard(context.host, ident)
        if rec is None:
            continue
        if not force and await run_in_bg_desens(is_standard_desensitized, context.host, rec):
            skipped_already += 1
            continue
        if str(rec.get("desensitization_status") or "") == "preparing" and not force:
            continue
        targets.append(ident)

    # Mark queued standards immediately as preparing so UI polls cleanly.
    for ident in targets:
        try:
            await standards_service.update_standard(context.host, ident, desensitization_status="preparing")
        except Exception:
            pass

    async def _run_backfill() -> dict[str, Any]:
        succeeded = 0
        failed = 0
        items: list[dict[str, Any]] = []
        for ident in targets:
            try:
                rec = await standards_service.get_standard(context.host, ident)
                if rec is None:
                    continue
                if force:
                    record_dir = standards_service.standard_dir(context.host, ident)
                    source_path = standards_service._contained_file(Path(str(rec.get("file_path") or "")), record_dir)
                    manifest = await run_in_bg_desens(
                        pre_desensitize_standard_sync, record_dir, source_path,
                        str(rec.get("file_name") or source_path.name),
                        ocr_cache_dir=_ocr_cache_root(context.host),
                        force=True,
                    )
                    await _persist_standard_desensitization_metadata(context.host, ident, manifest)
                # Strict order: prepare_standard desensitizes FIRST and then compiles/parses from the desensitized file.
                updated = await standards_service.prepare_standard(context.host, ident)
                if updated is None or str(updated.get("desensitization_status") or "") not in {"ready", "pending_review"}:
                    raise RuntimeError(str((updated or {}).get("read_error") or "脱敏失败"))
                if rec.get("pack"):
                    await standards_service.compile_standard(context.host, ident)
                succeeded += 1
                items.append({
                    "id": ident,
                    "success": True,
                    "status": str(updated.get("desensitization_status") or "ready"),
                    "read_status": str(updated.get("read_status") or ""),
                })
            except Exception as exc:
                failed += 1
                logger.warning("Desensitization failed for standard %s: %s", ident, exc)
                items.append({"id": ident, "success": False, "error": str(exc)[:200]})
        return {
            "queued": len(targets),
            "skipped_already_desensitized": skipped_already,
            "succeeded": succeeded,
            "failed": failed,
            "items": items,
        }

    if sync:
        return await _run_backfill()

    if targets:
        task = asyncio.create_task(_run_backfill())
        _BACKFILL_TASKS.add(task)
        task.add_done_callback(_BACKFILL_TASKS.discard)
    return {
        "queued": len(targets),
        "skipped_already_desensitized": skipped_already,
        "standard_ids": targets,
        "background": True,
    }


def _scan_file_residual_warnings_sync(path: Path, custom_terms: list[str] | None = None) -> list[dict[str, Any]]:
    skill = _load_desensitize_skill()
    pol = skill["core"].load_policy("lab-audit-report", custom_terms=custom_terms)
    ext = path.suffix.lower()
    if ext == ".pdf":
        import pymupdf
        warnings: list[dict[str, Any]] = []
        with _PYMUPDF_LOCK:
            with pymupdf.open(str(path)) as doc:
                for p_idx, page in enumerate(doc, 1):
                    txt = page.get_text("text") or ""
                    for w in skill["core"].scan_residual_risks(txt, pol, location=f"第 {p_idx} 页", max_warnings=10):
                        w["page"] = p_idx
                        warnings.append(w)
                    if len(warnings) >= 50:
                        break
        return warnings[:50]
    if ext == ".docx":
        import docx
        d = docx.Document(str(path))
        chunks = [p.text for p in d.paragraphs if p.text.strip()]
        for t in d.tables:
            for row in t.rows:
                chunks.append(" ".join(c.text.strip() for c in row.cells if c.text.strip()))
        return skill["core"].scan_residual_risks("\n".join(chunks), pol, location=path.name)
    if ext in SPREADSHEET_EXTENSIONS:
        import openpyxl
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        warnings = []
        try:
            for ws in wb.worksheets:
                lines = []
                for row in ws.iter_rows(values_only=True):
                    vals = [str(v) for v in row if v is not None and str(v).strip()]
                    if vals:
                        lines.append(" ".join(vals))
                warnings.extend(skill["core"].scan_residual_risks("\n".join(lines), pol, location=f"工作表 {ws.title}", max_warnings=15))
        finally:
            wb.close()
        return warnings[:50]
    if ext in TEXT_EXTENSIONS:
        txt = path.read_text(encoding="utf-8", errors="replace")
        return skill["core"].scan_residual_risks(txt, pol, location=path.name)
    return []


# ---------------------------------------------------------------------------
# Track B: Per-Document Desensitization Bundle & Confirmation Gate (PR-3)
# ---------------------------------------------------------------------------


def _attempt_desens_dir(
    host: Any, document_id: str, attempt_id: str, document: dict[str, Any] | None = None,
) -> Path:
    return _doc_dir(host, document_id, document) / "runs" / attempt_id / "desensitization"


def _confirmations_log_path(
    host: Any, document_id: str, document: dict[str, Any] | None = None,
) -> Path:
    return _doc_dir(host, document_id, document) / "desensitization-confirmations.jsonl"


def _read_confirmation_history(
    host: Any, document_id: str, document: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    log_path = _confirmations_log_path(host, document_id, document)
    if not log_path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    try:
        for line in log_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            if isinstance(item, dict):
                entries.append(item)
    except (OSError, ValueError):
        return []
    return entries


def _append_confirmation_history(
    host: Any, document_id: str, receipt: dict[str, Any], document: dict[str, Any] | None = None,
) -> None:
    log_path = _confirmations_log_path(host, document_id, document)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(receipt, ensure_ascii=False) + "\n")


def _find_prior_confirmation(
    host: Any, document_id: str, bundle_sha256: str, document: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if not bundle_sha256:
        return None
    for entry in reversed(_read_confirmation_history(host, document_id, document)):
        if str(entry.get("bundle_sha256") or "").lower() == bundle_sha256.lower():
            return {
                "confirmation_id": entry.get("confirmation_id"),
                "confirmed_by": entry.get("confirmed_by") or entry.get("owner_id") or "",
                "confirmed_at": entry.get("confirmed_at") or "",
                "bundle_sha256": entry.get("bundle_sha256") or "",
                "item_count": len(entry.get("items") or []),
            }
    return None


def _is_standard_embedded_image(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and str(item.get("category") or "") == "image"
        and str(item.get("parent_kind") or "") == "standard"
    )


def _recompute_bundle_sha(items: list[dict[str, Any]]) -> str:
    skill = _load_desensitize_skill()
    # Canonical hash covers all non-excluded top-level & image items
    return skill["core"].compute_bundle_sha256(items)


def _compute_manifest_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    active = [i for i in items if not i.get("excluded")]
    excluded = [i for i in items if i.get("excluded")]
    reports = [i for i in active if i.get("category") == "report"]
    attachments = [i for i in active if i.get("category") == "attachment"]
    images = [i for i in active if i.get("category") == "image"]
    standards = [i for i in active if i.get("category") == "standard"]
    total_warnings = sum(len(i.get("residual_warnings") or []) for i in active)
    total_redactions = sum(int(i.get("redaction_count") or 0) for i in active)
    required_unreviewed = [
        i["item_id"] for i in active
        if not i.get("reviewed")
    ]
    ocr_statuses = {str(i.get("ocr_status") or "") for i in active if i.get("ocr_status")}
    ocr_unavailable = "models_unavailable" in ocr_statuses
    return {
        "total_items": len(items),
        "active_items": len(active),
        "excluded_items": len(excluded),
        "report_count": len(reports),
        "report_reviewed": sum(1 for i in reports if i.get("reviewed")),
        "attachment_count": len(attachments),
        "attachment_reviewed": sum(1 for i in attachments if i.get("reviewed")),
        "image_count": len(images),
        "image_reviewed": sum(1 for i in images if i.get("reviewed")),
        "standard_count": len(standards),
        "standard_reviewed": sum(1 for i in standards if i.get("reviewed")),
        "standard_reused_count": sum(1 for i in standards if i.get("reused_pre_desensitized")),
        "total_redactions": total_redactions,
        "total_residual_warnings": total_warnings,
        "unreviewed_count": len(required_unreviewed),
        "all_reviewed": len(required_unreviewed) == 0 and len(reports) == 1,
        "ocr_models_unavailable": ocr_unavailable,
    }


def _public_item(base_url: str, item: dict[str, Any], *, can_view_raw_standard: bool = True) -> dict[str, Any]:
    iid = str(item["item_id"])
    cat = str(item.get("category") or "attachment")
    allow_raw = can_view_raw_standard if cat == "standard" else True
    return {
        "item_id": iid,
        "category": cat,
        "parent_item_id": str(item.get("parent_item_id") or ""),
        "parent_kind": str(item.get("parent_kind") or ""),
        "standard_id": str(item.get("standard_id") or ""),
        "attachment_id": str(item.get("attachment_id") or ""),
        "material_type": str(item.get("material_type") or ""),
        "file_name": str(item.get("file_name") or ""),
        "extension": str(item.get("extension") or ""),
        "source_sha256": str(item.get("source_sha256") or "") if allow_raw else "",
        "desensitized_sha256": str(item.get("desensitized_sha256") or ""),
        "page_count": item.get("page_count"),
        "reused_pre_desensitized": bool(item.get("reused_pre_desensitized")),
        "library_confirmed": bool(item.get("library_confirmed")),
        "excludable": bool(item.get("excludable")),
        "excluded": bool(item.get("excluded")),
        "reviewed": bool(item.get("reviewed")),
        "replaced_by_user": bool(item.get("replaced_by_user")),
        "has_original_compare": bool(item.get("source_pdf_path") or item.get("source_path")) if allow_raw else False,
        "has_table_supplement": item.get("table_supplement_status") == "complete",
        "redaction_count": int(item.get("redaction_count") or 0),
        "stats": item.get("stats") or {},
        "residual_warnings": list(item.get("residual_warnings") or []),
        "ocr_boxes": list(item.get("ocr_boxes") or []),
        "ocr_status": str(item.get("ocr_status") or "not_applicable"),
        "disabled_box_ids": list(item.get("disabled_box_ids") or []),
        "manual_boxes": list(item.get("manual_boxes") or []),
        "diff_preview": list(item.get("diff_preview") or []) if allow_raw else _strip_diff_before(item.get("diff_preview")),
        "embedded_sheet": str(item.get("embedded_sheet") or ""),
        "embedded_index": item.get("embedded_index"),
        "urls": {
            "preview": f"{base_url}/items/{iid}/preview",
            "download": f"{base_url}/items/{iid}/download",
            "replace": f"{base_url}/items/{iid}/replace",
            "patch": f"{base_url}/items/{iid}",
        },
    }


def _public_manifest(
    base_url: str, document: dict[str, Any], manifest: dict[str, Any], host: Any, *, context: Any = None,
) -> dict[str, Any]:
    items = manifest.get("items") or []
    summary = _compute_manifest_summary(items)
    bundle_sha = str(manifest.get("bundle_sha256") or "")
    prior = _find_prior_confirmation(host, str(document["id"]), bundle_sha)
    can_raw_std = _can_view_raw_standard(context)
    return {
        "document_id": document["id"],
        "file_name": document.get("file_name") or "",
        "status": document.get("status") or "awaiting_confirmation",
        "attempt_id": str(manifest.get("attempt_id") or ""),
        "policy_version": str(manifest.get("policy_version") or ""),
        "profile": str(manifest.get("profile") or "lab-audit-report"),
        "bundle_sha256": bundle_sha,
        "custom_terms": list(manifest.get("custom_terms") or []),
        "created_at": str(manifest.get("created_at") or ""),
        "updated_at": str(manifest.get("updated_at") or ""),
        "summary": summary,
        "prior_confirmation": prior,
        "matches_prior_confirmation": prior is not None,
        "signature_presence_count": len(manifest.get("signature_presence") or []),
        "items": [_public_item(base_url, item, can_view_raw_standard=can_raw_std) for item in items],
        "policy_info": get_policy_info(),
        "urls": {
            "download_zip": f"{base_url}/download-zip",
            "redactions": f"{base_url}/redactions",
            "confirm": f"{base_url}/confirm",
            "cancel": f"{base_url}/cancel",
            "receipt": f"{base_url}/receipt",
        },
    }


def _prepare_main_report_item_sync(
    doc_dir: Path,
    original_path: Path,
    file_name: str,
    item_dir: Path,
    *,
    custom_terms: list[str] | None = None,
    manual_boxes: list[dict[str, Any]] | None = None,
    disabled_box_ids: list[str] | None = None,
    ocr_cache_dir: Path | None = None,
    source_sha256: str = "",
    progress_callback: Callable[[int, str], None] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Desensitize main report (PDF/DOCX) via audit_preparation.prepare_report, reusing per-document base cache."""
    scripts = _skill_scripts_dir()
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import audit_preparation

    item_dir.mkdir(parents=True, exist_ok=True)
    visual_cache = doc_dir / "visual-source-cache"
    base_cache_dir = doc_dir / "desensitized-report-cache"
    norm_terms = _normalize_custom_terms(custom_terms)
    norm_manual = _normalize_manual_boxes(manual_boxes)
    norm_disabled = sorted({str(x).strip() for x in (disabled_box_ids or []) if str(x).strip()})
    has_overrides = bool(norm_terms or norm_manual or norm_disabled)
    src_sha = str(source_sha256 or "").strip().lower() or _sha256_file(original_path)
    skill = _load_desensitize_skill()
    current_pol_ver = _current_lab_policy_version()

    prep: dict[str, Any] | None = None
    if not has_overrides:
        with _get_report_cache_lock(base_cache_dir):
            meta_file = base_cache_dir / "cache-meta.json"
            cached_pdf = base_cache_dir / "desensitized.pdf"
            cached_prep_file = base_cache_dir / "preparation.json"
            if meta_file.is_file() and cached_pdf.is_file() and cached_prep_file.is_file():
                cmeta = _read_json(meta_file)
                if (
                    str(cmeta.get("source_sha256") or "").lower() == src_sha
                    and cmeta.get("preparation_version") == audit_preparation.PREPARATION_VERSION
                    and cmeta.get("visual_source_version") == getattr(audit_preparation, "VISUAL_SOURCE_VERSION", 2)
                    and str(cmeta.get("policy_version") or "") == current_pol_ver
                ):
                    loaded_prep = _read_json(cached_prep_file)
                    if loaded_prep.get("pdf_sha256"):
                        target_pdf = (item_dir / "desensitized.pdf").resolve()
                        _link_or_copy(cached_pdf, target_pdf)
                        rebased_prep = {**loaded_prep, "pdf": str(target_pdf)}
                        _write_json(item_dir / "preparation.json", rebased_prep)
                        cached_sig = base_cache_dir / "signature-presence.json"
                        if cached_sig.is_file():
                            _link_or_copy(cached_sig, item_dir / "signature-presence.json")
                        prep = rebased_prep
            if prep is None:
                prep_kwargs: dict[str, Any] = {
                    "visual_cache_dir": visual_cache,
                    "custom_terms": None,
                    "manual_boxes": None,
                    "enable_ocr": True,
                    "ocr_cache_dir": ocr_cache_dir,
                    "ocr_disabled_boxes": None,
                }
                import inspect as _inspect
                prep_params = _inspect.signature(audit_preparation.prepare_report).parameters
                if "source_sha256" in prep_params:
                    prep_kwargs["source_sha256"] = src_sha
                if "scan_residual" in prep_params:
                    prep_kwargs["scan_residual"] = True
                if "progress_callback" in prep_params:
                    prep_kwargs["progress_callback"] = progress_callback
                prep = audit_preparation.prepare_report(original_path, item_dir, **prep_kwargs)
                try:
                    base_cache_dir.mkdir(parents=True, exist_ok=True)
                    _link_or_copy(Path(str(prep["pdf"])).resolve(), base_cache_dir / "desensitized.pdf")
                    if (item_dir / "preparation.json").is_file():
                        _link_or_copy(item_dir / "preparation.json", base_cache_dir / "preparation.json")
                    if (item_dir / "signature-presence.json").is_file():
                        _link_or_copy(item_dir / "signature-presence.json", base_cache_dir / "signature-presence.json")
                    if (item_dir / "page-ocr-raw.json").is_file():
                        _link_or_copy(item_dir / "page-ocr-raw.json", base_cache_dir / "page-ocr-raw.json")
                    _write_json(base_cache_dir / "cache-meta.json", {
                        "source_sha256": src_sha,
                        "pdf_sha256": str(prep.get("pdf_sha256") or ""),
                        "preparation_version": audit_preparation.PREPARATION_VERSION,
                        "visual_source_version": getattr(audit_preparation, "VISUAL_SOURCE_VERSION", 2),
                        "policy_version": current_pol_ver,
                        "updated_at": _now(),
                    })
                except OSError:
                    logger.debug("Skipping base desensitized report cache write", exc_info=True)
    else:
        # Fast reversible overlay path: when no base OCR boxes are disabled and base cache is valid,
        # overlay custom_terms + manual_boxes directly onto cached base desensitized.pdf (~0.1-0.25s).
        if not norm_disabled and subprocess.run is getattr(audit_preparation, "_ORIG_SUBPROCESS_RUN", subprocess.run):
            with _get_report_cache_lock(base_cache_dir):
                meta_file = base_cache_dir / "cache-meta.json"
                cached_pdf = base_cache_dir / "desensitized.pdf"
                cached_prep_file = base_cache_dir / "preparation.json"
                if meta_file.is_file() and cached_pdf.is_file() and cached_prep_file.is_file():
                    cmeta = _read_json(meta_file)
                    if (
                        str(cmeta.get("source_sha256") or "").lower() == src_sha
                        and cmeta.get("preparation_version") == audit_preparation.PREPARATION_VERSION
                        and cmeta.get("visual_source_version") == getattr(audit_preparation, "VISUAL_SOURCE_VERSION", 2)
                        and str(cmeta.get("policy_version") or "") == current_pol_ver
                    ):
                        loaded_prep = _read_json(cached_prep_file)
                        if loaded_prep.get("pdf_sha256"):
                            ocr_raw_file = base_cache_dir / "page-ocr-raw.json"
                            page_ocr_raw = _read_json(ocr_raw_file) if ocr_raw_file.is_file() else None
                            target_pdf = (item_dir / "desensitized.pdf").resolve()
                            overlay_meta = skill["report"].overlay_pdf_custom_redactions(
                                cached_pdf,
                                target_pdf,
                                base_meta=loaded_prep.get("desensitization") if isinstance(loaded_prep.get("desensitization"), dict) else {},
                                custom_terms=norm_terms or None,
                                manual_boxes=norm_manual or None,
                                page_ocr_raw=page_ocr_raw if isinstance(page_ocr_raw, dict) else None,
                                ocr_cache_dir=ocr_cache_dir,
                                scan_residual=True,
                            )
                            new_pdf_sha = _sha256_file(target_pdf)
                            rebased_prep = {
                                **loaded_prep,
                                "pdf": str(target_pdf),
                                "pdf_sha256": new_pdf_sha,
                                "desensitization": overlay_meta,
                            }
                            _write_json(item_dir / "preparation.json", rebased_prep)
                            cached_sig = base_cache_dir / "signature-presence.json"
                            if cached_sig.is_file():
                                _link_or_copy(cached_sig, item_dir / "signature-presence.json")
                            prep = rebased_prep
        if prep is None:
            prep_kwargs = {
                "visual_cache_dir": visual_cache,
                "custom_terms": norm_terms or None,
                "manual_boxes": norm_manual or None,
                "enable_ocr": True,
                "ocr_cache_dir": ocr_cache_dir,
                "ocr_disabled_boxes": set(norm_disabled) if norm_disabled else None,
            }
            import inspect as _inspect
            prep_params = _inspect.signature(audit_preparation.prepare_report).parameters
            if "source_sha256" in prep_params:
                prep_kwargs["source_sha256"] = src_sha
            if "scan_residual" in prep_params:
                prep_kwargs["scan_residual"] = True
            if "progress_callback" in prep_params:
                prep_kwargs["progress_callback"] = progress_callback
            prep = audit_preparation.prepare_report(original_path, item_dir, **prep_kwargs)

    des_pdf = Path(str(prep["pdf"])).resolve()
    des_meta = prep.get("desensitization") if isinstance(prep.get("desensitization"), dict) else {}
    if des_meta.get("residual_scanned"):
        warnings = list(des_meta.get("residual_warnings") or [])
    else:
        warnings = list(des_meta.get("residual_warnings") or [])
        if not warnings:
            warnings = _scan_file_residual_warnings_sync(des_pdf, custom_terms=norm_terms)
    # Also scan DOCX floating table supplement if present
    supp = prep.get("table_supplement") if isinstance(prep.get("table_supplement"), dict) else {}
    if supp.get("status") == "ready" and supp.get("file"):
        supp_path = item_dir / str(supp["file"])
        if supp_path.is_file():
            pol = skill["core"].load_policy("lab-audit-report", custom_terms=norm_terms)
            supp_txt = supp_path.read_text(encoding="utf-8", errors="replace")
            if norm_terms:
                cleaned_supp, _hits = skill["core"].redact_direct_pii_in_text(supp_txt, pol)
                if cleaned_supp != supp_txt:
                    supp_path.write_text(cleaned_supp, encoding="utf-8")
                    supp_txt = cleaned_supp
            warnings.extend(skill["core"].scan_residual_risks(supp_txt, pol, location="Word 补充表格", max_warnings=10))

    # Source PDF for side-by-side comparison (original PDF or single-pass converted DOCX PDF)
    source_pdf_path = original_path if original_path.suffix.lower() == ".pdf" else (visual_cache / "visual-source.pdf")
    sig_presence = list(prep.get("signature_presence") or des_meta.get("signature_presence") or [])
    stats = {
        k: v for k, v in des_meta.items()
        if k not in {"file", "output", "residual_warnings", "residual_scanned", "ocr_boxes", "signature_presence"}
    }
    des_pdf_sha = str(prep.get("pdf_sha256") or "").strip().lower() or _sha256_file(des_pdf)
    item = {
        "item_id": "report_main",
        "category": "report",
        "file_name": file_name,
        "extension": ".pdf",
        "source_path": str(original_path.resolve()),
        "source_pdf_path": str(source_pdf_path.resolve()) if source_pdf_path.is_file() else "",
        "desensitized_path": str(des_pdf),
        "source_sha256": str(prep.get("source_sha256") or src_sha),
        "desensitized_sha256": des_pdf_sha,
        "page_count": int(prep.get("prepared_page_count") or prep.get("page_count") or 0),
        "reused_pre_desensitized": False,
        "library_confirmed": False,
        "excludable": False,
        "excluded": False,
        "reviewed": False,
        "replaced_by_user": False,
        "table_supplement_status": str(supp.get("status") or "none"),
        "preparation_dir": str(item_dir.resolve()),
        "redaction_count": _count_redactions(stats),
        "stats": stats,
        "residual_warnings": warnings[:50],
        "ocr_boxes": list(des_meta.get("ocr_boxes") or []),
        "ocr_status": str(des_meta.get("ocr_status") or "not_applicable"),
        "disabled_box_ids": norm_disabled,
        "manual_boxes": norm_manual,
        "diff_preview": [],
    }
    return item, sig_presence


def _prewarm_document_desensitization_sync(host: Any, document: dict[str, Any]) -> bool:
    """Background upload/setup pre-warm: convert DOCX->PDF and populate base desensitized-report-cache."""
    doc_id = str(document.get("id") or "").strip()
    file_path = Path(str(document.get("file_path") or ""))
    if not doc_id or not file_path.is_file() or file_path.suffix.lower() not in REPORT_DOCUMENT_SUFFIXES:
        return False
    doc_root = _doc_dir(host, doc_id, document).resolve()
    ocr_cache = _doc_ocr_cache_dir(doc_root)
    stage_dir = doc_root / "desensitized-report-cache" / (".prewarm-" + uuid.uuid4().hex)
    try:
        _prepare_main_report_item_sync(
            doc_root,
            file_path,
            str(document.get("file_name") or file_path.name),
            stage_dir,
            ocr_cache_dir=ocr_cache,
            source_sha256=str(document.get("sha256") or ""),
        )
        return True
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)


def schedule_document_desensitization_prewarm(host: Any, document: dict[str, Any]) -> asyncio.Task | None:
    """Bounded background pre-warm on upload or material-setup entry (0 LLM calls).

    Serializes background pre-warming (default concurrency=1) and yields whenever a user-triggered
    desensitization task is active so batch-uploading 30+ documents never saturates CPU/RAM or
    contends with foreground requests.
    """
    if host is None or not isinstance(document, dict):
        return None
    if os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("ATLASCLAW_ENABLE_TEST_PREWARM") != "1":
        return None
    if os.environ.get("ATLASCLAW_DISABLE_PREWARM") == "1":
        return None
    doc_id = str(document.get("id") or "").strip()
    if not doc_id or doc_id in _PREWARM_INFLIGHT_DOCS:
        return None
    if str(document.get("status") or "pending") in {"running", "preparing"}:
        return None
    file_path = Path(str(document.get("file_path") or ""))
    if not file_path.is_file() or file_path.suffix.lower() not in REPORT_DOCUMENT_SUFFIXES:
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None

    _PREWARM_INFLIGHT_DOCS.add(doc_id)
    sem = _get_prewarm_semaphore()

    async def _runner() -> None:
        try:
            async with sem:
                # Yield priority while any foreground user desensitization is actively running
                wait_loops = 0
                while _PREPARE_ACTIVE_COUNT > 0 and wait_loops < 120:
                    if any(d_id == doc_id and not t.done() for d_id, t in _PREPARE_TASKS.values()):
                        return
                    await asyncio.sleep(0.5)
                    wait_loops += 1
                if any(d_id == doc_id and not t.done() for d_id, t in _PREPARE_TASKS.values()):
                    return
                if not file_path.is_file():
                    return
                await run_in_bg_desens(_prewarm_document_desensitization_sync, host, dict(document))
        except Exception:
            logger.debug("Background desensitization pre-warm skipped for %s", doc_id, exc_info=True)
        finally:
            _PREWARM_INFLIGHT_DOCS.discard(doc_id)

    task = loop.create_task(_runner())
    _PREWARM_TASKS.add(task)
    task.add_done_callback(_PREWARM_TASKS.discard)
    return task


def _build_embedded_image_items(
    parent_item_id: str,
    parent_file_name: str,
    parent_kind: str,
    extracted_images: list[dict[str, Any]],
    *,
    target_dir: Path | None = None,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for idx, img in enumerate(extracted_images or [], 1):
        if not isinstance(img, dict):
            continue
        des_p = Path(str(img.get("desensitized_path") or ""))
        orig_p = Path(str(img.get("original_path") or ""))
        if not des_p.is_file():
            continue
        ext = des_p.suffix.lower() or ".png"
        final_des_p = des_p.resolve()
        final_orig_p = orig_p.resolve() if orig_p.is_file() else None
        if target_dir is not None:
            target_dir.mkdir(parents=True, exist_ok=True)
            staged_des = (target_dir / f"img_{idx}_desens{ext}").resolve()
            if staged_des != final_des_p:
                _link_or_copy(final_des_p, staged_des)
                final_des_p = staged_des
            if final_orig_p is not None and final_orig_p.is_file():
                orig_ext = final_orig_p.suffix.lower() or ext
                staged_orig = (target_dir / f"img_{idx}_orig{orig_ext}").resolve()
                if staged_orig != final_orig_p:
                    _link_or_copy(final_orig_p, staged_orig)
                    final_orig_p = staged_orig
        sheet = str(img.get("sheet") or "")
        boxes = list(img.get("boxes") or [])
        items.append({
            "item_id": f"{parent_item_id}_img_{idx}",
            "category": "image",
            "parent_item_id": parent_item_id,
            "parent_kind": parent_kind,
            "file_name": f"{parent_file_name} ({sheet or '嵌图'} #{idx})",
            "extension": ext,
            "source_path": str(final_orig_p) if (final_orig_p is not None and final_orig_p != final_des_p) else "",
            "desensitized_path": str(final_des_p),
            "source_sha256": _sha256_file(final_orig_p) if (final_orig_p is not None and final_orig_p.is_file()) else str(img.get("source_sha256") or ""),
            "desensitized_sha256": _sha256_file(final_des_p),
            "page_count": 1,
            "reused_pre_desensitized": parent_kind == "standard",
            "library_confirmed": parent_kind == "standard",
            "excludable": True,
            "excluded": False,
            "reviewed": True,
            "replaced_by_user": False,
            "redaction_count": _count_redactions(img),
            "stats": {
                "ocr_masked_boxes": int(img.get("ocr_masked_boxes") or 0),
                "manual_boxes": int(img.get("manual_boxes") or 0),
                "applied_boxes": int(img.get("applied_boxes") or 0),
                "image_size": img.get("image_size"),
            },
            "residual_warnings": list(img.get("residual_warnings") or []),
            "ocr_boxes": boxes,
            "ocr_status": str(img.get("ocr_status") or "not_applicable"),
            "disabled_box_ids": [],
            "manual_boxes": [],
            "diff_preview": [],
            "embedded_sheet": sheet,
            "embedded_index": idx,
        })
    return items


async def start_prepare_document_desensitization(
    context: Any,
    store: HostDocumentRepository,
    document: dict[str, Any],
    *,
    standard_ids: list[str],
    attachment_ids: list[str],
    custom_terms: list[str] | None = None,
    draft_id: str = "",
    draft_revision: int | None = None,
    sync: bool = False,
) -> dict[str, Any]:
    """Start local full desensitization (0 LLM calls) and move document to awaiting_confirmation."""
    import audit_service

    host = context.host
    doc_id = str(document["id"])
    user_id = _user_id(context)
    key = (store.task_scope, doc_id)
    if (document.get("status") in {"running", "preparing"}
            or audit_service.is_document_audit_active(store, doc_id)
            or is_document_preparing(store, doc_id)):
        raise ProviderError(
            "当前文档正在脱敏准备或审核中，请稍候。",
            status_code=409, code="audit_already_running",
        )
    file_path = Path(str(document.get("file_path") or ""))
    if not file_path.is_file():
        raise ProviderError("Original report file is missing", status_code=404, code="file_not_found")

    if draft_id:
        draft = await store.material_draft(doc_id, user_id, draft_id)
        if draft is None or int(draft["revision"]) != int(draft_revision if draft_revision is not None else -1):
            raise ProviderError("Material draft changed; reload and confirm the selection.",
                                status_code=409, code="draft_revision_conflict")

    # Fetch attachments & standards metadata before reserving
    standard_records: list[dict[str, Any]] = []
    for sid in standard_ids:
        rec = await standards_service.get_standard(host, sid)
        if rec is None or not await standards_service.standard_accessible(context, sid):
            raise ProviderError(f"Selected shared standard is unavailable: {sid}",
                                status_code=409, code="selected_standard_unavailable")
        standard_records.append(rec)
    if not any(standards_service.material_type(r) == "audit_rules" for r in standard_records):
        raise ProviderError("请选择审核规范；如无可用规范，请联系管理员授权。",
                            status_code=422, code="audit_rules_required")
    # Strict pre-audit check: EVERY selected shared standard must already be desensitized.
    await run_in_bg_desens(assert_standards_desensitized, host, standard_records)

    attachment_records: list[dict[str, Any]] = []
    doc_root = _doc_dir(host, doc_id, document).resolve()
    for aid in attachment_ids:
        att = await store.get_attachment(doc_id, aid, user_id)
        if att is None or not Path(str(att.get("file_path") or "")).is_file():
            raise ProviderError(f"Selected report attachment is unavailable: {aid}",
                                status_code=409, code="selected_attachment_unavailable")
        if not _is_contained(Path(str(att["file_path"])), doc_root):
            raise ProviderError(f"Selected report attachment is outside storage: {aid}",
                                status_code=409, code="selected_attachment_unavailable")
        attachment_records.append(att)

    previous_status = str(document.get("status") or "pending")
    reservation = asyncio.current_task()
    if reservation is not None:
        _PREPARE_TASKS[key] = (doc_id, reservation)
    try:
        reserved = await store.reserve_desensitization(doc_id, user_id)
        if not reserved:
            raise ProviderError("当前文档正在脱敏准备或审核中，请稍候。", status_code=409, code="audit_already_running")

        # Persist selected materials on the document record
        await store.set_material_selection(doc_id, user_id, standard_ids, attachment_ids, reserved=True)
        attempt_id = uuid.uuid4().hex
        des_root = _attempt_desens_dir(host, doc_id, attempt_id, document)
        await run_in_bg_desens(des_root.mkdir, parents=True, exist_ok=True)
        await store.update(doc_id, snapshot_attempt_id=attempt_id)
    except BaseException:
        if _PREPARE_TASKS.get(key) == (doc_id, reservation):
            _PREPARE_TASKS.pop(key, None)
        raise

    norm_terms = _normalize_custom_terms(custom_terms)
    state_path = des_root / "state.json"

    def _save_state(stage: str, progress: int, message: str, *, error: str = "") -> None:
        payload = {
            "attempt_id": attempt_id,
            "status": stage,
            "progress": progress,
            "message": message,
            "error": error,
            "updated_at": _now(),
        }
        try:
            _write_json(state_path, payload)
        except OSError:
            if stage != "preparing":
                raise
            logger.debug("Ignored transient state.json write contention during preparing for %s", doc_id, exc_info=True)

    async def _run_prepare() -> dict[str, Any]:
        global _PREPARE_WAITING_COUNT, _PREPARE_ACTIVE_COUNT
        prep_sem = _get_prepare_semaphore()
        if prep_sem.locked():
            _PREPARE_WAITING_COUNT += 1
            ahead = max(1, _PREPARE_WAITING_COUNT)
            queue_msg = f"正在排队等待本地脱敏（前方还有 {ahead} 份文档）…"
            await run_in_bg_desens(_save_state, "preparing", 5, queue_msg)
            await store.update(doc_id, progress=5, progress_text=queue_msg)
            try:
                await prep_sem.acquire()
            finally:
                _PREPARE_WAITING_COUNT = max(0, _PREPARE_WAITING_COUNT - 1)
        else:
            await prep_sem.acquire()
        _PREPARE_ACTIVE_COUNT += 1
        try:
            await run_in_bg_desens(_save_state, "preparing", 10, "正在本地脱敏待审核主文档")
            await store.update(doc_id, progress=10, progress_text="正在本地脱敏待审核主文档")

            doc_ocr_cache = _doc_ocr_cache_dir(doc_root)
            std_ocr_cache = _ocr_cache_root(host)
            skill = _load_desensitize_skill()
            pol = skill["core"].load_policy("lab-audit-report", custom_terms=norm_terms)
            items: list[dict[str, Any]] = []
            all_sig_presence: list[dict[str, Any]] = []

            # 1. Main report (streams live monotonic sub-stage progress into state.json)
            highest_pct = 12

            def _on_report_progress(pct: int, msg: str) -> None:
                nonlocal highest_pct
                bounded = max(highest_pct, min(80, int(pct)))
                highest_pct = bounded
                _save_state("preparing", bounded, msg)

            report_item, sig_presence = await run_in_bg_desens(
                _prepare_main_report_item_sync,
                doc_root, file_path, str(document.get("file_name") or file_path.name),
                des_root / "report" / "report_main",
                custom_terms=norm_terms,
                ocr_cache_dir=doc_ocr_cache,
                source_sha256=str(document.get("sha256") or ""),
                progress_callback=_on_report_progress,
            )
            items.append(report_item)
            all_sig_presence.extend(sig_presence)

            # 2. Supplementary attachments (real-time full desensitization)
            if attachment_records:
                await run_in_bg_desens(_save_state, "preparing", 76, f"正在本地脱敏 {len(attachment_records)} 份补充附件…")
                await store.update(doc_id, progress=76, progress_text=f"正在本地脱敏补充附件（{len(attachment_records)} 份）")
            for att in attachment_records:
                att_id = str(att["id"])
                att_src = Path(str(att["file_path"])).resolve()
                att_name = str(att.get("file_name") or att_src.name)
                att_ext = att_src.suffix.lower()
                is_img = att_ext in IMAGE_EXTENSIONS
                item_id = f"att_{att_id}"
                item_dir = des_root / "attachment" / item_id
                res = await run_in_bg_desens(
                    skill["bundle"].desensitize_file,
                    att_src, item_dir,
                    profile="lab-audit-report",
                    custom_terms=norm_terms or None,
                    enable_ocr=True,
                    ocr_cache_dir=doc_ocr_cache,
                )
                out_path = Path(str(res["output"])).resolve()
                stats = {
                    k: v for k, v in res.items()
                    if k not in {
                        "file", "output", "residual_warnings", "ocr_boxes", "boxes",
                        "diff_preview", "extracted_images", "signature_presence",
                    }
                }
                att_item = {
                    "item_id": item_id,
                    "category": "attachment",
                    "parent_kind": "",
                    "attachment_id": att_id,
                    "file_name": att_name,
                    "extension": out_path.suffix.lower(),
                    "source_path": str(att_src),
                    "source_pdf_path": str(att_src) if att_ext == ".pdf" else "",
                    "desensitized_path": str(out_path),
                    "source_sha256": str(res.get("source_sha256") or _sha256_file(att_src)),
                    "desensitized_sha256": _sha256_file(out_path),
                    "page_count": stats.get("pages") if att_ext == ".pdf" else (1 if is_img else None),
                    "reused_pre_desensitized": False,
                    "library_confirmed": False,
                    "excludable": True,
                    "excluded": False,
                    "reviewed": False,
                    "replaced_by_user": False,
                    "redaction_count": _count_redactions(stats),
                    "stats": stats,
                    "residual_warnings": list(res.get("residual_warnings") or []),
                    "ocr_boxes": list(res.get("ocr_boxes") or res.get("boxes") or []),
                    "ocr_status": str(res.get("ocr_status") or "not_applicable"),
                    "disabled_box_ids": [],
                    "manual_boxes": [],
                    "diff_preview": list(res.get("diff_preview") or []),
                }
                items.append(att_item)
                items.extend(_build_embedded_image_items(
                    item_id, att_name, "attachment", res.get("extracted_images") or [],
                    target_dir=item_dir / "embedded_images",
                ))

            # 3. Shared Standards (zero-wait reuse < 50ms when pre-desensitized!)
            await run_in_bg_desens(_save_state, "preparing", 86, f"正在载入 {len(standard_records)} 份共享检测标准…")
            await store.update(doc_id, progress=86, progress_text=f"正在载入共享标准（{len(standard_records)} 份）")
            for rec in standard_records:
                sid = str(rec["id"])
                s_name = str(rec.get("file_name") or "")
                s_cat = standards_service.material_type(rec)
                rec_dir = standards_service.standard_dir(host, sid)
                s_src = standards_service._contained_file(Path(str(rec.get("file_path") or "")), rec_dir)
                s_sha = str(rec.get("sha256") or "") or await run_in_bg_desens(_sha256_file, s_src)
                item_id = f"std_{sid}"
                item_dir = des_root / "standard" / item_id
                item_dir.mkdir(parents=True, exist_ok=True)

                cached_std = await run_in_bg_desens(load_valid_standard_desensitization, rec_dir, s_sha)
                if cached_std is None:
                    raise ProviderError(
                        f"审核前校验未通过：共享检测标准文档「{s_name}」尚未完成脱敏，请先在「共享检测标准库」执行脱敏后再审核。",
                        status_code=409,
                        code="undesensitized_documents",
                    )
                reused_std = False
                base_des = Path(str(cached_std["desensitized_path"])).resolve()
                if not norm_terms or not await run_in_bg_desens(_file_contains_any_term_fast, base_des, norm_terms):
                    reused_std = True
                    dest_file = item_dir / f"desensitized{base_des.suffix.lower()}"
                    await run_in_bg_desens(_link_or_copy, base_des, dest_file)
                    std_manifest = cached_std
                elif base_des.suffix.lower() == ".pdf":
                    dest_file = (item_dir / "desensitized.pdf").resolve()
                    ov_stats = await run_in_bg_desens(
                        skill["report"].overlay_pdf_custom_redactions,
                        base_des, dest_file,
                        base_meta=cached_std.get("stats") if isinstance(cached_std.get("stats"), dict) else {},
                        custom_terms=norm_terms,
                        ocr_cache_dir=std_ocr_cache,
                        scan_residual=True,
                    )
                    std_manifest = {
                        "source_sha256": cached_std.get("source_sha256") or s_sha,
                        "desensitized_sha256": _sha256_file(dest_file),
                        "page_count": ov_stats.get("pages") or cached_std.get("page_count"),
                        "redaction_count": _count_redactions(ov_stats),
                        "stats": {k: v for k, v in ov_stats.items() if k not in {"file", "output", "residual_warnings", "ocr_boxes", "signature_presence"}},
                        "residual_warnings": list(ov_stats.get("residual_warnings") or []),
                        "ocr_boxes": list(ov_stats.get("ocr_boxes") or []),
                        "ocr_status": str(ov_stats.get("ocr_status") or cached_std.get("ocr_status") or "not_applicable"),
                        "diff_preview": list(cached_std.get("diff_preview") or []),
                        "extracted_images": [],
                        "library_confirmed": bool(cached_std.get("library_confirmed")),
                    }
                else:
                    # Run-specific custom terms actually matched in shared standard: apply fast text pass on pre-desensitized copy
                    res = await run_in_bg_desens(
                        skill["bundle"].desensitize_file,
                        base_des, item_dir,
                        profile="lab-audit-report",
                        custom_terms=norm_terms,
                        enable_ocr=False,
                        ocr_cache_dir=std_ocr_cache,
                    )
                    dest_file = Path(str(res["output"])).resolve()
                    std_manifest = {
                        "source_sha256": res["source_sha256"],
                        "desensitized_sha256": res["desensitized_sha256"],
                        "page_count": res.get("pages"),
                        "redaction_count": _count_redactions(res),
                        "stats": {
                            k: v for k, v in res.items()
                            if k not in {"file", "output", "residual_warnings", "ocr_boxes", "boxes", "diff_preview", "extracted_images"}
                        },
                        "residual_warnings": list(res.get("residual_warnings") or []),
                        "ocr_boxes": list(res.get("ocr_boxes") or res.get("boxes") or []),
                        "ocr_status": str(res.get("ocr_status") or "not_applicable"),
                        "diff_preview": list(res.get("diff_preview") or []),
                        "extracted_images": list(res.get("extracted_images") or []),
                        "library_confirmed": False,
                    }

                std_item = {
                    "item_id": item_id,
                    "category": "standard",
                    "standard_id": sid,
                    "material_type": s_cat,
                    "file_name": s_name,
                    "extension": dest_file.suffix.lower(),
                    "source_path": str(s_src),
                    "source_pdf_path": str(s_src) if s_src.suffix.lower() == ".pdf" else "",
                    "desensitized_path": str(dest_file.resolve()),
                    "source_sha256": str(std_manifest.get("source_sha256") or s_sha),
                    "desensitized_sha256": _sha256_file(dest_file),
                    "page_count": std_manifest.get("page_count"),
                    "reused_pre_desensitized": reused_std,
                    "library_confirmed": bool(std_manifest.get("library_confirmed")),
                    "excludable": s_cat != "audit_rules",
                    "excluded": False,
                    "reviewed": True,
                    "replaced_by_user": bool(std_manifest.get("replaced_by_user")),
                    "redaction_count": int(std_manifest.get("redaction_count") or 0),
                    "stats": std_manifest.get("stats") or {},
                    "residual_warnings": list(std_manifest.get("residual_warnings") or []),
                    "ocr_boxes": list(std_manifest.get("ocr_boxes") or []),
                    "ocr_status": str(std_manifest.get("ocr_status") or "not_applicable"),
                    "disabled_box_ids": [],
                    "manual_boxes": [],
                    "diff_preview": list(std_manifest.get("diff_preview") or []),
                }
                items.append(std_item)

            # Verify every active item has a valid on-disk desensitized file distinct from source
            undes_prepared: list[str] = []
            for it in items:
                if it.get("excluded"):
                    continue
                dp = Path(str(it.get("desensitized_path") or "")).resolve()
                sp_str = str(it.get("source_path") or "").strip()
                sp = Path(sp_str).resolve() if sp_str else None
                if not _is_contained(dp, des_root) or not dp.is_file() or not it.get("desensitized_sha256"):
                    undes_prepared.append(str(it.get("file_name") or it.get("item_id")))
                elif sp is not None and dp == sp:
                    undes_prepared.append(str(it.get("file_name") or it.get("item_id")))
            if undes_prepared:
                raise ProviderError(
                    f"以下文档未生成有效的脱敏副本，无法进入确认环节：{'、'.join(undes_prepared)}",
                    status_code=409,
                    code="undesensitized_documents",
                )

            bundle_sha = _recompute_bundle_sha(items)
            manifest: dict[str, Any] = {
                "schema_version": 1,
                "attempt_id": attempt_id,
                "document_id": doc_id,
                "owner_id": user_id,
                "policy_version": pol.policy_version,
                "profile": pol.profile,
                "custom_terms": norm_terms,
                "standard_ids": list(standard_ids),
                "attachment_ids": list(attachment_ids),
                "bundle_sha256": bundle_sha,
                "items": items,
                "signature_presence": all_sig_presence,
                "created_at": _now(),
                "updated_at": _now(),
            }
            await run_in_bg_desens(_write_json, des_root / "bundle-manifest.json", manifest)
            if all_sig_presence:
                await run_in_bg_desens(
                    (des_root / "signature-presence.json").write_text,
                    json.dumps(all_sig_presence, ensure_ascii=False, indent=2), encoding="utf-8",
                )
            # Pre-render eager pages (Page 1, Page 2, and first residual-warning pages) so confirmation workbench opens lock-free
            try:
                rpt_pdf = Path(str(report_item.get("desensitized_path") or "")).resolve()
                if rpt_pdf.suffix.lower() == ".pdf" and rpt_pdf.is_file():
                    p_key = f"report_main_{str(report_item.get('desensitized_sha256') or '')[:10]}_desensitized"
                    rpt_pages = int(report_item.get("page_count") or 1)
                    warm_pages: list[int] = [1]
                    if rpt_pages >= 2:
                        warm_pages.append(2)
                    for w_item in (report_item.get("residual_warnings") or []):
                        wp = int(w_item.get("page") or 0) if isinstance(w_item, dict) else 0
                        if 1 <= wp <= rpt_pages and wp not in warm_pages:
                            warm_pages.append(wp)
                            if len(warm_pages) >= 4:
                                break
                    for wp in warm_pages:
                        await run_in_bg_desens(_render_pdf_page_preview, rpt_pdf, des_root / "preview-cache", p_key, wp, 130)
            except Exception:
                logger.debug("Eager preview pre-render skipped", exc_info=True)
            await run_in_bg_desens(_save_state, "awaiting_confirmation", 100, "文档脱敏已完成，等待确认脱敏文档")
            await store.update(
                doc_id,
                status="awaiting_confirmation",
                progress=100,
                progress_text="文档脱敏已完成，请确认脱敏文档",
                desensitized_path=report_item["desensitized_path"],
                desensitized_name=f"{Path(str(document.get('file_name') or 'report')).stem}_脱敏.pdf",
                error_code="",
                error_message="",
            )
            try:
                import admin_audit_service
                refreshed_doc = await store.get(doc_id, user_id) or document
                act_items = [i for i in items if not i.get("excluded")]
                red_total = sum(int(i.get("redaction_count") or 0) for i in act_items)
                warn_total = sum(len(i.get("residual_warnings") or []) for i in act_items)
                await admin_audit_service.record_event(
                    context,
                    category="desensitization",
                    action="desensitization.prepare",
                    target_type="document",
                    target_id=doc_id,
                    target_name=str(document.get("file_name") or ""),
                    document_id=doc_id,
                    summary=(
                        f"完成本地文档脱敏「{document.get('file_name')}」"
                        f"（覆盖 {len(act_items)} 份送审材料，脱敏 {red_total} 处，疑似残留告警 {warn_total} 处）"
                    ),
                    details={
                        "attempt_id": attempt_id,
                        "bundle_sha256": bundle_sha,
                        "item_count": len(act_items),
                        "redaction_count": red_total,
                        "residual_warning_count": warn_total,
                    },
                    document_snapshot=refreshed_doc,
                )
            except Exception:
                logger.debug("Admin audit event log skipped on desensitization prepare", exc_info=True)
            return manifest
        except Exception as exc:
            logger.exception("Local desensitization preparation failed for document %s", doc_id)
            friendly_err = _friendly_desensitization_error(exc)
            try:
                await run_in_bg_desens(_save_state, "failed", 100, "脱敏准备失败", error=friendly_err)
            except OSError:
                logger.warning("Could not persist failed state.json for %s", doc_id, exc_info=True)
            try:
                await store.update(
                    doc_id,
                    status=previous_status if previous_status in {"pending", "completed", "failed"} else "failed",
                    progress=0,
                    progress_text="脱敏准备失败",
                    error_code="desensitization_prepare_failed",
                    error_message=friendly_err,
                )
            except Exception:
                logger.warning("Could not persist failed status in DB for %s", doc_id, exc_info=True)
            if sync:
                raise
            return {}
        finally:
            _PREPARE_ACTIVE_COUNT = max(0, _PREPARE_ACTIVE_COUNT - 1)
            prep_sem.release()
            active = _PREPARE_TASKS.get(key)
            if active is not None and active[1] is asyncio.current_task():
                _PREPARE_TASKS.pop(key, None)

    if sync:
        try:
            manifest = await _run_prepare()
        finally:
            if _PREPARE_TASKS.get(key) == (doc_id, reservation):
                _PREPARE_TASKS.pop(key, None)
        return {"attempt_id": attempt_id, "status": "awaiting_confirmation", "bundle_sha256": manifest["bundle_sha256"]}

    task = asyncio.create_task(_run_prepare())
    _PREPARE_TASKS[key] = (doc_id, task)
    await asyncio.sleep(0)
    return {"attempt_id": attempt_id, "status": "preparing"}


def _load_active_manifest(host: Any, document: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    doc_id = str(document["id"])
    attempt_id = str(document.get("snapshot_attempt_id") or "").strip()
    if not attempt_id or Path(attempt_id).name != attempt_id:
        raise ProviderError("当前文档尚未生成脱敏确认包，请先点击「下一步：文档脱敏」。", status_code=404, code="desensitization_not_prepared")
    des_root = _attempt_desens_dir(host, doc_id, attempt_id, document)
    manifest_path = des_root / "bundle-manifest.json"
    if not manifest_path.is_file():
        raise ProviderError("脱敏确认清单不存在，请重新执行文档脱敏。", status_code=404, code="desensitization_not_prepared")
    manifest = _read_json(manifest_path)
    if not manifest or not isinstance(manifest.get("items"), list):
        raise ProviderError("脱敏确认清单已损坏，请重新执行文档脱敏。", status_code=500, code="desensitization_manifest_invalid")
    if any(_is_standard_embedded_image(i) for i in manifest["items"]):
        manifest["items"] = [i for i in manifest["items"] if not _is_standard_embedded_image(i)]
        manifest["bundle_sha256"] = _recompute_bundle_sha(manifest["items"])
        try:
            _write_json(manifest_path, manifest)
        except OSError:
            pass
    return des_root, manifest


async def get_document_desensitization(
    context: Any, store: HostDocumentRepository, document: dict[str, Any], base_url: str,
) -> dict[str, Any]:
    host = context.host
    doc_id = str(document["id"])
    status = str(document.get("status") or "pending")
    attempt_id = str(document.get("snapshot_attempt_id") or "").strip()
    if status == "preparing":
        state = _read_json(_attempt_desens_dir(host, doc_id, attempt_id, document) / "state.json") if attempt_id else {}
        return {
            "document_id": doc_id,
            "file_name": document.get("file_name") or "",
            "status": "preparing",
            "attempt_id": attempt_id,
            "progress": int(state.get("progress") or document.get("progress") or 10),
            "message": str(state.get("message") or document.get("progress_text") or "正在本地脱敏"),
            "policy_info": get_policy_info(),
        }
    if attempt_id and Path(attempt_id).name == attempt_id:
        state_file = _attempt_desens_dir(host, doc_id, attempt_id, document) / "state.json"
        manifest_file = _attempt_desens_dir(host, doc_id, attempt_id, document) / "bundle-manifest.json"
        if not manifest_file.is_file() and state_file.is_file():
            state = _read_json(state_file)
            if str(state.get("status") or "") == "failed":
                return {
                    "document_id": doc_id,
                    "file_name": document.get("file_name") or "",
                    "status": "failed",
                    "attempt_id": attempt_id,
                    "error": _friendly_desensitization_error(
                        str(state.get("error") or document.get("error_message") or "脱敏准备失败")
                    ),
                    "policy_info": get_policy_info(),
                }
    _des_root, manifest = _load_active_manifest(host, document)
    return _public_manifest(base_url, document, manifest, host, context=context)


async def preview_document_desensitization_item(
    context: Any, document: dict[str, Any], item_id: str,
    *, mode: str = "desensitized", page: int = 1, dpi: int = 130,
) -> tuple[str, Any, dict[str, str]]:
    host = context.host
    des_root, manifest = _load_active_manifest(host, document)
    item = next((i for i in manifest["items"] if i.get("item_id") == item_id), None)
    if item is None:
        raise ProviderError("脱敏条目不存在。", status_code=404, code="item_not_found")
    is_std_item = str(item.get("category") or "") == "standard"
    allow_raw = _can_view_raw_standard(context) if is_std_item else True
    if not allow_raw:
        mode = "desensitized"
    des_path = Path(str(item.get("desensitized_path") or "")).resolve()
    src_path = Path(str(item.get("source_path") or "")).resolve() if (allow_raw and item.get("source_path")) else None
    src_pdf = Path(str(item.get("source_pdf_path") or "")).resolve() if (allow_raw and item.get("source_pdf_path")) else None
    diffs_for_preview = item.get("diff_preview") if allow_raw else _strip_diff_before(item.get("diff_preview"))
    ext = des_path.suffix.lower()

    if ext == ".pdf":
        target = src_pdf if (mode == "original" and src_pdf and src_pdf.is_file()) else des_path
        cache_key = f"{item_id}_{str(item.get('desensitized_sha256') or '')[:10]}_{mode}"
        png_bytes, headers = await run_in_bg_preview(
            _render_pdf_page_preview, target, des_root / "preview-cache", cache_key, page, dpi,
        )
        headers["Content-Type"] = "image/png"
        return "binary", png_bytes, headers
    if ext in IMAGE_EXTENSIONS:
        target = src_path if (mode == "original" and src_path and src_path.is_file()) else des_path
        if not target.is_file():
            raise ProviderError("图片文件不存在。", status_code=404, code="file_not_found")
        media_type = mimetypes.guess_type(target.name)[0] or "image/png"
        return "binary", await run_in_bg_preview(target.read_bytes), {
            "Content-Type": media_type,
            "X-Content-Type-Options": "nosniff",
        }
    if ext in SPREADSHEET_EXTENSIONS:
        data = await run_in_bg_preview(
            _build_spreadsheet_preview, des_path, src_path, mode=mode, diff_preview=diffs_for_preview,
        )
        return "json", data, {}
    if ext == ".docx":
        data = await run_in_bg_preview(
            _build_docx_preview, des_path, src_path, mode=mode, diff_preview=diffs_for_preview,
        )
        return "json", data, {}
    data = await run_in_bg_preview(
        _build_text_preview, des_path, src_path, mode=mode, diff_preview=diffs_for_preview,
    )
    return "json", data, {}


async def download_document_desensitization_item(
    context: Any, document: dict[str, Any], item_id: str,
) -> tuple[bytes, str, str]:
    des_root, manifest = _load_active_manifest(context.host, document)
    item = next((i for i in manifest["items"] if i.get("item_id") == item_id), None)
    if item is None:
        raise ProviderError("脱敏条目不存在。", status_code=404, code="item_not_found")
    des_path = Path(str(item.get("desensitized_path") or "")).resolve()
    if not _is_contained(des_path, des_root) or not des_path.is_file():
        raise ProviderError("脱敏文件不存在。", status_code=404, code="file_not_found")
    stem = Path(str(item.get("file_name") or des_path.stem)).stem
    ext = des_path.suffix.lower()
    download_name = f"{stem}_脱敏{ext}"
    media_type = mimetypes.guess_type(download_name)[0] or "application/octet-stream"
    return await run_in_bg_desens(des_path.read_bytes), download_name, media_type


async def download_document_desensitization_zip(
    context: Any, document: dict[str, Any],
) -> tuple[bytes, str]:
    des_root, manifest = _load_active_manifest(context.host, document)

    def _build_zip() -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            summary_manifest = {
                "document_id": document["id"],
                "file_name": document.get("file_name"),
                "attempt_id": manifest.get("attempt_id"),
                "bundle_sha256": manifest.get("bundle_sha256"),
                "policy_version": manifest.get("policy_version"),
                "items": [
                    {
                        "item_id": i["item_id"],
                        "category": i["category"],
                        "file_name": i["file_name"],
                        "desensitized_sha256": i["desensitized_sha256"],
                        "excluded": i.get("excluded", False),
                        "reviewed": i.get("reviewed", False),
                    }
                    for i in manifest.get("items") or []
                ],
            }
            zf.writestr("bundle-manifest.json", json.dumps(summary_manifest, ensure_ascii=False, indent=2))
            used_names: set[str] = set()
            for item in manifest.get("items") or []:
                if item.get("excluded"):
                    continue
                p = Path(str(item.get("desensitized_path") or "")).resolve()
                if not _is_contained(p, des_root) or not p.is_file():
                    continue
                cat_dir = {
                    "report": "01_主报告",
                    "attachment": "02_补充附件",
                    "image": "03_视觉图片",
                    "standard": "04_共享标准",
                }.get(str(item.get("category") or ""), "99_其他")
                safe = standards_service.safe_name(f"{Path(str(item['file_name'])).stem}_脱敏{p.suffix.lower()}")
                arc = f"{cat_dir}/{safe}"
                if arc in used_names:
                    arc = f"{cat_dir}/{item['item_id']}_{safe}"
                used_names.add(arc)
                zf.write(p, arc)
        return buf.getvalue()

    zip_bytes = await run_in_bg_desens(_build_zip)
    stem = standards_service.safe_name(Path(str(document.get("file_name") or "report")).stem)
    return zip_bytes, f"{stem}_全量脱敏包.zip"


def _rederive_item_sync(
    host: Any,
    doc_root: Path,
    des_root: Path,
    manifest: dict[str, Any],
    item: dict[str, Any],
    *,
    global_terms: list[str],
    ocr_cache: Path,
) -> None:
    """Re-run local desensitization on one item using its stored original + current terms/OCR overrides/manual boxes."""
    skill = _load_desensitize_skill()
    cat = str(item.get("category") or "")
    item_id = str(item["item_id"])
    disabled = list(item.get("disabled_box_ids") or [])
    manual = list(item.get("manual_boxes") or [])
    pol = skill["core"].load_policy("lab-audit-report", custom_terms=global_terms)
    doc_ocr = _doc_ocr_cache_dir(doc_root)
    std_ocr = _ocr_cache_root(host)

    if cat == "report":
        item_dir = des_root / "report" / "report_main"
        shutil.rmtree(item_dir, ignore_errors=True)
        updated_item, sig_presence = _prepare_main_report_item_sync(
            doc_root, Path(item["source_path"]), item["file_name"], item_dir,
            custom_terms=global_terms, manual_boxes=manual, disabled_box_ids=disabled,
            ocr_cache_dir=doc_ocr,
        )
        updated_item["reviewed"] = False
        item.clear()
        item.update(updated_item)
        manifest["signature_presence"] = sig_presence
        if sig_presence:
            (des_root / "signature-presence.json").write_text(
                json.dumps(sig_presence, ensure_ascii=False, indent=2), encoding="utf-8",
            )
    elif cat == "image" or (cat == "attachment" and Path(str(item.get("desensitized_path") or "")).suffix.lower() in IMAGE_EXTENSIONS):
        was_reviewed = bool(item.get("reviewed", cat == "image"))
        out = Path(str(item["desensitized_path"])).resolve()
        src_raw = str(item.get("source_path") or "").strip()
        src = Path(src_raw).resolve() if (src_raw and Path(src_raw).is_file()) else out
        if out.exists() and out != src:
            out.unlink(missing_ok=True)
        res = skill["visual"].desensitize_image(
            src, out, policy=pol, enable_ocr=True,
            ocr_cache_dir=(std_ocr if str(item.get("parent_kind") or "") == "standard" else doc_ocr),
            disabled_box_ids=set(disabled), manual_boxes=manual,
        )
        item["desensitized_sha256"] = _sha256_file(out)
        item["ocr_boxes"] = list(res.get("boxes") or [])
        item["ocr_status"] = str(res.get("ocr_status") or "not_applicable")
        item["residual_warnings"] = list(res.get("residual_warnings") or [])
        item["redaction_count"] = _count_redactions(res)
        item["reviewed"] = was_reviewed
        item["replaced_by_user"] = False
        # If this is an embedded image inside a spreadsheet, sync pixels back into parent workbook!
        parent_id = str(item.get("parent_item_id") or "")
        if parent_id and item.get("embedded_sheet") and item.get("embedded_index"):
            parent = next((i for i in manifest["items"] if i.get("item_id") == parent_id), None)
            if parent and Path(str(parent.get("desensitized_path") or "")).suffix.lower() in SPREADSHEET_EXTENSIONS:
                parent["desensitized_sha256"] = _sync_embedded_image_into_workbook(
                    Path(parent["desensitized_path"]),
                    sheet_name=str(item["embedded_sheet"]),
                    image_index=int(item["embedded_index"]),
                    new_image_path=out,
                    remove_image=bool(item.get("excluded")),
                )
    elif cat == "standard":
        sid = str(item.get("standard_id") or "")
        if not sid and item_id.startswith("std_"):
            sid = item_id[4:]
        src = Path(str(item["source_path"])).resolve()
        s_sha = str(item.get("source_sha256") or "") or _sha256_file(src)
        rec_dir = standards_service.standard_dir(host, sid) if sid else None
        cached_std = load_valid_standard_desensitization(rec_dir, s_sha) if (rec_dir is not None and rec_dir.is_dir()) else None
        item_dir = des_root / "standard" / item_id
        item_dir.mkdir(parents=True, exist_ok=True)
        prev_out = Path(str(item.get("desensitized_path") or "")).resolve() if item.get("desensitized_path") else None
        if cached_std is not None and not disabled and not manual:
            base_des = Path(str(cached_std["desensitized_path"])).resolve()
            if not global_terms or not _file_contains_any_term_fast(base_des, global_terms):
                dest_file = (item_dir / f"desensitized{base_des.suffix.lower()}").resolve()
                if prev_out is not None and prev_out.exists() and prev_out != src and _is_contained(prev_out, des_root):
                    prev_out.unlink(missing_ok=True)
                _link_or_copy(base_des, dest_file)
                item["desensitized_path"] = str(dest_file)
                item["desensitized_sha256"] = _sha256_file(dest_file)
                item["reused_pre_desensitized"] = True
                item["library_confirmed"] = bool(cached_std.get("library_confirmed"))
                item["replaced_by_user"] = bool(cached_std.get("replaced_by_user"))
                item["reviewed"] = True
                item["redaction_count"] = int(cached_std.get("redaction_count") or 0)
                item["stats"] = dict(cached_std.get("stats") or {})
                item["residual_warnings"] = list(cached_std.get("residual_warnings") or [])
                item["ocr_boxes"] = list(cached_std.get("ocr_boxes") or [])
                item["ocr_status"] = str(cached_std.get("ocr_status") or "not_applicable")
                item["diff_preview"] = list(cached_std.get("diff_preview") or [])
                return
            if base_des.suffix.lower() == ".pdf":
                dest_file = (item_dir / "desensitized.pdf").resolve()
                if prev_out is not None and prev_out.exists() and prev_out != src and _is_contained(prev_out, des_root):
                    prev_out.unlink(missing_ok=True)
                ov_stats = skill["report"].overlay_pdf_custom_redactions(
                    base_des, dest_file,
                    base_meta=cached_std.get("stats") if isinstance(cached_std.get("stats"), dict) else {},
                    custom_terms=global_terms,
                    ocr_cache_dir=std_ocr,
                    scan_residual=True,
                )
                clean_stats = {
                    k: v for k, v in ov_stats.items()
                    if k not in {"file", "output", "residual_warnings", "ocr_boxes", "signature_presence"}
                }
                item["desensitized_path"] = str(dest_file)
                item["desensitized_sha256"] = _sha256_file(dest_file)
                item["reused_pre_desensitized"] = False
                item["library_confirmed"] = False
                item["replaced_by_user"] = False
                item["reviewed"] = True
                item["redaction_count"] = _count_redactions(clean_stats)
                item["stats"] = clean_stats
                item["residual_warnings"] = list(ov_stats.get("residual_warnings") or [])
                item["ocr_boxes"] = list(ov_stats.get("ocr_boxes") or [])
                item["ocr_status"] = str(ov_stats.get("ocr_status") or cached_std.get("ocr_status") or "not_applicable")
                item["diff_preview"] = list(cached_std.get("diff_preview") or [])
                return
            src = base_des
        if prev_out is not None and prev_out.exists() and prev_out != src and _is_contained(prev_out, des_root):
            prev_out.unlink(missing_ok=True)
        res = skill["bundle"].desensitize_file(
            src, item_dir, profile="lab-audit-report", custom_terms=global_terms or None,
            enable_ocr=bool(disabled or manual or cached_std is None), ocr_cache_dir=std_ocr,
            disabled_box_ids=set(disabled), manual_boxes=manual,
        )
        out = Path(str(res["output"])).resolve()
        stats = {
            k: v for k, v in res.items()
            if k not in {"file", "output", "residual_warnings", "ocr_boxes", "boxes", "diff_preview", "extracted_images", "signature_presence"}
        }
        item["desensitized_path"] = str(out)
        item["desensitized_sha256"] = _sha256_file(out)
        item["reused_pre_desensitized"] = False
        item["library_confirmed"] = False
        item["replaced_by_user"] = False
        item["reviewed"] = True
        item["redaction_count"] = _count_redactions(stats)
        item["stats"] = stats
        item["residual_warnings"] = list(res.get("residual_warnings") or [])
        item["ocr_boxes"] = list(res.get("ocr_boxes") or res.get("boxes") or [])
        item["ocr_status"] = str(res.get("ocr_status") or "not_applicable")
        item["diff_preview"] = list(res.get("diff_preview") or [])
    else:
        was_reviewed_att = bool(item.get("reviewed"))
        prev_sha_att = str(item.get("desensitized_sha256") or "")
        src = Path(str(item["source_path"])).resolve()
        item_dir = des_root / cat / item_id
        prev_out = Path(str(item.get("desensitized_path") or "")).resolve() if item.get("desensitized_path") else None
        if prev_out is not None and prev_out.exists() and prev_out != src and _is_contained(prev_out, des_root):
            prev_out.unlink(missing_ok=True)
        res = skill["bundle"].desensitize_file(
            src, item_dir, profile="lab-audit-report", custom_terms=global_terms or None,
            enable_ocr=True, ocr_cache_dir=doc_ocr,
            disabled_box_ids=set(disabled), manual_boxes=manual,
        )
        out = Path(str(res["output"])).resolve()
        new_sha_att = _sha256_file(out)
        stats = {
            k: v for k, v in res.items()
            if k not in {"file", "output", "residual_warnings", "ocr_boxes", "boxes", "diff_preview", "extracted_images", "signature_presence"}
        }
        item["desensitized_path"] = str(out)
        item["desensitized_sha256"] = new_sha_att
        item["reused_pre_desensitized"] = False
        item["library_confirmed"] = False
        item["replaced_by_user"] = False
        item["reviewed"] = True if cat == "standard" else (was_reviewed_att and new_sha_att == prev_sha_att)
        item["redaction_count"] = _count_redactions(stats)
        item["stats"] = stats
        item["residual_warnings"] = list(res.get("residual_warnings") or [])
        item["ocr_boxes"] = list(res.get("ocr_boxes") or res.get("boxes") or [])
        item["ocr_status"] = str(res.get("ocr_status") or "not_applicable")
        item["diff_preview"] = list(res.get("diff_preview") or [])


async def apply_document_redactions(
    context: Any, store: HostDocumentRepository, document: dict[str, Any], payload: dict[str, Any], base_url: str,
) -> dict[str, Any]:
    if document.get("status") != "awaiting_confirmation":
        raise ProviderError("仅在「待脱敏确认」状态下可修改脱敏规则与涂黑框。", status_code=409, code="invalid_state")
    host = context.host
    doc_root = _doc_dir(host, str(document["id"]), document).resolve()
    des_root, manifest = _load_active_manifest(host, document)
    ocr_cache = _doc_ocr_cache_dir(doc_root)

    terms_changed = False
    force_reapply = bool(payload.get("force_reapply"))
    if "custom_terms" in payload:
        new_terms = _normalize_custom_terms(payload["custom_terms"])
        if new_terms != list(manifest.get("custom_terms") or []):
            manifest["custom_terms"] = new_terms
            terms_changed = True
        elif force_reapply:
            terms_changed = True
    elif "add_terms" in payload:
        merged = _normalize_custom_terms([*(manifest.get("custom_terms") or []), *(_normalize_custom_terms(payload["add_terms"]))])
        if merged != list(manifest.get("custom_terms") or []):
            manifest["custom_terms"] = merged
            terms_changed = True
        elif force_reapply:
            terms_changed = True

    global_terms = list(manifest.get("custom_terms") or [])
    target_item_id = str(payload.get("item_id") or "").strip()
    affected_ids: set[str] = set()

    if target_item_id:
        item = next((i for i in manifest["items"] if i.get("item_id") == target_item_id), None)
        if item is None:
            raise ProviderError("目标脱敏条目不存在。", status_code=404, code="item_not_found")
        if "disabled_box_ids" in payload:
            item["disabled_box_ids"] = sorted({str(x).strip() for x in (payload.get("disabled_box_ids") or []) if str(x).strip()})
            affected_ids.add(target_item_id)
        if "toggle_box_id" in payload:
            box_id = str(payload.get("toggle_box_id") or "").strip()
            if box_id:
                disabled = set(item.get("disabled_box_ids") or [])
                if box_id in disabled:
                    disabled.remove(box_id)
                else:
                    disabled.add(box_id)
                item["disabled_box_ids"] = sorted(disabled)
                affected_ids.add(target_item_id)
        if "manual_boxes" in payload:
            item["manual_boxes"] = _normalize_manual_boxes(payload["manual_boxes"])
            affected_ids.add(target_item_id)
        if "add_manual_box" in payload and isinstance(payload["add_manual_box"], dict):
            existing_boxes = list(item.get("manual_boxes") or [])
            added = _normalize_manual_boxes([payload["add_manual_box"]])
            item["manual_boxes"] = existing_boxes + added
            affected_ids.add(target_item_id)
        if "remove_manual_box_id" in payload:
            rm_id = str(payload.get("remove_manual_box_id") or "").strip()
            item["manual_boxes"] = [b for b in (item.get("manual_boxes") or []) if b.get("box_id") != rm_id]
            affected_ids.add(target_item_id)

    if terms_changed:
        # Global custom terms apply to all non-excluded, non-user-replaced items
        for it in manifest["items"]:
            if not it.get("excluded") and not it.get("replaced_by_user"):
                affected_ids.add(str(it["item_id"]))

    if affected_ids:
        def _apply_all() -> None:
            shutil.rmtree(des_root / "preview-cache", ignore_errors=True)
            for it in manifest["items"]:
                if str(it.get("item_id")) in affected_ids:
                    _rederive_item_sync(host, doc_root, des_root, manifest, it, global_terms=global_terms, ocr_cache=ocr_cache)

        await run_in_bg_desens(_apply_all)
        manifest["bundle_sha256"] = _recompute_bundle_sha(manifest["items"])
        manifest["updated_at"] = _now()
        await run_in_bg_desens(_write_json, des_root / "bundle-manifest.json", manifest)

        report_item = next((i for i in manifest["items"] if i.get("category") == "report"), None)
        if report_item:
            await store.update(str(document["id"]), desensitized_path=report_item["desensitized_path"])

    pub = _public_manifest(base_url, document, manifest, host, context=context)
    if "custom_terms" in payload or "add_terms" in payload:
        total_custom_hits = 0
        matched_files: list[str] = []
        terms_tuple = tuple(global_terms)
        skill = _load_desensitize_skill()
        for it in manifest["items"]:
            if it.get("excluded") or it.get("replaced_by_user"):
                continue
            item_hits = int((it.get("stats") or {}).get("custom_term_hits") or 0)
            if item_hits == 0 and terms_tuple:
                for ob in (it.get("ocr_boxes") or []):
                    if isinstance(ob, dict) and ob.get("enabled", True) and ob.get("category") == "custom_term":
                        item_hits += 1
                for df in (it.get("diff_preview") or []):
                    if isinstance(df, dict):
                        bf = str(df.get("before") or "")
                        if bf and skill["core"].find_custom_term_spans(bf, terms_tuple):
                            item_hits += 1
            if item_hits > 0:
                total_custom_hits += item_hits
                matched_files.append(str(it.get("file_name") or it.get("item_id") or ""))
        pub["redaction_feedback"] = {
            "custom_terms": global_terms,
            "custom_term_hits": total_custom_hits,
            "matched_items": matched_files,
        }
    return pub


async def replace_document_desensitization_item(
    context: Any, store: HostDocumentRepository, document: dict[str, Any],
    item_id: str, file_bytes: bytes, uploaded_name: str, base_url: str,
) -> dict[str, Any]:
    if document.get("status") != "awaiting_confirmation":
        raise ProviderError("仅在「待脱敏确认」状态下可替换脱敏文件。", status_code=409, code="invalid_state")
    host = context.host
    des_root, manifest = _load_active_manifest(host, document)
    item = next((i for i in manifest["items"] if i.get("item_id") == item_id), None)
    if item is None:
        raise ProviderError("目标脱敏条目不存在。", status_code=404, code="item_not_found")
    expected_ext = str(item.get("extension") or Path(str(item.get("desensitized_path") or "")).suffix).lower()
    uploaded_ext = Path(uploaded_name or "").suffix.lower()
    if expected_ext and uploaded_ext != expected_ext:
        raise ProviderError(
            f"替换文件格式须与脱敏件一致（期望 {expected_ext}，实际 {uploaded_ext or '无后缀'}）。",
            status_code=422, code="extension_mismatch",
        )
    dest_path = Path(str(item["desensitized_path"])).resolve()
    if not _is_contained(dest_path, des_root):
        raise ProviderError("脱敏文件路径非法。", status_code=403, code="file_forbidden")
    tmp_path = dest_path.with_name(f".replace-{uuid.uuid4().hex}{uploaded_ext}")
    try:
        await run_in_bg_desens(tmp_path.write_bytes, file_bytes)
        await run_in_bg_desens(validate_upload, tmp_path, uploaded_name or f"desensitized{uploaded_ext}")
        await run_in_bg_desens(_replace_file_with_retry, tmp_path, dest_path)
    finally:
        tmp_path.unlink(missing_ok=True)

    shutil.rmtree(des_root / "preview-cache", ignore_errors=True)
    des_sha = await run_in_bg_desens(_sha256_file, dest_path)
    warnings = await run_in_bg_desens(
        _scan_file_residual_warnings_sync, dest_path, manifest.get("custom_terms"),
    )
    if item.get("category") == "report" and item.get("desensitized_sha256") != des_sha:
        item["table_supplement_status"] = "none"
    item["desensitized_sha256"] = des_sha
    item["replaced_by_user"] = True
    item["reused_pre_desensitized"] = False
    item["reviewed"] = False
    item["residual_warnings"] = warnings
    item["ocr_boxes"] = []
    item["ocr_status"] = "replaced_by_user"
    if uploaded_ext == ".pdf":
        try:
            import pymupdf
            with _PYMUPDF_LOCK:
                with pymupdf.open(str(dest_path)) as doc:
                    item["page_count"] = int(doc.page_count)
        except Exception:
            pass
    # If replaced item is an embedded image, sync back into parent Excel workbook
    parent_id = str(item.get("parent_item_id") or "")
    if parent_id and item.get("embedded_sheet") and item.get("embedded_index"):
        parent = next((i for i in manifest["items"] if i.get("item_id") == parent_id), None)
        if parent and Path(str(parent.get("desensitized_path") or "")).suffix.lower() in SPREADSHEET_EXTENSIONS:
            parent["desensitized_sha256"] = await run_in_bg_desens(
                _sync_embedded_image_into_workbook,
                Path(parent["desensitized_path"]),
                sheet_name=str(item["embedded_sheet"]),
                image_index=int(item["embedded_index"]),
                new_image_path=dest_path,
            )

    manifest["bundle_sha256"] = _recompute_bundle_sha(manifest["items"])
    manifest["updated_at"] = _now()
    await run_in_bg_desens(_write_json, des_root / "bundle-manifest.json", manifest)
    return _public_manifest(base_url, document, manifest, host, context=context)


async def patch_document_desensitization_item(
    context: Any, document: dict[str, Any], item_id: str, payload: dict[str, Any], base_url: str,
) -> dict[str, Any]:
    if document.get("status") != "awaiting_confirmation":
        raise ProviderError("仅在「待脱敏确认」状态下可更新核对状态。", status_code=409, code="invalid_state")
    host = context.host
    des_root, manifest = _load_active_manifest(host, document)

    # Batch shortcut: mark an entire category (or all non-excluded items) reviewed in one atomic write
    if item_id == "_bulk_group":
        target_cat = str(payload.get("category") or "all").strip().lower()
        if target_cat not in {"report", "attachment", "standard", "image", "all"}:
            raise ProviderError("无效的分组类型。", status_code=422, code="invalid_category")
        want_reviewed = bool(payload.get("reviewed", True))
        for it in manifest["items"]:
            if it.get("excluded"):
                continue
            if target_cat == "all" or str(it.get("category") or "") == target_cat:
                it["reviewed"] = want_reviewed
        manifest["updated_at"] = _now()
        await run_in_bg_preview(_write_json, des_root / "bundle-manifest.json", manifest)
        return _public_manifest(base_url, document, manifest, host, context=context)

    # Backward-compatible batch shortcut for clean pre-desensitized standards
    if item_id == "_bulk_standards" and payload.get("mark_clean_standards_reviewed"):
        for it in manifest["items"]:
            if (it.get("category") == "standard" and not it.get("excluded")
                    and it.get("reused_pre_desensitized") and not (it.get("residual_warnings") or [])):
                it["reviewed"] = True
        manifest["updated_at"] = _now()
        await run_in_bg_preview(_write_json, des_root / "bundle-manifest.json", manifest)
        return _public_manifest(base_url, document, manifest, host, context=context)

    item = next((i for i in manifest["items"] if i.get("item_id") == item_id), None)
    if item is None:
        raise ProviderError("脱敏条目不存在。", status_code=404, code="item_not_found")

    bundle_changed = False
    if "reviewed" in payload:
        item["reviewed"] = bool(payload["reviewed"])
    if "excluded" in payload:
        want_excluded = bool(payload["excluded"])
        if want_excluded and not item.get("excludable"):
            raise ProviderError("主报告与必选审核规则不可排除出送审范围。", status_code=422, code="item_not_excludable")
        if want_excluded != bool(item.get("excluded")):
            item["excluded"] = want_excluded
            bundle_changed = True
            # Cascade exclusion to child embedded images if parent attachment/standard is excluded
            for child in manifest["items"]:
                if child.get("parent_item_id") == item_id:
                    child["excluded"] = want_excluded
            # If excluding an embedded image inside an Excel workbook, remove it from parent workbook
            parent_id = str(item.get("parent_item_id") or "")
            if parent_id and item.get("embedded_sheet") and item.get("embedded_index"):
                parent = next((i for i in manifest["items"] if i.get("item_id") == parent_id), None)
                if parent and Path(str(parent.get("desensitized_path") or "")).suffix.lower() in SPREADSHEET_EXTENSIONS:
                    if want_excluded:
                        parent["desensitized_sha256"] = await run_in_bg_desens(
                            _sync_embedded_image_into_workbook,
                            Path(parent["desensitized_path"]),
                            sheet_name=str(item["embedded_sheet"]),
                            image_index=int(item["embedded_index"]),
                            new_image_path=None,
                            remove_image=True,
                        )
                    else:
                        # Re-derive parent to restore embedded image cleanly
                        doc_root = _doc_dir(host, str(document["id"]), document).resolve()
                        await run_in_bg_desens(
                            _rederive_item_sync, host, doc_root, des_root, manifest, parent,
                            global_terms=list(manifest.get("custom_terms") or []),
                            ocr_cache=_doc_ocr_cache_dir(doc_root),
                        )

    if bundle_changed:
        manifest["bundle_sha256"] = _recompute_bundle_sha(manifest["items"])
    manifest["updated_at"] = _now()
    await run_in_bg_preview(_write_json, des_root / "bundle-manifest.json", manifest)
    return _public_manifest(base_url, document, manifest, host, context=context)


async def cancel_document_desensitization(
    context: Any, store: HostDocumentRepository, document: dict[str, Any],
) -> dict[str, Any]:
    doc_id = str(document["id"])
    status = str(document.get("status") or "pending")
    if status not in {"awaiting_confirmation", "preparing"}:
        raise ProviderError("当前状态无需取消脱敏确认。", status_code=409, code="invalid_state")
    key = (store.task_scope, doc_id)
    active = _PREPARE_TASKS.get(key)
    if active is not None and not active[1].done():
        active[1].cancel()
    await store.update(doc_id, status="pending", progress=0, progress_text="已取消脱敏确认，请重新配置资料")
    return {"cancelled": True, "document_id": doc_id, "status": "pending"}


def _materialize_confirmed_library_sync(
    host: Any,
    destination: Path,
    manifest: dict[str, Any],
    standard_records_by_id: dict[str, dict[str, Any]],
    confirmation_id: str,
    audit_started_at: str,
) -> dict[str, Any]:
    """Build runs/{attempt_id}/library/ strictly from confirmed, non-excluded desensitized files."""
    destination = destination.resolve()
    if destination.exists():
        shutil.rmtree(destination)
    materials_root = destination / "materials"
    private_rules_root = destination / "rules"
    destination.mkdir(parents=True, exist_ok=True)
    materials_root.mkdir(parents=True, exist_ok=True)

    material_paths: list[Path] = []
    manifest_items: list[dict[str, Any]] = []
    rule_documents: list[dict[str, Any]] = []
    confirmed_file_hashes: dict[str, str] = {}

    # Main report PDF hash
    report_item = next((i for i in manifest["items"] if i.get("category") == "report" and not i.get("excluded")), None)
    if report_item is None:
        raise ProviderError("待审核主文档缺失。", status_code=409, code="report_missing")
    report_pdf = Path(str(report_item["desensitized_path"])).resolve()
    confirmed_file_hashes[str(report_pdf)] = str(report_item["desensitized_sha256"])

    ref_idx = 0
    for item in manifest["items"]:
        if item.get("excluded"):
            continue
        cat = str(item.get("category") or "")
        if cat == "report":
            continue
        # Skip embedded child images (already embedded inside parent desensitized workbook!)
        if cat == "image" and item.get("parent_item_id"):
            continue
        src_des = Path(str(item["desensitized_path"])).resolve()
        if not src_des.is_file():
            raise ProviderError(f"脱敏文件缺失：{item.get('file_name')}", status_code=409, code="desensitized_file_missing")
        file_name = standards_service.safe_name(str(item.get("file_name") or src_des.name))
        # Ensure target filename has the actual desensitized file extension
        if Path(file_name).suffix.lower() != src_des.suffix.lower():
            file_name = f"{Path(file_name).stem}{src_des.suffix.lower()}"

        if cat == "standard":
            sid = str(item["standard_id"])
            rec = standard_records_by_id.get(sid) or {}
            s_cat = str(item.get("material_type") or standards_service.material_type(rec))
            id_dir_name = standards_service.safe_name(sid)
            target_dir = materials_root / id_dir_name
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / file_name
            _link_or_copy(src_des, target)
            copied_sha = _sha256_file(target)
            if copied_sha.lower() != str(item["desensitized_sha256"]).lower():
                raise ProviderError(f"脱敏标准文件校验失败：{file_name}", status_code=409, code="bundle_hash_mismatch")
            confirmed_file_hashes[str(target.resolve())] = copied_sha
            ref_idx += 1
            reference_id = f"M{ref_idx:02d}"
            record_root = standards_service.standard_dir(host, sid)
            if s_cat == "audit_rules":
                cached_plan_path = standards_service._preprocessed_dir(record_root) / "rule_execution_plan.json"
                valid_plan = standards_service._load_valid_execution_plan(
                    record_root, str(item.get("source_sha256") or ""), rec.get("rule_sheets"),
                )
                rule_documents.append({
                    "document_id": sid,
                    "file_name": file_name,
                    "path": target,
                    "sha256": copied_sha,
                    "rule_sheets": rec.get("rule_sheets"),
                    "pack_cache_path": str(standards_service._preprocessed_dir(record_root) / "rule_pack.json"),
                    "execution_plan_path": str(cached_plan_path) if valid_plan is not None else None,
                })
            # Freeze preprocessed index files ONLY if derived from this exact desensitized version
            prep_index_file = None
            for idx_name in ("standard_index.json", "ledger_index.json"):
                candidate_idx = standards_service._preprocessed_dir(record_root) / idx_name
                if candidate_idx.is_file():
                    idx_payload = _read_json(candidate_idx)
                    idx_des_sha = str(idx_payload.get("desensitized_sha256") or "").lower()
                    if idx_des_sha and idx_des_sha == copied_sha.lower():
                        frozen_idx_dir = destination / "preprocessed" / id_dir_name
                        frozen_idx_dir.mkdir(parents=True, exist_ok=True)
                        frozen_idx = frozen_idx_dir / idx_name
                        _link_or_copy(candidate_idx, frozen_idx)
                        prep_index_file = str(frozen_idx)
                        break
            material_paths.append(target)
            manifest_items.append({
                "reference_id": reference_id,
                "standard_id": sid,
                "source": "shared_standard",
                "filename": file_name,
                "kind": standards_service.MATERIAL_TYPES.get(s_cat, "supplement"),
                "material_type": s_cat,
                "sha256": copied_sha,
                "desensitized": True,
                **({"preprocessed_index": prep_index_file} if prep_index_file else {}),
            })
        elif cat in {"attachment", "image"}:
            aid = str(item.get("attachment_id") or item["item_id"])
            id_dir_name = standards_service.safe_name(aid)
            target_dir = materials_root / f"attachment-{id_dir_name}"
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / file_name
            _link_or_copy(src_des, target)
            copied_sha = _sha256_file(target)
            if copied_sha.lower() != str(item["desensitized_sha256"]).lower():
                raise ProviderError(f"脱敏附件校验失败：{file_name}", status_code=409, code="bundle_hash_mismatch")
            confirmed_file_hashes[str(target.resolve())] = copied_sha
            ref_idx += 1
            reference_id = f"M{ref_idx:02d}"
            material_paths.append(target)
            manifest_items.append({
                "reference_id": reference_id,
                "attachment_id": aid,
                "source": "report_attachment",
                "filename": file_name,
                "kind": standards_service.classify_material(file_name),
                "sha256": copied_sha,
                "desensitized": True,
            })

    rule_snapshot = standards_service._snapshot_selected_rules(private_rules_root, rule_documents)
    snapshot_payload = {
        "materials": manifest_items,
        "rules": rule_snapshot,
        "material_paths": [str(p.resolve()) for p in material_paths],
        "rules_dir": str(Path(rule_snapshot["rules_dir"]).resolve()),
        "prepared": False,
        "desensitized": True,
        "confirmation_id": confirmation_id,
        "bundle_sha256": str(manifest.get("bundle_sha256") or ""),
        "audit_started_at": audit_started_at,
    }
    _write_json(destination / "audit-library-snapshot.json", snapshot_payload)
    return {
        "snapshot_payload": snapshot_payload,
        "confirmed_file_hashes": confirmed_file_hashes,
        "report_pdf": str(report_pdf),
    }


async def confirm_document_desensitization(
    context: Any,
    store: HostDocumentRepository,
    document: dict[str, Any],
    payload: dict[str, Any],
    *,
    client_ip: str = "",
) -> dict[str, Any]:
    """Verify full bundle_sha256 against live disk bytes, write immutable receipt, and launch AI audit."""
    import audit_service

    host = context.host
    doc_id = str(document["id"])
    user_id = _user_id(context)
    doc_status = str(document.get("status") or "pending")
    req_attempt = str(payload.get("attempt_id") or "").strip()

    # Multi-tab / double-click idempotency: if another tab already confirmed this attempt and launched AI audit,
    # return the persisted confirmation receipt cleanly instead of failing with a 409 state error.
    if doc_status == "running":
        try:
            running_des_root, running_manifest = _load_active_manifest(host, document)
            existing_receipt_path = running_des_root / "confirmation-receipt.json"
            if existing_receipt_path.is_file() and (
                not req_attempt or req_attempt == str(running_manifest.get("attempt_id") or "")
            ):
                existing_receipt = await run_in_bg_desens(_read_json, existing_receipt_path)
                if isinstance(existing_receipt, dict) and existing_receipt.get("confirmation_id"):
                    return {**existing_receipt, "already_running": True}
        except ProviderError:
            pass
        raise ProviderError("该文档已完成脱敏确认并正在执行 AI 审核中，无需重复确认。", status_code=409, code="audit_already_running")

    allow_from_non_awaiting = False
    if doc_status != "awaiting_confirmation":
        if doc_status in {"pending", "completed", "failed"}:
            try:
                cand_des_root, cand_manifest = _load_active_manifest(host, document)
                cand_state = _read_json(cand_des_root / "state.json") if (cand_des_root / "state.json").is_file() else {}
                if (
                    str(cand_state.get("status") or "") == "awaiting_confirmation"
                    and (not req_attempt or req_attempt == str(cand_manifest.get("attempt_id") or ""))
                ):
                    allow_from_non_awaiting = True
            except ProviderError:
                pass
        if not allow_from_non_awaiting:
            raise ProviderError("当前文档不在「待脱敏确认」状态，无法签发确认。", status_code=409, code="invalid_state")

    if payload.get("acknowledged_declaration") is not True:
        raise ProviderError("请先勾选《脱敏数据规范》核对确认声明。", status_code=422, code="declaration_required")

    des_root, manifest = _load_active_manifest(host, document)
    if req_attempt and req_attempt != str(manifest.get("attempt_id") or ""):
        raise ProviderError("脱敏会话已变更，请刷新确认台后重试。", status_code=409, code="attempt_mismatch")

    items = manifest.get("items") or []
    active_items = [i for i in items if not i.get("excluded")]

    # Allow frontend to submit final reviewed item IDs in confirm payload as well
    confirmed_items_input = payload.get("confirmed_items")
    if isinstance(confirmed_items_input, list) and confirmed_items_input:
        confirmed_map: dict[str, str] = {}
        for entry in confirmed_items_input:
            if isinstance(entry, dict) and entry.get("item_id"):
                confirmed_map[str(entry["item_id"])] = str(entry.get("desensitized_sha256") or "").strip().lower()
        for it in active_items:
            iid = str(it["item_id"])
            if iid in confirmed_map:
                if confirmed_map[iid] and confirmed_map[iid] != str(it.get("desensitized_sha256") or "").lower():
                    raise ProviderError(
                        f"文件「{it.get('file_name')}」脱敏版本已变化，请刷新预览重新核对。",
                        status_code=409, code="bundle_hash_mismatch",
                    )
                it["reviewed"] = True

    # Enforce mandatory review guardrails:
    # Main report, all non-excluded attachments, all non-excluded images, and any standard with warnings MUST be reviewed
    unreviewed = [
        it.get("file_name") or it.get("item_id")
        for it in active_items
        if not it.get("reviewed")
    ]
    if unreviewed and not payload.get("reuse_prior_confirmation"):
        raise ProviderError(
            f"尚有 {len(unreviewed)} 项送审文件未完成人工核对（例如：{unreviewed[0]}），请逐项核对后再放行。",
            status_code=422, code="items_unreviewed",
        )

    # Check residual risk acknowledgement
    total_warnings = sum(len(i.get("residual_warnings") or []) for i in active_items)
    if total_warnings > 0 and payload.get("acknowledged_residual_risks") is not True:
        raise ProviderError(
            f"当前仍有 {total_warnings} 处疑似敏感残留告警，请在二次确认框中明确核实后放行。",
            status_code=422, code="residual_risks_unacknowledged",
        )

    # Recompute LIVE SHA-256 on disk for EVERY non-excluded item and verify EVERY doc is desensitized!
    def _verify_live_hashes() -> tuple[str, list[dict[str, Any]]]:
        verified_items: list[dict[str, Any]] = []
        undesensitized_names: list[str] = []
        has_report = False
        for it in items:
            if it.get("excluded"):
                verified_items.append(it)
                continue
            if it.get("category") == "report":
                has_report = True
            p = Path(str(it.get("desensitized_path") or "")).resolve()
            src_raw = str(it.get("source_path") or "").strip()
            src_p = Path(src_raw).resolve() if src_raw else None
            if (not _is_contained(p, des_root) or not p.is_file()
                    or not str(it.get("desensitized_sha256") or "").strip()
                    or (src_p is not None and p == src_p)):
                undesensitized_names.append(str(it.get("file_name") or it.get("item_id")))
                continue
            live_sha = _sha256_file(p)
            if live_sha.lower() != str(it.get("desensitized_sha256") or "").lower():
                raise ProviderError(
                    f"检测到脱敏文件「{it.get('file_name')}」在确认前发生变更，已中止发送。",
                    status_code=409, code="bundle_hash_mismatch",
                )
            verified_items.append(it)
        if not has_report:
            undesensitized_names.insert(0, str(document.get("file_name") or "待审核主文档"))
        if undesensitized_names:
            raise ProviderError(
                f"审核前校验未通过：以下文档尚未完成脱敏，已中止审核：{'、'.join(undesensitized_names)}",
                status_code=409,
                code="undesensitized_documents",
            )
        return _recompute_bundle_sha(verified_items), verified_items

    live_bundle_sha, _ = await run_in_bg_desens(_verify_live_hashes)
    submitted_bundle_sha = str(payload.get("bundle_sha256") or "").strip().lower()
    if not submitted_bundle_sha or submitted_bundle_sha != live_bundle_sha.lower():
        raise ProviderError(
            "脱敏包整体哈希（bundle_sha256）不匹配，文件可能已更新，请刷新预览后重新确认。",
            status_code=409, code="bundle_hash_mismatch",
        )

    # Re-validate current standard access before materializing
    std_records_by_id: dict[str, dict[str, Any]] = {}
    selected_std_ids: list[str] = []
    selected_att_ids: list[str] = []
    for it in active_items:
        if it.get("category") == "standard":
            sid = str(it["standard_id"])
            rec = await standards_service.get_standard(host, sid)
            if rec is None or not await standards_service.standard_accessible(context, sid):
                raise ProviderError("部分已选共享标准的授权已变更，请重新选择资料。", status_code=409, code="selection_revoked")
            std_records_by_id[sid] = rec
            selected_std_ids.append(sid)
        elif it.get("category") in {"attachment", "image"} and it.get("attachment_id"):
            selected_att_ids.append(str(it["attachment_id"]))

    if not any(standards_service.material_type(r) == "audit_rules" for r in std_records_by_id.values()):
        raise ProviderError("至少需要保留一份已授权的审核规范。", status_code=422, code="audit_rules_required")
    await run_in_bg_desens(assert_standards_desensitized, host, list(std_records_by_id.values()))

    attempt_id = str(manifest["attempt_id"])
    attempt_dir = des_root.parent
    library_dir = attempt_dir / "library"
    confirmation_id = uuid.uuid4().hex
    confirmed_at = _now()

    should_start_audit = payload.get("start_audit") is not False
    materialized = await run_in_bg_desens(
        _materialize_confirmed_library_sync,
        host, library_dir, manifest, std_records_by_id, confirmation_id, confirmed_at,
    )
    frozen_manifest = materialized["snapshot_payload"]
    await standards_service.validate_frozen_rule_access(context, frozen_manifest)
    if should_start_audit:
        await audit_service._preflight_visual_model(context, library_dir, frozen_manifest)

    # Write immutable confirmation receipt on disk & append audit log BEFORE starting LLM!
    report_item = next(i for i in active_items if i.get("category") == "report")
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "confirmation_id": confirmation_id,
        "confirmation_mode": str(manifest.get("confirmation_mode") or "workbench_confirmed"),
        "document_id": doc_id,
        "attempt_id": attempt_id,
        "owner_id": user_id,
        "confirmed_by": _user_display_name(context),
        "confirmed_at": confirmed_at,
        "bundle_sha256": live_bundle_sha,
        "policy_version": str(manifest.get("policy_version") or ""),
        "declaration_version": DECLARATION_VERSION,
        "acknowledged_declaration": True,
        "acknowledged_residual_risks": bool(payload.get("acknowledged_residual_risks")),
        "residual_warning_count": total_warnings,
        "client_ip": str(client_ip or ""),
        "custom_terms": list(manifest.get("custom_terms") or []),
        "manual_redactions": [
            {"item_id": i["item_id"], "boxes": i.get("manual_boxes") or []}
            for i in active_items if i.get("manual_boxes")
        ],
        "ocr_overrides": [
            {"item_id": i["item_id"], "disabled_box_ids": i.get("disabled_box_ids") or []}
            for i in active_items if i.get("disabled_box_ids")
        ],
        "report_desensitized_path": materialized["report_pdf"],
        "preparation_dir": str(report_item.get("preparation_dir") or ""),
        "signature_presence_path": str(des_root / "signature-presence.json") if (des_root / "signature-presence.json").is_file() else "",
        "confirmed_file_hashes": materialized["confirmed_file_hashes"],
        "items": [
            {
                "item_id": i["item_id"],
                "category": i["category"],
                "file_name": i["file_name"],
                "desensitized_sha256": i["desensitized_sha256"],
                "excluded": bool(i.get("excluded")),
                "reused_pre_desensitized": bool(i.get("reused_pre_desensitized")),
                "replaced_by_user": bool(i.get("replaced_by_user")),
                "redaction_count": int(i.get("redaction_count") or 0),
                "residual_warning_count": len(i.get("residual_warnings") or []),
            }
            for i in items
        ],
    }
    await run_in_bg_desens(_write_json, des_root / "confirmation-receipt.json", receipt)
    await run_in_bg_desens(_append_confirmation_history, host, doc_id, receipt, document)
    _DESENS_META_CACHE.clear()

    if not should_start_audit:
        await run_in_bg_desens(_write_json, des_root / "state.json", {
            "attempt_id": attempt_id,
            "status": "confirmed",
            "progress": 100,
            "message": "文档脱敏已人工确认，等待提交审核",
            "error": "",
            "updated_at": confirmed_at,
        })
        await store.update(
            doc_id,
            status="pending",
            progress=100,
            progress_text="文档脱敏已确认，可提交审核",
            snapshot_attempt_id=attempt_id,
            desensitized_path=materialized["report_pdf"],
            desensitized_name=f"{Path(str(document.get('file_name') or 'report')).stem}_脱敏.pdf",
            error_code="",
            error_message="",
        )
        try:
            refreshed_after_confirm = await store.get(doc_id, user_id) or document
            await run_in_bg_desens(
                prune_superseded_document_runs,
                host,
                refreshed_after_confirm,
                extra_keep_ids={attempt_id},
            )
        except Exception:
            logger.debug("Superseded run pruning skipped after confirm-only", exc_info=True)
        return {**receipt, "audit_started": False}

    # Start the audit using the confirmed attempt directory & confirmation receipt!
    await audit_service.start_confirmed_document_audit(
        context,
        store,
        document,
        attempt_dir=attempt_dir,
        attempt_id=attempt_id,
        standard_ids=selected_std_ids,
        attachment_ids=selected_att_ids,
        confirmation_receipt=receipt,
        allow_from_non_awaiting=allow_from_non_awaiting,
    )
    try:
        refreshed_after_confirm = await store.get(doc_id, user_id) or document
        await run_in_bg_desens(
            prune_superseded_document_runs,
            host,
            refreshed_after_confirm,
            extra_keep_ids={attempt_id},
        )
    except Exception:
        logger.debug("Superseded run pruning skipped after confirmation", exc_info=True)
    return {**receipt, "audit_started": True}


def prune_superseded_document_runs(
    host: Any,
    document: dict[str, Any],
    *,
    extra_keep_ids: set[str] | None = None,
    min_age_seconds: float = 120.0,
) -> int:
    """Delete abandoned/superseded `runs/<old_attempt_id>` folders while keeping active & confirmed artifacts."""
    import time

    if host is None or not isinstance(document, dict) or not document.get("id"):
        return 0
    doc_id = str(document["id"])
    try:
        doc_root = _doc_dir(host, doc_id, document).resolve()
        runs_dir = (doc_root / "runs").resolve()
        runs_dir.relative_to(doc_root)
    except (OSError, ValueError):
        return 0
    if not runs_dir.is_dir():
        return 0

    keep: set[str] = set(extra_keep_ids or ())
    snap_id = str(document.get("snapshot_attempt_id") or "").strip()
    if snap_id:
        keep.add(snap_id)
    for raw_path in (document.get("report_path"), document.get("desensitized_path")):
        txt = str(raw_path or "").strip()
        if not txt:
            continue
        try:
            rel = Path(txt).resolve().relative_to(runs_dir)
            if rel.parts:
                keep.add(rel.parts[0])
        except (OSError, ValueError):
            continue
    history = _read_confirmation_history(host, doc_id, document)
    if history:
        latest_conf_aid = str(history[-1].get("attempt_id") or "").strip()
        if latest_conf_aid:
            keep.add(latest_conf_aid)

    now = time.time()
    removed = 0
    try:
        subdirs = [p for p in runs_dir.iterdir() if p.is_dir()]
    except OSError:
        return 0
    for cand in subdirs:
        if cand.name in keep:
            continue
        try:
            if min_age_seconds > 0 and (now - cand.stat().st_mtime) < min_age_seconds:
                continue
            state_path = cand / "desensitization" / "state.json"
            if state_path.is_file():
                st = _read_json(state_path)
                if str(st.get("status") or "") in {"preparing", "running"}:
                    continue
            shutil.rmtree(cand, ignore_errors=True)
            if not cand.exists():
                removed += 1
        except OSError:
            continue
    return removed


def sanitize_receipt_for_client(receipt: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(receipt, dict) or not receipt.get("confirmation_id"):
        return None
    items = [i for i in (receipt.get("items") or []) if not _is_standard_embedded_image(i)]
    active_items = [i for i in items if isinstance(i, dict) and not i.get("excluded")]
    excluded_items = [i for i in items if isinstance(i, dict) and i.get("excluded")]
    return {
        "confirmation_id": receipt.get("confirmation_id"),
        "confirmation_mode": str(receipt.get("confirmation_mode") or ""),
        "document_id": receipt.get("document_id"),
        "attempt_id": receipt.get("attempt_id"),
        "confirmed_by": receipt.get("confirmed_by") or receipt.get("owner_id") or "",
        "confirmed_at": receipt.get("confirmed_at") or "",
        "bundle_sha256": receipt.get("bundle_sha256") or "",
        "policy_version": receipt.get("policy_version") or "",
        "declaration_version": receipt.get("declaration_version") or DECLARATION_VERSION,
        "acknowledged_residual_risks": bool(receipt.get("acknowledged_residual_risks")),
        "residual_warning_count": int(receipt.get("residual_warning_count") or 0),
        "custom_terms": list(receipt.get("custom_terms") or []),
        "included_count": (
            len(active_items)
            if isinstance(receipt.get("items"), list) and len(receipt.get("items") or []) > 0
            else int(receipt.get("included_count") or 0)
        ),
        "excluded_count": (
            len(excluded_items)
            if isinstance(receipt.get("items"), list) and len(receipt.get("items") or []) > 0
            else int(receipt.get("excluded_count") or 0)
        ),
        "items": items,
    }


def load_document_receipt(host: Any, document: dict[str, Any], attempt_id: str = "") -> dict[str, Any] | None:
    doc_id = str(document["id"])
    aid = attempt_id.strip() or str(document.get("snapshot_attempt_id") or "").strip()
    if aid and Path(aid).name == aid:
        receipt_path = _attempt_desens_dir(host, doc_id, aid, document) / "confirmation-receipt.json"
        if receipt_path.is_file():
            data = _read_json(receipt_path)
            if data.get("confirmation_id"):
                return data
    # Fallback to latest entry in append-only confirmation log
    history = _read_confirmation_history(host, doc_id, document)
    return history[-1] if history else None


def verify_confirmation_id_for_audit(
    host: Any,
    document: dict[str, Any],
    user_id: str,
    confirmation_id: str,
    *,
    retry_snapshot_id: str = "",
) -> dict[str, Any]:
    """Verify confirmation_id AND ensure every participating document is desensitized on disk."""
    cid = str(confirmation_id or "").strip()
    if not cid:
        raise ProviderError(
            "审核前校验未通过：文档尚未完成脱敏确认，请先完成所有待审核文档及参考资料的脱敏确认后再审核。",
            status_code=409,
            code="desensitization_confirmation_required",
        )
    doc_id = str(document["id"])
    history = _read_confirmation_history(host, doc_id, document)
    matched = next((e for e in reversed(history) if str(e.get("confirmation_id") or "") == cid), None)
    if matched is None:
        # Also check current attempt's confirmation-receipt.json directly
        aid = retry_snapshot_id or str(document.get("snapshot_attempt_id") or "")
        if aid and Path(aid).name == aid:
            cand = _read_json(_attempt_desens_dir(host, doc_id, aid, document) / "confirmation-receipt.json")
            if str(cand.get("confirmation_id") or "") == cid:
                matched = cand
    if matched is None:
        raise ProviderError(
            "审核前校验未通过：脱敏确认凭证无效或已失效，请重新完成所有文档的脱敏确认。",
            status_code=409,
            code="desensitization_confirmation_required",
        )
    if str(matched.get("document_id") or "") != doc_id:
        raise ProviderError("脱敏确认凭证与当前文档不匹配。", status_code=409, code="desensitization_confirmation_required")
    allowed_owners = {
        str(x).strip()
        for x in (
            user_id,
            document.get("owner_id"),
            getattr(getattr(host, "user", None), "storage_user_id", ""),
        )
        if str(x or "").strip()
    }
    if allowed_owners and str(matched.get("owner_id") or "").strip() and str(matched.get("owner_id")).strip() not in allowed_owners:
        raise ProviderError("脱敏确认凭证不属于当前用户。", status_code=403, code="confirmation_forbidden")

    # Verify live desensitized report & confirmed hashes when recorded on the receipt
    raw_file = Path(str(document.get("file_path") or "")).resolve() if document.get("file_path") else None
    report_des = str(matched.get("report_desensitized_path") or "").strip()
    if report_des:
        rp = Path(report_des).resolve()
        if not rp.is_file() or (raw_file is not None and rp == raw_file):
            raise ProviderError(
                f"审核前校验未通过：主文档「{document.get('file_name') or doc_id}」缺少有效的脱敏副本，请重新脱敏后再审核。",
                status_code=409,
                code="undesensitized_documents",
            )
    confirmed_hashes = matched.get("confirmed_file_hashes")
    if isinstance(confirmed_hashes, dict) and confirmed_hashes:
        missing_or_changed: list[str] = []
        for fpath_str, expected_sha in confirmed_hashes.items():
            fp = Path(str(fpath_str)).resolve()
            if not fp.is_file() or (raw_file is not None and fp == raw_file):
                missing_or_changed.append(fp.name)
                continue
            if expected_sha and _sha256_file(fp).lower() != str(expected_sha).strip().lower():
                missing_or_changed.append(fp.name)
        if missing_or_changed:
            raise ProviderError(
                f"审核前校验未通过：以下脱敏文档缺失或已变更，请重新完成脱敏确认：{'、'.join(missing_or_changed[:6])}",
                status_code=409,
                code="undesensitized_documents",
            )

    if retry_snapshot_id:
        snap_path = _doc_dir(host, doc_id, document) / "runs" / retry_snapshot_id / "library" / "audit-library-snapshot.json"
        if snap_path.is_file():
            snap_data = _read_json(snap_path)
            snap_cid = str(snap_data.get("desensitization_confirmation_id") or "").strip()
            if snap_cid and snap_cid != cid:
                raise ProviderError(
                    "审核前校验未通过：历史审核快照与当前脱敏确认凭证不一致，请重新执行脱敏确认后再审核。",
                    status_code=409,
                    code="undesensitized_documents",
                )
    return matched


_DESENS_META_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}


def load_document_desensitization_meta(host: Any, document: dict[str, Any]) -> dict[str, Any]:
    """Lightweight summary fields attached to document list/detail DTOs (with mtime-keyed cache)."""
    doc_id = str(document.get("id") or "")
    status = str(document.get("status") or "pending")
    error_code = str(document.get("error_code") or "")
    snap_aid = str(document.get("snapshot_attempt_id") or "")
    cache_key: tuple[Any, ...] | None = None
    if host is not None and doc_id:
        try:
            d_dir = _doc_dir(host, doc_id, document)
            hist_p = d_dir / "desensitization-confirmations.jsonl"
            hist_m = hist_p.stat().st_mtime_ns if hist_p.is_file() else 0
            rcpt_m = 0
            mfst_m = 0
            if snap_aid and Path(snap_aid).name == snap_aid:
                rp = d_dir / "runs" / snap_aid / "desensitization" / "confirmation-receipt.json"
                if rp.is_file():
                    rcpt_m = rp.stat().st_mtime_ns
                mp = d_dir / "runs" / snap_aid / "desensitization" / "bundle-manifest.json"
                if mp.is_file():
                    mfst_m = mp.stat().st_mtime_ns
            cache_key = (str(d_dir), doc_id, status, error_code, snap_aid, str(document.get("updated_at") or ""), hist_m, rcpt_m, mfst_m)
            cached = _DESENS_META_CACHE.get(cache_key)
            if cached is not None:
                return dict(cached)
        except OSError:
            cache_key = None

    receipt = sanitize_receipt_for_client(load_document_receipt(host, document))
    pending_warn_cnt = 0
    if status == "awaiting_confirmation" and host is not None and doc_id and snap_aid and Path(snap_aid).name == snap_aid:
        try:
            mfst_data = _read_json(_attempt_desens_dir(host, doc_id, snap_aid, document) / "bundle-manifest.json")
            for it in mfst_data.get("items") or []:
                if isinstance(it, dict) and not it.get("excluded"):
                    pending_warn_cnt += len(it.get("residual_warnings") or [])
        except Exception:
            pending_warn_cnt = 0
    if status == "preparing":
        d_status = "preparing"
    elif status == "awaiting_confirmation":
        d_status = "awaiting_confirmation"
    elif error_code == "desensitization_prepare_failed" and status != "running":
        d_status = "failed"
    elif receipt is not None:
        d_status = "confirmed"
    else:
        d_status = ""
    result = {
        "desensitization_status": d_status,
        "confirmation_mode": str((receipt or {}).get("confirmation_mode") or ""),
        "pending_attempt_id": snap_aid if status in {"preparing", "awaiting_confirmation"} else "",
        "pending_residual_warning_count": pending_warn_cnt,
        "confirmed_bundle_sha256": str((receipt or {}).get("bundle_sha256") or ""),
        "confirmed_by": str((receipt or {}).get("confirmed_by") or ""),
        "confirmed_at": str((receipt or {}).get("confirmed_at") or ""),
        "confirmed_included_count": int((receipt or {}).get("included_count") or 0),
        "has_confirmation_receipt": receipt is not None,
    }
    if cache_key is not None:
        if len(_DESENS_META_CACHE) >= 2048:
            _DESENS_META_CACHE.pop(next(iter(_DESENS_META_CACHE)), None)
        _DESENS_META_CACHE[cache_key] = dict(result)
    return result


def _find_confirmed_receipt_and_manifest(
    host: Any, document: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Locate the latest valid confirmation receipt and its corresponding bundle-manifest.json."""
    doc_id = str(document.get("id") or "").strip()
    if not doc_id:
        return None, {}
    receipt = load_document_receipt(host, document)
    if not isinstance(receipt, dict) or not receipt.get("confirmation_id"):
        return None, {}
    aid = str(receipt.get("attempt_id") or "").strip()
    manifest: dict[str, Any] = {}
    if aid and Path(aid).name == aid:
        manifest = _read_json(_attempt_desens_dir(host, doc_id, aid, document) / "bundle-manifest.json")
    return receipt, manifest


def get_reusable_desensitization_info(
    host: Any, document: dict[str, Any], attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Check whether this document already has a verified desensitization confirmation reusable on re-audit."""
    empty = {
        "can_reuse_desensitization": False,
        "confirmed_attachment_ids": [],
        "prior_confirmed_by": "",
        "prior_confirmed_at": "",
    }
    if host is None or not isinstance(document, dict):
        return empty
    doc_id = str(document.get("id") or "").strip()
    raw_file_str = str(document.get("file_path") or "").strip()
    if not doc_id or not raw_file_str:
        return empty
    doc_root = _doc_dir(host, doc_id, document).resolve()
    raw_file = Path(raw_file_str).resolve()
    receipt, prior_manifest = _find_confirmed_receipt_and_manifest(host, document)
    if receipt is None:
        return empty

    report_des_str = str(receipt.get("report_desensitized_path") or "").strip()
    if not report_des_str:
        return empty
    report_des = Path(report_des_str).resolve()
    if not _is_contained(report_des, doc_root) or not report_des.is_file() or report_des == raw_file:
        return empty

    confirmed_att_ids: list[str] = []
    seen_att: set[str] = set()
    for it in prior_manifest.get("items") or []:
        if not isinstance(it, dict) or it.get("excluded"):
            continue
        aid = str(it.get("attachment_id") or "").strip()
        if not aid or aid in seen_att:
            continue
        dp_str = str(it.get("desensitized_path") or "").strip()
        if dp_str and Path(dp_str).is_file():
            seen_att.add(aid)
            confirmed_att_ids.append(aid)

    return {
        "can_reuse_desensitization": True,
        "confirmed_attachment_ids": confirmed_att_ids,
        "prior_confirmed_by": str(receipt.get("confirmed_by") or receipt.get("owner_id") or ""),
        "prior_confirmed_at": str(receipt.get("confirmed_at") or ""),
    }


async def try_reuse_confirmed_desensitization_and_start_audit(
    context: Any,
    store: HostDocumentRepository,
    document: dict[str, Any],
    *,
    standard_ids: list[str],
    attachment_ids: list[str],
    draft_id: str = "",
    draft_revision: int | None = None,
    client_ip: str = "",
) -> dict[str, Any] | None:
    """Fast-path re-audit: reuse verified desensitized main report + pre-desensitized standards without repeating Step 2.

    Returns None when any participating report or newly uploaded attachment lacks a verified confirmed
    desensitized copy, allowing the caller to fall back cleanly to Step 2 preparation.
    """
    import audit_service

    host = context.host
    doc_id = str(document["id"])
    user_id = _user_id(context)
    if (
        document.get("status") in {"running", "preparing"}
        or audit_service.is_document_audit_active(store, doc_id)
        or is_document_preparing(store, doc_id)
    ):
        raise ProviderError("当前文档正在脱敏准备或审核中，请稍候。", status_code=409, code="audit_already_running")

    file_path = Path(str(document.get("file_path") or ""))
    if not file_path.is_file():
        raise ProviderError("Original report file is missing", status_code=404, code="file_not_found")
    raw_resolved = file_path.resolve()
    doc_root = _doc_dir(host, doc_id, document).resolve()

    if draft_id:
        draft = await store.material_draft(doc_id, user_id, draft_id)
        if draft is None or int(draft["revision"]) != int(draft_revision if draft_revision is not None else -1):
            raise ProviderError(
                "Material draft changed; reload and confirm the selection.",
                status_code=409, code="draft_revision_conflict",
            )

    prior_receipt, prior_manifest = await run_in_bg_desens(_find_confirmed_receipt_and_manifest, host, document)
    if prior_receipt is None:
        return None

    allowed_owners = {
        str(x).strip()
        for x in (
            user_id,
            document.get("owner_id"),
            document.get("user_id"),
            getattr(getattr(host, "user", None), "storage_user_id", ""),
        )
        if str(x or "").strip()
    }
    rec_owner = str(prior_receipt.get("owner_id") or "").strip()
    if allowed_owners and rec_owner and rec_owner not in allowed_owners:
        return None

    prior_report_str = str(prior_receipt.get("report_desensitized_path") or "").strip()
    if not prior_report_str:
        return None
    prior_report_pdf = Path(prior_report_str).resolve()
    if not _is_contained(prior_report_pdf, doc_root) or not prior_report_pdf.is_file() or prior_report_pdf == raw_resolved:
        return None

    prior_items = [i for i in (prior_manifest.get("items") or []) if isinstance(i, dict)]
    prior_report_item = next((i for i in prior_items if i.get("category") == "report" and not i.get("excluded")), None)
    expected_report_sha = str(
        (prior_receipt.get("confirmed_file_hashes") or {}).get(str(prior_report_pdf))
        or (prior_report_item or {}).get("desensitized_sha256")
        or ""
    ).strip().lower()
    if not expected_report_sha:
        return None

    # Verify every selected attachment already has a confirmed desensitized copy in prior_manifest
    attachment_records: list[dict[str, Any]] = []
    prior_att_map: dict[str, dict[str, Any]] = {}
    for it in prior_items:
        if it.get("excluded"):
            continue
        aid_val = str(it.get("attachment_id") or "").strip()
        if aid_val and it.get("category") in {"attachment", "image"} and not it.get("parent_item_id"):
            prior_att_map[aid_val] = it

    for aid in attachment_ids:
        att = await store.get_attachment(doc_id, aid, user_id)
        if att is None or not Path(str(att.get("file_path") or "")).is_file():
            raise ProviderError(f"Selected report attachment is unavailable: {aid}",
                                status_code=409, code="selected_attachment_unavailable")
        att_src = Path(str(att["file_path"])).resolve()
        if not _is_contained(att_src, doc_root):
            raise ProviderError(f"Selected report attachment is outside storage: {aid}",
                                status_code=409, code="selected_attachment_unavailable")
        prior_att = prior_att_map.get(aid)
        if prior_att is None:
            # Brand-new attachment not yet desensitized & confirmed -> must go through Step 2
            return None
        prior_att_des = Path(str(prior_att.get("desensitized_path") or "")).resolve()
        if not _is_contained(prior_att_des, doc_root) or not prior_att_des.is_file() or prior_att_des == att_src:
            return None
        att_src_sha = str(att.get("sha256") or "") or await run_in_bg_desens(_sha256_file, att_src)
        if prior_att.get("source_sha256") and str(prior_att["source_sha256"]).lower() != att_src_sha.lower():
            return None
        attachment_records.append(att)

    # Validate selected shared standards (all must be accessible + already desensitized in library)
    standard_records: list[dict[str, Any]] = []
    std_records_by_id: dict[str, dict[str, Any]] = {}
    for sid in standard_ids:
        rec = await standards_service.get_standard(host, sid)
        if rec is None or not await standards_service.standard_accessible(context, sid):
            raise ProviderError(f"Selected shared standard is unavailable: {sid}",
                                status_code=409, code="selected_standard_unavailable")
        standard_records.append(rec)
        std_records_by_id[sid] = rec
    if not any(standards_service.material_type(r) == "audit_rules" for r in standard_records):
        raise ProviderError("请选择审核规范；如无可用规范，请联系管理员授权。",
                            status_code=422, code="audit_rules_required")
    await run_in_bg_desens(assert_standards_desensitized, host, standard_records)

    attempt_id = uuid.uuid4().hex
    des_root = _attempt_desens_dir(host, doc_id, attempt_id, document)
    attempt_dir = des_root.parent
    prior_terms = _normalize_custom_terms(prior_receipt.get("custom_terms") or prior_manifest.get("custom_terms"))
    skill = _load_desensitize_skill()
    pol = skill["core"].load_policy("lab-audit-report", custom_terms=prior_terms)
    std_ocr_cache = _ocr_cache_root(host)

    def _build_reused_bundle_sync() -> tuple[dict[str, Any], dict[str, Any], str] | None:
        scripts = _skill_scripts_dir()
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import audit_preparation

        des_root.mkdir(parents=True, exist_ok=True)
        items: list[dict[str, Any]] = []
        all_sig_presence: list[dict[str, Any]] = []

        # 1. Confirmation covers this exact PDF. A new preparation must go through user review.
        report_dir = des_root / "report" / "report_main"
        report_dir.mkdir(parents=True, exist_ok=True)
        prior_prep_dir = Path(str(prior_receipt.get("preparation_dir") or ""))
        prior_prep = _read_json(prior_prep_dir / "preparation.json") if str(prior_prep_dir) else {}
        prior_replaced = bool((prior_report_item or {}).get("replaced_by_user"))
        # A confirmed mask or OCR override is tied to the original page coordinates.
        manual_boxes = list((prior_report_item or {}).get("manual_boxes") or [])
        if not manual_boxes:
            for entry in prior_receipt.get("manual_redactions") or []:
                if isinstance(entry, dict) and entry.get("item_id") == "report_main":
                    manual_boxes = list(entry.get("boxes") or [])
        disabled_ids = list((prior_report_item or {}).get("disabled_box_ids") or [])
        if not disabled_ids:
            for entry in prior_receipt.get("ocr_overrides") or []:
                if isinstance(entry, dict) and entry.get("item_id") == "report_main":
                    disabled_ids = list(entry.get("disabled_box_ids") or [])
        dest_report_pdf = (report_dir / "desensitized.pdf").resolve()
        _link_or_copy(prior_report_pdf, dest_report_pdf)
        # Verify the actual copy before reusing the previous confirmation.
        if _sha256_file(dest_report_pdf) != expected_report_sha:
            return None
        supplement_status = "none"
        if prior_prep:
            from docx_table_supplement import SUPPLEMENT_FILENAME, read_table_supplement

            supplement = prior_prep.get("table_supplement")
            if prior_prep.get("pdf_sha256") != expected_report_sha or not isinstance(supplement, dict):
                prior_prep.pop("table_supplement", None)
            elif supplement.get("status") == "complete":
                try:
                    data = read_table_supplement(prior_report_pdf.parent, supplement)
                    (report_dir / SUPPLEMENT_FILENAME).write_bytes(data)
                except (OSError, ValueError) as exc:
                    # Older bundles may have copied only the metadata. Keep the PDF and report the gap.
                    prior_prep["table_supplement"] = {"status": "unavailable", "reason": type(exc).__name__}
            supplement_status = str(prior_prep.get("table_supplement", {}).get("status") or "none")
            _write_json(report_dir / "preparation.json", {**prior_prep, "pdf": str(dest_report_pdf)})
        prior_sig_str = str(prior_receipt.get("signature_presence_path") or "").strip()
        if prior_sig_str and Path(prior_sig_str).is_file():
            _link_or_copy(Path(prior_sig_str).resolve(), report_dir / "signature-presence.json")
            try:
                loaded_sig = json.loads(Path(prior_sig_str).read_text(encoding="utf-8"))
                if isinstance(loaded_sig, list):
                    all_sig_presence.extend(loaded_sig)
            except (OSError, ValueError):
                pass
        elif isinstance(prior_manifest.get("signature_presence"), list):
            all_sig_presence.extend(prior_manifest["signature_presence"])

        visual_src = file_path if file_path.suffix.lower() == ".pdf" else (doc_root / "visual-source-cache" / "visual-source.pdf")
        page_cnt = int((prior_report_item or {}).get("page_count") or prior_prep.get("prepared_page_count") or 0)
        if page_cnt < 1:
            page_cnt = int(audit_preparation._read_valid_pdf_pages(dest_report_pdf) or 0)
        base_item = dict(prior_report_item or {})
        report_item = {
            "item_id": "report_main",
            "category": "report",
            "file_name": str(document.get("file_name") or file_path.name),
            "extension": ".pdf",
            "source_path": str(raw_resolved),
            "source_pdf_path": str(visual_src.resolve()) if visual_src.is_file() else "",
            "desensitized_path": str(dest_report_pdf),
            "source_sha256": str(base_item.get("source_sha256") or document.get("sha256") or _sha256_file(raw_resolved)),
            "desensitized_sha256": expected_report_sha,
            "page_count": page_cnt,
            "reused_pre_desensitized": True,
            "library_confirmed": True,
            "excludable": False,
            "excluded": False,
            "reviewed": True,
            "replaced_by_user": prior_replaced,
            "table_supplement_status": supplement_status,
            "preparation_dir": str(report_dir.resolve()),
            "redaction_count": int(base_item.get("redaction_count") or 0),
            "stats": dict(base_item.get("stats") or {}),
            "residual_warnings": list(base_item.get("residual_warnings") or []),
            "ocr_boxes": list(base_item.get("ocr_boxes") or []),
            "ocr_status": str(base_item.get("ocr_status") or "not_applicable"),
            "disabled_box_ids": disabled_ids,
            "manual_boxes": manual_boxes,
            "diff_preview": [],
        }
        items.append(report_item)

        # 2. Reuse confirmed attachments (if any)
        for att in attachment_records:
            aid = str(att["id"])
            prior_att = prior_att_map[aid]
            prior_att_des = Path(str(prior_att["desensitized_path"])).resolve()
            is_img = prior_att.get("category") == "image"
            item_id = str(prior_att["item_id"])
            att_dir = des_root / ("image" if is_img else "attachment") / item_id
            att_dir.mkdir(parents=True, exist_ok=True)
            dest_att = (att_dir / prior_att_des.name).resolve()
            _link_or_copy(prior_att_des, dest_att)
            copied_att = {
                **prior_att,
                "desensitized_path": str(dest_att),
                "desensitized_sha256": _sha256_file(dest_att),
                "reused_pre_desensitized": True,
                "reviewed": True,
            }
            items.append(copied_att)
            for child in prior_items:
                if child.get("parent_item_id") == item_id:
                    c_des = Path(str(child.get("desensitized_path") or "")).resolve()
                    if not c_des.is_file():
                        continue
                    emb_dir = att_dir / "embedded_images"
                    emb_dir.mkdir(parents=True, exist_ok=True)
                    dest_c = (emb_dir / c_des.name).resolve()
                    _link_or_copy(c_des, dest_c)
                    items.append({
                        **child,
                        "desensitized_path": str(dest_c),
                        "desensitized_sha256": _sha256_file(dest_c),
                        "reviewed": True,
                    })

        # 3. Link selected pre-desensitized shared standards
        for rec in standard_records:
            sid = str(rec["id"])
            s_name = str(rec.get("file_name") or "")
            s_cat = standards_service.material_type(rec)
            rec_dir = standards_service.standard_dir(host, sid)
            s_src = standards_service._contained_file(Path(str(rec.get("file_path") or "")), rec_dir)
            s_sha = str(rec.get("sha256") or "") or _sha256_file(s_src)
            item_id = f"std_{sid}"
            item_dir = des_root / "standard" / item_id
            item_dir.mkdir(parents=True, exist_ok=True)
            cached_std = load_valid_standard_desensitization(rec_dir, s_sha)
            if cached_std is None:
                raise ProviderError(
                    f"审核前校验未通过：共享检测标准文档「{s_name}」尚未完成脱敏，请先在「共享检测标准库」执行脱敏后再审核。",
                    status_code=409, code="undesensitized_documents",
                )
            if not prior_terms:
                src_des = Path(str(cached_std["desensitized_path"])).resolve()
                dest_file = (item_dir / f"desensitized{src_des.suffix.lower()}").resolve()
                _link_or_copy(src_des, dest_file)
                std_manifest = cached_std
                des_sha = _sha256_file(dest_file)
            else:
                base_des = Path(str(cached_std["desensitized_path"])).resolve()
                res = skill["bundle"].desensitize_file(
                    base_des, item_dir, profile="lab-audit-report",
                    custom_terms=prior_terms, enable_ocr=True, ocr_cache_dir=std_ocr_cache,
                )
                dest_file = Path(str(res["output"])).resolve()
                des_sha = str(res.get("desensitized_sha256") or "") or _sha256_file(dest_file)
                std_manifest = {
                    "source_sha256": res["source_sha256"],
                    "desensitized_sha256": des_sha,
                    "page_count": res.get("pages"),
                    "redaction_count": _count_redactions(res),
                    "stats": {
                        k: v for k, v in res.items()
                        if k not in {"file", "output", "residual_warnings", "ocr_boxes", "boxes", "diff_preview", "extracted_images"}
                    },
                    "residual_warnings": list(res.get("residual_warnings") or []),
                    "ocr_boxes": list(res.get("ocr_boxes") or res.get("boxes") or []),
                    "ocr_status": str(res.get("ocr_status") or "not_applicable"),
                    "diff_preview": list(res.get("diff_preview") or []),
                    "extracted_images": list(res.get("extracted_images") or []),
                    "library_confirmed": True,
                }
            items.append({
                "item_id": item_id,
                "category": "standard",
                "standard_id": sid,
                "material_type": s_cat,
                "file_name": s_name,
                "extension": dest_file.suffix.lower(),
                "source_path": str(s_src),
                "source_pdf_path": str(s_src) if s_src.suffix.lower() == ".pdf" else "",
                "desensitized_path": str(dest_file),
                "source_sha256": str(std_manifest.get("source_sha256") or s_sha),
                "desensitized_sha256": des_sha,
                "page_count": std_manifest.get("page_count"),
                "reused_pre_desensitized": True,
                "library_confirmed": True,
                "excludable": s_cat != "audit_rules",
                "excluded": False,
                "reviewed": True,
                "replaced_by_user": bool(std_manifest.get("replaced_by_user")),
                "redaction_count": int(std_manifest.get("redaction_count") or 0),
                "stats": std_manifest.get("stats") or {},
                "residual_warnings": list(std_manifest.get("residual_warnings") or []),
                "ocr_boxes": list(std_manifest.get("ocr_boxes") or []),
                "ocr_status": str(std_manifest.get("ocr_status") or "not_applicable"),
                "disabled_box_ids": [],
                "manual_boxes": [],
                "diff_preview": list(std_manifest.get("diff_preview") or []),
            })

        bundle_sha = _recompute_bundle_sha(items)
        now_iso = _now()
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "attempt_id": attempt_id,
            "document_id": doc_id,
            "owner_id": user_id,
            "policy_version": pol.policy_version,
            "profile": pol.profile,
            "custom_terms": prior_terms,
            "standard_ids": list(standard_ids),
            "attachment_ids": list(attachment_ids),
            "bundle_sha256": bundle_sha,
            "items": items,
            "signature_presence": all_sig_presence,
            "reused_from_confirmation_id": str(prior_receipt.get("confirmation_id") or ""),
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        _write_json(des_root / "bundle-manifest.json", manifest)
        if all_sig_presence:
            (des_root / "signature-presence.json").write_text(
                json.dumps(all_sig_presence, ensure_ascii=False, indent=2), encoding="utf-8",
            )
        _write_json(des_root / "state.json", {
            "attempt_id": attempt_id,
            "status": "confirmed",
            "progress": 100,
            "message": "已自动复用历史脱敏确认文档",
            "error": "",
            "updated_at": now_iso,
        })
        confirmation_id = uuid.uuid4().hex
        materialized = _materialize_confirmed_library_sync(
            host, attempt_dir / "library", manifest, std_records_by_id, confirmation_id, now_iso,
        )
        return manifest, materialized, confirmation_id

    try:
        bundle = await run_in_bg_desens(_build_reused_bundle_sync)
        if bundle is None:
            await run_in_bg_desens(shutil.rmtree, attempt_dir, True)
            return None
        manifest, materialized, confirmation_id = bundle
        frozen_manifest = materialized["snapshot_payload"]
        await standards_service.validate_frozen_rule_access(context, frozen_manifest)
        await audit_service._preflight_visual_model(context, attempt_dir / "library", frozen_manifest)

        active_items = [i for i in manifest["items"] if not i.get("excluded")]
        total_warnings = sum(len(i.get("residual_warnings") or []) for i in active_items)
        report_item = next(i for i in active_items if i.get("category") == "report")
        confirmed_at = _now()
        receipt: dict[str, Any] = {
            "schema_version": 1,
            "confirmation_id": confirmation_id,
            "reused_from_confirmation_id": str(prior_receipt.get("confirmation_id") or ""),
            "document_id": doc_id,
            "attempt_id": attempt_id,
            "owner_id": user_id,
            "confirmed_by": str(prior_receipt.get("confirmed_by") or _user_display_name(context)),
            "confirmed_at": confirmed_at,
            "bundle_sha256": manifest["bundle_sha256"],
            "policy_version": str(manifest.get("policy_version") or ""),
            "declaration_version": DECLARATION_VERSION,
            "acknowledged_declaration": True,
            "acknowledged_residual_risks": bool(prior_receipt.get("acknowledged_residual_risks") or total_warnings == 0),
            "residual_warning_count": total_warnings,
            "client_ip": str(client_ip or ""),
            "custom_terms": list(manifest.get("custom_terms") or []),
            "manual_redactions": [
                {"item_id": i["item_id"], "boxes": i.get("manual_boxes") or []}
                for i in active_items if i.get("manual_boxes")
            ],
            "ocr_overrides": [
                {"item_id": i["item_id"], "disabled_box_ids": i.get("disabled_box_ids") or []}
                for i in active_items if i.get("disabled_box_ids")
            ],
            "report_desensitized_path": materialized["report_pdf"],
            "preparation_dir": str(report_item.get("preparation_dir") or ""),
            "signature_presence_path": str(des_root / "signature-presence.json") if (des_root / "signature-presence.json").is_file() else "",
            "confirmed_file_hashes": materialized["confirmed_file_hashes"],
            "items": [
                {
                    "item_id": i["item_id"],
                    "category": i["category"],
                    "file_name": i["file_name"],
                    "desensitized_sha256": i["desensitized_sha256"],
                    "excluded": bool(i.get("excluded")),
                    "reused_pre_desensitized": bool(i.get("reused_pre_desensitized")),
                    "replaced_by_user": bool(i.get("replaced_by_user")),
                    "redaction_count": int(i.get("redaction_count") or 0),
                    "residual_warning_count": len(i.get("residual_warnings") or []),
                }
                for i in manifest["items"]
            ],
        }
        await run_in_bg_desens(_write_json, des_root / "confirmation-receipt.json", receipt)
        await run_in_bg_desens(_append_confirmation_history, host, doc_id, receipt, document)

        await audit_service.start_confirmed_document_audit(
            context,
            store,
            document,
            attempt_dir=attempt_dir,
            attempt_id=attempt_id,
            standard_ids=list(standard_ids),
            attachment_ids=list(attachment_ids),
            confirmation_receipt=receipt,
            allow_from_non_awaiting=True,
        )
        return {
            "attempt_id": attempt_id,
            "status": "running",
            "reused_confirmation": True,
            "confirmation_id": confirmation_id,
            "bundle_sha256": manifest["bundle_sha256"],
        }
    except BaseException:
        await run_in_bg_desens(shutil.rmtree, attempt_dir, True)
        raise


async def register_uploaded_desensitized_document(
    context: Any,
    store: HostDocumentRepository,
    document: dict[str, Any],
    *,
    client_ip: str = "",
) -> dict[str, Any]:
    """Register an uploaded document explicitly declared by the uploader as already desensitized.

    Creates a derived desensitized PDF copy under `runs/<attempt_id>/desensitization/report/report_main/`
    (converting `.docx`/`.doc`/`.wps` to PDF locally without running PII/OCR redaction), writes an
    immutable `confirmation-receipt.json` (`confirmation_mode: "uploaded_desensitized"`), and marks
    the document `confirmed` so it can skip Step 2 in both single-document and batch audit flows.
    """
    host = context.host
    doc_id = str(document["id"])
    user_id = _user_id(context)
    file_path = Path(str(document.get("file_path") or "")).resolve()
    if not file_path.is_file():
        raise ProviderError("Original report file is missing", status_code=404, code="file_not_found")
    doc_root = _doc_dir(host, doc_id, document).resolve()
    attempt_id = uuid.uuid4().hex
    des_root = _attempt_desens_dir(host, doc_id, attempt_id, document)
    report_dir = des_root / "report" / "report_main"
    src_sha = str(document.get("sha256") or "").strip().lower()
    actor_raw = _user_display_name(context) or user_id
    confirmed_by_label = f"{actor_raw}（上传已脱敏）" if actor_raw else "上传已脱敏"

    def _build_uploaded_desensitized_sync() -> tuple[dict[str, Any], Path, int]:
        scripts = _skill_scripts_dir()
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import audit_preparation

        skill = _load_desensitize_skill()
        pol = skill["core"].load_policy("lab-audit-report")
        resolved_src_sha = src_sha or _sha256_file(file_path)
        report_dir.mkdir(parents=True, exist_ok=True)
        dest_pdf = (report_dir / "desensitized.pdf").resolve()
        ext = file_path.suffix.lower()
        if ext == ".pdf":
            _link_or_copy(file_path, dest_pdf)
            valid_pages = audit_preparation._read_valid_pdf_pages(dest_pdf)
            if valid_pages is None:
                raise ProviderError(
                    "上传的已脱敏 PDF 文档无法读取或已加密，请上传可读的 PDF 文档。",
                    status_code=422,
                    code="invalid_document",
                )
            page_cnt = int(valid_pages)
            source_format = "pdf"
            conversion_renderer = "uploaded-desensitized-pdf"
            pagination_matches_source = True
        else:
            try:
                vis_info = audit_preparation.prepare_visual_pdf(
                    file_path,
                    doc_root / "visual-source-cache",
                    source_sha256=resolved_src_sha,
                )
            except ValueError as exc:
                raise ProviderError(str(exc), status_code=422, code="invalid_document") from exc
            converted_pdf = Path(str(vis_info["pdf"])).resolve()
            _link_or_copy(converted_pdf, dest_pdf)
            page_cnt = int(vis_info.get("page_count") or audit_preparation._read_valid_pdf_pages(dest_pdf) or 1)
            source_format = "docx"
            conversion_renderer = str(vis_info.get("conversion_renderer") or "LibreOffice")
            pagination_matches_source = False

        pdf_sha = _sha256_file(dest_pdf)
        now_iso = _now()
        prep_payload: dict[str, Any] = {
            "preparation_version": audit_preparation.PREPARATION_VERSION,
            "pdf": str(dest_pdf),
            "pdf_sha256": pdf_sha,
            "source_sha256": resolved_src_sha,
            "source_format": source_format,
            "conversion_renderer": conversion_renderer,
            "pagination_matches_source": pagination_matches_source,
            "source_page_count": page_cnt if source_format == "pdf" else None,
            "prepared_page_count": page_cnt,
            "page_count": page_cnt,
            "uploaded_desensitized": True,
            "desensitization": {
                "uploaded_desensitized": True,
                "ocr_status": "uploaded_desensitized",
                "residual_scanned": True,
                "residual_warnings": [],
            },
            "updated_at": now_iso,
        }
        _write_json(report_dir / "preparation.json", prep_payload)

        report_item: dict[str, Any] = {
            "item_id": "report_main",
            "category": "report",
            "file_name": str(document.get("file_name") or file_path.name),
            "extension": ".pdf",
            "source_path": str(file_path),
            "source_pdf_path": str(dest_pdf),
            "desensitized_path": str(dest_pdf),
            "source_sha256": resolved_src_sha,
            "desensitized_sha256": pdf_sha,
            "page_count": page_cnt,
            "reused_pre_desensitized": True,
            "library_confirmed": False,
            "excludable": False,
            "excluded": False,
            "reviewed": True,
            "replaced_by_user": True,
            "uploaded_desensitized": True,
            "table_supplement_status": "none",
            "preparation_dir": str(report_dir.resolve()),
            "redaction_count": 0,
            "stats": {"uploaded_desensitized": True},
            "residual_warnings": [],
            "ocr_boxes": [],
            "ocr_status": "uploaded_desensitized",
            "disabled_box_ids": [],
            "manual_boxes": [],
            "diff_preview": [],
        }
        items = [report_item]
        bundle_sha = _recompute_bundle_sha(items)
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "attempt_id": attempt_id,
            "document_id": doc_id,
            "owner_id": user_id,
            "confirmation_mode": "uploaded_desensitized",
            "policy_version": pol.policy_version,
            "profile": pol.profile,
            "custom_terms": [],
            "standard_ids": [],
            "attachment_ids": [],
            "bundle_sha256": bundle_sha,
            "items": items,
            "signature_presence": [],
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        _write_json(des_root / "bundle-manifest.json", manifest)
        _write_json(des_root / "state.json", {
            "attempt_id": attempt_id,
            "status": "confirmed",
            "progress": 100,
            "message": "上传时已声明为已脱敏文档",
            "error": "",
            "updated_at": now_iso,
        })
        confirmation_id = uuid.uuid4().hex
        receipt: dict[str, Any] = {
            "schema_version": 1,
            "confirmation_id": confirmation_id,
            "confirmation_mode": "uploaded_desensitized",
            "document_id": doc_id,
            "attempt_id": attempt_id,
            "owner_id": user_id,
            "confirmed_by": confirmed_by_label,
            "confirmed_at": now_iso,
            "bundle_sha256": bundle_sha,
            "policy_version": str(pol.policy_version),
            "declaration_version": DECLARATION_VERSION,
            "acknowledged_declaration": True,
            "acknowledged_residual_risks": True,
            "residual_warning_count": 0,
            "client_ip": str(client_ip or ""),
            "custom_terms": [],
            "manual_redactions": [],
            "ocr_overrides": [],
            "report_desensitized_path": str(dest_pdf),
            "preparation_dir": str(report_dir.resolve()),
            "signature_presence_path": "",
            "confirmed_file_hashes": {str(dest_pdf): pdf_sha},
            "items": [
                {
                    "item_id": "report_main",
                    "category": "report",
                    "file_name": report_item["file_name"],
                    "desensitized_sha256": pdf_sha,
                    "excluded": False,
                    "reused_pre_desensitized": True,
                    "replaced_by_user": True,
                    "redaction_count": 0,
                    "residual_warning_count": 0,
                }
            ],
        }
        _write_json(des_root / "confirmation-receipt.json", receipt)
        _append_confirmation_history(host, doc_id, receipt, document)
        return receipt, dest_pdf, page_cnt

    receipt, dest_pdf, page_cnt = await run_in_bg_desens(_build_uploaded_desensitized_sync)
    _DESENS_META_CACHE.clear()
    await store.update(
        doc_id,
        pages=page_cnt,
        snapshot_attempt_id=attempt_id,
        desensitized_path=str(dest_pdf),
        desensitized_name=f"{Path(str(document.get('file_name') or 'report')).stem}_已脱敏.pdf",
    )
    return receipt


async def batch_confirm_and_start_audit_for_awaiting(
    context: Any,
    store: HostDocumentRepository,
    document: dict[str, Any],
    *,
    standard_ids: list[str] | None = None,
    acknowledged_declaration: bool,
    acknowledged_residual_risks: bool,
    client_ip: str = "",
    start_audit: bool = True,
) -> dict[str, Any]:
    """Confirm an `awaiting_confirmation` bundle in batch mode (and optionally start AI audit) via the SHA-256 gate."""
    host = context.host
    des_root, manifest = await run_in_bg_desens(_load_active_manifest, host, document)
    norm_terms = _normalize_custom_terms(manifest.get("custom_terms"))

    if standard_ids is not None and list(standard_ids) != list(manifest.get("standard_ids") or []):
        standard_records: list[dict[str, Any]] = []
        for sid in standard_ids:
            rec = await standards_service.get_standard(host, sid)
            if rec is None or not await standards_service.standard_accessible(context, sid):
                raise ProviderError(
                    f"Selected shared standard is unavailable: {sid}",
                    status_code=409,
                    code="selected_standard_unavailable",
                )
            standard_records.append(rec)
        if not any(standards_service.material_type(r) == "audit_rules" for r in standard_records):
            raise ProviderError("请选择审核规范；如无可用规范，请联系管理员授权。",
                                status_code=422, code="audit_rules_required")
        await run_in_bg_desens(assert_standards_desensitized, host, standard_records)

        def _refresh_standard_items_sync() -> None:
            skill = _load_desensitize_skill()
            std_ocr_cache = _ocr_cache_root(host)
            non_std_items = [
                it for it in (manifest.get("items") or [])
                if isinstance(it, dict) and it.get("category") != "standard"
            ]
            shutil.rmtree(des_root / "standard", ignore_errors=True)
            new_std_items: list[dict[str, Any]] = []
            for rec in standard_records:
                sid = str(rec["id"])
                s_name = str(rec.get("file_name") or "")
                s_cat = standards_service.material_type(rec)
                rec_dir = standards_service.standard_dir(host, sid)
                s_src = standards_service._contained_file(Path(str(rec.get("file_path") or "")), rec_dir)
                s_sha = str(rec.get("sha256") or "") or _sha256_file(s_src)
                item_id = f"std_{sid}"
                item_dir = des_root / "standard" / item_id
                item_dir.mkdir(parents=True, exist_ok=True)
                cached_std = load_valid_standard_desensitization(rec_dir, s_sha)
                if cached_std is None:
                    raise ProviderError(
                        f"审核前校验未通过：共享检测标准文档「{s_name}」尚未完成脱敏，请先在「共享检测标准库」执行脱敏后再审核。",
                        status_code=409,
                        code="undesensitized_documents",
                    )
                base_des = Path(str(cached_std["desensitized_path"])).resolve()
                reused_std = False
                if not norm_terms or not _file_contains_any_term_fast(base_des, norm_terms):
                    reused_std = True
                    dest_file = (item_dir / f"desensitized{base_des.suffix.lower()}").resolve()
                    _link_or_copy(base_des, dest_file)
                    std_manifest = cached_std
                elif base_des.suffix.lower() == ".pdf":
                    dest_file = (item_dir / "desensitized.pdf").resolve()
                    ov_stats = skill["report"].overlay_pdf_custom_redactions(
                        base_des,
                        dest_file,
                        base_meta=cached_std.get("stats") if isinstance(cached_std.get("stats"), dict) else {},
                        custom_terms=norm_terms,
                        ocr_cache_dir=std_ocr_cache,
                        scan_residual=True,
                    )
                    std_manifest = {
                        "source_sha256": cached_std.get("source_sha256") or s_sha,
                        "desensitized_sha256": _sha256_file(dest_file),
                        "page_count": ov_stats.get("pages") or cached_std.get("page_count"),
                        "redaction_count": _count_redactions(ov_stats),
                        "stats": {k: v for k, v in ov_stats.items() if k not in {"file", "output", "residual_warnings", "ocr_boxes", "signature_presence"}},
                        "residual_warnings": list(ov_stats.get("residual_warnings") or []),
                        "ocr_boxes": list(ov_stats.get("ocr_boxes") or []),
                        "ocr_status": str(ov_stats.get("ocr_status") or cached_std.get("ocr_status") or "not_applicable"),
                        "diff_preview": list(cached_std.get("diff_preview") or []),
                        "library_confirmed": bool(cached_std.get("library_confirmed")),
                    }
                else:
                    res = skill["bundle"].desensitize_file(
                        base_des,
                        item_dir,
                        profile="lab-audit-report",
                        custom_terms=norm_terms,
                        enable_ocr=False,
                        ocr_cache_dir=std_ocr_cache,
                    )
                    dest_file = Path(str(res["output"])).resolve()
                    std_manifest = {
                        "source_sha256": res["source_sha256"],
                        "desensitized_sha256": res["desensitized_sha256"],
                        "page_count": res.get("pages"),
                        "redaction_count": _count_redactions(res),
                        "stats": {k: v for k, v in res.items() if k not in {"file", "output", "residual_warnings", "ocr_boxes", "boxes", "diff_preview", "extracted_images"}},
                        "residual_warnings": list(res.get("residual_warnings") or []),
                        "ocr_boxes": list(res.get("ocr_boxes") or res.get("boxes") or []),
                        "ocr_status": str(res.get("ocr_status") or "not_applicable"),
                        "diff_preview": list(res.get("diff_preview") or []),
                        "library_confirmed": False,
                    }
                new_std_items.append({
                    "item_id": item_id,
                    "category": "standard",
                    "standard_id": sid,
                    "material_type": s_cat,
                    "file_name": s_name,
                    "extension": dest_file.suffix.lower(),
                    "source_path": str(s_src),
                    "source_pdf_path": str(s_src) if s_src.suffix.lower() == ".pdf" else "",
                    "desensitized_path": str(dest_file),
                    "source_sha256": str(std_manifest.get("source_sha256") or s_sha),
                    "desensitized_sha256": _sha256_file(dest_file),
                    "page_count": std_manifest.get("page_count"),
                    "reused_pre_desensitized": reused_std,
                    "library_confirmed": bool(std_manifest.get("library_confirmed")),
                    "excludable": s_cat != "audit_rules",
                    "excluded": False,
                    "reviewed": True,
                    "replaced_by_user": bool(std_manifest.get("replaced_by_user")),
                    "redaction_count": int(std_manifest.get("redaction_count") or 0),
                    "stats": std_manifest.get("stats") or {},
                    "residual_warnings": list(std_manifest.get("residual_warnings") or []),
                    "ocr_boxes": list(std_manifest.get("ocr_boxes") or []),
                    "ocr_status": str(std_manifest.get("ocr_status") or "not_applicable"),
                    "disabled_box_ids": [],
                    "manual_boxes": [],
                    "diff_preview": list(std_manifest.get("diff_preview") or []),
                })
            manifest["items"] = non_std_items + new_std_items
            manifest["standard_ids"] = list(standard_ids)

        await run_in_bg_desens(_refresh_standard_items_sync)

    def _mark_reviewed_and_save_sync() -> str:
        for it in manifest.get("items") or []:
            if isinstance(it, dict) and not it.get("excluded"):
                it["reviewed"] = True
        bundle_sha = _recompute_bundle_sha(manifest.get("items") or [])
        manifest["bundle_sha256"] = bundle_sha
        manifest["updated_at"] = _now()
        _write_json(des_root / "bundle-manifest.json", manifest)
        return bundle_sha

    live_bundle_sha = await run_in_bg_desens(_mark_reviewed_and_save_sync)
    if standard_ids is not None:
        await store.set_material_selection(
            str(document["id"]),
            _user_id(context),
            list(standard_ids),
            list(manifest.get("attachment_ids") or document.get("attachment_ids") or []),
            reserved=True,
        )
    return await confirm_document_desensitization(
        context,
        store,
        document,
        {
            "attempt_id": manifest.get("attempt_id"),
            "bundle_sha256": live_bundle_sha,
            "acknowledged_declaration": acknowledged_declaration,
            "acknowledged_residual_risks": acknowledged_residual_risks,
            "start_audit": bool(start_audit),
        },
        client_ip=client_ip,
    )
