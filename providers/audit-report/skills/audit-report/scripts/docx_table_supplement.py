"""Recover verifiable text omitted by a PDF renderer from desensitized floating tables."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unicodedata
from collections import Counter
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pymupdf
from lxml import etree

_PYMUPDF_LOCK: threading.RLock = sys.__dict__.setdefault("_atlasclaw_pymupdf_rlock", threading.RLock())

SUPPLEMENT_FILENAME = "docx-table-supplement.txt"
SUPPLEMENT_MAX_BYTES = 65536
SUPPLEMENT_RENDER_TIMEOUT_SECONDS = 300
_ORIG_SUBPROCESS_RUN = subprocess.run
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WORD = re.compile(r"[A-Za-z]{5,}|\d+(?:[.,]\d+)+(?:[A-Za-z%]+)?|[\u3400-\u9fff]{3,}")
_COMPARISON = re.compile(r"(?:\d+(?:\.\d+)?[a-zA-Z%]*[<>≤≥~]+)(?:[a-zA-Z]+[<>≤≥~]+)?\d+(?:\.\d+)?")
_HIDDEN = {_W + name for name in ("vanish", "webHidden", "specVanish")}
_EXCLUDED = _HIDDEN | {_W + name for name in
                      ("del", "ins", "moveFrom", "moveTo", "fldChar", "fldSimple", "instrText")}
_STYLE = {_W + name for name in ("pStyle", "rStyle", "tblStyle")}
_CHILDREN = {_W + tag: {_W + child for child in children.split()} for tag, children in {
    "tr": "trPr tblPrEx tc", "tc": "tcPr p", "p": "pPr r", "r": "rPr t",
}.items()}


def read_table_supplement(directory: Path, record: dict) -> bytes | None:
    """Read a bounded, hashed supplement from its fixed path or raise on invalid metadata."""
    if record.get("status") == "none":
        return None
    path = directory / SUPPLEMENT_FILENAME
    if record.get("status") != "complete" or record.get("file") != path.name:
        raise ValueError("Invalid prepared table supplement")
    if path.is_symlink() or not path.is_file():
        raise ValueError("Invalid prepared table supplement")
    with path.open("rb") as stream:
        data = stream.read(SUPPLEMENT_MAX_BYTES + 1)
    if len(data) > SUPPLEMENT_MAX_BYTES or hashlib.sha256(data).hexdigest() != record.get("sha256"):
        raise ValueError("Prepared table supplement content mismatch")
    return data


def _norm(s: str) -> str:
    return "".join(unicodedata.normalize("NFKC", s).split())


def _hidden_styles(styles) -> set[str]:
    """Exclude text hidden by a paragraph, character, table or inherited style."""
    definitions = {s.get(_W + "styleId"): s for s in styles.findall(_W + "style")} if styles is not None else {}
    hidden = {key for key, style in definitions.items() if any(n.tag in _HIDDEN for n in style.iter())}
    while True:
        derived = {key for key, style in definitions.items() if any(
            base.get(_W + "val") in hidden for base in style.findall(_W + "basedOn"))}
        if derived <= hidden:
            break
        hidden |= derived
    if styles is not None and (any(n.tag in _HIDDEN for node in styles.findall(_W + "docDefaults")
                                   for n in node.iter()) or any(
            key in hidden and style.get(_W + "default") in ("1", "true") for key, style in definitions.items())):
        hidden.add("*")
    return hidden


def _plain_cells(row, hidden_styles: set[str]) -> list[str]:
    """Only take literal, direct text in ordinary cells, paragraphs and runs."""
    for elem in row.iter():
        allowed = _CHILDREN.get(elem.tag)
        if (elem.tag in _EXCLUDED or (elem.tag in _STYLE and elem.get(_W + "val") in hidden_styles)
                or (isinstance(elem.tag, str) and elem.tag.endswith("PrChange"))
                or (allowed and any(child.tag not in allowed for child in elem))):
            return []
    cells = []
    for cell in row.findall(_W + "tc"):
        paragraphs = ("".join(t.text or "" for t in p.iterfind(_W + "r/" + _W + "t")) for p in cell.findall(_W + "p"))
        cells.append(" ".join(" ".join(paragraphs).split()))
    return cells if len(cells) >= 2 and all(cells) else []


def _visible_table_rows(page: pymupdf.Page) -> set[tuple[frozenset[str], ...]]:
    """Verify complete cells of a single ruled table row against painted glyphs."""
    found = set()
    # An invisible text overlay, white/transparent glyphs, or an opaque object
    # painted over text must not authorize text absent from the displayed page.
    covers = [(i, pymupdf.Rect(bounds)) for i, (kind, bounds) in enumerate(page.get_bboxlog())
              if kind in ("fill-image", "fill-path", "fill-shade")]
    glyphs = []
    for span in page.get_texttrace():
        color = span.get("color")
        rgb = (color,) if isinstance(color, (float, int)) else color
        if (span["type"] not in (0, 1) or span.get("opacity", 0) < 0.99
                or not rgb or min(rgb) > 0.9 or span.get("layer")):
            continue
        later = [r for seq, r in covers if seq > span["seqno"] and r.intersects(span["bbox"])]
        for code, _, _, bbox in span["chars"]:
            box = pymupdf.Rect(bbox)
            center = (box.tl + box.br) / 2
            if page.rect.contains(box) and not any(r.intersects(box) for r in later):
                glyphs.append((center, chr(code)))
    textpage = page.get_textpage()
    try:
        found_tables = page.find_tables(use_layout=False)
    except TypeError:
        found_tables = page.find_tables()
    for table in found_tables.tables:
        for row in table.rows:
            rects = [pymupdf.Rect(c) for c in row.cells if c]
            # Some renderers add nested border rectangles inside real cells.
            rects = sorted({tuple(r) for r in rects
                            if not any(other != r and other.contains(r) for other in rects)})
            values = []
            for bounds in rects:
                rect = pymupdf.Rect(bounds)
                # get_text(..., textpage=...) ignores clip; use the TextPage textbox for native order.
                spatial = _norm(page.get_text("text", clip=rect, sort=True))
                native = _norm(textpage.extractTextbox(rect))
                painted = Counter(_norm("".join(ch for center, ch in glyphs if rect.contains(center))))
                texts = {s for s in (spatial, native) if s and Counter(s) == painted}
                if not texts:
                    break
                values.append(texts)
            else:
                if len(values) >= 2:
                    # Preserve the column combination, including independently wrapped bilingual cells.
                    found.add(tuple(frozenset(v) for v in values))
    return found


def _matches(cells: list[str], rows: set) -> bool:
    expected = [_norm(c) for c in cells]
    return any(len(row) == len(expected) and all(c in choices for c, choices in zip(expected, row))
               for row in rows)


def has_floating_tables(source: Path) -> bool:
    """Check the source structure without reading any source cell values."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    with ZipFile(source) as package:
        xml = etree.fromstring(package.read("word/document.xml"), parser)
    return xml.find(f"{_W}body/{_W}tbl/{_W}tblPr/{_W}tblpPr") is not None


