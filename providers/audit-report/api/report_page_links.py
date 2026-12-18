"""Add source-page links to the hosted preview of a published audit report."""

from __future__ import annotations

import html
import re
from urllib.parse import quote

from lxml import html as dom


# Only inspect the small presentation fragments we own. Evidence image data in
# the rest of the standalone report can be many megabytes.
_FRAGMENTS = re.compile(
    rb'<table class="finding-overview-table">.*?</table>|'
    rb'<h3 class="finding">(?P<fid>F-[A-Za-z0-9-]+)(?=\s).*?</h3>',
    re.DOTALL,
)
_PAGE = re.compile(r"(?:第\s*)?([1-9][0-9]{0,8})(?:\s*页)?")


def _page_number(value) -> int | None:
    match = _PAGE.fullmatch(str(value or "").strip())
    return int(match[1]) if match else None


def _final_pdf_picker(attachments: list, selected: str, target: str) -> str:
    choices = []
    current = ""
    for item in attachments:
        if str(item.get("file_name") or "").lower().endswith(".pdf"):
            ident = str(item["id"])
            name = html.escape(item["file_name"])
            if selected == ident:
                current = f" · {name}"
            choices.append(f'<li><a href="?preview=html&amp;final_pdf={quote(ident, safe="")}"{target}>{name}</a></li>')
    if not choices:
        return "<p>对照 Word / WPS 页码时，可在本报告的「补充附件」上传从原稿导出的定稿 PDF，然后重新打开此报告。</p>"
    if selected:
        choices.append(f'<li><a href="?preview=html"{target}>仅显示审核 PDF 页码</a></li>')
    return (f'<details><summary>按定稿 PDF 定位{current}</summary>'
            '<p>请选择由本份原稿导出的 PDF。仅对能用原文证据唯一定位的问题显示定稿页码。</p><ul>'
            + "".join(choices) + "</ul></details>")


def link_report_pages(data: bytes, verification: dict, *, audit_pdf: bool, attachments: list | None = None,
                      final_id: str = "", final_matches: dict | None = None, error: str = "",
                      embedded: bool = False, captures: list | None = None) -> bytes:
    """Link overview cells and detailed findings, including saved historical previews."""
    audit_pages = {
        item["id"]: item.get("page") for key in ("findings", "review_findings")
        for item in verification.get(key) or [] if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    if not audit_pages:
        return data
    evidence_pages = {}
    for finding in captures or []:
        if not isinstance(finding, dict) or finding.get("id") not in audit_pages:
            continue
        pages = evidence_pages.setdefault(finding["id"], {})
        for key in ("images", "comparison_images"):
            for image in finding.get(key) or []:
                if isinstance(image, dict) and image.get("annotation_verified") is True:
                    number = _page_number(image.get("page"))
                    if number:
                        pages[number] = "对照" if key == "comparison_images" else "证据"
    matches = final_matches or {}
    picker_target = ' target="_blank" rel="noopener noreferrer"' if embedded else ""
    pdf_target = ' target="_blank" rel="noopener noreferrer"'
    picker = _final_pdf_picker(attachments, final_id, picker_target) if attachments is not None else ""
    if error:
        picker += f'<p role="alert">{html.escape(error)}</p>'
    picker_inserted = False

    def links(fid):
        result = []
        if fid not in audit_pages:
            return ""
        raw = str(audit_pages[fid] or "").strip()
        page = _page_number(raw)
        if page and audit_pdf:
            result.append(f'<a href="desensitized#page={page}"{pdf_target}>审核 PDF 第 {page} 页</a>')
        elif raw:
            result.append(f'审核 PDF {html.escape(raw)}')
        if audit_pdf:
            for number, label in evidence_pages.get(fid, {}).items():
                if number != page:
                    result.append(f'<a href="desensitized#page={number}"{pdf_target}>{label}第 {number} 页</a>')
        match = matches.get(fid) or {}
        if final_id and match.get("status") == "matched":
            for value in match.get("pages") or [match.get("page")]:
                final_page = _page_number(value)
                if final_page:
                    path = f'attachments/{quote(final_id, safe="")}?preview=1#page={final_page}'
                    result.append(f'<a href="{path}"{pdf_target}>定稿 PDF 第 {final_page} 页</a>')
        elif final_id and not error:
            result.append("定稿 PDF 有多个可能位置" if match.get("status") == "ambiguous" else "定稿 PDF 未定位")
        return " · ".join(result)

    def fragment(match):
        nonlocal picker_inserted
        prefix = ""
        if not picker_inserted:
            prefix, picker_inserted = picker, True
        raw = match[0].decode("utf-8")
        if match["fid"]:
            evidence = links(match["fid"].decode("ascii"))
            return (prefix + raw + (f"<p>{evidence}</p>" if evidence else "")).encode("utf-8")
        table = dom.fromstring(raw)
        for row in table.xpath("./tbody/tr"):
            cells = row.findall("td")
            if len(cells) != 4:
                continue
            fid = cells[0].text_content().strip()
            raw = cells[2].text_content().strip()
            recorded = str(audit_pages.get(fid) or "").strip()
            if (_page_number(raw) or raw) != (_page_number(recorded) or recorded):
                continue
            evidence = links(fid)
            if evidence:
                cells[2].clear()
                cells[2].append(dom.fragment_fromstring(evidence, create_parent="span"))
        return prefix.encode("utf-8") + dom.tostring(table, encoding="utf-8")

    return _FRAGMENTS.sub(fragment, data)
