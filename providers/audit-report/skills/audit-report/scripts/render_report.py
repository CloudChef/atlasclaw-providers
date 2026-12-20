#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render an audit-report Markdown file into a standalone HTML report.

The Markdown file is the validation source (checked by check_coverage.py);
this script produces the human-facing HTML deliverable.

Usage:
    python render_report.py <audit-report.md> [--out report.html] [--title "..."]
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import mimetypes
import re
import sys
from string import Template
from datetime import datetime
from pathlib import Path
from finding_ids import FINDING_ID_PATTERN
from report_presentation import prepare_publication_markdown, publication_footer
from rule_tables import find_rule_tables

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
LIST_RE = re.compile(r"^(\s*)([-*]|\d+\.)\s+(.*)$")
IMAGE_RE = re.compile(r"^!\[(.*?)\]\((.+?)\)$")
SCRIPT_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = SCRIPT_DIR.parent / "references" / "report"


def load_template(name: str) -> str:
    """Load a trusted UTF-8 presentation template beside this skill."""
    path = TEMPLATE_DIR / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Unable to load report template {path}: {exc}") from exc


def inline(text: str) -> str:
    """Render inline Markdown (code, bold, links) after escaping HTML."""
    # Inline links are emitted with a quoted href below, so escape quotes in
    # the source before inserting any text into HTML attributes.
    text = html.escape(text, quote=True)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2">\1</a>', text)
    return text.replace("&lt;br&gt;", "<br>")


def cell_html(cell: str) -> str:
    text = cell.strip()
    css = ""
    if text in {"A", "B", "C"}:
        css = f"sev sev-{text.lower()}"
    elif re.match(r"^[ABC] · ", text):
        css = f"sev sev-{text[0].lower()}"
    elif text in {"通过", "未发现问题"}:
        css = "result result-pass"
    elif text in {"不通过", "发现问题"}:
        css = "result result-fail"
    elif text in {"待复核", "证据不足", "证据不足（待复核）"}:
        css = "result result-review"
    elif text in {"不适用", "未执行审核"}:
        css = "result result-na"
    inner = inline(text)
    return f'<span class="{css}">{inner}</span>' if css else inner


