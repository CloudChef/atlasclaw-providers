#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Prepare a local desensitized PDF using the existing skill programs."""
from __future__ import annotations

import errno
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from collections import Counter
from pathlib import Path
from typing import Callable
from xml.etree import ElementTree as ET

import pymupdf

_ORIG_SUBPROCESS_RUN = subprocess.run
_ORIG_SUBPROCESS_POPEN = subprocess.Popen
_PYMUPDF_LOCK: threading.RLock = sys.__dict__.setdefault("_atlasclaw_pymupdf_rlock", threading.RLock())
_VISUAL_CACHE_LOCKS_GUARD = threading.Lock()
_VISUAL_CACHE_LOCKS: dict[str, threading.Lock] = {}


def _get_visual_cache_lock(cache_dir: Path) -> threading.Lock:
    key = str(cache_dir.resolve())
    with _VISUAL_CACHE_LOCKS_GUARD:
        lock = _VISUAL_CACHE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _VISUAL_CACHE_LOCKS[key] = lock
        return lock

PREPARATION_VERSION = 22
VISUAL_SOURCE_VERSION = 7
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
CONVERTIBLE_WORD_SUFFIXES = frozenset({".docx", ".doc", ".wps"})
SUPPORTED_REPORT_SUFFIXES = frozenset({".pdf", ".docx", ".doc", ".wps"})
_CACHED_UNAVAILABLE_SUPPLEMENT_REASONS = frozenset({
    "TimeoutExpired",
    "hidden_default_style",
    "no_verified_rows",
    "nonstandard_document_xml",
    "verified_rows_exceed_budget",
})