def write_table_supplement(sanitized: Path, audit_pdf: Path, output_dir: Path) -> dict:
    """Write a hashed local supplement only for missing cells confirmed by an independent render."""
    with _PYMUPDF_LOCK:
        return _write_table_supplement_unlocked(sanitized, audit_pdf, output_dir)


def _write_table_supplement_unlocked(sanitized: Path, audit_pdf: Path, output_dir: Path) -> dict:
    from extract_report import find_soffice

    try:
        with ZipFile(sanitized) as package:
            parser = etree.XMLParser(resolve_entities=False, no_network=True)
            xml = etree.fromstring(package.read("word/document.xml"), parser)
            styles = (etree.fromstring(package.read("word/styles.xml"), parser)
                      if "word/styles.xml" in package.namelist() else None)
        if xml.getroottree().docinfo.doctype:
            return {"status": "unavailable", "reason": "nonstandard_document_xml"}
        tables = xml.findall(_W + "body/" + _W + "tbl")
        floating = {i: table for i, table in enumerate(tables, 1)
                    if table.find(_W + "tblPr/" + _W + "tblpPr") is not None}
        if not floating:
            return {"status": "none"}
        hidden = _hidden_styles(styles)
        if "*" in hidden:
            return {"status": "unavailable", "reason": "hidden_default_style"}
        # A complex field can start outside a table and end in a later row.
        field_depth = 0
        field_rows = set()
        for element in xml.iter():
            if element.tag == _W + "fldChar":
                kind = element.get(_W + "fldCharType")
                field_depth = max(0, field_depth + (kind == "begin") - (kind == "end"))
            elif element.tag == _W + "tr" and field_depth:
                field_rows.add(element)
        with pymupdf.open(audit_pdf) as doc:
            primary = "\n".join(_norm(p.get_text(sort=sort)) for p in doc for sort in (False, True))
        candidates = {}
        headers = {}
        for tid, table in floating.items():
            if any(s.get(_W + "val") in hidden for s in table.iterfind(_W + "tblPr/" + _W + "tblStyle")):
                continue
            for rid, row in enumerate(table.findall(_W + "tr"), 1):
                cells = [] if row in field_rows else _plain_cells(row, hidden)
                if not cells:
                    continue
                headers.setdefault((tid, len(cells)), (rid, cells))
                tokens = {w for cell in cells for w in _WORD.findall(unicodedata.normalize("NFKC", cell))}
                tokens.update(w for cell in cells for w in _COMPARISON.findall(_norm(cell)))
                missing = {w for w in tokens if w not in primary}
                if missing:
                    candidates[tid, rid] = (cells, missing)
        if not candidates:
            return {"status": "none"}
        exe = find_soffice()
        if not exe:
            return {"status": "unavailable", "reason": "renderer_unavailable"}
        for tid in {key[0] for key in candidates}:
            for anchor in list(floating[tid].iter(_W + "tblpPr")):
                parent = anchor.getparent()
                if parent is not None:
                    parent.remove(anchor)
        stage = Path(tempfile.mkdtemp(prefix="table-check-", dir=output_dir))
        try:
            edited = stage / "inline.docx"
            new_doc_xml = etree.tostring(xml, encoding="UTF-8", xml_declaration=True, standalone=True)
            with ZipFile(sanitized) as original, ZipFile(edited, "w", compression=ZIP_STORED) as retry:
                for member in original.infolist():
                    if member.filename == "word/document.xml":
                        retry.writestr(member.filename, new_doc_xml, compress_type=ZIP_STORED)
                    else:
                        with original.open(member) as src_f, retry.open(member.filename, "w") as dst_f:
                            shutil.copyfileobj(src_f, dst_f, length=65536)
            cmd = [
                exe,
                "-env:UserInstallation=" + (stage / "profile").as_uri(),
                "--headless",
                "--norestore",
                "--nolockcheck",
                "--nofirststartwizard",
                "--convert-to",
                "pdf",
                "--outdir",
                str(stage),
                str(edited),
            ]
            env = {**os.environ, "SAL_DISABLE_OPENCL": "1", "SAL_DISABLE_SKIA": "1"}
            if os.name == "nt" and subprocess.run is _ORIG_SUBPROCESS_RUN:
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
                try:
                    rc = proc.wait(timeout=SUPPLEMENT_RENDER_TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:
                    sys_root = (os.environ.get("SystemRoot") or os.environ.get("WINDIR") or "").strip()
                    tk_exe = str(Path(sys_root) / "System32" / "taskkill.exe") if sys_root and (Path(sys_root) / "System32" / "taskkill.exe").is_file() else "taskkill"
                    subprocess.call(
                        [tk_exe, "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    raise
                if rc != 0:
                    raise subprocess.CalledProcessError(rc, cmd)
            else:
                subprocess.run(
                    cmd,
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=SUPPLEMENT_RENDER_TIMEOUT_SECONDS,
                )
            accepted = set()
            painted_rows = set()
            with pymupdf.open(stage / "inline.pdf") as proof:
                for page in proof:
                    text = _norm(page.get_text()) + "\n" + _norm(page.get_text(sort=True))
                    relevant = [key for key, (_, missing) in candidates.items() if all(w in text for w in missing)]
                    if relevant:
                        rows = _visible_table_rows(page)
                        painted_rows.update(rows)
                        accepted.update(key for key in relevant if _matches(candidates[key][0], rows))
            if not accepted:
                return {"status": "unavailable", "reason": "no_verified_rows"}
            lines = []
            included_headers = set()
            size = count = 0
            for tid, rid in sorted(accepted):
                cells = candidates[tid, rid][0]
                header_id, header = headers[tid, len(cells)]
                batch = []
                if (tid, header_id) not in included_headers and header_id < rid and _matches(header, painted_rows):
                    batch.append(f"表 T{tid:02d} | 列参考 行 {header_id} | " + " | ".join(header))
                    included_headers.add((tid, header_id))
                batch.append(f"表 T{tid:02d} | 行 {rid} | " + " | ".join(cells))
                extra = sum(len((s + "\n").encode("utf-8")) for s in batch)
                if size + extra > SUPPLEMENT_MAX_BYTES:
                    break
                lines.extend(batch)
                size += extra
                count += 1
            if not count:
                return {"status": "unavailable", "reason": "verified_rows_exceed_budget"}
            blob = ("\n".join(lines) + "\n").encode("utf-8")
            staged = stage / SUPPLEMENT_FILENAME
            staged.write_bytes(blob)
            staged.replace(output_dir / SUPPLEMENT_FILENAME)
            return {"status": "complete", "file": SUPPLEMENT_FILENAME,
                    "sha256": hashlib.sha256(blob).hexdigest(), "row_count": count,
                    "truncated": count < len(accepted)}
        finally:
            import time as _time
            for _attempt in range(5):
                try:
                    if stage.exists():
                        shutil.rmtree(stage)
                    break
                except OSError:
                    if _attempt == 4:
                        shutil.rmtree(stage, ignore_errors=True)
                    else:
                        _time.sleep(0.08 * (_attempt + 1))
    except Exception as exc:
        # Side evidence is optional. Never publish raw exception text or an unverified Word value.
        return {"status": "unavailable", "reason": type(exc).__name__}
