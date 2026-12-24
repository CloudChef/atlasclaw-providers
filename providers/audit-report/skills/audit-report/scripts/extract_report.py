#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Extract text, tables and page images from PDF/DOCX for report auditing.

Examples:
    python extract_report.py report.pdf --out .audit/report
    python extract_report.py report.docx --out .audit/report --dpi 200
    python extract_report.py a.pdf b.docx --out .audit --no-images

Output per input file (under <out>/<stem>/):
    manifest.json         summary: hash, page count, text layer, images, docx info
    document.md           PDF: page-separated text; DOCX: paragraphs + tables
    pdf_pages.md          DOCX only, page text from LibreOffice PDF conversion
    pages/page-001.png    rendered page images (PDF, or DOCX after conversion)
    tables.md             tables detected in PDF text layer
    media/                DOCX embedded images

Dependencies:
    PDF: PyMuPDF (pip install pymupdf)
    DOCX: standard library only; LibreOffice optional for page rendering
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
APP_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}"
REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
DRAWING_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
REL_ATTR_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
VML_NS = "{urn:schemas-microsoft-com:vml}"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def md_escape(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\r", " ").replace("\n", "<br>").replace("|", "\\|").strip()


def md_table(rows: list[list[Any]]) -> str:
    rows = [[md_escape(cell) for cell in row] for row in rows if row]
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    lines.extend("| " + " | ".join(row) + " |" for row in rows[1:])
    return "\n".join(lines)


def reset_generated(outdir: Path) -> None:
    """Remove artifacts from a previous extraction of this output directory.

    Only touches files/directories this script creates, so unrelated content in
    the parent output root is never deleted.
    """
    for name in ("document.md", "pdf_pages.md", "tables.md", "lines.md", "pdf_lines.md", "manifest.json"):
        target = outdir / name
        if target.is_file():
            target.unlink()
    for name in ("pages", "media"):
        target = outdir / name
        if target.is_dir():
            shutil.rmtree(target)


def dir_owned_by_other(outdir: Path, source: Path) -> bool:
    """True when outdir holds output for a different source file."""
    manifest = outdir / "manifest.json"
    if manifest.is_file():
        try:
            previous = json.loads(manifest.read_text(encoding="utf-8")).get("source")
        except (OSError, ValueError):
            return True
        if not previous:
            return True
        try:
            return Path(previous).resolve() != source.resolve()
        except OSError:
            return True
    if outdir.exists():
        try:
            return any(outdir.iterdir())
        except OSError:
            return True
    return False


def choose_output_dir(out_root: Path, source: Path) -> Path:
    candidate = out_root / source.stem
    if not dir_owned_by_other(candidate, source):
        return candidate
    suffix = source.suffix.lower().lstrip(".")
    candidate = out_root / f"{source.stem}-{suffix}"
    counter = 2
    while dir_owned_by_other(candidate, source):
        candidate = out_root / f"{source.stem}-{suffix}-{counter}"
        counter += 1
    return candidate


def _windows_soffice_registry_candidates() -> list[str]:
    if os.name != "nt":
        return []
    found: list[str] = []
    try:
        import winreg  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return found
    for hive_name in ("HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER"):
        hive = getattr(winreg, hive_name, None)
        if hive is None:
            continue
        for subkey, is_dir in (
            (r"SOFTWARE\LibreOffice\UNO\InstallPath", True),
            (r"SOFTWARE\WOW6432Node\LibreOffice\UNO\InstallPath", True),
            (r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\soffice.exe", False),
        ):
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, "")
                    if isinstance(val, str) and val.strip():
                        raw = val.strip().strip('"')
                        found.append(str(Path(raw) / "soffice.exe") if is_dir else raw)
            except OSError:
                continue
    return found


def find_soffice() -> str | None:
    candidates: list[str | None] = []
    explicit_env = os.environ.get("ATLASCLAW_SOFFICE_PATH", "").strip()
    if explicit_env:
        candidates.append(explicit_env)
    # Portable/bundled layout relative to current runtime (<InstallRoot>/service/LibreOffice/program/soffice.exe)
    try:
        exe_path = Path(sys.executable).resolve()
        for parent in list(exe_path.parents)[:5]:
            portable = parent / "service" / "LibreOffice" / "program" / ("soffice.exe" if os.name == "nt" else "soffice")
            candidates.append(str(portable))
    except OSError:
        pass
    candidates.extend([
        shutil.which("soffice"),
        shutil.which("libreoffice"),
    ])
    if os.name == "nt":
        candidates.extend(_windows_soffice_registry_candidates())
        seen_dirs: set[str] = set()
        for env_key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
            prog_dir = os.environ.get(env_key, "").strip()
            if prog_dir and prog_dir.lower() not in seen_dirs:
                seen_dirs.add(prog_dir.lower())
                candidates.append(str(Path(prog_dir) / "LibreOffice" / "program" / "soffice.exe"))
    else:
        candidates.extend([
            "/Applications/LibreOffice.app/Contents/MacOS/soffice",
            "/usr/bin/soffice",
            "/usr/local/bin/soffice",
        ])
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def is_ooxml_package(path: Path, prefix: str) -> bool:
    """Return True when `path` is an OOXML ZIP containing entries under `prefix` (e.g. `word/` or `xl/`)."""
    if not path.is_file() or not zipfile.is_zipfile(path):
        return False
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
        if prefix == "word/":
            return "word/document.xml" in names
        if prefix == "xl/":
            return "xl/workbook.xml" in names or any(name.startswith("xl/worksheets/") for name in names)
        return any(name.startswith(prefix) for name in names)
    except (OSError, zipfile.BadZipFile):
        return False


def detect_encrypted_office_hint(path: Path) -> str | None:
    """Detect password-protected OLE2 / OOXML / WPS Cloud DRM containers for friendly error reporting."""
    try:
        with path.open("rb") as fh:
            head = fh.read(262144)
    except OSError:
        return None
    if not head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return None
    markers = (
        b"EncryptedPackage",
        b"E\x00n\x00c\x00r\x00y\x00p\x00t\x00e\x00d\x00P\x00a\x00c\x00k\x00a\x00g\x00e",
        b"EncryptionInfo",
        b"E\x00n\x00c\x00r\x00y\x00p\x00t\x00i\x00o\x00n\x00I\x00n\x00f\x00o",
        b"VelvetSweatshop",
        b"Kingsoft_DRM",
        b"K\x00i\x00n\x00g\x00s\x00o\x00f\x00t\x00_\x00D\x00R\x00M",
        b"WpsCloud",
        b"DRMEncrypted",
    )
    if any(m in head for m in markers):
        return (
            f"无法解析文档「{path.name}」：文件受密码或 WPS 权限加密保护，"
            "请在 Word 或 WPS 中另存为未加密的 .docx / .xlsx / .pdf 后重新上传。"
        )
    return None


def _convert_xls_to_xlsx_fallback(source: Path, destination: Path) -> tuple[Path | None, str]:
    """Convert BIFF `.xls` / OLE2 `.et` spreadsheet to `.xlsx` via `xlrd` + `openpyxl` when Calc is absent."""
    try:
        import xlrd  # type: ignore
        from openpyxl import Workbook
    except ImportError as exc:
        return None, f"xlrd/openpyxl unavailable: {exc}"
    try:
        book = xlrd.open_workbook(str(source), formatting_info=False)
    except Exception as exc:  # noqa: BLE001
        return None, f"xlrd open failed: {exc}"
    wb = Workbook()
    default_ws = wb.active
    created_any = False
    for idx in range(book.nsheets):
        sh = book.sheet_by_index(idx)
        title = (sh.name or f"Sheet{idx + 1}")[:31]
        if not created_any and default_ws is not None:
            ws = default_ws
            ws.title = title
            created_any = True
        else:
            ws = wb.create_sheet(title=title)
            created_any = True
        for r_idx in range(sh.nrows):
            row_vals: list[Any] = []
            for c_idx in range(sh.ncols):
                cell = sh.cell(r_idx, c_idx)
                ctype = cell.ctype
                val = cell.value
                if ctype == xlrd.XL_CELL_EMPTY:
                    row_vals.append(None)
                elif ctype == xlrd.XL_CELL_DATE:
                    try:
                        dt_val = xlrd.xldate_as_datetime(val, book.datemode)
                        row_vals.append(dt_val)
                    except Exception:  # noqa: BLE001
                        row_vals.append(val)
                elif ctype == xlrd.XL_CELL_BOOLEAN:
                    row_vals.append(bool(val))
                elif ctype == xlrd.XL_CELL_NUMBER and isinstance(val, float) and val.is_integer():
                    row_vals.append(int(val))
                else:
                    row_vals.append(val)
            ws.append(row_vals)
        for rlo, rhi, clo, chi in getattr(sh, "merged_cells", []) or []:
            if rhi - rlo > 1 or chi - clo > 1:
                try:
                    ws.merge_cells(
                        start_row=rlo + 1,
                        start_column=clo + 1,
                        end_row=rhi,
                        end_column=chi,
                    )
                except Exception:  # noqa: BLE001
                    pass
    destination.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(destination))
    wb.close()
    return (destination, "") if destination.is_file() else (None, "xlrd conversion produced no output")


