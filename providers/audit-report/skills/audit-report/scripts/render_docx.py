#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render a publication-gated audit Markdown report as an editable DOCX."""

from __future__ import annotations

import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from finding_ids import FINDING_ID_PATTERN
from report_presentation import prepare_publication_markdown

STYLE_PATH = SCRIPT_DIR.parent / "references" / "report" / "docx-style.json"
IMAGE_RE = re.compile(r"^!\[(.*?)\]\((.+?)\)$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
FIELD_RE = re.compile(r"^\s*(?:[-*+]\s+)?\*\*(.+?)\*\*[：:]\s*(.*)$")
FINDING_RE = re.compile(rf"^###\s+({FINDING_ID_PATTERN})\b")
FINDING_ID_RE = re.compile(rf"`?({FINDING_ID_PATTERN})`?")


def _style() -> dict[str, Any]:
    """Load external DOCX style settings and field labels."""
    return json.loads(STYLE_PATH.read_text(encoding="utf-8"))


def _safe_image(path_text: str, report_dir: Path) -> Path | None:
    """Resolve evidence images only from the report's evidence directory."""
    candidate = Path(path_text)
    if candidate.is_absolute() or candidate.parts[:1] != ("evidence",) or len(candidate.parts) != 2:
        return None
    root = (report_dir / "evidence").resolve()
    resolved = (report_dir / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return None
    return resolved if resolved.is_file() and resolved.suffix.lower() == ".png" else None


def _set_cell_shading(cell, color: str) -> None:
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), color)
    cell._tc.get_or_add_tcPr().append(shading)


def _set_cell_margins(cell, twips: int) -> None:
    margins = OxmlElement("w:tcMar")
    for edge in ("top", "start", "bottom", "end"):
        item = OxmlElement(f"w:{edge}")
        item.set(qn("w:w"), str(twips))
        item.set(qn("w:type"), "dxa")
        margins.append(item)
    cell._tc.get_or_add_tcPr().append(margins)


def _repeat_table_header(row) -> None:
    properties = row._tr.get_or_add_trPr()
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    properties.append(repeat)


def _no_table_borders(table) -> None:
    properties = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        item = OxmlElement(f"w:{edge}")
        item.set(qn("w:val"), "nil")
        borders.append(item)
    properties.append(borders)


def _set_run_font(run, style: dict[str, Any], *, bold: bool | None = None,
                  size_pt: float | None = None) -> None:
    run.font.name = style["font"]
    run._element.rPr.rFonts.set(qn("w:eastAsia"), style["font"])
    if size_pt is not None:
        run.font.size = Pt(size_pt)
    if bold is not None:
        run.bold = bold


def _append_inline(paragraph, text: str, style: dict[str, Any], *, size_pt: float | None = None) -> None:
    """Append simple Markdown inline emphasis and code as editable Word runs."""
    pieces = re.split(r"(\*\*.*?\*\*|`[^`]+`)", text)
    for piece in pieces:
        if not piece:
            continue
        if piece.startswith("**") and piece.endswith("**"):
            run = paragraph.add_run(piece[2:-2])
            _set_run_font(run, style, bold=True, size_pt=size_pt)
        elif piece.startswith("`") and piece.endswith("`"):
            run = paragraph.add_run(piece[1:-1])
            _set_run_font(run, style, size_pt=size_pt)
        else:
            run = paragraph.add_run(re.sub(r"<br\s*/?>", "\n", piece))
            _set_run_font(run, style, size_pt=size_pt)


def _add_field_table(document: Document, fields: list[tuple[str, str]], style: dict[str, Any],
                     available_width: float) -> None:
    if not fields:
        return
    table = document.add_table(rows=0, cols=2)
    table.style = "Table Grid"
    table.autofit = False
    label_width = min(1.35, available_width * 0.25)
    value_width = available_width - label_width
    table.columns[0].width = Inches(label_width)
    table.columns[1].width = Inches(value_width)
    for label, value in fields:
        row = table.add_row()
        row.cells[0].width = Inches(label_width)
        row.cells[1].width = Inches(value_width)
        for index, text in enumerate((label, value)):
            cell = row.cells[index]
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            _set_cell_margins(cell, style["cell_margin_twips"])
            if index == 0:
                _set_cell_shading(cell, style["label_fill"])
            paragraph = cell.paragraphs[0]
            paragraph.paragraph_format.space_after = Pt(2)
            _append_inline(paragraph, text, style)
            if index == 0:
                for run in paragraph.runs:
                    run.bold = True