def _table_cells(line: str) -> list[str]:
    """Split Markdown table cells while preserving escaped pipes."""
    return [cell.replace(r"\|", "|").strip()
            for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def render_table(lines: list[str], base_dir: Path | None = None) -> str:
    rows = [_table_cells(line) for line in lines]
    if len(rows) < 2:
        return ""
    header, body = rows[0], rows[2:]
    finding_table = "复核结果" in header and any(label in header for label in ("问题摘要", "问题标题"))
    rule_table = (
        all(label in header for label in ("检查项", "结果", "证据位置/说明"))
        or all(label in header for label in ("检查项", "检查结果", "检查说明"))
    )
    if finding_table:
        # Keep the overview scannable; canonical ### FID sections own detail and evidence.
        index = {name: header.index(name) for name in header}
        overview_header = ["问题编号", "问题摘要", "页码", "结论"]
        field_rows = []
        for row in body:
            if len(row) != len(header):
                raise ValueError("A report table has mismatched header and cell counts")
            result = row[index["复核结果"]] if "复核结果" in index else ""
            if not re.match(r"^(?:成立|不通过)(?:$|[\s/／（(，,。；;：:])", result.strip("* ")):
                continue
            identity = row[index.get("问题编号", 0)]
            title = row[index.get("问题摘要", index.get("问题标题", 0))]
            page = row[index["页码"]] if "页码" in index else ""
            result = row[index["复核结果"]] if "复核结果" in index else ""
            grade = row[index["最终等级"]] if "最终等级" in index else ""
            conclusion = " / ".join(item for item in (result, grade) if item and item != "—")
            values = [identity, title, page, conclusion]
            field_rows.append("<tr>" + "".join(f"<td>{cell_html(cell)}</td>" for cell in values) + "</tr>")
        if not field_rows:
            return ""
        return (
            '<section class="check-point finding-point finding-overview">'
            '<h3>问题总览</h3><div class="table-wrap"><table class="finding-overview-table">'
            "<thead><tr>" + "".join(f"<th>{inline(cell)}</th>" for cell in overview_header)
            + "</tr></thead><tbody>" + "".join(field_rows)
            + "</tbody></table></div></section>"
        )
    if rule_table:
        out = ['<div class="table-wrap"><table class="coverage-table">', "<thead><tr>"]
        out.extend(f"<th>{inline(cell)}</th>" for cell in header)
        out.append("</tr></thead><tbody>")
        for row in body:
            if len(row) != len(header):
                raise ValueError("A report table has mismatched header and cell counts")
            out.append("<tr>" + "".join(f"<td>{cell_html(cell)}</td>" for cell in row) + "</tr>")
        out.append("</tbody></table></div>")
        return "\n".join(out)
    if finding_table or rule_table or len(header) > 6:
        out = []
        field_row_template = Template(load_template("field-row.html"))
        check_point_template = Template(load_template("check-point.html"))
        for number, row in enumerate(body, 1):
            if len(row) != len(header):
                raise ValueError("A report table has mismatched header and cell counts")
            values = dict(zip(header, row))
            fid = next((cell.strip("` ") for cell in row if re.fullmatch(rf"`?{FINDING_ID_PATTERN}`?", cell)), None)
            title = values.get("问题摘要", values.get("问题标题", values.get("检查项", " / ".join(row[:2]))))
            identity = fid or row[0] or str(number)
            kind = "finding-point" if finding_table else "rule-point" if rule_table else "record-point"
            field_rows = "\n".join(
                field_row_template.substitute(
                    label=inline(label), value=cell_html(value),
                )
                for label, value in zip(header, row)
            )
            evidence_markup = ""
            if finding_table and fid and base_dir is not None:
                evidence_dir = base_dir / "evidence"
                rule_id = values.get("规则号", values.get("最终规则号", "")).strip("` ")
                is_r32 = any(evidence_dir.glob(f"{fid}-compare*-p*.png"))
                paged_images = sorted(evidence_dir.glob(f"{fid}-p*.png"))
                base_image = evidence_dir / f"{fid}.png"
                candidates = [*paged_images, base_image] if is_r32 else [base_image, *paged_images]
                issue_images: list[Path] = []
                seen: set[bytes] = set()
                for path in candidates:
                    if path.is_file():
                        data = path.read_bytes()
                        if data not in seen:
                            seen.add(data)
                            issue_images.append(path)
                comparison_images = sorted(
                    (path for path in evidence_dir.glob(f"{fid}-compare*-p*.png")
                     if re.fullmatch(rf"{re.escape(fid)}-compare\d+-p\d+\.png", path.name)),
                    key=lambda path: tuple(map(int, re.search(r"-compare(\d+)-p(\d+)\.png$", path.name).groups())),
                ) if is_r32 else []
                primary_issue = next(
                    (path for path in issue_images if re.search(r"-p\d+\.png$", path.name)),
                    issue_images[0] if issue_images else None,
                )
                if (is_r32 and primary_issue and re.search(r"-p\d+\.png$", primary_issue.name)
                        and comparison_images):
                    for comparison_image in comparison_images:
                        if _r32_pair_id(str(primary_issue), str(comparison_image)):
                            evidence_markup += _render_r32_evidence(fid, primary_issue, comparison_image, base_dir)
                    for path in issue_images:
                        if path != primary_issue:
                            page = re.search(r"-p(\d+)\.png$", path.name)
                            label = f"{fid} · PDF物理页 {page.group(1)}" if page else f"{fid} · {values.get('页码', '报告原文')}"
                            evidence_markup += render_image(label, str(path), base_dir)
                else:
                    for path in issue_images:
                        page = re.search(r"-p(\d+)\.png$", path.name)
                        label = f"{fid} · PDF物理页 {page.group(1)}" if page else f"{fid} · {values.get('页码', '报告原文')}"
                        evidence_markup += render_image(label, str(path), base_dir)
                if not seen:
                    evidence_markup = Template(load_template("missing-evidence.html")).substitute(
                        finding_id=inline(fid),
                    )
            out.append(check_point_template.substitute(
                kind=kind, identity=inline(identity), title=inline(title), rows=field_rows,
                evidence=evidence_markup,
            ))
        return "\n".join(out)
    table_tag = '<table class="coverage-table">' if rule_table else '<table>'
    out = [f'<div class="table-wrap">{table_tag}', "<thead><tr>"]
    out.extend(f"<th>{inline(cell)}</th>" for cell in header)
    out.append("</tr></thead><tbody>")
    for row in body:
        out.append("<tr>" + "".join(f"<td>{cell_html(cell)}</td>" for cell in row) + "</tr>")
    out.append("</tbody></table></div>")
    return "\n".join(out)


def render_list(lines: list[str], start: int) -> tuple[str, int]:
    first = LIST_RE.match(lines[start])
    base = len(first.group(1)) if first else 0
    tag = "ol" if first and first.group(2).endswith(".") else "ul"
    out = [f"<{tag}>"]
    index = start
    while index < len(lines):
        match = LIST_RE.match(lines[index])
        if not match:
            break
        indent = len(match.group(1))
        if indent != base:
            break
        item_tag = "ol" if match.group(2).endswith(".") else "ul"
        if item_tag != tag:
            break
        text = match.group(3)
        index += 1
        item = f"<li>{inline(text)}"
        if index < len(lines):
            nested = LIST_RE.match(lines[index])
            if nested and len(nested.group(1)) > base:
                sub, index = render_list(lines, index)
                item += sub
        item += "</li>"
        out.append(item)
    out.append(f"</{tag}>")
    return "\n".join(out), index


def render_quote(lines: list[str], start: int) -> tuple[str, int]:
    out = ["<blockquote>"]
    index = start
    while index < len(lines) and lines[index].lstrip().startswith(">"):
        text = lines[index].lstrip()[1:].lstrip()
        out.append(f"<p>{inline(text)}</p>")
        index += 1
    out.append("</blockquote>")
    return "\n".join(out), index


def render_paragraph(lines: list[str], start: int, *, pending_publication: bool = False) -> tuple[str, int]:
    buffer: list[str] = []
    index = start
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            break
        if (
            HEADING_RE.match(line)
            or line.lstrip().startswith("|")
            or LIST_RE.match(line)
            or line.lstrip().startswith(">")
            or line.strip() == "---"
        ):
            break
        buffer.append(line.strip())
        index += 1
    text = " ".join(buffer)
    css = ""
    if text.startswith("**总评："):
        text = text.replace("**总评：", "**审核结论：", 1)
        if "不通过" in text:
            css = ' class="verdict verdict-fail"'
        elif "通过" in text:
            css = ' class="verdict verdict-pass"'
        else:
            css = ' class="verdict verdict-unknown"'
    content = f"<p{css}>{inline(text)}</p>"
    return content, index


def strip_sections(markdown: str, keywords: list[str], *, strip_rule_tables: bool = False) -> str:
    """Drop delivery-only prose sections and structurally identified rule tables."""
    if strip_rule_tables:
        for table in reversed(find_rule_tables(markdown, full_report=True)):
            markdown = markdown[:table.start] + markdown[table.end:]
    out: list[str] = []
    skipping = False
    for line in markdown.splitlines():
        heading = re.match(r"^##\s+(.*)$", line)
        if heading:
            skipping = any(keyword in heading.group(1) for keyword in keywords)
            if skipping:
                continue
        if not skipping:
            out.append(line)
    return "\n".join(out)


def renumber_h2(markdown: str) -> str:
    """Renumber numbered level-2 headings sequentially."""
    out: list[str] = []
    counter = 0
    for line in markdown.splitlines():
        heading = re.match(r"^##\s+\d+\.\s*(.*)$", line)
        if heading:
            counter += 1
            line = f"## {counter}. {heading.group(1)}"
        out.append(line)
    return "\n".join(out)


_HTML_IMAGE_JPEG_THRESHOLD_BYTES = 120 * 1024
_HTML_IMAGE_MAX_SIDE = 1440


def _encode_evidence_for_html(path: Path) -> tuple[str, bytes]:
    """Transcode large photo/full-page evidence crops to compact JPEG while keeping small text crops PNG."""
    raw = path.read_bytes()
    default_mime = mimetypes.guess_type(path.name)[0] or "image/png"
    if len(raw) <= _HTML_IMAGE_JPEG_THRESHOLD_BYTES:
        return default_mime, raw
    try:
        import io
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as img:
            rgb = img.convert("RGB")
            if max(rgb.width, rgb.height) > _HTML_IMAGE_MAX_SIDE:
                ratio = _HTML_IMAGE_MAX_SIDE / float(max(rgb.width, rgb.height))
                rgb = rgb.resize(
                    (max(1, int(round(rgb.width * ratio))), max(1, int(round(rgb.height * ratio)))),
                    Image.Resampling.LANCZOS,
                )
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=80, optimize=True)
            jpeg_bytes = buf.getvalue()
            if len(jpeg_bytes) < len(raw):
                return "image/jpeg", jpeg_bytes
    except Exception:
        pass
    return default_mime, raw