def _replace_with_retry(src: Path, dst: Path, *, retries: int = 12) -> None:
    """Atomically replace `dst` with `src`, retrying transient Windows sharing/AV locks (WinError 5 / 32)."""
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
    if src.is_file():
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


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        _replace_with_retry(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _convert_docx_with_word(source: Path, target: Path) -> Path:
    """Convert DOCX to PDF with local Microsoft Word when LibreOffice is absent."""
    try:
        import win32com.client  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Neither LibreOffice nor pywin32 is available for DOCX to PDF conversion") from exc
    pythoncom_mod = None
    try:
        import pythoncom  # type: ignore
        pythoncom.CoInitialize()
        pythoncom_mod = pythoncom
    except Exception:
        pythoncom_mod = None
    target.parent.mkdir(parents=True, exist_ok=True)
    word = None
    document = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        document = word.Documents.Open(
            FileName=str(source), ConfirmConversions=False, ReadOnly=True,
            AddToRecentFiles=False, Visible=False,
        )
        document.SaveAs2(str(target), FileFormat=17)
    finally:
        if document is not None:
            try:
                document.Close(False)
            except Exception:
                pass
        if word is not None:
            try:
                word.Quit()
            except Exception:
                pass
        if pythoncom_mod is not None:
            try:
                pythoncom_mod.CoUninitialize()
            except Exception:
                pass
    if not target.is_file():
        raise RuntimeError("Word did not produce the visual PDF")
    return target


def _read_valid_pdf_pages(pdf: Path) -> int | None:
    if not pdf.is_file():
        return None
    try:
        with _PYMUPDF_LOCK:
            with pymupdf.open(pdf) as document:
                if document.needs_pass or document.page_count < 1:
                    return None
                return int(document.page_count)
    except Exception:  # noqa: BLE001
        return None


def prepare_visual_pdf(
    source: str | Path,
    output_dir: str | Path,
    *,
    desensitized_pdf: str | Path | None = None,
    source_sha256: str | None = None,
) -> dict:
    """Return a PDF for visual review.

    When ``desensitized_pdf`` is provided (mandatory for external Vision LLM compliance),
    return the validated desensitized PDF directly so raw un-desensitized pages are never
    transmitted to a visual model. The legacy ``source`` conversion path is retained for
    local DOCX->PDF pre-redaction conversion inside ``prepare_report()``.
    """
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    if desensitized_pdf is not None:
        des_path = Path(desensitized_pdf).resolve()
        if des_path.suffix.lower() != ".pdf" or not des_path.is_file():
            raise ValueError("A readable desensitized PDF is required for visual review")
        page_count = _read_valid_pdf_pages(des_path)
        if page_count is None:
            raise ValueError("Visual desensitized PDF is empty or encrypted")
        return {
            "pdf": str(des_path),
            "page_count": page_count,
            "source_sha256": file_digest(des_path),
            "desensitized": True,
            "conversion_renderer": "desensitized-pdf",
        }

    source = Path(source).resolve()
    if source.suffix.lower() not in SUPPORTED_REPORT_SUFFIXES or not source.is_file():
        raise ValueError("A readable PDF or DOCX report is required for visual review")
    source_sha = str(source_sha256 or "").strip().lower() or file_digest(source)
    if source.suffix.lower() == ".pdf":
        pdf = source
        page_count = _read_valid_pdf_pages(pdf)
        if page_count is None:
            raise ValueError("Visual PDF is empty or encrypted")
        return {"pdf": str(pdf), "page_count": page_count, "source_sha256": source_sha,
                "desensitized": False, "conversion_renderer": "none (source PDF)"}

    with _get_visual_cache_lock(output_dir):
        pdf = output_dir / "visual-source.pdf"
        meta_path = output_dir / "visual-source.meta.json"
        cached_sha = ""
        cached_renderer = "LibreOffice"
        cached_version = 0
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(meta, dict):
                    cached_sha = str(meta.get("source_sha256") or "")
                    cached_renderer = str(meta.get("conversion_renderer") or "LibreOffice")
                    raw_ver = meta.get("visual_source_version")
                    cached_version = int(raw_ver) if isinstance(raw_ver, int) and not isinstance(raw_ver, bool) else 0
            except (OSError, ValueError):
                cached_sha = ""
        if cached_sha == source_sha and cached_version == VISUAL_SOURCE_VERSION:
            cached_pages = _read_valid_pdf_pages(pdf)
            if cached_pages is not None:
                return {"pdf": str(pdf), "page_count": cached_pages, "source_sha256": source_sha,
                        "conversion_renderer": cached_renderer, "cached": True,
                        "visual_source_version": VISUAL_SOURCE_VERSION}

        import shutil

        work_dir = output_dir / f".visual-tmp-{uuid.uuid4().hex}"
        work_dir.mkdir(parents=True, exist_ok=True)
        try:
            from extract_report import convert_office, detect_encrypted_office_hint
            enc_hint = detect_encrypted_office_hint(source)
            if enc_hint:
                raise ValueError(enc_hint)
            candidate = work_dir / "visual-source.pdf"
            converted, _note = convert_office(source, work_dir, "pdf")
            if converted is None:
                try:
                    _convert_docx_with_word(source, candidate)
                    conversion_renderer = "Microsoft Word"
                except Exception as word_exc:
                    if source.suffix.lower() in {".doc", ".wps"}:
                        raise ValueError(
                            f"无法解析文档「{source.name}」（可能受密码或 WPS 权限加密保护，或文件格式已损坏），"
                            "请在 Word/WPS 中另存为未加密的 .docx 或 .pdf 后重新上传。"
                        ) from word_exc
                    raise
            else:
                _replace_with_retry(converted, candidate)
                conversion_renderer = "LibreOffice"
            page_count = _read_valid_pdf_pages(candidate)
            if page_count is None:
                raise ValueError("Visual PDF is empty or encrypted")
            _replace_with_retry(candidate, pdf)
            meta_tmp = work_dir / "visual-source.meta.json"
            meta_tmp.write_text(
                json.dumps({
                    "source_sha256": source_sha,
                    "page_count": page_count,
                    "conversion_renderer": conversion_renderer,
                    "visual_source_version": VISUAL_SOURCE_VERSION,
                }),
                encoding="utf-8",
            )
            _replace_with_retry(meta_tmp, meta_path)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
        return {"pdf": str(pdf), "page_count": page_count, "source_sha256": source_sha,
                "conversion_renderer": conversion_renderer, "cached": False,
                "visual_source_version": VISUAL_SOURCE_VERSION}


def file_digest(path: Path) -> str:
    """Hash a file without retaining its bytes in memory."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def has_automatic_page_pair(source: str | Path | None) -> bool:
    """Check header/footer fields even when reusing an older prepared PDF."""
    if not source or Path(source).suffix.lower() not in CONVERTIBLE_WORD_SUFFIXES:
        return False
    from extract_report import page_field_names

    try:
        with zipfile.ZipFile(source) as archive:
            for name in archive.namelist():
                if not re.fullmatch(r"word/(?:header|footer)\d+\.xml", name):
                    continue
                fields = page_field_names(ET.fromstring(archive.read(name)))
                if "PAGE" in fields and fields & {"SECTIONPAGES", "NUMPAGES"}:
                    return True
    except (OSError, zipfile.BadZipFile, ET.ParseError):
        return False
    return False


def _docx_pagination_features(source: Path) -> dict[str, bool | None]:
    """Detect structural numbering and page fields without extracting source text."""
    unknown = {"has_automatic_numbering": None, "has_page_number_fields": None}
    try:
        with zipfile.ZipFile(source) as archive:
            names = set(archive.namelist())
            if "word/document.xml" not in names:
                return unknown
            document = ET.fromstring(archive.read("word/document.xml"))
            styles: dict[str, tuple[str | None, bool]] = {}
            if "word/styles.xml" in names:
                style_root = ET.fromstring(archive.read("word/styles.xml"))
                for style in style_root.findall(f"{WORD_NS}style"):
                    style_id = style.get(f"{WORD_NS}styleId")
                    if not style_id:
                        continue
                    based_on = style.find(f"{WORD_NS}basedOn")
                    properties = style.find(f"{WORD_NS}pPr")
                    styles[style_id] = (
                        based_on.get(f"{WORD_NS}val") if based_on is not None else None,
                        properties is not None and properties.find(f"{WORD_NS}numPr") is not None,
                    )

            has_numbering = False
            for paragraph in document.findall(f".//{WORD_NS}body//{WORD_NS}p"):
                properties = paragraph.find(f"{WORD_NS}pPr")
                if properties is None:
                    continue
                if properties.find(f"{WORD_NS}numPr") is not None:
                    has_numbering = True
                    break
                style = properties.find(f"{WORD_NS}pStyle")
                style_id = style.get(f"{WORD_NS}val") if style is not None else None
                seen: set[str] = set()
                while style_id and style_id not in seen:
                    seen.add(style_id)
                    based_on, numbered = styles.get(style_id, (None, False))
                    if numbered:
                        has_numbering = True
                        break
                    style_id = based_on
                if has_numbering:
                    break

            from extract_report import page_field_names

            has_page_fields = False
            for name in names:
                if name != "word/document.xml" and not re.fullmatch(
                    r"word/(?:header|footer)\d+\.xml", name
                ):
                    continue
                root = ET.fromstring(archive.read(name))
                if page_field_names(root) & {"PAGE", "NUMPAGES", "SECTIONPAGES"}:
                    has_page_fields = True
                    break
    except (OSError, zipfile.BadZipFile, ET.ParseError):
        return unknown
    return {"has_automatic_numbering": has_numbering, "has_page_number_fields": has_page_fields}


def prepare_report(
    source: str | Path,
    output_dir: str | Path,
    *,
    visual_cache_dir: str | Path | None = None,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    manual_boxes: list[dict] | None = None,
    enable_ocr: bool = False,
    ocr_model_dir: str | Path | None = None,
    ocr_cache_dir: str | Path | None = None,
    ocr_disabled_boxes: set[str] | None = None,
    source_sha256: str | None = None,
    scan_residual: bool = True,
    progress_callback: Callable[[int, str], None] | None = None,
) -> dict:
    """Desensitize a PDF/DOCX and return its checked PDF and local provenance.

    A valid prior preparation in the same directory can be reused when no custom
    redaction overrides are requested. For DOCX inputs on the in-process path,
    convert the original DOCX to PDF (reusing ``visual_cache_dir`` when supplied)
    and redact that PDF so text and visual review share identical pagination.
    """
    source, output_dir = Path(source).resolve(), Path(output_dir).resolve()
    if source.suffix.lower() not in SUPPORTED_REPORT_SUFFIXES or not source.is_file():
        raise ValueError("A readable PDF or DOCX report is required")
    output_dir.mkdir(parents=True, exist_ok=True)
    original_sha = str(source_sha256 or "").strip().lower() or file_digest(source)
    from docx_table_supplement import read_table_supplement, write_table_supplement

    has_custom_overrides = bool(custom_terms or manual_boxes or enable_ocr or ocr_disabled_boxes)
    record_path = output_dir / "preparation.json"
    if record_path.is_file() and not has_custom_overrides:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        prepared = Path(record.get("pdf", ""))
        docx_aligned = source.suffix.lower() not in CONVERTIBLE_WORD_SUFFIXES or record.get("single_pass_pdf_redaction") is True
        if (record.get("preparation_version") == PREPARATION_VERSION
                and docx_aligned
                and record.get("source_sha256") == original_sha and prepared.is_file()
                and file_digest(prepared) == record.get("pdf_sha256")):
            supp_record = record.get("table_supplement") or {}
            if (isinstance(supp_record, dict)
                    and supp_record.get("status") == "unavailable"
                    and supp_record.get("reason") in _CACHED_UNAVAILABLE_SUPPLEMENT_REASONS):
                return record
            try:
                read_table_supplement(output_dir, supp_record)
            except (OSError, ValueError):
                pass
            else:
                return record
    stage = output_dir / ("prepare-" + uuid.uuid4().hex)
    stage.mkdir()
    try:
        return _prepare_report_in_stage(
            source,
            output_dir,
            stage,
            original_sha=original_sha,
            record_path=record_path,
            visual_cache_dir=visual_cache_dir,
            custom_terms=custom_terms,
            manual_boxes=manual_boxes,
            enable_ocr=enable_ocr,
            ocr_model_dir=ocr_model_dir,
            ocr_cache_dir=ocr_cache_dir,
            ocr_disabled_boxes=ocr_disabled_boxes,
            scan_residual=scan_residual,
            progress_callback=progress_callback,
        )
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _kill_subproc_tree(proc: subprocess.Popen) -> None:
    """Terminate `proc` and any child processes (Windows `taskkill /F /T` or POSIX `kill`)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            sys_root = (os.environ.get("SystemRoot") or os.environ.get("WINDIR") or "").strip()
            tk_exe = (
                str(Path(sys_root) / "System32" / "taskkill.exe")
                if sys_root and (Path(sys_root) / "System32" / "taskkill.exe").is_file()
                else "taskkill"
            )
            _ORIG_SUBPROCESS_RUN(
                [tk_exe, "/F", "/T", "/PID", str(proc.pid)],
                check=False,
                capture_output=True,
                timeout=10,
            )
        except Exception:
            pass
    try:
        proc.kill()
    except Exception:
        pass


def _run_isolated_desensitize_once(
    sub_cmd: list[str],
    sub_env: dict[str, str],
    stderr_log_path: Path,
    subproc_timeout: int,
    progress_callback: Callable[[int, str], None] | None,
) -> tuple[int, str, bool]:
    """Run isolated `desensitize_report.py` without stderr pipe deadlock and with a full-lifecycle watchdog."""
    timed_out = False

    def _on_timeout() -> None:
        nonlocal timed_out
        timed_out = True
        _kill_subproc_tree(proc)

    with stderr_log_path.open("w", encoding="utf-8", errors="replace") as stderr_fh:
        proc = subprocess.Popen(
            sub_cmd,
            stdout=subprocess.PIPE,
            stderr=stderr_fh,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=sub_env,
        )
        watchdog = threading.Timer(float(subproc_timeout), _on_timeout)
        watchdog.daemon = True
        watchdog.start()
        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if line.startswith("__ATLAS_PROGRESS__\t") and progress_callback is not None:
                    parts = line.split("\t", 2)
                    if len(parts) == 3:
                        try:
                            progress_callback(int(parts[1]), parts[2])
                        except Exception:
                            pass
            rc = proc.wait(timeout=max(5, subproc_timeout))
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_subproc_tree(proc)
            rc = -9
        finally:
            watchdog.cancel()
            if proc.poll() is None:
                _kill_subproc_tree(proc)
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass
    try:
        stderr_out = stderr_log_path.read_text(encoding="utf-8", errors="replace") if stderr_log_path.is_file() else ""
    except OSError:
        stderr_out = ""
    return rc, stderr_out, timed_out


def _prepare_report_in_stage(
    source: Path,
    output_dir: Path,
    stage: Path,
    *,
    original_sha: str,
    record_path: Path,
    visual_cache_dir: str | Path | None = None,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    manual_boxes: list[dict] | None = None,
    enable_ocr: bool = False,
    ocr_model_dir: str | Path | None = None,
    ocr_cache_dir: str | Path | None = None,
    ocr_disabled_boxes: set[str] | None = None,
    scan_residual: bool = True,
    progress_callback: Callable[[int, str], None] | None = None,
) -> dict:
    from docx_table_supplement import write_table_supplement

    scripts = Path(__file__).resolve().parent
    desensitize_report_path = stage / "desensitize.json"
    conversion_renderer = "none (source PDF)"
    single_pass_pdf_redaction = False
    metadata_already_cleared = False
    known_prepared_pages: int | None = None
    if subprocess.run is _ORIG_SUBPROCESS_RUN:
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import desensitize_report as _dr
        if source.suffix.lower() in CONVERTIBLE_WORD_SUFFIXES:
            convert_dir = Path(visual_cache_dir).resolve() if visual_cache_dir is not None else (stage / "converted")
            if progress_callback is not None:
                try:
                    label = "WPS" if source.suffix.lower() == ".wps" else "Word"
                    progress_callback(14, f"正在转换 {label} 文档版式…")
                except Exception:
                    pass
            visual_info = prepare_visual_pdf(source, convert_dir, source_sha256=original_sha)
            conversion_renderer = str(visual_info.get("conversion_renderer") or "LibreOffice")
            redaction_input = Path(visual_info["pdf"])
            single_pass_pdf_redaction = True
        else:
            redaction_input = source
        sanitized = stage / "desensitized.pdf"
        resolved_ocr_cache = Path(ocr_cache_dir).resolve() if ocr_cache_dir else (output_dir / ".ocr-cache")
        use_isolated_subproc = (
            subprocess.Popen is _ORIG_SUBPROCESS_POPEN
            and getattr(_dr.desensitize_pdf, "_is_default_desensitize_pdf", False)
            and os.environ.get("ATLASCLAW_INPROCESS_DESENSITIZE") != "1"
        )
        try:
            if use_isolated_subproc:
                norm_terms_opt = (
                    list(custom_terms)
                    if isinstance(custom_terms, (list, tuple, set))
                    else custom_terms
                )
                options_payload = {
                    "tables": True,
                    "clear_metadata": True,
                    "custom_terms": norm_terms_opt,
                    "manual_boxes": list(manual_boxes) if manual_boxes else None,
                    "enable_ocr": bool(enable_ocr),
                    "ocr_model_dir": str(ocr_model_dir) if ocr_model_dir else None,
                    "ocr_cache_dir": str(resolved_ocr_cache),
                    "ocr_disabled_boxes": sorted(ocr_disabled_boxes) if ocr_disabled_boxes else None,
                    "scan_residual": bool(scan_residual),
                }
                options_path = stage / "desensitize-options.json"
                options_path.write_text(json.dumps(options_payload, ensure_ascii=False), encoding="utf-8")
                sub_cmd = [
                    sys.executable,
                    str(scripts / "desensitize_report.py"),
                    str(redaction_input),
                    "--out", str(sanitized),
                    "--report", str(desensitize_report_path),
                    "--options-json", str(options_path),
                    "--progress-stdout",
                ]
                sub_env = {
                    **os.environ,
                    "PYTHONUTF8": "1",
                    "OPENBLAS_NUM_THREADS": "1",
                    "OMP_NUM_THREADS": "1",
                    "MKL_NUM_THREADS": "1",
                }
                subproc_timeout = max(1, int(os.environ.get("ATLASCLAW_DESENS_SUBPROC_TIMEOUT", "600")))
                rc, stderr_out, timed_out = _run_isolated_desensitize_once(
                    sub_cmd,
                    sub_env,
                    stage / "desensitize-stderr.log",
                    subproc_timeout,
                    progress_callback,
                )
                if timed_out:
                    raise RuntimeError(f"Isolated desensitize_report subprocess timed out after {subproc_timeout}s")
                if rc != 0 or not sanitized.is_file() or not desensitize_report_path.is_file():
                    # Native MuPDF C-layer crash (e.g., Windows 0xC0000005 / 3221225477 on corrupt XObject/SMask):
                    # automatically retry once in safe rasterized physical-redaction fallback mode!
                    sanitized.unlink(missing_ok=True)
                    desensitize_report_path.unlink(missing_ok=True)
                    if progress_callback is not None:
                        try:
                            progress_callback(22, "检测到复杂图形图层，正在切换安全光栅化脱敏模式…")
                        except Exception:
                            pass
                    options_payload["safe_raster_fallback"] = True
                    options_path.write_text(json.dumps(options_payload, ensure_ascii=False), encoding="utf-8")
                    rc, stderr_out, timed_out = _run_isolated_desensitize_once(
                        [*sub_cmd, "--safe-raster-fallback"],
                        sub_env,
                        stage / "desensitize-fallback-stderr.log",
                        subproc_timeout,
                        progress_callback,
                    )
                    if timed_out:
                        raise RuntimeError(
                            f"Isolated desensitize_report safe fallback timed out after {subproc_timeout}s"
                        )
                if rc != 0 or not sanitized.is_file() or not desensitize_report_path.is_file():
                    raise RuntimeError(
                        f"Isolated desensitize_report subprocess exited with code {rc}: {stderr_out[-400:]}"
                    )
                summary = json.loads(desensitize_report_path.read_text(encoding="utf-8"))
            else:
                desens_kwargs: dict = {
                    "tables": True,
                    "clear_metadata": True,
                    "custom_terms": custom_terms,
                    "manual_boxes": manual_boxes,
                    "enable_ocr": enable_ocr,
                    "ocr_model_dir": ocr_model_dir,
                    "ocr_cache_dir": resolved_ocr_cache,
                    "ocr_disabled_boxes": ocr_disabled_boxes,
                    "scan_residual": scan_residual,
                }
                import inspect as _inspect
                if "progress_callback" in _inspect.signature(_dr.desensitize_pdf).parameters:
                    desens_kwargs["progress_callback"] = progress_callback
                summary = _dr.desensitize_pdf(
                    redaction_input,
                    sanitized,
                    **desens_kwargs,
                )
                desensitize_report_path.write_text(
                    json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8",
                )
            metadata_already_cleared = bool(summary.get("metadata_cleared"))
            if isinstance(summary.get("pages"), int) and int(summary["pages"]) >= 1:
                known_prepared_pages = int(summary["pages"])
        except ValueError as exc:
            if any("\u4e00" <= ch <= "\u9fff" for ch in str(exc)):
                raise
            raise RuntimeError("Local desensitization failed; no model request was made") from exc
        except Exception as exc:
            raise RuntimeError("Local desensitization failed; no model request was made") from exc
        if not sanitized.is_file():
            raise RuntimeError("Local desensitization failed; no model request was made")
        pdf = sanitized
    else:
        sanitized_ext = ".docx" if source.suffix.lower() in CONVERTIBLE_WORD_SUFFIXES else source.suffix.lower()
        sanitized = stage / ("desensitized" + sanitized_ext)
        command = [sys.executable, str(scripts / "desensitize_report.py"), str(source),
                   "--out", str(sanitized), "--report", str(desensitize_report_path)]
        if source.suffix.lower() == ".pdf":
            command.append("--tables")
        result = subprocess.run(command, capture_output=True)
        if result.returncode or not sanitized.is_file():
            raise RuntimeError("Local desensitization failed; no model request was made")
        if sanitized.suffix in CONVERTIBLE_WORD_SUFFIXES:
            from extract_report import convert_office
            pdf, _note = convert_office(sanitized, stage, "pdf")
            if pdf is None:
                pdf = _convert_docx_with_word(sanitized, stage / (sanitized.stem + ".pdf"))
                conversion_renderer = "Microsoft Word"
            else:
                conversion_renderer = "LibreOffice"
        else:
            pdf = sanitized
    split_regions = 0  # Split label/value handling is part of the shared redactor.
    if metadata_already_cleared and known_prepared_pages is not None:
        pages = known_prepared_pages
        clean_pdf = pdf
    else:
        with _PYMUPDF_LOCK:
            with pymupdf.open(pdf) as document:
                if document.needs_pass or document.page_count < 1:
                    raise ValueError("Prepared PDF is empty or encrypted")
                pages = document.page_count
                if not metadata_already_cleared:
                    document.set_metadata({})
                    document.del_xml_metadata()
                    clean_pdf = stage / "metadata-cleared.pdf"
                    document.save(clean_pdf, garbage=4, deflate=True)
                else:
                    clean_pdf = pdf
    final = output_dir / "desensitized.pdf"
    _replace_with_retry(clean_pdf, final)
    import shutil as _shutil
    desens_meta = json.loads((stage / "desensitize.json").read_text(encoding="utf-8"))
    page_ocr_raw = desens_meta.pop("page_ocr_raw", None)
    if isinstance(page_ocr_raw, dict):
        _atomic_write_text(
            output_dir / "page-ocr-raw.json",
            json.dumps(page_ocr_raw, ensure_ascii=False),
        )
    source_page_count = None
    pagination_features = {"has_automatic_numbering": None, "has_page_number_fields": None}
    if source.suffix.lower() == ".pdf":
        source_page_count = known_prepared_pages
        if source_page_count is None:
            with _PYMUPDF_LOCK:
                with pymupdf.open(source) as source_document:
                    source_page_count = source_document.page_count
    else:
        pagination_features = _docx_pagination_features(source)
    pagination_matches_source = source_page_count == pages if source_page_count is not None else False
    table_supplement = {"status": "none"}
    # On single_pass_pdf_redaction + LibreOffice (VISUAL_SOURCE_VERSION >= 2), _prepare_docx_for_libreoffice
    # already normalized all body & nested <w:tblpPr> floating tables inline before PDF export, so zero
    # floating body tables remain clipped and re-running desensitize_docx + write_table_supplement is redundant.
    if conversion_renderer == "LibreOffice" and not single_pass_pdf_redaction:
        try:
            table_supplement = write_table_supplement(sanitized, final, output_dir)
        except Exception as exc:
            # Supplemental evidence must not block delivery of the primary PDF.
            table_supplement = {"status": "unavailable", "reason": type(exc).__name__}
    sig_presence = list(desens_meta.get("signature_presence") or [])
    if sig_presence:
        _atomic_write_text(
            output_dir / "signature-presence.json",
            json.dumps(sig_presence, ensure_ascii=False, indent=2),
        )
    record = {"preparation_version": PREPARATION_VERSION,
              "pdf": str(final), "source_sha256": original_sha,
              "pdf_sha256": file_digest(final), "page_count": pages,
              "prepared_page_count": pages,
              "source_format": source.suffix.lower().lstrip("."),
              "conversion_renderer": conversion_renderer,
              "table_supplement": table_supplement,
              "source_page_count": source_page_count,
              "pagination_matches_source": pagination_matches_source,
              "pagination_basis": "source_pdf_page_count_only" if source_page_count is not None
                  else "converted_docx_pdf_physical_page_index",
              **pagination_features,
              "single_pass_pdf_redaction": single_pass_pdf_redaction,
              "split_label_regions": split_regions,
              "signature_presence": sig_presence,
              "desensitization": desens_meta}
    _atomic_write_text(record_path, json.dumps(record, ensure_ascii=False, indent=2))
    return record

def report_text(pdf_path: str | Path) -> tuple[str, int]:
    """Read every PDF page in layout order, falling back per page if text differs."""
    pdf_path = Path(pdf_path).resolve()
    with _PYMUPDF_LOCK:
        with pymupdf.open(pdf_path) as pdf:
            native_pages = [page.get_text() for page in pdf]
            page_count = pdf.page_count
            layout_text: str | None = None
            if subprocess.run is _ORIG_SUBPROCESS_RUN:
                try:
                    from pymupdf import __main__ as _pymupdf_cli
                    buf = io.BytesIO()
                    flags = pymupdf.TEXT_PRESERVE_LIGATURES | pymupdf.TEXT_PRESERVE_WHITESPACE
                    for page in pdf:
                        _pymupdf_cli.page_layout(page, buf, 2, 0, False, False, flags=flags)
                    layout_text = buf.getvalue().decode("utf-8")
                except Exception:
                    layout_text = None

    if layout_text is None:
        with tempfile.TemporaryDirectory(prefix="audit-layout-text-") as temp_dir:
            layout_path = Path(temp_dir) / "layout.txt"
            command = [
                sys.executable, "-m", "pymupdf", "gettext", str(pdf_path),
                "-mode", "layout", "-fontsize", "0", "-output", str(layout_path),
            ]
            try:
                result = subprocess.run(command, capture_output=True)
            except OSError as exc:
                raise RuntimeError(f"PyMuPDF layout text extraction could not start: {exc}") from exc
            if result.returncode != 0 or not layout_path.is_file():
                raise RuntimeError("PyMuPDF layout text extraction failed")
            try:
                layout_text = layout_path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                raise RuntimeError(f"PyMuPDF layout text output could not be read: {exc}") from exc

    layout_pages = layout_text.split("\f")
    if layout_pages and not layout_pages[-1].strip():
        layout_pages.pop()
    if len(layout_pages) != page_count:
        raise RuntimeError(
            f"PyMuPDF layout text page count mismatch: expected {page_count}, got {len(layout_pages)}"
        )

    def non_whitespace_counts(text: str) -> Counter[str]:
        return Counter(character for character in text if not character.isspace())

    pages = []
    for index, (native, layout) in enumerate(zip(native_pages, layout_pages), start=1):
        page_text = layout if non_whitespace_counts(native) == non_whitespace_counts(layout) else native
        pages.append(f"## Page {index}\n\n{page_text}")
    return "\n\n".join(pages), page_count