_ORIG_SUBPROCESS_RUN = subprocess.run
_LAST_LO_TEMP_SWEEP_AT = 0.0


def _rmtree_with_retry(target: str | Path, *, retries: int = 10) -> None:
    """Remove temporary LibreOffice profile/staging folders with short backoff on Windows AV/file locks."""
    import errno
    import time

    path = Path(target)
    if not path.exists():
        return
    for attempt in range(max(1, retries)):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(0.03 * (attempt + 1))
        except OSError as exc:
            if getattr(exc, "winerror", None) in (5, 32, 145) or exc.errno in (errno.EACCES, errno.EBUSY, errno.ENOTEMPTY):
                time.sleep(0.03 * (attempt + 1))
            else:
                break
    shutil.rmtree(path, ignore_errors=True)


def _sweep_stale_lo_temp_dirs(*, max_age_seconds: float = 7200.0) -> None:
    """Periodically sweep abandoned `lo-profile-*` / `lo-stage-*` folders older than `max_age_seconds`."""
    global _LAST_LO_TEMP_SWEEP_AT
    import time

    now = time.time()
    if now - _LAST_LO_TEMP_SWEEP_AT < 3600.0:
        return
    _LAST_LO_TEMP_SWEEP_AT = now
    tmp_root = Path(tempfile.gettempdir())
    try:
        entries = list(tmp_root.iterdir())
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if not (name.startswith("lo-profile-") or name.startswith("lo-stage-")):
            continue
        try:
            if not entry.is_dir():
                continue
            if now - entry.stat().st_mtime >= max_age_seconds:
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            continue


def _taskkill_cmd(pid: int) -> list[str]:
    sys_root = (os.environ.get("SystemRoot") or os.environ.get("WINDIR") or "").strip()
    if sys_root:
        exe = Path(sys_root) / "System32" / "taskkill.exe"
        if exe.is_file():
            return [str(exe), "/F", "/T", "/PID", str(pid)]
    return ["taskkill", "/F", "/T", "/PID", str(pid)]