def _add_markdown_table(document: Document, lines: list[str], style: dict[str, Any],
                        available_width: float) -> None:
    rows = [_table_cells(line) for line in lines]
    if len(rows) < 2:
        return
    content_rows = [rows[0], *rows[2:]]
    columns = max((len(row) for row in content_rows), default=0)
    if not columns:
        return
    table = document.add_table(rows=1, cols=columns)
    table.style = "Table Grid"
    table.autofit = True
    header = rows[0]
    widths = None
    if header == ["等级", "数量", "问题编号"]:
        widths = [0.15, 0.10, 0.75]
    elif len(header) == 4 and any("证据" in cell for cell in header):
        widths = [0.12, 0.28, 0.12, 0.48]
    elif len(header) == 3 and any("证据" in cell or "说明" in cell for cell in header):
        widths = [0.25, 0.12, 0.63]
    if widths:
        for column, fraction in enumerate(widths):
            table.columns[column].width = Inches(available_width * fraction)
    _repeat_table_header(table.rows[0])
    for row_index, cells in enumerate(content_rows):
        row = table.rows[0] if row_index == 0 else table.add_row()
        for column in range(columns):
            cell = row.cells[column]
            _set_cell_margins(cell, style["cell_margin_twips"])
            if widths:
                cell.width = Inches(available_width * widths[column])
            value = cells[column] if column < len(cells) else ""
            if row_index == 0:
                _set_cell_shading(cell, style["header_fill"])
            paragraph = cell.paragraphs[0]
            _append_inline(paragraph, value, style)
            if row_index == 0:
                for run in paragraph.runs:
                    run.bold = True