def render_image(alt: str, src: str, base_dir: Path) -> str:
    path = Path(src)
    if not path.is_absolute():
        path = base_dir / path
    if not path.is_file():
        return f'<p class="missing-evidence">[缺少证据截图：{html.escape(src)}]</p>'
    mime, payload = _encode_evidence_for_html(path)
    encoded = base64.b64encode(payload).decode("ascii")
    return Template(load_template("evidence.html")).substitute(
        mime=html.escape(mime, quote=True), encoded=encoded,
        alt_attribute=html.escape(alt, quote=True), alt_text=inline(alt),
    )


def _render_r32_evidence(fid: str, issue_image: Path, comparison_image: Path,
                         base_dir: Path) -> str:
    """Render one R32 issue photo beside one comparison photo."""
    issue_page = re.search(r"-p(\d+)\.png$", issue_image.name)
    comparison = re.search(r"-compare\d+-p(\d+)\.png$", comparison_image.name)
    captions = json.loads(load_template("evidence-publication.json"))
    issue_label = f"{fid} {captions['comparison_issue_caption'].format(page=issue_page.group(1))}"
    comparison_label = f"{fid} {captions['comparison_reference_caption'].format(page=comparison.group(1))}"
    issue_markup = render_image(issue_label, str(issue_image), base_dir)
    comparison_markup = render_image(comparison_label, str(comparison_image), base_dir)
    return Template(load_template("evidence-pair.html")).substitute(
        issue_evidence=issue_markup, comparison_evidence=comparison_markup,
    )