def _kill_soffice_process_tree(proc: subprocess.Popen[bytes]) -> None:
    """Terminate hung `soffice` and any child `soffice.bin` processes cleanly on Windows and POSIX."""
    pid = getattr(proc, "pid", None)
    if os.name == "nt" and pid:
        try:
            _ORIG_SUBPROCESS_RUN(
                _taskkill_cmd(int(pid)),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        except Exception:  # noqa: BLE001
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.communicate(timeout=5)
    except Exception:  # noqa: BLE001
        pass


def _replace_with_retry(src: Path, dst: Path, *, retries: int = 12) -> None:
    """Atomically replace `dst` with `src`, retrying transient Windows sharing/AV locks."""
    import errno
    import time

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


_MAX_OOXML_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
_MAX_OOXML_XML_BYTES = 128 * 1024 * 1024


def _prepare_docx_for_libreoffice(path: Path, stage_dir: Path) -> Path:
    """Normalize floating body/nested tables (`<w:tblpPr>`) to inline tables for LibreOffice.

    Why:
      - LibreOffice 7.x renders `<w:tblpPr>` floating tables as unbreakable single-page fly frames,
        causing multi-page project tables and nested sub-tables to overflow directly onto page footers
        and clip rows off the bottom of the page.
      - LibreOffice 24.8+/26.8 enters an infinite `SplitFly` layout oscillation loop on nested
        `<w:tblpPr>` tables, and `<w:doNotBreakWrappedTables/>` brings back the same footer-overlap
        and page-bottom clipping defect.
      - Stripping `<w:tblpPr>` from `word/document.xml` body/cell tables (leaving headers, footers,
        and drawing textboxes untouched) lets LibreOffice split multi-page tables cleanly before the
        page footer while streaming media entries in 64 KB chunks.
    """
    ext = path.suffix.lower()
    if ext in {".xls", ".et"} and is_ooxml_package(path, "xl/"):
        staged_xlsx = stage_dir / f"{path.stem}.xlsx"
        shutil.copy2(path, staged_xlsx)
        return staged_xlsx
    if ext not in {".docx", ".doc", ".wps"} or not is_ooxml_package(path, "word/"):
        return path
    try:
        from lxml import etree as _etree

        parser = _etree.XMLParser(resolve_entities=False, no_network=True)
        with zipfile.ZipFile(path) as zin:
            infos = zin.infolist()
            if len(infos) > 10_000 or sum(max(0, m.file_size) for m in infos) > _MAX_OOXML_UNCOMPRESSED_BYTES:
                raise ValueError("OOXML package exceeds safe uncompressed size limits")
            names = {m.filename for m in infos}
            if "word/document.xml" not in names:
                return path
            if zin.getinfo("word/document.xml").file_size > _MAX_OOXML_XML_BYTES:
                raise ValueError("word/document.xml exceeds safe memory limits")
            doc_bytes = zin.read("word/document.xml")
            if b"tblpPr" not in doc_bytes:
                if ext != ".docx":
                    staged_copy = stage_dir / f"{path.stem}.docx"
                    shutil.copy2(path, staged_copy)
                    return staged_copy
                return path
            doc_xml = _etree.fromstring(doc_bytes, parser)
            del doc_bytes
            removed = 0
            txbx_tag = WORD_NS + "txbxContent"
            for tp in list(doc_xml.iter(WORD_NS + "tblpPr")):
                if any(anc.tag == txbx_tag for anc in tp.iterancestors()):
                    continue
                parent = tp.getparent()
                if parent is not None:
                    parent.remove(tp)
                    removed += 1
            if removed == 0:
                if ext != ".docx":
                    staged_copy = stage_dir / f"{path.stem}.docx"
                    shutil.copy2(path, staged_copy)
                    return staged_copy
                return path
            new_doc = _etree.tostring(doc_xml, encoding="UTF-8", xml_declaration=True, standalone=True)
            del doc_xml

            new_settings: bytes | None = None
            if "word/settings.xml" in names:
                settings_bytes = zin.read("word/settings.xml")
                if b"doNotBreakWrappedTables" in settings_bytes:
                    s_xml = _etree.fromstring(settings_bytes, parser)
                    changed_settings = False
                    for node in list(s_xml.iter(WORD_NS + "doNotBreakWrappedTables")):
                        parent = node.getparent()
                        if parent is not None:
                            parent.remove(node)
                            changed_settings = True
                    if changed_settings:
                        new_settings = _etree.tostring(
                            s_xml, encoding="UTF-8", xml_declaration=True, standalone=True
                        )

            staged_docx = stage_dir / f"{path.stem}.docx"
            with zipfile.ZipFile(staged_docx, "w") as zout:
                for m in zin.infolist():
                    if m.filename == "word/document.xml":
                        zout.writestr(m.filename, new_doc, compress_type=zipfile.ZIP_DEFLATED)
                    elif m.filename == "word/settings.xml" and new_settings is not None:
                        zout.writestr(m.filename, new_settings, compress_type=zipfile.ZIP_DEFLATED)
                    else:
                        with zin.open(m) as src_f, zout.open(m.filename, "w") as dst_f:
                            shutil.copyfileobj(src_f, dst_f, length=65536)
            return staged_docx
    except ValueError as exc:
        if "exceeds safe" in str(exc):
            raise
        if ext != ".docx":
            try:
                staged_copy = stage_dir / f"{path.stem}.docx"
                shutil.copy2(path, staged_copy)
                return staged_copy
            except OSError:
                pass
        return path
    except Exception:
        if ext != ".docx":
            try:
                staged_copy = stage_dir / f"{path.stem}.docx"
                shutil.copy2(path, staged_copy)
                return staged_copy
            except OSError:
                pass
        return path


_PAGE_PAIR = re.compile(r"第(\d+)页[,，/]?共(\d+)页|Page(?:No\.?)?[:：.]?(\d+)(?:of|/)(\d+)", re.I)


_PAGE_ONLY = re.compile(r"(?:Page(?:No\.?)?[:：.]?|第|-)?(\d+)(?:页|-)?", re.I)


def _running_content(body, headers):
    """Identify repeating Word text before relaxing the PDF margin heuristic."""
    w = WORD_NS

    def lines(element):
        for paragraph in element.iter(w + "p"):
            value = "".join("".join(t.text or "" for t in paragraph.iter(w + "t")).split())
            if value:
                yield value

    table_labels = set()
    for row in body.iter(w + "tr"):
        flag = row.find(f"{w}trPr/{w}tblHeader")
        if flag is not None and flag.get(w + "val") not in {"0", "false", "off"}:
            table_labels.update(lines(row))
    header_labels = {line for part in headers for line in lines(part)}
    has_logo = any(part.find(".//" + w + tag) is not None for part in headers for tag in ("drawing", "pict"))
    return table_labels, header_labels, has_logo


def _pagination_signature(pdf: Path, running=(frozenset(), frozenset(), False)):
    """Check line multiplicity and picture content, allowing rows to cross pages."""
    from collections import Counter

    text, margins, images, counters = Counter(), {}, [], []
    page_labels = {}
    table_labels, header_labels, has_logo = running
    lock = sys.__dict__.setdefault("_atlasclaw_pymupdf_rlock", threading.RLock())
    with lock, load_pymupdf().open(pdf) as document:
        for page in document:
            pair = None
            height = page.rect.height
            for block in page.get_text("blocks"):
                # Use the block centre: a multi-line header can extend below the first body row of a different form.
                centre = (block[1] + block[3]) / 2
                edge = centre <= height * .12 or centre >= height * .90
                for line in block[4].splitlines():
                    value = "".join(line.split())
                    in_header = centre <= height * .22 and value in header_labels
                    in_table = centre <= height * .25 and value in table_labels
                    if edge or in_header:
                        match = _PAGE_PAIR.search(value)
                        if match:
                            pair = (int(match[1] or match[3]), int(match[2] or match[4]))
                            value = _PAGE_PAIR.sub("", value)
                        # A bare number might be a measurement. Require the full sequence at a fixed height.
                        single = _PAGE_ONLY.fullmatch(value)
                        if single and int(single[1]) == page.number + 1:
                            style = (round(block[1]), re.sub(r"\d+", "#", value))
                            page_labels.setdefault(style, {})[page.number] = value
                    if edge or in_header or in_table:
                        # Only collapse repeated running text at the same position across pages.
                        key = (round(block[0]), round(block[1]), value)
                        if margins.setdefault(key, page.number) != page.number:
                            continue
                    if value:
                        text[value] += 1
            counters.append(pair)
            for image in page.get_image_info(hashes=True):
                digest = image["digest"]
                x, y, _, bottom = image["bbox"]
                tall_logo = has_logo and y <= height * .12 and bottom <= height * .22
                if bottom <= height * .12 or y >= height * .90 or tall_logo:
                    if margins.setdefault((round(x), round(y), digest), page.number) != page.number:
                        continue
                images.append(digest)
    for labels in page_labels.values():
        if len(labels) == len(counters) > 1:
            text.subtract(labels.values())
    return counters, text, sorted(images)


def page_fields(root):
    """Join runs within a field only. Never rewrite an instruction nested in a formula."""
    w = WORD_NS
    stack = []
    for node in root.iter():
        if node.tag == w + "fldChar":
            kind = node.get(w + "fldCharType")
            if kind == "begin":
                stack.append([])
            elif kind in ("separate", "end") and stack:
                if len(stack) == 1 and stack[0]:
                    yield "".join(n.text or "" for n in stack[0]).strip().upper(), stack[0]
                if kind == "end":
                    stack.pop()
                else:
                    stack[-1] = None
        elif node.tag == w + "instrText":
            if not stack:
                yield (node.text or "").strip().upper(), [node]
            elif stack[-1] is not None:
                stack[-1].append(node)
        elif node.tag == w + "fldSimple" and not stack:
            yield node.get(w + "instr", "").strip().upper(), [node]


def page_field_names(root) -> set[str]:
    return {code.split()[0] for code, _ in page_fields(root) if code}


def _section_fields(body, xml):
    """Only replace SECTIONPAGES in a private final section that restarts at one."""
    from lxml import etree

    w = WORD_NS
    section = body.find(w + "sectPr")
    if section is None or len(body) < 2:
        return {}
    last = body[-2]
    if last.tag == w + "tbl":
        last = last.xpath("(.//w:p)[last()]", namespaces={"w": w[1:-1]})
        last = last[0] if last else None
    if last is None or last.tag != w + "p":
        return {}
    numbering = section.find(w + "pgNumType")
    if numbering is None or numbering.get(w + "start") != "1":
        return {}
    parts = {e.get("Id"): e.get("Target") for e in xml("word/_rels/document.xml.rels")}
    refs = list(body.iter(w + "headerReference", w + "footerReference"))
    fields = {}
    for ref in refs:
        name = parts.get(ref.get(REL_ATTR_NS + "id")) or ""
        if ref.getparent() != section or not re.fullmatch(r"(?:header|footer)\d+\.xml", name):
            continue
        if any(other.getparent() != section and parts.get(other.get(REL_ATTR_NS + "id")) == name for other in refs):
            continue
        part = xml("word/" + name)
        if "PAGE" not in page_field_names(part):
            continue
        for code, nodes in page_fields(part):
            if not re.fullmatch(r"SECTIONPAGES(?:\s+\\\*\s+MERGEFORMAT)?", code):
                continue
            replacement = " PAGEREF AtlasAuditSectionEnd \\* MERGEFORMAT "
            if nodes[0].tag == w + "fldSimple":
                nodes[0].set(w + "instr", replacement)
            else:
                nodes[0].text = replacement
                for node in nodes[1:]:
                    node.text = ""
            fields["word/" + name] = part
    if not fields or any(e.get(w + "name") == "AtlasAuditSectionEnd" for e in body.iter(w + "bookmarkStart")):
        return {}

    # PAGEREF follows the last printed page of a section starting at 1, unlike cached SECTIONPAGES.
    bookmark = str(1 + max((int(e.get(w + "id")) for e in body.iter(w + "bookmarkStart")), default=0))
    etree.SubElement(last, w + "bookmarkStart", {w + "id": bookmark, w + "name": "AtlasAuditSectionEnd"})
    etree.SubElement(last, w + "bookmarkEnd", {w + "id": bookmark})
    return fields


def _relax_layout(body, scale, section_fields):
    """Relax minimums on a disposable copy. Keep explicit breaks and fixed heights."""
    from lxml import etree

    w = WORD_NS
    sections = list(body.iter(w + "sectPr"))
    restart = len(sections) > 1 and sections[-1].find(f"{w}pgNumType[@{w}start='1']") is not None
    # Keep the independently numbered body on its original grid. In a continuous
    # photo table, changing the grid can shift every subsequent illustration.
    illustrated = body.find(".//" + w + "drawing") is not None
    if len(sections) > 1 or not illustrated:
        for grid in list(body.iter(w + "docGrid")):
            if restart and not section_fields and grid.getparent() == sections[-1]:
                continue
            if grid.get(w + "type") == "lines":
                grid.getparent().remove(grid)
        # Blank cell paragraphs in nested forms can push the signature row onto a new sheet.
        # Leave photo captions, automatic numbering, and explicit spacing intact.
        paragraphs = body.findall(w + "p")
        if not illustrated and not restart and not section_fields and scale < .95:
            for table in body.findall(w + "tbl"):
                if table.find(".//" + w + "tbl") is not None:
                    paragraphs.extend(table.iter(w + "p"))
        blanks = {p for p in paragraphs if all(e.tag == w + "pPr" for e in p)
                  and not any(e.tag in (w + "sectPr", w + "pageBreakBefore", w + "numPr") for e in p.iter())}
        for p in blanks:
            if section_fields and p.getprevious() not in blanks and p.getnext() not in blanks:
                continue
            pp = p.find(w + "pPr")
            if pp is None:
                pp = etree.SubElement(p, w + "pPr")
            spacing = pp.find(w + "spacing")
            if spacing is None:
                spacing = etree.SubElement(pp, w + "spacing")
            if spacing.get(w + "lineRule", "auto") == "auto":
                spacing.set(w + "lineRule", "exact")
                spacing.set(w + "line", "100")
    if restart or section_fields:
        return False
    adjustable = False
    for row in body.iter(w + "trHeight"):
        if row.get(w + "hRule", "atLeast") == "atLeast" and row.get(w + "val"):
            adjustable = True
            row.set(w + "val", str(round(int(row.get(w + "val")) * scale)))
    # Do not strand a full-width table heading at the foot of the preceding page.
    for table in body.findall(w + "tbl"):
        for row in table.findall(w + "tr"):
            following = row.getnext()
            if following is None or len(following.findall(w + "tc")) < 2:
                continue
            if len(row.findall(w + "tc")) != 1 or row.find(".//" + w + "drawing") is not None:
                continue
            if row.find(".//" + w + "tbl") is None:
                for pp in row.iter(w + "pPr"):
                    if pp.find(w + "keepNext") is None:
                        etree.SubElement(pp, w + "keepNext")
    return adjustable


def _valid_page_sequence(pages, section_fields, *, document_total=False):
    previous = None
    start = 0
    for index, pair in enumerate(pages, 1):
        if not pair:
            if previous and previous[0] < previous[1]:
                return False
            continue
        n, total = pair
        if not 0 < n <= total:
            return False
        if n == 1 and (not previous or previous[0] == previous[1]):
            start = index
        elif previous:
            if pair != (previous[0] + 1, previous[1]):
                return False
        elif n != index:
            return False
        previous = pair

    if section_fields:
        return bool(start and pages[-1] and previous[0] == previous[1])
    if not previous or previous[0] == previous[1]:
        return True
    # PAGE may restart after a cover while NUMPAGES still counts the whole document.
    return bool(document_total and start > 1 and pages[-1] and previous == (len(pages) - start + 1, len(pages)))


def _try_section_pagination(source: Path, baseline: Path, stage: Path, render) -> None:
    """Only accept a verified reflow. The stored DOCX page count can be stale."""
    from lxml import etree

    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    with zipfile.ZipFile(source) as archive:
        def xml(name):
            if archive.getinfo(name).file_size > _MAX_OOXML_XML_BYTES:
                raise ValueError("Oversized pagination metadata")
            return etree.fromstring(archive.read(name), parser)

        if "docProps/app.xml" not in archive.namelist():
            return
        expected = int(xml("docProps/app.xml").findtext(APP_NS + "Pages") or 0)
        if expected < 1:
            return
        lock = sys.__dict__.setdefault("_atlasclaw_pymupdf_rlock", threading.RLock())
        with lock, load_pymupdf().open(baseline) as pdf:
            actual = len(pdf)
        if actual < expected:
            return
        # LIMS templates often retain the page count of an empty form.
        limit = 1 if expected == 1 else max(2, (expected + 3) // 4)
        overflow = 0 < actual - expected <= limit
        headers = [xml(name) for name in archive.namelist() if re.fullmatch(r"word/(?:header|footer)\d+\.xml", name)]
        names = {name for part in headers for name in page_field_names(part)}
        if not overflow and "SECTIONPAGES" not in names:
            return
        body = xml("word/document.xml").find(WORD_NS + "body")
        running = _running_content(body, headers)
        pages, text, images = _pagination_signature(baseline, running)
        fix_section = pages[-1] and pages[-1][0] != pages[-1][1]
        if not overflow and not fix_section:
            return

        # Try a small reduction first. At most one stronger trial, only for adjustable rows.
        for scale in (.95, .75):
            if scale < .95:
                body = xml("word/document.xml").find(WORD_NS + "body")
            fields = _section_fields(body, xml) if fix_section and "word/_rels/document.xml.rels" in archive.namelist() else {}
            section_fields = bool(fields)
            if not overflow and not section_fields:
                return
            # A separate cover and a restarted section can each spill. Use the
            # single field-repair pass for modest combined drift, never a second trial.
            reflow = overflow or (section_fields and 0 < actual - expected <= min(3, expected // 2))
            target = expected if reflow else actual
            adjustable = reflow and _relax_layout(body, scale, section_fields)
            trial_doc = stage / "reflow" / "section.docx"
            trial_doc.parent.mkdir(exist_ok=True)
            fields["word/document.xml"] = body.getparent()
            with zipfile.ZipFile(trial_doc, "w", compression=zipfile.ZIP_DEFLATED) as out:
                for entry in archive.infolist():
                    if entry.filename in fields:
                        out.writestr(entry.filename, etree.tostring(fields[entry.filename], encoding="UTF-8", xml_declaration=True))
                    else:
                        with archive.open(entry) as src, out.open(entry.filename, "w") as dst:
                            shutil.copyfileobj(src, dst, length=65536)
            with tempfile.TemporaryDirectory(prefix=".lo-reflow-", dir=baseline.parent) as trial:
                candidate, _ = render(trial_doc, Path(trial) / "section.pdf")
                if not candidate:
                    return
                new_pages, new_text, new_images = _pagination_signature(candidate, running)
                if len(new_pages) == target and text == new_text and images == new_images:
                    if any(pages) and (not any(new_pages) or (all(pages) and not all(new_pages))):
                        return
                    if _valid_page_sequence(new_pages, section_fields, document_total="NUMPAGES" in names):
                        _replace_with_retry(candidate, baseline)
                    return
                if len(new_pages) <= target or not adjustable:
                    return


def convert_office(path: Path, outdir: Path, target: str) -> tuple[Path | None, str]:
    """Convert with LibreOffice (plus OOXML fast-path and xlrd fallback). Returns (output, note)."""
    outdir.mkdir(parents=True, exist_ok=True)
    target_base = target.split(":")[0].lower()
    suffix = "." + target_base
    output = outdir / (path.stem + suffix)

    # Fast-path when `.doc`/`.wps` or `.xls`/`.et` already holds an OOXML `.docx`/`.xlsx` container.
    if target_base == "docx" and is_ooxml_package(path, "word/"):
        if path.resolve() != output.resolve():
            shutil.copy2(path, output)
        return output, ""
    if target_base == "xlsx" and is_ooxml_package(path, "xl/"):
        if path.resolve() != output.resolve():
            shutil.copy2(path, output)
        return output, ""

    exe = find_soffice()
    if not exe:
        if target_base == "xlsx" and path.suffix.lower() in {".xls", ".et"}:
            return _convert_xls_to_xlsx_fallback(path, output)
        return None, "LibreOffice (soffice) not found; conversion skipped"

    _sweep_stale_lo_temp_dirs()

    def _run_soffice(src_input: Path, output: Path) -> tuple[Path | None, str]:
        outdir = output.parent
        profile = tempfile.mkdtemp(prefix="lo-profile-")
        try:
            # Configure temporary LibreOffice profile to default CJK runs to Simplified Chinese (zh-CN)
            # so runs lacking explicit East Asian font tags do not split Common vs Simplified Han glyphs
            # across PMingLiU (zh-TW) and SimSun (zh-CN) in the exported PDF text stream on Windows.
            user_cfg_dir = Path(profile) / "user"
            user_cfg_dir.mkdir(parents=True, exist_ok=True)
            (user_cfg_dir / "registrymodifications.xcu").write_text(
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
                'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
                'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                '<item oor:path="/org.openoffice.Office.Linguistic/General">'
                '<prop oor:name="DefaultLocale_CJK" oor:op="fuse"><value>zh-CN</value></prop></item>'
                '<item oor:path="/org.openoffice.Setup/L10N">'
                '<prop oor:name="ooLocale" oor:op="fuse"><value>zh-CN</value></prop></item>'
                '</oor:items>',
                encoding="utf-8",
            )
            cmd = [
                exe,
                f"-env:UserInstallation={Path(profile).as_uri()}",
                "--headless",
                "--norestore",
                "--nolockcheck",
                "--nofirststartwizard",
                "--convert-to",
                target,
                "--outdir",
                str(outdir),
                str(src_input),
            ]
            produced = outdir / (src_input.stem + suffix)
            if produced.exists():
                produced.unlink()
            if output.exists() and output != produced:
                output.unlink()
            env = {
                **os.environ,
                "SAL_DISABLE_OPENCL": "1",
                "SAL_DISABLE_SKIA": "1",
                "OPENBLAS_NUM_THREADS": "1",
                "OMP_NUM_THREADS": "1",
            }
            run_kwargs: dict = {"check": False, "capture_output": True, "env": env}
            timeout_val: int | None = None
            raw_timeout = os.environ.get("ATLASCLAW_SOFFICE_TIMEOUT_SECONDS", "").strip()
            if raw_timeout and raw_timeout != "0":
                try:
                    timeout_val = max(10, int(raw_timeout))
                    run_kwargs["timeout"] = timeout_val
                except ValueError:
                    timeout_val = None
            effective_popen_timeout: int | None = (
                None if raw_timeout == "0" else (timeout_val if timeout_val is not None else 300)
            )
            try:
                if effective_popen_timeout is not None and subprocess.run is _ORIG_SUBPROCESS_RUN:
                    popen_proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        env=env,
                    )
                    try:
                        out_bytes, err_bytes = popen_proc.communicate(timeout=effective_popen_timeout)
                    except subprocess.TimeoutExpired:
                        _kill_soffice_process_tree(popen_proc)
                        return None, "LibreOffice conversion timed out"
                    proc = subprocess.CompletedProcess(
                        cmd, popen_proc.returncode or 0, out_bytes, err_bytes,
                    )
                else:
                    proc = subprocess.run(cmd, **run_kwargs)
            except subprocess.TimeoutExpired:
                return None, "LibreOffice conversion timed out"
            except OSError as exc:
                return None, f"LibreOffice conversion failed: {exc}"
            if proc.returncode != 0 or not produced.exists():
                detail = (proc.stderr or proc.stdout or b"").decode("utf-8", errors="replace")[:300]
                return None, f"LibreOffice conversion failed: {detail}"
            if produced.resolve() != output.resolve():
                _replace_with_retry(produced, output)
            return output, ""
        finally:
            _rmtree_with_retry(profile)

    stage_dir = tempfile.mkdtemp(prefix="lo-stage-")
    try:
        effective_input = _prepare_docx_for_libreoffice(path, Path(stage_dir))
        converted, note = _run_soffice(effective_input, output)
        if converted is not None and target_base == "pdf" and path.suffix.lower() in {".docx", ".doc", ".wps"}:
            try:
                if is_ooxml_package(effective_input, "word/"):
                    _try_section_pagination(effective_input, converted, Path(stage_dir), _run_soffice)
            except Exception as exc:
                print(f"LibreOffice pagination check skipped ({type(exc).__name__})", file=sys.stderr)
        if converted is not None:
            return converted, note

        # Retry OLE2 `.wps` / `.et` once with `.doc` / `.xls` extension in case a minimal
        # LibreOffice installation lacks explicit `.wps`/`.et` suffix registration.
        ext = path.suffix.lower()
        try:
            with path.open("rb") as fh:
                is_ole2 = fh.read(8) == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
        except OSError:
            is_ole2 = False
        if is_ole2 and ext in {".wps", ".et"}:
            alias_ext = ".doc" if ext == ".wps" else ".xls"
            alias_input = Path(stage_dir) / f"{path.stem}{alias_ext}"
            shutil.copy2(path, alias_input)
            converted, alias_note = _run_soffice(alias_input, output)
            if converted is not None:
                return converted, alias_note
            note = alias_note or note

        # Fallback for `.xls`/`.et` -> `.xlsx` when LibreOffice Calc module is not installed.
        if target_base == "xlsx" and ext in {".xls", ".et"}:
            fb_out, fb_note = _convert_xls_to_xlsx_fallback(path, output)
            if fb_out is not None:
                return fb_out, fb_note
            note = f"{note}; {fb_note}"

        return None, note
    finally:
        _rmtree_with_retry(stage_dir)


def _convert_word_to_docx_with_com(source: Path, target: Path) -> Path | None:
    """Fallback conversion to `.docx` via local Microsoft Word COM on Windows when LibreOffice is absent."""
    try:
        import win32com.client  # type: ignore
    except ImportError:
        return None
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
            FileName=str(source),
            ConfirmConversions=False,
            ReadOnly=True,
            AddToRecentFiles=False,
            Visible=False,
        )
        document.SaveAs2(str(target), FileFormat=16)  # wdFormatXMLDocument (.docx)
    except Exception:  # noqa: BLE001
        return None
    finally:
        if document is not None:
            try:
                document.Close(False)
            except Exception:  # noqa: BLE001
                pass
        if word is not None:
            try:
                word.Quit()
            except Exception:  # noqa: BLE001
                pass
        if pythoncom_mod is not None:
            try:
                pythoncom_mod.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass
    return target if target.is_file() else None


def ensure_docx_file(path: Path, outdir: Path) -> Path:
    """Return a readable `.docx` file for `.docx` / `.doc` / `.wps` inputs, converting if needed."""
    path = Path(path).resolve()
    if is_ooxml_package(path, "word/"):
        if path.suffix.lower() == ".docx":
            return path
        outdir.mkdir(parents=True, exist_ok=True)
        staged = outdir / f"{path.stem}.docx"
        if staged.resolve() != path:
            shutil.copy2(path, staged)
        return staged
    enc_hint = detect_encrypted_office_hint(path)
    if enc_hint:
        raise ValueError(enc_hint)
    converted, note = convert_office(path, outdir, "docx")
    if converted is not None and is_ooxml_package(converted, "word/"):
        return converted
    com_target = outdir / f"{path.stem}.docx"
    com_out = _convert_word_to_docx_with_com(path, com_target)
    if com_out is not None and is_ooxml_package(com_out, "word/"):
        return com_out
    raise ValueError(
        f"无法解析文档「{path.name}」（可能受密码或 WPS 权限加密保护，或文件格式已损坏），"
        f"请在 Word/WPS 中另存为未加密的 .docx 或 .pdf 后重新上传。({note})"
    )


def ensure_xlsx_file(path: Path, outdir: Path) -> Path:
    """Return a readable `.xlsx`/`.xlsm` file for `.xlsx`/`.xlsm`/`.xls`/`.et` inputs, converting if needed."""
    path = Path(path).resolve()
    if is_ooxml_package(path, "xl/"):
        if path.suffix.lower() in {".xlsx", ".xlsm"}:
            return path
        outdir.mkdir(parents=True, exist_ok=True)
        staged = outdir / f"{path.stem}.xlsx"
        if staged.resolve() != path:
            shutil.copy2(path, staged)
        return staged
    enc_hint = detect_encrypted_office_hint(path)
    if enc_hint:
        raise ValueError(enc_hint)
    converted, note = convert_office(path, outdir, "xlsx")
    if converted is not None and is_ooxml_package(converted, "xl/"):
        return converted
    raise ValueError(
        f"无法解析表格「{path.name}」（可能受密码或 WPS 权限加密保护，或文件格式已损坏），"
        f"请在 Excel/WPS 中另存为未加密的 .xlsx 后重新上传。({note})"
    )


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #
def load_pymupdf():
    try:
        import pymupdf  # type: ignore

        return pymupdf
    except ImportError:
        try:
            import fitz  # type: ignore

            return fitz
        except ImportError as exc:
            raise SystemExit(
                "PyMuPDF is required for PDF extraction. Install with: pip install pymupdf"
            ) from exc


def extract_pdf(
    path: Path,
    outdir: Path,
    *,
    dpi: int = 150,
    render: bool = True,
    max_pages: int | None = None,
    extract_tables: bool = True,
    text_filename: str = "document.md",
    page_dir_name: str = "pages",
    lines_filename: str = "lines.md",
) -> dict[str, Any]:
    import sys as _sys
    import threading as _threading
    lock: _threading.RLock = _sys.__dict__.setdefault("_atlasclaw_pymupdf_rlock", _threading.RLock())
    with lock:
        return _extract_pdf_unlocked(
            path,
            outdir,
            dpi=dpi,
            render=render,
            max_pages=max_pages,
            extract_tables=extract_tables,
            text_filename=text_filename,
            page_dir_name=page_dir_name,
            lines_filename=lines_filename,
        )


def _extract_pdf_unlocked(
    path: Path,
    outdir: Path,
    *,
    dpi: int = 150,
    render: bool = True,
    max_pages: int | None = None,
    extract_tables: bool = True,
    text_filename: str = "document.md",
    page_dir_name: str = "pages",
    lines_filename: str = "lines.md",
) -> dict[str, Any]:
    pymupdf = load_pymupdf()
    doc = pymupdf.open(str(path))
    page_dir = outdir / page_dir_name
    if render:
        page_dir.mkdir(parents=True, exist_ok=True)

    pages: list[dict[str, Any]] = []
    md_lines: list[str] = [f"# PDF: {path.name}", ""]
    table_lines: list[str] = [f"# Tables: {path.name}", ""]
    index_lines: list[str] = [
        f"# Line index: {path.name}",
        "",
        "> L001 = first text line on the page, counted from top to bottom in reading order.",
        "",
    ]

    limit = len(doc) if max_pages is None else min(len(doc), max_pages)
    for index in range(limit):
        page = doc[index]
        text = page.get_text("text", sort=True) or ""
        stripped = text.strip()
        image_count = len(page.get_images(full=True))
        pages.append(
            {
                "page": index + 1,
                "chars": len(stripped),
                "text_layer": len(stripped) >= 20,
                "images": image_count,
            }
        )
        md_lines.append(f"## Page {index + 1}")
        md_lines.append("")
        md_lines.append(stripped if stripped else "<!-- NO TEXT LAYER: inspect page image or OCR -->")
        md_lines.append("")

        page_text_lines = [line for line in stripped.splitlines() if line.strip()]
        index_lines.append(f"## Page {index + 1}")
        if page_text_lines:
            for line_no, line in enumerate(page_text_lines, start=1):
                index_lines.append(f"L{line_no:03d} | {line}")
        else:
            index_lines.append("<!-- no text layer: cite the page image region -->")
        index_lines.append("")

        if render:
            pixmap = page.get_pixmap(dpi=dpi)
            pixmap.save(str(page_dir / f"page-{index + 1:03d}.png"))

        if extract_tables and len(stripped) >= 20:
            try:
                try:
                    found = page.find_tables(use_layout=False)
                except TypeError:
                    found = page.find_tables()
            except Exception:
                found = None
            if found is not None:
                for table_index, table in enumerate(found.tables, start=1):
                    try:
                        rows = table.extract()
                    except Exception:
                        continue
                    if not rows:
                        continue
                    table_lines.append(f"## Page {index + 1} - Table {table_index}")
                    table_lines.append("")
                    table_lines.append(md_table(rows))
                    table_lines.append("")

    page_count = doc.page_count
    metadata = {
        str(key): (None if value is None else str(value))
        for key, value in (doc.metadata or {}).items()
    }
    doc.close()

    write_text(outdir / text_filename, "\n".join(md_lines))
    write_text(outdir / lines_filename, "\n".join(index_lines))
    if extract_tables:
        write_text(outdir / "tables.md", "\n".join(table_lines))

    empty_pages = [p["page"] for p in pages if not p["text_layer"]]
    return {
        "source": str(path.resolve()),
        "type": "pdf",
        "sha256": sha256_file(path),
        "size": path.stat().st_size,
        "page_count": page_count,
        "pages_extracted": limit,
        "pages": pages,
        "has_text_layer": not empty_pages,
        "empty_text_pages": empty_pages,
        "metadata": metadata,
        "render_dpi": dpi if render else None,
        "text_file": text_filename,
        "lines_file": lines_filename,
        "line_numbering": "page visual text lines, 1-based (L001 = first text line on the page)",
        "tables_file": "tables.md" if extract_tables else None,
    }


# --------------------------------------------------------------------------- #
# DOCX
# --------------------------------------------------------------------------- #
def docx_relationships(archive: zipfile.ZipFile) -> dict[str, str]:
    if "word/_rels/document.xml.rels" not in archive.namelist():
        return {}
    try:
        root = ET.fromstring(archive.read("word/_rels/document.xml.rels"))
    except ET.ParseError:
        return {}
    return {
        rel.get("Id", ""): rel.get("Target", "")
        for rel in root.findall(REL_NS + "Relationship")
        if rel.get("Id")
    }


def docx_part_name(target: str) -> str:
    """Normalize an OPC relationship target to a package part name."""
    target = target.lstrip("/")
    return target if target.startswith("word/") else f"word/{target}"


def docx_referenced_parts(root: ET.Element, relationships: dict[str, str]) -> set[str]:
    referenced: set[str] = set()
    for node in root.iter():
        rel_id = None
        if node.tag in (WORD_NS + "headerReference", WORD_NS + "footerReference"):
            rel_id = node.get(REL_ATTR_NS + "id")
        elif node.tag == DRAWING_NS + "blip":
            rel_id = node.get(REL_ATTR_NS + "embed")
        elif node.tag == VML_NS + "imagedata":
            rel_id = node.get(REL_ATTR_NS + "id")
        target = relationships.get(rel_id or "")
        if target:
            referenced.add(docx_part_name(target))
    return referenced


def docx_image_names(element: ET.Element, relationships: dict[str, str]) -> list[str]:
    names: list[str] = []
    for node in element.iter():
        rel_id = None
        if node.tag == DRAWING_NS + "blip":
            rel_id = node.get(REL_ATTR_NS + "embed")
        elif node.tag == VML_NS + "imagedata":
            rel_id = node.get(REL_ATTR_NS + "id")
        if rel_id:
            target = relationships.get(rel_id, rel_id)
            names.append(Path(target).name)
    return names


def docx_paragraph_text(paragraph: ET.Element, relationships: dict[str, str] | None = None) -> str:
    parts: list[str] = []
    for node in paragraph.iter():
        if node.tag == WORD_NS + "t" and node.text:
            parts.append(node.text)
        elif node.tag == WORD_NS + "tab":
            parts.append("\t")
        elif node.tag in (WORD_NS + "br", WORD_NS + "cr"):
            parts.append("\n")
    text = "".join(parts)
    images = docx_image_names(paragraph, relationships or {})
    if images:
        text = f"{text} {' '.join(f'[图片: {name}]' for name in images)}".strip()
    return text


def docx_cell_text(cell: ET.Element, relationships: dict[str, str]) -> str:
    texts = [docx_paragraph_text(p, relationships).strip() for p in cell.findall(WORD_NS + "p")]
    return "<br>".join(t for t in texts if t)


def docx_table_rows(table: ET.Element, relationships: dict[str, str]) -> list[list[str]]:
    rows: list[list[str]] = []
    for row in table.findall(WORD_NS + "tr"):
        rows.append([docx_cell_text(cell, relationships) for cell in row.findall(WORD_NS + "tc")])
    return rows


def docx_part_text(xml_bytes: bytes) -> str:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return ""
    return "\n".join(
        text for text in (docx_paragraph_text(p).strip() for p in root.iter(WORD_NS + "p")) if text
    )


def docx_block_elements(container: ET.Element):
    """Yield body-level paragraphs/tables, looking through content controls."""
    for child in container:
        if child.tag in (WORD_NS + "p", WORD_NS + "tbl"):
            yield child
        elif child.tag in (WORD_NS + "sdt", WORD_NS + "sdtContent", WORD_NS + "customXml"):
            yield from docx_block_elements(child)


def extract_docx(
    path: Path,
    outdir: Path,
    *,
    dpi: int = 150,
    render: bool = True,
    max_pages: int | None = None,
    convert: bool = True,
) -> dict[str, Any]:
    outdir.mkdir(parents=True, exist_ok=True)
    media_dir = outdir / "media"
    media_dir.mkdir(exist_ok=True)

    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if "word/document.xml" not in names:
            raise SystemExit(f"Not a valid DOCX (missing word/document.xml): {path}")
        root = ET.fromstring(archive.read("word/document.xml"))
        body = root.find(WORD_NS + "body")
        relationships = docx_relationships(archive)
        referenced_parts = docx_referenced_parts(root, relationships)

        blocks: list[str] = [f"# DOCX: {path.name}", ""]
        line_index: list[str] = [
            f"# Line index: {path.name}",
            "",
            "> DOCX has no fixed visual line numbers. P### = paragraph index; T##-R## = table row.",
            "> Convert to PDF (pdf_lines.md) for page visual line numbers.",
            "",
        ]
        paragraph_count = 0
        table_count = 0
        if body is not None:
            for child in docx_block_elements(body):
                if child.tag == WORD_NS + "p":
                    text = docx_paragraph_text(child, relationships).strip()
                    if text:
                        blocks.append(text)
                        paragraph_count += 1
                        line_index.append(f"P{paragraph_count:03d} | {text}")
                elif child.tag == WORD_NS + "tbl":
                    rows = docx_table_rows(child, relationships)
                    if rows:
                        blocks.append(md_table(rows))
                        blocks.append("")
                        table_count += 1
                        for row_no, row in enumerate(rows, start=1):
                            cells = " | ".join(md_escape(cell) for cell in row)
                            line_index.append(f"T{table_count:02d}-R{row_no:02d} | {cells}")

        headers = []
        footers = []
        for name in names:
            if re.fullmatch(r"word/header\d*\.xml", name):
                headers.append(
                    {
                        "part": name,
                        "text": docx_part_text(archive.read(name)),
                        "referenced": name in referenced_parts,
                    }
                )
            elif re.fullmatch(r"word/footer\d*\.xml", name):
                footers.append(
                    {
                        "part": name,
                        "text": docx_part_text(archive.read(name)),
                        "referenced": name in referenced_parts,
                    }
                )

        media_files = []
        for name in names:
            if name.startswith("word/media/"):
                target = media_dir / Path(name).name
                with archive.open(name) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                media_files.append(
                    {
                        "part": name,
                        "saved_as": str(target.relative_to(outdir)),
                        "referenced": name in referenced_parts,
                    }
                )

        notes = []
        for name in ("word/footnotes.xml", "word/endnotes.xml"):
            if name in names:
                text = docx_part_text(archive.read(name))
                if text:
                    notes.append({"part": name, "text": text})

        orphaned_parts = [
            entry["part"]
            for entry in [*headers, *footers, *media_files]
            if not entry["referenced"]
        ]

        declared_pages = None
        if "docProps/app.xml" in names:
            try:
                app = ET.fromstring(archive.read("docProps/app.xml"))
                pages_node = app.find(APP_NS + "Pages")
                if pages_node is not None and pages_node.text and pages_node.text.isdigit():
                    declared_pages = int(pages_node.text)
            except ET.ParseError:
                pass

    write_text(outdir / "document.md", "\n".join(blocks))
    write_text(outdir / "lines.md", "\n".join(line_index))

    manifest: dict[str, Any] = {
        "source": str(path.resolve()),
        "type": "docx",
        "sha256": sha256_file(path),
        "size": path.stat().st_size,
        "declared_page_count": declared_pages,
        "page_count": declared_pages,
        "page_count_source": "docProps/app.xml" if declared_pages else "unknown",
        "converted_pdf": None,
        "conversion_note": "",
        "lines_file": "lines.md",
        "line_numbering": "P### paragraph / T##-R## table row; pdf_lines.md for visual lines after conversion",
        "docx": {
            "paragraphs": paragraph_count,
            "tables": table_count,
            "headers": headers,
            "footers": footers,
            "notes": notes,
            "media": media_files,
            "orphaned_parts": orphaned_parts,
        },
    }

    if convert:
        pdf_path, note = convert_office(path, outdir, "pdf")
        manifest["conversion_note"] = note
        if pdf_path is not None:
            manifest["converted_pdf"] = pdf_path.name
            pdf_manifest = extract_pdf(
                pdf_path,
                outdir,
                dpi=dpi,
                render=render,
                max_pages=max_pages,
                text_filename="pdf_pages.md",
                lines_filename="pdf_lines.md",
            )
            manifest["pdf_pages"] = {
                "page_count": pdf_manifest["page_count"],
                "has_text_layer": pdf_manifest["has_text_layer"],
                "empty_text_pages": pdf_manifest["empty_text_pages"],
                "pages": pdf_manifest["pages"],
                "lines_file": "pdf_lines.md",
            }
            manifest["page_count"] = pdf_manifest["page_count"]
            manifest["page_count_source"] = "libreoffice"
    elif not find_soffice():
        manifest["conversion_note"] = "conversion disabled (--no-convert)"

    return manifest


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def process_file(
    path: Path,
    out_root: Path,
    *,
    dpi: int,
    render: bool,
    max_pages: int | None,
    convert: bool,
) -> dict[str, Any]:
    if not path.exists():
        raise SystemExit(f"File not found: {path}")
    if path.suffix.lower() not in {".pdf", ".docx", ".doc", ".wps"}:
        raise SystemExit(f"Unsupported file type: {path.suffix} (expected .pdf/.docx/.doc/.wps)")

    file_out = choose_output_dir(out_root, path)
    file_out.mkdir(parents=True, exist_ok=True)
    reset_generated(file_out)

    if path.suffix.lower() in {".doc", ".wps"}:
        try:
            converted = ensure_docx_file(path, file_out)
        except ValueError as exc:
            raise SystemExit(
                f"Legacy {path.suffix} must be converted to .docx first. {exc}\n"
                f"Try: soffice --headless --convert-to docx \"{path}\""
            ) from exc
        manifest = extract_docx(
            converted, file_out, dpi=dpi, render=render, max_pages=max_pages, convert=convert
        )
        manifest["converted_from"] = str(path.resolve())
        manifest["converted_docx"] = str(converted.resolve())
        manifest["converted_docx_sha256"] = manifest["sha256"]
        manifest["source"] = str(path.resolve())
        manifest["sha256"] = sha256_file(path)
        manifest["size"] = path.stat().st_size
        manifest["original_sha256"] = manifest["sha256"]
    elif path.suffix.lower() == ".pdf":
        manifest = extract_pdf(
            path, file_out, dpi=dpi, render=render, max_pages=max_pages
        )
    else:
        manifest = extract_docx(
            path, file_out, dpi=dpi, render=render, max_pages=max_pages, convert=convert
        )

    manifest["output_dir"] = str(file_out.resolve())
    write_text(file_out / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="Extract PDF/DOCX text, tables and page images for test-report auditing."
    )
    parser.add_argument("files", nargs="+", help="PDF/DOCX files to extract")
    parser.add_argument("--out", default=".audit", help="Output root directory (default: .audit)")
    parser.add_argument("--dpi", type=int, default=150, help="Page render DPI (default: 150)")
    parser.add_argument("--no-images", action="store_true", help="Do not render page images")
    parser.add_argument("--no-tables", action="store_true", help="Skip PDF table detection")
    parser.add_argument("--no-convert", action="store_true", help="Do not convert DOCX to PDF")
    parser.add_argument("--max-pages", type=int, default=None, help="Limit pages (debug only)")
    args = parser.parse_args()

    out_root = Path(args.out)
    render = not args.no_images

    for raw in args.files:
        path = Path(raw)
        try:
            manifest = process_file(
                path,
                out_root,
                dpi=args.dpi,
                render=render,
                max_pages=args.max_pages,
                convert=not args.no_convert,
            )
        except SystemExit:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            print(f"[ERROR] {path}: {exc}", file=sys.stderr)
            continue

        page_count = manifest.get("page_count")
        empty = manifest.get("empty_text_pages") or (manifest.get("pdf_pages") or {}).get(
            "empty_text_pages", []
        )
        print(f"[OK] {path.name}")
        print(f"     type={manifest['type']} pages={page_count} out={manifest['output_dir']}")
        if empty:
            print(f"     pages without text layer: {empty} -> inspect page images or OCR")
        if manifest.get("conversion_note"):
            print(f"     note: {manifest['conversion_note']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