def _table_cells(line: str) -> list[str]:
    """Split Markdown table cells while preserving escaped pipe characters."""
    return [cell.replace(r"\|", "|").strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def _add_finding_summary(document: Document, lines: list[str], style: dict[str, Any],
                         report_dir: Path, available_width: float, max_height: float,
                         finding_seen: bool) -> tuple[bool, int, bool]:
    """Render wide summary rows as editable finding field tables and evidence pairs."""
    rows = [_table_cells(line) for line in lines]
    if len(rows) < 3:
        return finding_seen, 0, False
    header = rows[0]
    if "复核结果" not in header or not any(label in header for label in ("问题摘要", "问题标题")):
        return finding_seen, 0, False
    captions = json.loads((SCRIPT_DIR.parent / "references" / "report" / "evidence-publication.json").read_text(
        encoding="utf-8"))
    embedded = 0
    for cells in rows[2:]:
        if not cells or len(cells) != len(header):
            continue
        values = dict(zip(header, cells))
        identity = next(
            (match.group(1) for value in cells if (match := FINDING_ID_RE.fullmatch(value.strip()))),
            None,
        )
        if not identity:
            continue
        finding_seen = True
        title = values.get("问题摘要", values.get("问题标题", identity))
        heading = document.add_paragraph(style="Heading 3")
        _append_inline(heading, f"{identity} {title}", style, size_pt=style["h2_size_pt"])
        _add_field_table(document, [(key, value) for key, value in zip(header, cells)], style, available_width)
        evidence_root = (report_dir / "evidence").resolve()
        issue_paths = sorted(evidence_root.glob(f"{identity}-p*.png"), key=lambda item: item.name)
        if not issue_paths:
            base = evidence_root / f"{identity}.png"
            issue_paths = [base] if base.is_file() else []
        comparison_paths = sorted(evidence_root.glob(f"{identity}-compare*-p*.png"), key=lambda item: item.name)
        evidence_entries = []
        for issue in issue_paths:
            match = re.search(r"-p(\d+)\.png$", issue.name)
            if identity.startswith("F-R32-") and match and comparison_paths:
                comparison = next((item for item in comparison_paths
                                   if re.search(r"-p(\d+)\.png$", item.name)), None)
                if comparison:
                    compare_page = re.search(r"-p(\d+)\.png$", comparison.name).group(1)
                    evidence_entries.extend([
                        (f"{identity} {captions['comparison_issue_caption'].format(page=match.group(1))}", issue),
                        (f"{identity} {captions['comparison_reference_caption'].format(page=compare_page)}", comparison),
                    ])
                    comparison_paths.remove(comparison)
                    continue
            label = (style["generic_evidence_caption"].format(finding_id=identity, page=match.group(1)) if match
                     else style["finding_page_caption"].format(
                         finding_id=identity,
                         page_label=values.get("页码", style["default_page_label"]),
                     ))
            evidence_entries.append((label, issue))
        for comparison in comparison_paths:
            match = re.search(r"-p(\d+)\.png$", comparison.name)
            if match:
                evidence_entries.append((style["comparison_extra_caption"].format(
                    finding_id=identity, page=match.group(1),
                ), comparison))
        embedded += _add_evidence(document, evidence_entries, style, available_width, max_height)
    return finding_seen, embedded, True


def _add_evidence(document: Document, entries: list[tuple[str, Path]], style: dict[str, Any],
                  available_width: float, max_height: float) -> int:
    if not entries:
        return 0
    embedded = 0
    for start in range(0, len(entries), 2):
        row_entries = entries[start:start + 2]
        width_in = available_width / len(row_entries)
        table = document.add_table(rows=1, cols=len(row_entries))
        table.autofit = False
        for column in range(len(row_entries)):
            table.columns[column].width = Inches(width_in)
        _no_table_borders(table)
        row_properties = table.rows[0]._tr.get_or_add_trPr()
        row_properties.append(OxmlElement("w:cantSplit"))
        for column in range(len(row_entries)):
            cell = table.rows[0].cells[column]
            cell.width = Inches(width_in)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
            _set_cell_margins(cell, style["cell_margin_twips"])
            caption, path = row_entries[column]
            paragraph = cell.paragraphs[0]
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            paragraph.paragraph_format.keep_with_next = True
            run = paragraph.add_run()
            from docx.image.image import Image
            image = Image.from_file(str(path))
            aspect = image.width / image.height
            image_width = min(width_in, max_height * aspect)
            image_height = image_width / aspect
            run.add_picture(str(path), width=Inches(image_width), height=Inches(image_height))
            embedded += 1
            cap = cell.add_paragraph()
            cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
            cap.paragraph_format.space_after = Pt(6)
            cap.paragraph_format.keep_together = True
            cap_run = cap.add_run(caption)
            _set_run_font(cap_run, style, bold=True)
    return embedded


def _page_number(paragraph, style: dict[str, Any]) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.add_run(style["page_label"] + " ")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    paragraph._p.append(field)


def _parse_image_line(line: str, report_dir: Path) -> tuple[str, Path] | None:
    match = IMAGE_RE.match(line.strip())
    if not match:
        return None
    path = _safe_image(match.group(2), report_dir)
    if not path:
        return None
    caption = match.group(1).strip()
    finding_id = re.search(r"F-R\d{2}-\d{4}", path.name)
    page = re.search(r"-p(\d+)\.png$", path.name)
    if finding_id and finding_id.group(0) not in caption:
        caption = f"{finding_id.group(0)} {caption}".strip()
    if page and f"第 {page.group(1)} 页" not in caption and f"第{page.group(1)}页" not in caption:
        caption = f"{caption}（第 {page.group(1)} 页）".strip()
    return caption, path


def render_docx(markdown_path: str | Path, output_path: str | Path) -> Path:
    """Render gated Markdown into a validated, editable DOCX with embedded evidence.

    Args:
        markdown_path: Publication-gated Markdown containing safe evidence references.
        output_path: Destination DOCX path.

    Returns:
        The final DOCX path.

    Raises:
        ValueError: If the Markdown is empty or a referenced evidence image is unsafe.
        RuntimeError: If the generated package is structurally invalid.
    """
    source = Path(markdown_path).resolve()
    destination = Path(output_path).resolve()
    report_dir = source.parent
    markdown = prepare_publication_markdown(source.read_text(encoding="utf-8"))
    if not markdown.strip():
        raise ValueError("Cannot render an empty report")
    style = _style()
    document = Document()
    section = document.sections[0]
    section.top_margin = Inches(style["margin_top_in"])
    section.bottom_margin = Inches(style["margin_bottom_in"])
    section.left_margin = Inches(style["margin_left_in"])
    section.right_margin = Inches(style["margin_right_in"])
    section.page_width = Inches(style["page_width_in"])
    section.page_height = Inches(style["page_height_in"])
    available_width = (section.page_width - section.left_margin - section.right_margin) / 914400
    available_height = (section.page_height - section.top_margin - section.bottom_margin) / 914400
    normal = document.styles["Normal"]
    normal.font.name = style["font"]
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), style["font"])
    normal.font.size = Pt(style["body_size_pt"])
    normal.paragraph_format.space_after = Pt(style["paragraph_after_pt"])
    for name, key in (("Title", "title_size_pt"), ("Heading 1", "h1_size_pt"),
                      ("Heading 2", "h2_size_pt"), ("Heading 3", "h3_size_pt")):
        heading_style = document.styles[name]
        heading_style.font.name = style["font"]
        heading_style._element.rPr.rFonts.set(qn("w:eastAsia"), style["font"])
        heading_style.font.size = Pt(style[key])
        heading_style.font.color.rgb = RGBColor.from_string(
            style["title_color"] if name == "Title" else style["heading_color"]
        )
        if name == "Title" and heading_style._element.pPr is not None:
            border = heading_style._element.pPr.find(qn("w:pBdr"))
            if border is not None:
                heading_style._element.pPr.remove(border)
    _page_number(section.footer.paragraphs[0], style)

    lines = markdown.splitlines()
    index = 0
    finding_seen = False
    pending_fields: list[tuple[str, str]] = []
    evidence: list[tuple[str, Path]] = []
    embedded_images = 0

    def flush_fields() -> None:
        nonlocal pending_fields
        if pending_fields:
            _add_field_table(document, pending_fields, style, available_width)
            pending_fields = []

    def flush_evidence() -> None:
        nonlocal evidence, embedded_images
        if evidence:
            embedded_images += _add_evidence(document, evidence, style, available_width, available_height * 0.62)
            evidence = []

    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        finding = FINDING_RE.match(line)
        if finding:
            flush_fields()
            flush_evidence()
            finding_seen = True
        image = _parse_image_line(line, report_dir)
        if line.strip().startswith("!["):
            if not image:
                flush_fields()
                notice = document.add_paragraph(style="Quote")
                notice.add_run(style["missing_evidence_notice"])
            else:
                flush_fields()
                evidence.append(image)
            index += 1
            continue
        if evidence:
            flush_evidence()
        heading = HEADING_RE.match(line)
        if heading:
            flush_fields()
            level = len(heading.group(1))
            paragraph = document.add_paragraph(style="Title" if level == 1 else f"Heading {min(level, 3)}")
            heading_size = style[{1: "title_size_pt", 2: "h1_size_pt", 3: "h2_size_pt"}.get(level, "h3_size_pt")]
            _append_inline(paragraph, heading.group(2), style, size_pt=heading_size)
            index += 1
            continue
        if line.lstrip().startswith("|"):
            flush_fields()
            table_lines = []
            while index < len(lines) and lines[index].lstrip().startswith("|"):
                table_lines.append(lines[index])
                index += 1
            finding_seen, summary_images, handled = _add_finding_summary(
                document, table_lines, style, report_dir, available_width,
                available_height * 0.62, finding_seen,
            )
            embedded_images += summary_images
            if not handled:
                _add_markdown_table(document, table_lines, style, available_width)
            continue
        field = FIELD_RE.match(line)
        if field:
            pending_fields.append((field.group(1), field.group(2)))
            index += 1
            continue
        flush_fields()
        if line.strip() == "---":
            document.add_paragraph().paragraph_format.space_after = Pt(2)
        elif line.lstrip().startswith(">"):
            paragraph = document.add_paragraph(style="Quote")
            _append_inline(paragraph, line.lstrip()[1:].strip(), style)
        elif re.match(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)", line):
            paragraph = document.add_paragraph(style="List Bullet")
            content = re.sub(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)", "", line)
            _append_inline(paragraph, content, style)
        else:
            paragraph = document.add_paragraph()
            _append_inline(paragraph, line.strip(), style)
        index += 1
    flush_fields()
    flush_evidence()

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.stem}.{id(document)}.tmp.docx")
    try:
        document.save(temporary)
        validate_docx(temporary, require_images=embedded_images > 0)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def validate_docx(path: str | Path, *, require_images: bool = False) -> None:
    """Validate DOCX ZIP/XML, editable body text, and optional embedded images."""
    target = Path(path)
    try:
        with zipfile.ZipFile(target) as package:
            names = set(package.namelist())
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise RuntimeError("DOCX package is missing required parts")
            document_xml = package.read("word/document.xml")
            relationships = package.read("word/_rels/document.xml.rels")
            root = ElementTree.fromstring(document_xml)
            namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            if not "".join(node.text or "" for node in root.findall(".//w:t", namespace)).strip():
                raise RuntimeError("DOCX has no editable body text")
            image_parts = [name for name in names if name.startswith("word/media/")]
            if require_images and not image_parts:
                raise RuntimeError("DOCX is missing embedded evidence images")
            if image_parts and b"relationships/image" not in relationships:
                raise RuntimeError("DOCX image relationships are missing")
    except (OSError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise RuntimeError(f"Invalid DOCX package: {exc}") from exc