def _r32_pair_id(issue_src: str, comparison_src: str) -> tuple[str, str, str] | None:
    """Return finding ID and page numbers for adjacent canonical R32 image paths."""
    issue_match = re.fullmatch(rf"({FINDING_ID_PATTERN})-p(\d+)\.png", Path(issue_src).name)
    comparison_match = re.fullmatch(
        rf"({FINDING_ID_PATTERN})-compare\d+-p(\d+)\.png", Path(comparison_src).name,
    )
    if not issue_match or not comparison_match or issue_match.group(1) != comparison_match.group(1):
        return None
    return issue_match.group(1), issue_match.group(2), comparison_match.group(2)


def markdown_to_html(markdown: str, base_dir: Path) -> str:
    markdown = prepare_publication_markdown(markdown)
    lines = markdown.splitlines()
    pending_marker = load_template("pending-publication-marker.md").strip()
    pending_publication = any(line.strip().startswith(pending_marker) for line in lines)
    body: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        if line.strip() == "---":
            body.append("<hr>")
            index += 1
            continue
        fence = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fence:
            marker = fence.group(1)
            code_lines = []
            index += 1
            while index < len(lines) and not re.match(rf"^\s*{re.escape(marker[0])}{{{len(marker)},}}\s*$", lines[index]):
                code_lines.append(lines[index])
                index += 1
            if index < len(lines):
                index += 1
            body.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
            continue
        heading = HEADING_RE.match(line)
        if heading:
            level = len(heading.group(1))
            title = heading.group(2)
            css = ' class="finding"' if level == 3 and title.startswith("F-") else ""
            body.append(f"<h{level}{css}>{inline(title)}</h{level}>")
            index += 1
            continue
        if line.lstrip().startswith("|"):
            table_lines = []
            while index < len(lines) and lines[index].lstrip().startswith("|"):
                table_lines.append(lines[index])
                index += 1
            body.append(render_table(table_lines, base_dir))
            continue
        image = IMAGE_RE.match(line.strip())
        if image:
            pair_end = index + 1
            paired = False
            while pair_end < len(lines):
                next_image = IMAGE_RE.match(lines[pair_end].strip())
                if not next_image:
                    break
                pair = _r32_pair_id(image.group(2), next_image.group(2))
                if not pair:
                    break
                body.append(_render_r32_evidence(
                    pair[0], base_dir / image.group(2), base_dir / next_image.group(2), base_dir,
                ))
                paired = True
                pair_end += 1
            if paired:
                index = pair_end
                continue
            body.append(render_image(image.group(1), image.group(2), base_dir))
            index += 1
            continue
        if LIST_RE.match(line):
            block, index = render_list(lines, index)
            body.append(block)
            continue
        if line.lstrip().startswith(">"):
            block, index = render_quote(lines, index)
            body.append(block)
            continue
        block, index = render_paragraph(lines, index, pending_publication=pending_publication)
        body.append(block)
    return "\n".join(body)


def build_html(title: str, body: str, footer: str) -> str:
    return Template(load_template("document.html")).substitute(
        title=html.escape(title), css=load_template("report.css"), body=body,
        footer=html.escape(footer),
    )


def render_markdown_file(
    source: str | Path,
    out: str | Path | None = None,
    *,
    title: str | None = None,
    delivery: bool = False,
) -> Path:
    """Render an audit-report Markdown file directly to standalone HTML in-process."""
    source_path = Path(source)
    if not source_path.is_file():
        raise FileNotFoundError(f"File not found: {source_path}")
    markdown = source_path.read_text(encoding="utf-8")
    if delivery:
        markdown = strip_sections(markdown, ["流程状态", "补充观察", "审核记录"], strip_rule_tables=True)
        markdown = renumber_h2(markdown)
    prepared_for_title = prepare_publication_markdown(markdown)
    h1_match = re.search(r"(?m)^#\s+(.+?)\s*$", prepared_for_title)
    body = markdown_to_html(markdown, source_path.parent)
    now = datetime.now()
    if title and (title != "检测报告审核报告" or not h1_match):
        resolved_title = title
    elif h1_match and h1_match.group(1).strip() != "检测报告审核报告":
        resolved_title = h1_match.group(1).strip()
    elif title:
        resolved_title = title
    elif source_path.stem in {"audit-report", "audit-report.enriched", "audit"}:
        resolved_title = f"文件审核_{now:%Y%m%d_%H%M%S}"
    else:
        resolved_title = source_path.stem
    footer = publication_footer(f"{now:%Y-%m-%d %H:%M}")
    output = Path(out) if out else source_path.with_suffix(".html")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(build_html(resolved_title, body, footer), encoding="utf-8")
    return output


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Render an audit-report Markdown file to standalone HTML.")
    parser.add_argument("source", help="Audit report Markdown file")
    parser.add_argument("--out", help="Output HTML path (default: same stem with .html)")
    parser.add_argument("--title", help="HTML title (default: source file stem)")
    parser.add_argument(
        "--delivery",
        action="store_true",
        help="Omit coverage table, observations and audit record; renumber sections",
    )
    args = parser.parse_args()

    try:
        output = render_markdown_file(
            args.source, args.out, title=args.title, delivery=args.delivery,
        )
    except FileNotFoundError as exc:
        raise SystemExit(str(exc)) from None
    print(f"[OK] {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
