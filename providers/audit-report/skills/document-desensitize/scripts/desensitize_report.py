#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local PDF/DOCX desensitization engine (part of document-desensitize skill).

Confirmed scope: redact organization/supplier identity, contact details,
customer/project identity, sample/part descriptions, personal names/signatures,
direct PII patterns (mobile/landline/email/ID), custom terms, manual boxes,
optional offline OCR boxes on scanned/image PDF pages, and hidden metadata.
Preserve all identifiers, versions, materials, dates, quantities, test phases,
lab names/addresses, and audit standards.
Only redact identified text or its value cell; never mask row/table bands.
Signature images/names are removed from labeled signature cells while recording
zero-PII boolean signature presence metadata; seals/dates remain.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
from pathlib import Path
from typing import Any, Callable

_PYMUPDF_LOCK: threading.RLock = sys.__dict__.setdefault("_atlasclaw_pymupdf_rlock", threading.RLock())

from desensitize_core import (
    CN_ADDRESS_RE,
    CN_ID_CARD_RE,
    CN_LANDLINE_RE,
    CN_MOBILE_RE,
    EMAIL_RE,
    EN_ADDRESS_RE,
    DesensitizationPolicy,
    find_custom_term_spans,
    find_sensitive_company_spans,
    load_policy,
    normalize_custom_terms,
    scan_residual_risks,
)
from desensitize_visual import (
    _make_box_id,
    _mask_preview_label,
    detect_pdf_page_ocr_boxes,
    normalize_bbox,
)

EXCLUDE_KEYWORDS = [
    "检测项目", "检测依据", "判定依据", "检测方法", "检测标准",
    "试验日期", "检测日期", "校准有效期", "报告编号",
]

SIGNATURE_LABELS = [
    "编制", "编制人", "编写", "编写人", "审核", "审核人", "批准", "批准人", "签名", "签字", "签署",
    "Prepared by", "Prepare", "Audited by", "Audit", "Reviewed by", "Review", "Approved by", "Approve", "Signature", "Signed by",
]

ALL_LABELS = [
    [
        "委托单位名称", "Client Name", "Applicant name", "Applicant", "生产单位名称", "委托单位",
        "客户名称", "受检方", "试验单位名称", "实验室名称", "检测单位名称", "检测机构名称", "试验单位",
        "Testing Laboratory", "Test Lab", "Client", "Customer", "零件生产商", "Part Manufacturer",
    ],
    ["材质供应商", "Material Supplier", "材料供应商", "表面处理供应商", "Coating Supplier", "零部件一级供应商", "Tier 1 Supplier", "一级供应商", "供应商", "Supplier"],
    [
        "委托单位地址", "Client Address", "Client's Address", "Applicant address", "客户地址", "生产单位地址",
        "试验单位地址", "实验室地址", "中心地址", "检测单位地址", "Lab Address",
        "检测地点", "试验地点", "测试地点", "Test place", "Test location",
        "场所A", "场所B", "场所C", "场所地址", "检测场所", "Location A", "Location B", "Location C",
        "Tel.", "Tel", "电话", "手机", "手机号", "联系电话", "Fax", "传真",
        "E-mail", "Email", "电子邮箱", "邮箱", "地址", "Address", "联系人", "CONTACT", "Attn.",
    ],
    [
        "车厂", "OEM", "车型", "Vehicle Model",
        "车型项目号", "整车项目号", "Vehicle Project Number", "Vehicle Project No.", "Vehicle Project No",
        "Project number of the vehicle model", "Project number of",
        "整车项目", "车型项目", "车型代号", "项目名称", "项目代号", "项目编号", "内部项目", "Project Name", "Vehicle Project",
    ],
    [
        "样品名称", "Sample Name", "Samples Name", "Samples' name", "Sample's name",
        "样品规格", "Sample Specification", "样品信息", "Sample information",
        "零件名称", "被测件名称", "外来设备/测试系统/工装名称", "Name of client's device / system / assemble", "Name of client's device", "DUT",
    ],
    SIGNATURE_LABELS,
]

MATERIAL_LABELS = [
    "材质信息", "Material information", "材料名称", "Material name", "材料牌号", "Material brand",
    "表面处理信息", "Coating information",
]

RETAINED_LABELS = EXCLUDE_KEYWORDS + MATERIAL_LABELS + [
    "零件号", "Part No.", "Part Number", "批次号", "Batch No.", "样件件号", "Sample Part Number",
    "合同号", "Contract No", "Contract No.",
    "测试计划编号", "Test plan No", "Test Plan Approval Number", "测试计划版本", "Test plan Revision",
    "软件版本号", "Software Version", "软件版本", "硬件版本号", "Hardware Version", "硬件版本",
    "生产日期", "Manufacture date", "测试阶段", "试验阶段", "Test phase",
    "零件数量", "Qty", "试验标准", "Specification", "试验大纲", "Test plan", "Report No", "Report No.",
    "收样日期", "Samples received date", "Test date", "序号", "No.", "No",
    "样品编号", "Sample No.", "Sample No", "Samples' numbers", "Samples numbers",
    "样品代码", "样件代码", "Sample code", "Samples' code", "Samples code",
    "样品数量", "样件数量", "Sample quantity", "Quantity",
    "客户样品编号", "Client's Sample No.", "Client Sample No.",
    "试验样品类型", "Samples' type", "Samples type",
    "编号", "Number", "设备编号", "Equipment number", "设备名称", "Equipment name",
    "型号规格", "规格型号", "Model type", "校准有效期", "有效期", "Calibration due date",
    "状态确认", "Status check", "确认状态", "备注", "Remark", "Remarks",
    "签发日期", "Issue Date", "Batch number", "production date",
]

TECHNICAL_HEADER_MARKERS = (
    "产品端电压", "产品工作电流", "静态电流", "MCU温度", "试验样件工作模式",
    "Terminal Voltage", "Operating Current", "Operating mode",
)
TECHNICAL_HEADER_HINTS = (
    "产品端", "端电压", "产品工作电", "工作电流", "静态电", "温度", "MCU",
    "Termina", "Voltage", "Operat", "Current", "工作模式",
)

_DEFAULT_LAB_POLICY = load_policy("lab-audit-report")
PARTIAL_REPLACE_WORDS = list(_DEFAULT_LAB_POLICY.partial_replace_words)
PARTIAL_REPLACE_WORDS_LOWER = tuple(word.casefold() for word in PARTIAL_REPLACE_WORDS)
SENSITIVE_LABELS = [label for group in ALL_LABELS for label in group]
SENSITIVE_LABEL_TOKENS = tuple(
    sorted(
        {re.sub(r"[\s:：/／()（）\[\]【】'’.]", "", label).casefold() for label in SENSITIVE_LABELS},
        key=len,
        reverse=True,
    )
)
FIELD_LABELS = SENSITIVE_LABELS + RETAINED_LABELS
FIELD_ALTERNATIVES = "|".join(re.escape(label) for label in sorted(FIELD_LABELS, key=len, reverse=True))
LABEL_SEPARATORS = re.compile(r"[\s:：/／()（）\[\]【】'’.]")
INLINE_LABEL = (
    rf"(?:{FIELD_ALTERNATIVES})(?:[ \t/／()（）\[\]【】]+(?:{FIELD_ALTERNATIVES}))*"
    r"[ \t)）\]】]*\s*[:：]\s*"
)
LABEL_PATTERN = re.compile(
    rf"(?<![A-Za-z])({INLINE_LABEL})([^\n]*?)(?=(?<![A-Za-z]){INLINE_LABEL}|\n|$)",
    re.IGNORECASE | re.MULTILINE,
)
LABEL_VALUE_RE = re.compile(r"^\s*(.+?)\s*[:：]\s*(.*)$")
PICTURE_PATH_RE = re.compile(r"(?<![\w/\\])(?:[A-Za-z]:[\\/]|\\\\[^\\\s]+\\|file:[\\/]+|/(?![/\s])\S)", re.IGNORECASE)
LABEL_MATCHERS = {
    tuple(labels): re.compile("(?:" + "|".join(re.escape(label) for label in sorted(
        {LABEL_SEPARATORS.sub("", label).casefold() for label in labels}, key=len, reverse=True
    )) + ")+") for labels in (SENSITIVE_LABELS, RETAINED_LABELS, FIELD_LABELS, SIGNATURE_LABELS, MATERIAL_LABELS)
}


def is_excluded(text: str) -> bool:
    return any(keyword in text for keyword in EXCLUDE_KEYWORDS)


def _matches_labels(text: str, labels: list[str]) -> bool:
    clean = LABEL_SEPARATORS.sub("", text).casefold()
    key = tuple(labels)
    if clean and LABEL_MATCHERS[key].fullmatch(clean):
        return True
    if "\n" in text and key == tuple(SENSITIVE_LABELS) and not is_excluded(text):
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if lines and not any(
            LABEL_MATCHERS[tuple(RETAINED_LABELS)].fullmatch(LABEL_SEPARATORS.sub("", ln).casefold())
            for ln in lines
        ):
            return any(
                bool(LABEL_SEPARATORS.sub("", ln))
                and LABEL_MATCHERS[key].fullmatch(LABEL_SEPARATORS.sub("", ln).casefold())
                for ln in lines
            )
    return False


def is_label(text: str) -> bool:
    """Recognize confirmed identity/contact/description and signature field labels."""
    return not is_excluded(text.split(":", 1)[0].split("：", 1)[0]) and _matches_labels(text.split(":", 1)[0].split("：", 1)[0], SENSITIVE_LABELS)


_SENSITIVE_COL_HEADER_CN = ("供应商", "生产商", "生产厂家", "生产单位", "委托单位", "客户名称", "线体地址", "生产地址", "工厂地址")
_SENSITIVE_COL_HEADER_EN = ("supplier", "manufacturer", "line location", "plant address", "factory address")
_RETAINED_COL_HEADER_SUBSTR = ("供应商代号", "供应商编号", "供应商代码", "supplier number", "supplier code", "supplier no")


def _is_sensitive_column_header(text: str) -> bool:
    raw = str(text or "").strip()
    if not raw or is_excluded(raw) or _matches_labels(raw, RETAINED_LABELS):
        return False
    low = raw.casefold()
    if any(k in low for k in _RETAINED_COL_HEADER_SUBSTR):
        return False
    if is_label(raw):
        return True
    for ln in (x.strip() for x in raw.splitlines() if x.strip()):
        ln_low = ln.casefold()
        if any(ln.endswith(suf) for suf in _SENSITIVE_COL_HEADER_CN):
            return True
        if any(ln_low.endswith(suf) for suf in _SENSITIVE_COL_HEADER_EN):
            return True
    return False


_FORM_DATE = r"\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?(?:\d{1,2}[:：]\d{2}(?:[:：]\d{2})?)?"
_FORM_DATE_VALUE = re.compile(rf"{_FORM_DATE}(?:(?:[-~～至到—–]|(?i:to)){_FORM_DATE})?")


_HEADER_DATA_LITERAL_RE = re.compile(
    r"^(?:N/A|NA|/|—|-|OK|NG|PASS|FAIL|合格|不合格|无|见清单|"
    r"20\d{2}[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?)?|"
    r"[+-]?\d+(?:\.\d+)?(?:\s*(?:%|℃|°C|mm|cm|m|g|kg|h|min|s|V|A|Hz|N|MPa|Pa|kPa))?)$",
    re.IGNORECASE,
)


def _looks_like_data_value_cell(text: str) -> bool:
    s = str(text or "").strip()
    if not s:
        return True
    if _HEADER_DATA_LITERAL_RE.fullmatch(s):
        return True
    if any(k in s for k in ("有限公司", "股份有限", "Co.,", "GmbH", "Ltd.", "LTD")):
        return True
    return False


def _aligned_sensitive_value(key, value, header) -> bool:
    """Distinguish a sensitive column from a split header or a merged form value."""
    if header.x0 <= (key.x0 + key.x1) / 2 < header.x1:
        return False
    overlap = min(header.x1, value.x1) - max(header.x0, value.x0)
    # Allow small shifts at either border without counting them twice as a merge.
    tolerance = max(12.0, header.width / 8)
    aligned_edges = max(abs(value.x0 - header.x0), abs(value.x1 - header.x1)) <= tolerance
    return overlap >= value.width / 2 and (aligned_edges or value.width <= header.width + tolerance)


def _is_column_header_row(header_texts: list[str], next_row_first_cell: str = "") -> bool:
    if len(header_texts) < 2:
        return False
    if any(not h.strip() or len(h) > 90 or h.rstrip().endswith((":", "：")) for h in header_texts):
        return False
    if all(_matches_labels(h, FIELD_LABELS) for h in header_texts):
        return True
    if len(header_texts) >= 3 and any(_is_sensitive_column_header(h) for h in header_texts):
        if any(_looks_like_data_value_cell(h) for h in header_texts):
            return False
        # Exclude 2k-column alternating key-value forms (Label | Value | Label | Value ...)
        if len(header_texts) % 2 == 0:
            pairs = [(header_texts[i], header_texts[i + 1]) for i in range(0, len(header_texts), 2)]
            kv_pairs = sum(
                1
                for k, v in pairs
                if _is_field_label(k) and not _is_field_label(v) and not _is_sensitive_column_header(v)
            )
            if kv_pairs >= 2:
                return False
        if next_row_first_cell and _is_field_label(next_row_first_cell):
            return False
        return True
    return False


def _is_field_label(text: str) -> bool:
    return _matches_labels(text, FIELD_LABELS) or bool(LABEL_VALUE_RE.match(text))


def _sensitive_ranges(text: str):
    for match in LABEL_PATTERN.finditer(text):
        if is_label(match.group(1)) and match.group(2).strip() not in ("", "N/A"):
            start, end = match.span(2)
            while start < end and text[start].isspace():
                start += 1
            while end > start and text[end - 1].isspace():
                end -= 1
            yield start, end
            # If a multi-line paragraph has wrapped continuation lines below an inline Label: Value
            tail_pos = match.end()
            while tail_pos < len(text) and text[tail_pos] == "\n":
                nl_end = text.find("\n", tail_pos + 1)
                if nl_end == -1:
                    nl_end = len(text)
                cont_line = text[tail_pos + 1:nl_end]
                cont_stripped = cont_line.strip()
                if (
                    not cont_stripped
                    or cont_stripped in ("N/A", "/")
                    or ":" in cont_stripped
                    or "：" in cont_stripped
                    or _is_field_label(cont_stripped)
                    or is_excluded(cont_stripped)
                    or re.match(r"^(?:第\s*\d+\s*页|\d+[.、)）]\s|\d+\.\d+|[（(]\d+[)）]|[-•*]\s)", cont_stripped)
                ):
                    break
                c_start = tail_pos + 1
                c_end = nl_end
                while c_start < c_end and text[c_start].isspace():
                    c_start += 1
                while c_end > c_start and text[c_end - 1].isspace():
                    c_end -= 1
                if c_end > c_start:
                    yield c_start, c_end
                tail_pos = nl_end


def _direct_pii_ranges(
    text: str,
    policy: DesensitizationPolicy | None = None,
    *,
    include_companies: bool = True,
):
    pol = policy or _DEFAULT_LAB_POLICY
    for regex in (EMAIL_RE, CN_ID_CARD_RE, CN_MOBILE_RE, CN_LANDLINE_RE, CN_ADDRESS_RE, EN_ADDRESS_RE):
        for match in regex.finditer(text):
            yield match.span()
    if include_companies:
        for start, end, _org in find_sensitive_company_spans(text, pol):
            yield start, end


def _normalize_header_context(text: str) -> str:
    """Normalize whitespace and case only for recognizing technical headers."""
    return re.sub(r"\s+", "", text).casefold()


def _is_technical_header(text: str) -> bool:
    normalized = _normalize_header_context(text)
    return any(_normalize_header_context(marker) in normalized for marker in TECHNICAL_HEADER_MARKERS)


def _is_bare_dut(text: str) -> bool:
    return re.fullmatch(r"\s*DUT\s*", text, re.IGNORECASE) is not None


def _is_technical_dut_line(text: str, rect, has_technical_header: bool, hints: list) -> bool:
    if not _is_bare_dut(text) or not has_technical_header:
        return False
    center_y = (rect.y0 + rect.y1) / 2
    for hint_text, hint_rect in hints:
        normalized = _normalize_header_context(hint_text)
        if not any(_normalize_header_context(hint) in normalized for hint in TECHNICAL_HEADER_HINTS):
            continue
        center_hint_y = (hint_rect.y0 + hint_rect.y1) / 2
        horizontal_gap = max(rect.x0 - hint_rect.x1, hint_rect.x0 - rect.x1, 0)
        if abs(center_y - center_hint_y) <= 55 and horizontal_gap <= 250:
            return True
    return False


def _set_paragraph_text(paragraph, text: str) -> None:
    """Replace paragraph text while preserving the first run's formatting."""
    if paragraph.runs:
        paragraph.runs[0].text = text
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(text)


def _clear_cell_text(cell, text: str = "N/A") -> None:
    """Clear a table cell and write text while preserving basic formatting."""
    if not cell.paragraphs:
        cell.text = text
        return
    first = cell.paragraphs[0]
    _set_paragraph_text(first, text)
    for paragraph in cell.paragraphs[1:]:
        paragraph._element.getparent().remove(paragraph._element)


def _remove_images(element) -> int:
    """Remove w:drawing / w:pict descendants (header logos, shapes)."""
    removed = 0
    for child in list(element.iter()):
        tag = str(child.tag)
        if tag.endswith("}drawing") or tag.endswith("}pict"):
            parent = child.getparent()
            if parent is not None:
                parent.remove(child)
                removed += 1
    return removed


def _record_signature_presence(stats: dict, *, field: str, present: bool, kind: str, page: int | None = None) -> None:
    entry: dict[str, Any] = {
        "field": re.sub(r"\s+", " ", field).strip(" :："),
        "present": bool(present),
        "kind": kind,
    }
    if page is not None:
        entry["page"] = int(page)
    stats.setdefault("signature_presence", []).append(entry)


def _append_docx_diff(
    stats: dict | None,
    *,
    location: str,
    field: str = "",
    before: str = "",
    after: str = "N/A",
    reason: str = "敏感字段脱敏",
) -> None:
    if stats is None:
        return
    diffs = stats.setdefault("diff_preview", [])
    if len(diffs) >= 80:
        return
    clean_field = re.sub(r"\s+", " ", str(field or "")).strip(" :：")[:60]
    clean_before = re.sub(r"\s+", " ", str(before or "")).strip()[:120]
    diffs.append({
        "location": location,
        "field": clean_field,
        "before": clean_before,
        "before_len": len(clean_before),
        "after": str(after)[:120],
        "reason": reason,
    })


def _process_paragraph(
    paragraph,
    stats: dict | None = None,
    policy: DesensitizationPolicy | None = None,
    *,
    include_companies: bool = True,
    location: str = "段落",
) -> int:
    text = "".join(run.text for run in paragraph.runs)
    left_label = text.split(":", 1)[0].split("：", 1)[0]
    if _matches_labels(left_label, SIGNATURE_LABELS):
        removed = _remove_images(paragraph._element)
        right_val = text.split(":", 1)[1] if ":" in text else (text.split("：", 1)[1] if "：" in text else "")
        has_val = bool(right_val.strip() and right_val.strip() not in {"N/A", "/"})
        if stats is not None and (removed or has_val):
            _record_signature_presence(
                stats,
                field=left_label,
                present=True,
                kind="image" if removed else "text",
            )
            if removed:
                _append_docx_diff(
                    stats, location=location, field=left_label,
                    before="手写签名图片", after="[已移除]", reason="手写签名脱敏",
                )
    new_text = text
    ranges = sorted(
        set(list(_sensitive_ranges(text)) + list(_direct_pii_ranges(text, policy, include_companies=include_companies))),
        reverse=True,
    )
    # Merge overlapping spans before slicing from right to left
    merged_desc: list[tuple[int, int]] = []
    for s, e in ranges:
        if merged_desc and e > merged_desc[-1][0]:
            merged_desc[-1] = (min(s, merged_desc[-1][0]), max(e, merged_desc[-1][1]))
        else:
            merged_desc.append((s, e))
    for start, end in merged_desc:
        orig_frag = new_text[start:end]
        _append_docx_diff(
            stats, location=location, field=left_label if len(left_label) <= 32 else "",
            before=orig_frag, after="N/A", reason="敏感键值/实体脱敏",
        )
        new_text = new_text[:start] + "N/A" + new_text[end:]
    if new_text != text:
        _set_paragraph_text(paragraph, new_text)
        return 1
    return 0


def _compile_custom_word_pattern(word: str) -> re.Pattern[str]:
    """Compile case-insensitive matcher for a custom term, tolerating horizontal kerning spaces between CJK chars."""
    if len(word) >= 2 and any("\u4e00" <= ch <= "\u9fff" for ch in word):
        pieces = [re.escape(ch) for ch in word if not ch.isspace()]
        if len(pieces) >= 2:
            return re.compile(r"[ \t\u3000]*".join(pieces), flags=re.IGNORECASE)
    return re.compile(re.escape(word), flags=re.IGNORECASE)


def _custom_word_ranges(text: str, extra_words: tuple[str, ...] = ()):
    """Unconditionally locate user-specified custom terms anywhere in `text` (never blocked by retained labels/colons)."""
    if not text or not extra_words:
        return
    for word in extra_words:
        if not word:
            continue
        pat = _compile_custom_word_pattern(word)
        for match in pat.finditer(text):
            yield match.span()


def _partial_word_ranges(
    text: str,
    extra_words: tuple[str, ...] = (),
    *,
    include_builtin: bool = True,
):
    if include_builtin and not is_excluded(text):
        retained = [match.span(2) for match in LABEL_PATTERN.finditer(text) if not is_label(match.group(1))]
        for word in PARTIAL_REPLACE_WORDS:
            if not word:
                continue
            for match in re.finditer(re.escape(word), text, flags=re.IGNORECASE):
                if not any(start <= match.start() and match.end() <= end for start, end in retained):
                    yield match.span()
    if extra_words:
        yield from _custom_word_ranges(text, extra_words)


def _replace_spans_desc(text: str, spans: list[tuple[int, int]], replacement: str = "N/A") -> tuple[str, list[str]]:
    if not spans:
        return text, []
    desc = sorted(set(spans), reverse=True)
    merged_desc: list[tuple[int, int]] = []
    for s, e in desc:
        if merged_desc and e > merged_desc[-1][0]:
            merged_desc[-1] = (min(s, merged_desc[-1][0]), max(e, merged_desc[-1][1]))
        else:
            merged_desc.append((s, e))
    new_text = text
    frags: list[str] = []
    for start, end in merged_desc:
        frags.append(new_text[start:end])
        new_text = new_text[:start] + replacement + new_text[end:]
    return new_text, frags


def _process_partial_paragraph(
    paragraph,
    extra_words: tuple[str, ...] = (),
    stats: dict | None = None,
    location: str = "正文",
    *,
    only_extra: bool = False,
) -> int:
    run_text = "".join(run.text for run in paragraph.runs)
    full_text = paragraph.text or run_text
    target_text = run_text if full_text == run_text else full_text
    custom_spans = list(_custom_word_ranges(target_text, extra_words)) if extra_words else []
    all_spans = custom_spans if only_extra else list(_partial_word_ranges(target_text, extra_words, include_builtin=True))
    if not all_spans:
        return 0
    if stats is not None and custom_spans:
        stats["custom_term_hits"] = int(stats.get("custom_term_hits") or 0) + len(set(custom_spans))
    new_text, frags = _replace_spans_desc(target_text, all_spans, "N/A")
    is_custom_only = only_extra or bool(custom_spans)
    for frag in frags:
        _append_docx_diff(
            stats,
            location=location,
            field="自定义敏感词" if is_custom_only else "主机厂/自定义敏感词",
            before=frag,
            after="N/A",
            reason="自定义敏感词脱敏" if is_custom_only else "敏感词匹配脱敏",
        )
    if new_text != target_text:
        if full_text == run_text:
            _set_paragraph_text(paragraph, new_text)
        else:
            # Handle text inside hyperlinks / content controls (<w:hyperlink>, <w:sdt>) where direct runs miss <w:t>
            t_nodes = paragraph._p.xpath(".//*[local-name()='t']")
            if t_nodes:
                t_nodes[0].text = new_text
                for extra_t in t_nodes[1:]:
                    extra_t.text = ""
            else:
                _set_paragraph_text(paragraph, new_text)
        return 1
    return 0


def _iter_tables(container):
    """Yield tables, including tables nested in cells."""
    for table in getattr(container, "tables", []):
        yield table
        for row in table.rows:
            for cell in row.cells:
                yield from _iter_tables(cell)


def _iter_paragraphs(container):
    for paragraph in getattr(container, "paragraphs", []):
        yield paragraph
    for table in getattr(container, "tables", []):
        for row in table.rows:
            for cell in row.cells:
                yield from _iter_paragraphs(cell)


def _process_table(table, stats: dict) -> None:
    headers = table.rows[0].cells if table.rows else []
    next_first = table.rows[1].cells[0].text.strip() if len(table.rows) > 1 and table.rows[1].cells else ""
    if len(headers) > 1 and _is_column_header_row([cell.text for cell in headers], next_first):
        for index, header in enumerate(headers):
            if _is_sensitive_column_header(header.text):
                is_sig = _matches_labels(header.text, SIGNATURE_LABELS)
                for row in table.rows[1:]:
                    removed = _remove_images(row.cells[index]._tc) if is_sig else 0
                    stats["removed_images"] += removed
                    cell_txt = row.cells[index].text.strip()
                    has_val = cell_txt not in ("", "N/A", "/")
                    if is_sig:
                        _record_signature_presence(
                            stats,
                            field=header.text,
                            present=bool(removed or has_val),
                            kind="image" if removed else ("text" if has_val else "empty"),
                        )
                    if removed or has_val:
                        _append_docx_diff(
                            stats,
                            location="表格列",
                            field=header.text,
                            before=cell_txt if has_val else "签名图片",
                            after="N/A",
                            reason="手写签名脱敏" if is_sig else f"敏感列「{' '.join(header.text.split())[:24]}」",
                        )
                        _clear_cell_text(row.cells[index])
                        stats["redacted_cells"] += 1
        return
    for row_idx, row in enumerate(table.rows, 1):
        unique_cells = []
        seen = set()
        for cell in row.cells:
            if id(cell._tc) not in seen:
                seen.add(id(cell._tc))
                unique_cells.append(cell)
        for index, cell in enumerate(unique_cells[:-1]):
            text = cell.text.strip()
            # A bilingual label cell can contain a colon on each line.
            if is_excluded(text) or not _matches_labels(text, SENSITIVE_LABELS):
                continue
            target = unique_cells[index + 1]
            target_text = target.text.strip()
            is_sig = _matches_labels(text, SIGNATURE_LABELS)
            removed = _remove_images(target._tc) if is_sig else 0
            stats["removed_images"] += removed
            if is_sig and not _is_field_label(target_text):
                has_val = bool(target_text and target_text != "N/A")
                _record_signature_presence(
                    stats,
                    field=text,
                    present=bool(removed or has_val),
                    kind="image" if removed else ("text" if has_val else "empty"),
                )
            if (removed or (target_text and target_text not in ("N/A", "/"))) and not _is_field_label(target_text):
                _append_docx_diff(
                    stats,
                    location=f"表格第 {row_idx} 行",
                    field=text,
                    before=target_text if target_text else "签名图片",
                    after="N/A",
                    reason="手写签名脱敏" if is_sig else f"敏感字段「{' '.join(text.split())[:24]}」",
                )
                _clear_cell_text(target)
                stats["redacted_cells"] += 1


def desensitize_docx(
    input_path: Path,
    output_path: Path,
    *,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    clear_metadata: bool = True,
) -> dict:
    try:
        from docx import Document
    except ImportError as exc:
        raise SystemExit(
            "python-docx is required for DOCX desensitization. Install: pip install python-docx"
        ) from exc

    extra_words = normalize_custom_terms(custom_terms)
    pol = load_policy("lab-audit-report", custom_terms=extra_words)
    doc = Document(str(input_path))
    stats: dict[str, Any] = {
        "file": str(input_path),
        "type": "docx",
        "redacted_paragraphs": 0,
        "redacted_cells": 0,
        "redacted_partial_words": 0,
        "removed_images": 0,
        "signature_presence": [],
        "diff_preview": [],
        "metadata_cleared": False,
    }

    # Headers/footers: remove logos and process text.
    for section in doc.sections:
        parts = [
            section.header, section.first_page_header, section.even_page_header,
            section.footer, section.first_page_footer, section.even_page_footer,
        ]
        for part in parts:
            removed_hdr_imgs = _remove_images(part._element)
            if removed_hdr_imgs > 0:
                stats["removed_images"] += removed_hdr_imgs
                _append_docx_diff(
                    stats,
                    location="页眉/页脚",
                    field="机构或客户标识图片",
                    before=f"嵌入 Logo/图形 ×{removed_hdr_imgs}",
                    after="[已物理移除]",
                    reason="视觉敏感元素（页眉页脚标识）",
                )
            for paragraph in part.paragraphs:
                stats["redacted_partial_words"] += _process_partial_paragraph(paragraph, extra_words, stats, "页眉/页脚")
                stats["redacted_paragraphs"] += _process_paragraph(paragraph, stats, pol, location="页眉/页脚")
            for table in _iter_tables(part):
                for row in table.rows:
                    seen_hdr_tc = set()
                    u_hdr_cells = []
                    for cell in row.cells:
                        if id(cell._tc) not in seen_hdr_tc:
                            seen_hdr_tc.add(id(cell._tc))
                            u_hdr_cells.append(cell)
                    for index, cell in enumerate(u_hdr_cells):
                        prev_ret = bool(index and _matches_labels(u_hdr_cells[index - 1].text, RETAINED_LABELS))
                        for paragraph in cell.paragraphs:
                            if not prev_ret or extra_words:
                                stats["redacted_partial_words"] += _process_partial_paragraph(
                                    paragraph, extra_words, stats, "页眉/页脚表格", only_extra=prev_ret,
                                )
                            stats["redacted_paragraphs"] += _process_paragraph(
                                paragraph, stats, pol, include_companies=not prev_ret, location="页眉/页脚表格",
                            )
                _process_table(table, stats)

    # Body: partial OEM / custom words first, then labels/tables.
    for paragraph in doc.paragraphs:
        stats["redacted_partial_words"] += _process_partial_paragraph(paragraph, extra_words, stats, "正文段落")
    for table in _iter_tables(doc):
        for row in table.rows:
            seen_body_tc = set()
            u_body_cells = []
            for cell in row.cells:
                if id(cell._tc) not in seen_body_tc:
                    seen_body_tc.add(id(cell._tc))
                    u_body_cells.append(cell)
            for index, cell in enumerate(u_body_cells):
                prev_ret = bool(index and _matches_labels(u_body_cells[index - 1].text, RETAINED_LABELS))
                if prev_ret and not extra_words:
                    continue
                for paragraph in cell.paragraphs:
                    stats["redacted_partial_words"] += _process_partial_paragraph(
                        paragraph, extra_words, stats, "表格单元格", only_extra=prev_ret,
                    )

    # Only the identified value cell is cleared; adjacent fields remain intact.
    for table in _iter_tables(doc):
        _process_table(table, stats)

    # Label-value paragraphs (body + table cells).
    for paragraph in doc.paragraphs:
        stats["redacted_paragraphs"] += _process_paragraph(paragraph, stats, pol, location="正文段落")
    for table in _iter_tables(doc):
        for row_idx, row in enumerate(table.rows, 1):
            seen_tcs = set()
            unique_cells = []
            for cell in row.cells:
                if id(cell._tc) not in seen_tcs:
                    seen_tcs.add(id(cell._tc))
                    unique_cells.append(cell)
            for index, cell in enumerate(unique_cells):
                prev_retained = bool(index and _matches_labels(unique_cells[index - 1].text, RETAINED_LABELS))
                for paragraph in cell.paragraphs:
                    stats["redacted_paragraphs"] += _process_paragraph(
                        paragraph, stats, pol, include_companies=not prev_retained, location=f"表格第 {row_idx} 行",
                    )

    # Office exports picture descriptions as PDF Alt text, including source paths.
    for picture in doc.element.xpath(".//wp:docPr | .//pic:cNvPr"):
        for attribute in ("descr", "title"):
            if PICTURE_PATH_RE.search(picture.get(attribute, "")):
                picture.attrib.pop(attribute)

    if clear_metadata:
        cp = doc.core_properties
        for attr in ("author", "last_modified_by", "comments", "title", "subject", "keywords", "category"):
            try:
                setattr(cp, attr, "")
            except Exception:
                pass
        # Strip revision / comment author names in XML body
        for node in doc.element.iter():
            for attr_key in list(node.attrib):
                if attr_key.endswith("}author") or attr_key == "author":
                    node.attrib[attr_key] = ""
        stats["metadata_cleared"] = True

    # Post-redaction residual risk scan across remaining DOCX paragraphs & tables
    rem_lines: list[str] = []
    for p in doc.paragraphs:
        if p.text and p.text.strip():
            rem_lines.append(p.text)
    for tb in _iter_tables(doc):
        for r in tb.rows:
            seen_rem = set()
            for c in r.cells:
                if id(c._tc) not in seen_rem:
                    seen_rem.add(id(c._tc))
                    if c.text and c.text.strip():
                        rem_lines.append(c.text)
    stats["residual_warnings"] = scan_residual_risks("\n".join(rem_lines), pol, location="Word 文档", max_warnings=30)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return stats


def _coalesce_interleaved_lines(raw_lines: list[dict[str, Any]], pymupdf: Any) -> list[dict[str, Any]]:
    """Merge co-baseline horizontal text runs split by CJK font fallback while preserving column gaps.

    When a Word/WPS document lacks an explicit East Asian font declaration, PDF exporters (e.g.
    LibreOffice on Windows) may emit Common Han characters in one CJK font run and Simplified-only
    Han characters in a second CJK font run at the missing x-positions on the same visual line.
    MuPDF's rawdict reports those non-monotonic x runs as separate `line` entries. Coalescing
    lines that share a horizontal baseline and either interleave horizontally or abut tightly
    (`gap <= 0.25 * line_height`, without colliding character midpoints) restores true reading order
    without merging distinct table columns.
    """
    if len(raw_lines) < 2:
        return raw_lines

    n = len(raw_lines)
    parent = list(range(n))

    def _find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def _can_merge(a: dict[str, Any], b: dict[str, Any]) -> bool:
        if not a.get("horizontal", True) or not b.get("horizontal", True):
            return False
        ra, rb = a["rect"], b["rect"]
        ha, hb = ra.height, rb.height
        min_h = min(ha, hb)
        if min_h <= 0 or max(ha, hb) > min_h * 1.65:
            return False
        ym_a = 0.5 * (ra.y0 + ra.y1)
        ym_b = 0.5 * (rb.y0 + rb.y1)
        if abs(ym_a - ym_b) > min_h * 0.36:
            return False
        v_ov = min(ra.y1, rb.y1) - max(ra.y0, rb.y0)
        if v_ov < min_h * 0.5:
            return False

        # Check horizontal relationship: interleaved x-extents OR tight single-word abutment
        x_gap = max(ra.x0, rb.x0) - min(ra.x1, rb.x1)
        if x_gap > min_h * 0.24:
            return False

        # Guard against faux-bold duplicate shadow text (identical glyphs drawn at nearly identical x)
        a_mids = [0.5 * (c["bbox"][0] + c["bbox"][2]) for c in a["chars"] if not str(c.get("c", "")).isspace()]
        b_mids = [0.5 * (c["bbox"][0] + c["bbox"][2]) for c in b["chars"] if not str(c.get("c", "")).isspace()]
        if a_mids and b_mids:
            tol = max(1.2, min_h * 0.14)
            collisions = sum(1 for bm in b_mids if any(abs(bm - am) < tol for am in a_mids))
            if collisions > 0 and collisions >= min(len(a_mids), len(b_mids)) * 0.5:
                return False
        return True

    # Sort indices by vertical band so we only compare lines near the same y
    order = sorted(range(n), key=lambda idx: (round(0.5 * (raw_lines[idx]["rect"].y0 + raw_lines[idx]["rect"].y1), 1), raw_lines[idx]["rect"].x0))
    for pos, i in enumerate(order):
        ym_i = 0.5 * (raw_lines[i]["rect"].y0 + raw_lines[i]["rect"].y1)
        hi = raw_lines[i]["rect"].height
        for j in order[pos + 1:]:
            ym_j = 0.5 * (raw_lines[j]["rect"].y0 + raw_lines[j]["rect"].y1)
            if ym_j - ym_i > max(hi, raw_lines[j]["rect"].height) * 0.5:
                break
            ri, rj = _find(i), _find(j)
            if ri != rj and _can_merge(raw_lines[i], raw_lines[j]):
                parent[rj] = ri

    groups: dict[int, list[int]] = {}
    for idx in range(n):
        groups.setdefault(_find(idx), []).append(idx)
    if len(groups) == n:
        return raw_lines

    merged_out: list[dict[str, Any]] = []
    seen_roots: set[int] = set()
    for idx in range(n):
        root = _find(idx)
        if root in seen_roots:
            continue
        seen_roots.add(root)
        members = groups[root]
        if len(members) == 1:
            merged_out.append(raw_lines[idx])
            continue
        all_chars: list[dict[str, Any]] = []
        for m_idx in members:
            all_chars.extend(raw_lines[m_idx]["chars"])
        all_chars.sort(key=lambda ch: (round(0.5 * (ch["bbox"][0] + ch["bbox"][2]), 2), ch["bbox"][0]))
        rect = pymupdf.Rect(all_chars[0]["bbox"])
        for ch in all_chars[1:]:
            rect |= pymupdf.Rect(ch["bbox"])
        max_h = max(raw_lines[m_idx]["rect"].height for m_idx in members)
        split_gap = max(3.5, max_h * 0.35)
        span_texts: list[str] = []
        span_items: list[tuple[str, Any]] = []
        cur_chars: list[dict[str, Any]] = []
        for ch in all_chars:
            if cur_chars and (ch["bbox"][0] - cur_chars[-1]["bbox"][2]) > split_gap:
                seg_txt = "".join(c["c"] for c in cur_chars).strip()
                if seg_txt:
                    s_rect = pymupdf.Rect(cur_chars[0]["bbox"])
                    for c_it in cur_chars[1:]:
                        s_rect |= pymupdf.Rect(c_it["bbox"])
                    span_texts.append(seg_txt)
                    span_items.append((seg_txt, s_rect))
                cur_chars = [ch]
            else:
                cur_chars.append(ch)
        if cur_chars:
            seg_txt = "".join(c["c"] for c in cur_chars).strip()
            if seg_txt:
                s_rect = pymupdf.Rect(cur_chars[0]["bbox"])
                for c_it in cur_chars[1:]:
                    s_rect |= pymupdf.Rect(c_it["bbox"])
                span_texts.append(seg_txt)
                span_items.append((seg_txt, s_rect))
        merged_out.append({
            "text": "".join(ch["c"] for ch in all_chars),
            "rect": rect,
            "chars": all_chars,
            "span_texts": span_texts,
            "span_items": span_items,
            "horizontal": True,
        })
    return merged_out


def _extract_page_rawdict_lines(page: Any, pymupdf: Any, flags: int) -> list[dict[str, Any]]:
    raw_lines: list[dict[str, Any]] = []
    for block in page.get_text("rawdict", flags=flags).get("blocks", []):
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            chars = [char for span in spans for char in span.get("chars", [])]
            text = "".join(char["c"] for char in chars)
            if text.strip() and chars:
                span_texts = []
                span_items = []
                for span in spans:
                    s_txt = "".join(char["c"] for char in span.get("chars", [])).strip()
                    span_texts.append(s_txt)
                    if s_txt and span.get("bbox"):
                        span_items.append((s_txt, pymupdf.Rect(span["bbox"])))
                ldir = line.get("dir") or (1.0, 0.0)
                is_horiz = (
                    int(line.get("wmode") or 0) == 0
                    and abs(float(ldir[0]) - 1.0) < 0.1
                    and abs(float(ldir[1])) < 0.1
                )
                raw_lines.append({
                    "text": text,
                    "rect": pymupdf.Rect(line["bbox"]),
                    "chars": chars,
                    "span_texts": span_texts,
                    "span_items": span_items,
                    "horizontal": is_horiz,
                })
    return _coalesce_interleaved_lines(raw_lines, pymupdf)


def _find_page_tables(page: Any) -> Any:
    """Run deterministic vector/line table detection without pymupdf_layout ONNX BoxRFDGNN."""
    try:
        return page.find_tables(use_layout=False)
    except TypeError:
        return page.find_tables()


def _redact_pdf_text(page, rects: list, stats: dict) -> None:
    if not rects:
        return
    for rect in rects:
        page.add_redact_annot(rect, fill=(0, 0, 0))
    page.apply_redactions(images=0, graphics=0)
    stats["redacted_regions"] += len(rects)


def _signature_regions_with_labels(page, lines: list, pymupdf) -> list[tuple[str, Any]]:
    """Locate signature value cells from their labels and actual table borders, returning `(label, rect)`."""
    horizontal, vertical = [], []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            segments = []
            if item[0] == "l":
                segments = [(item[1], item[2])]
            elif item[0] == "re":
                rect = item[1]
                segments = [(rect.tl, rect.tr), (rect.bl, rect.br), (rect.tl, rect.bl), (rect.tr, rect.br)]
            for start, end in segments:
                if abs(start.y - end.y) < 0.5:
                    horizontal.append((start.y, min(start.x, end.x), max(start.x, end.x)))
                if abs(start.x - end.x) < 0.5:
                    vertical.append((start.x, min(start.y, end.y), max(start.y, end.y)))
    regions: list[tuple[str, Any]] = []
    for line in lines:
        label = line["text"].split(":", 1)[0].split("：", 1)[0]
        if not _matches_labels(label, SIGNATURE_LABELS):
            continue
        area = line["rect"]
        center_x = (area.x0 + area.x1) / 2
        dividers = sorted({x for x, start, end in vertical if start <= area.y0 + 1 and end >= area.y1 + 2})
        left = max((x for x in dividers if x < center_x), default=None)
        right = min((x for x in dividers if x > center_x), default=None)
        if left is None or right is None:
            continue
        edges = sorted({y for y, start, end in horizontal
                        if y >= area.y1 and start <= left + 1 and end >= right - 1})
        if len(edges) >= 2:
            top, bottom = edges[:2]
            regions.append((label.strip(), pymupdf.Rect(left + 1, top + 1, right - 1, bottom - 1)))
    return regions


def _signature_regions(page, lines: list, pymupdf) -> list:
    """Backward-compatible wrapper returning signature cell rects."""
    return [rect for _label, rect in _signature_regions_with_labels(page, lines, pymupdf)]


def _cell_text_from_lines(cell, lines: list[dict], cache: dict) -> str:
    """Extract text inside a table cell from pre-parsed rawdict lines (avoids repeated MuPDF reparsing)."""
    key = (round(cell.x0, 2), round(cell.y0, 2), round(cell.x1, 2), round(cell.y1, 2))
    cached = cache.get(key)
    if cached is not None:
        return cached
    cx0, cy0, cx1, cy1 = cell.x0, cell.y0, cell.x1, cell.y1
    parts: list[str] = []
    for line in lines:
        rect = line["rect"]
        if rect.y1 < cy0 or rect.y0 > cy1 or rect.x1 < cx0 or rect.x0 > cx1:
            continue
        if (
            rect.x0 >= cx0 - 0.5
            and rect.x1 <= cx1 + 0.5
            and rect.y0 >= cy0 - 0.5
            and rect.y1 <= cy1 + 0.5
        ):
            snippet = line["text"].strip()
            if snippet:
                parts.append(snippet)
        else:
            chars = []
            for ch in line["chars"]:
                bx0, by0, bx1, by1 = ch["bbox"]
                mx = (bx0 + bx1) * 0.5
                my = (by0 + by1) * 0.5
                if cx0 <= mx <= cx1 and cy0 <= my <= cy1:
                    chars.append(ch["c"])
            snippet = "".join(chars).strip()
            if snippet:
                parts.append(snippet)
    result = "\n".join(parts).strip()
    cache[key] = result
    return result


def _page_needs_table_detection(
    lines: list[dict],
    has_technical_header: bool,
    technical_hints: list,
    extra_words_lower: tuple[str, ...] = (),
) -> bool:
    """Return True only when a page has sensitive-label or partial-word candidates that table analysis can affect."""
    words_lower = PARTIAL_REPLACE_WORDS_LOWER + extra_words_lower
    # Avoid broad tokens like "no." (which appear in "Page No." / "Report No." on every page)
    # so pure data/curve/photo pages skip expensive PyMuPDF `find_tables()` completely.
    _TABLE_MULTILINE_HINTS = ("有限公司", "股份有限", "co.,", "gmbh", "供应商", "生产商", "地址", "road,", "street,")
    for line in lines:
        low = line["text"].casefold()
        if any(word in low for word in words_lower) or any(h in low for h in _TABLE_MULTILINE_HINTS):
            return True
        if "no." in low and re.search(r"\bno\.\s*\d", low) and any(
            addr_kw in low for addr_kw in ("road", "rd.", "street", "avenue", "district", "county", "province")
        ):
            return True

    candidates: list[tuple[str, object]] = []
    for line in lines:
        text, rect = line["text"], line["rect"]
        if _is_technical_dut_line(text, rect, has_technical_header, technical_hints):
            continue
        lv_match = LABEL_VALUE_RE.match(text)
        inline_rhs = lv_match.group(2).strip() if lv_match else ""
        has_single_cell_inline_val = bool(
            inline_rhs
            and "  " not in inline_rhs
            and "\t" not in inline_rhs
            and not _matches_labels(inline_rhs, FIELD_LABELS)
        )
        if not has_single_cell_inline_val:
            if is_label(text):
                return True
            if any(True for _ in _sensitive_ranges(text)):
                return True
        span_items = line.get("span_items")
        if span_items:
            n_spans = len(span_items)
            for s_idx, (seg, s_rect) in enumerate(span_items):
                if not seg or not is_label(seg):
                    continue
                seg_lv = LABEL_VALUE_RE.match(seg)
                seg_rhs = seg_lv.group(2).strip() if seg_lv else ""
                if seg_rhs and "  " not in seg_rhs and "\t" not in seg_rhs and not _matches_labels(seg_rhs, FIELD_LABELS):
                    continue
                if _is_bare_dut(seg):
                    if _is_technical_dut_line(seg, s_rect, has_technical_header, technical_hints):
                        continue
                    prev_tight = s_idx > 0 and (s_rect.x0 - span_items[s_idx - 1][1].x1) < 4.0 and not _matches_labels(span_items[s_idx - 1][0], FIELD_LABELS)
                    next_tight = (s_idx + 1 < n_spans) and (span_items[s_idx + 1][1].x0 - s_rect.x1) < 4.0 and not _matches_labels(span_items[s_idx + 1][0], FIELD_LABELS)
                    if prev_tight or next_tight:
                        continue
                return True
        else:
            for seg in line.get("span_texts", ()):
                if not seg or not is_label(seg):
                    continue
                seg_lv = LABEL_VALUE_RE.match(seg)
                seg_rhs = seg_lv.group(2).strip() if seg_lv else ""
                if seg_rhs and "  " not in seg_rhs and "\t" not in seg_rhs and not _matches_labels(seg_rhs, FIELD_LABELS):
                    continue
                if _is_bare_dut(seg) and _is_technical_dut_line(seg, rect, has_technical_header, technical_hints):
                    continue
                return True
        if "  " in text or "\t" in text:
            for seg in re.split(r"(?: {2,}|\t+)", text):
                if seg and is_label(seg):
                    return True
        clean = LABEL_SEPARATORS.sub("", text.split(":", 1)[0].split("：", 1)[0]).casefold()
        if clean and len(clean) <= 24:
            candidates.append((clean, rect))

    if len(candidates) > 1:
        candidates.sort(key=lambda item: (round(item[1].y0, 1), round(item[1].x0, 1)))
        for i, (c1, r1) in enumerate(candidates):
            if not any(tok.startswith(c1) for tok in SENSITIVE_LABEL_TOKENS):
                continue
            acc = c1
            for j in range(i + 1, min(len(candidates), i + 4)):
                c2, r2 = candidates[j]
                if r2.y0 - r1.y1 > 60 or abs(r2.x0 - r1.x0) > 120:
                    continue
                acc_next = acc + c2
                if _matches_labels(acc_next, SENSITIVE_LABELS) and not is_excluded(acc_next):
                    return True
                if any(tok.startswith(acc_next) for tok in SENSITIVE_LABEL_TOKENS):
                    acc = acc_next
    return False


def _detect_region_signature_presence(page, region, lines: list[dict], pymupdf) -> tuple[bool, str]:
    """Detect whether a signature region contains an image, widget, or text BEFORE redaction (zero PII)."""
    for widget in list(page.widgets() or []):
        if region.intersects(widget.rect):
            return True, "widget"
    for info in page.get_image_info():
        bbox = info.get("bbox")
        if bbox and region.intersects(pymupdf.Rect(bbox)):
            return True, "image"
    for line in lines:
        mid = (line["rect"].tl + line["rect"].br) / 2
        if region.contains(mid) and line["text"].strip() not in {"", "N/A", "/"}:
            return True, "text"
    return False, "empty"


def desensitize_pdf(
    input_path: Path,
    output_path: Path,
    max_pages: int | None = None,
    tables: bool = False,
    clear_metadata: bool = False,
    *,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    manual_boxes: list[dict[str, Any]] | None = None,
    enable_ocr: bool = False,
    ocr_model_dir: str | Path | None = None,
    ocr_cache_dir: Path | None = None,
    ocr_disabled_boxes: set[str] | None = None,
    ocr_runner: Callable[[Any], list[dict[str, Any]]] | None = None,
    policy: DesensitizationPolicy | None = None,
    scan_residual: bool = False,
    progress_callback: Callable[[int, str], None] | None = None,
    safe_raster_fallback: bool = False,
) -> dict:
    with _PYMUPDF_LOCK:
        return _desensitize_pdf_unlocked(
            input_path,
            output_path,
            max_pages=max_pages,
            tables=tables,
            clear_metadata=clear_metadata,
            custom_terms=custom_terms,
            manual_boxes=manual_boxes,
            enable_ocr=enable_ocr,
            ocr_model_dir=ocr_model_dir,
            ocr_cache_dir=ocr_cache_dir,
            ocr_disabled_boxes=ocr_disabled_boxes,
            ocr_runner=ocr_runner,
            policy=policy,
            scan_residual=scan_residual,
            progress_callback=progress_callback,
            safe_raster_fallback=safe_raster_fallback,
        )


desensitize_pdf._is_default_desensitize_pdf = True  # type: ignore[attr-defined]


def _render_safe_raster_page(
    src_page,
    safe_out_doc,
    lines: list[dict[str, Any]],
    redaction_rects: list[Any],
    pymupdf,
    *,
    dpi: int = 165,
) -> None:
    """Rasterize one page, paint solid black over all redaction rects, and rebuild a clean PDF page."""
    import io as _io
    from PIL import Image, ImageDraw

    pw, ph = float(src_page.rect.width), float(src_page.rect.height)
    padded_rects = [
        pymupdf.Rect(
            max(0.0, r.x0 - 1.2),
            max(0.0, r.y0 - 1.2),
            min(pw, r.x1 + 1.2),
            min(ph, r.y1 + 1.2),
        )
        for r in redaction_rects
        if not r.is_empty
    ]
    pix = src_page.get_pixmap(dpi=dpi, alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), bytes(pix.samples))
    if padded_rects:
        draw = ImageDraw.Draw(img)
        sx = pix.width / max(1.0, pw)
        sy = pix.height / max(1.0, ph)
        for r in padded_rects:
            draw.rectangle(
                [int(r.x0 * sx), int(r.y0 * sy), int(round(r.x1 * sx)), int(round(r.y1 * sy))],
                fill=(0, 0, 0),
            )
    buf = _io.BytesIO()
    img.save(buf, format="JPEG", quality=85, optimize=True)
    new_page = safe_out_doc.new_page(width=pw, height=ph)
    new_page.insert_image(pymupdf.Rect(0.0, 0.0, pw, ph), stream=buf.getvalue())

    # Re-attach invisible searchable text ONLY for characters not intersecting any redaction rect
    for ln in lines:
        l_rect = ln["rect"]
        if not any(l_rect.intersects(r) for r in padded_rects):
            kept_txt = ln["text"].strip()
            if kept_txt:
                fs = max(6.0, min(24.0, float(l_rect.height) * 0.82))
                try:
                    new_page.insert_text(
                        (float(l_rect.x0), float(l_rect.y1 - l_rect.height * 0.15)),
                        kept_txt,
                        fontsize=fs,
                        fontname="china-ss",
                        render_mode=3,
                    )
                except Exception:
                    pass
            continue
        chars = ln.get("chars") or []
        kept_chars: list[dict[str, Any]] = []
        for ch in chars:
            cb = pymupdf.Rect(ch["bbox"])
            if not any(cb.intersects(r) for r in padded_rects):
                kept_chars.append(ch)
            elif kept_chars:
                seg_txt = "".join(c["c"] for c in kept_chars).strip()
                if seg_txt:
                    c0 = pymupdf.Rect(kept_chars[0]["bbox"])
                    fs = max(6.0, min(24.0, float(c0.height) * 0.82))
                    try:
                        new_page.insert_text(
                            (float(c0.x0), float(c0.y1 - c0.height * 0.15)),
                            seg_txt,
                            fontsize=fs,
                            fontname="china-ss",
                            render_mode=3,
                        )
                    except Exception:
                        pass
                kept_chars = []
        if kept_chars:
            seg_txt = "".join(c["c"] for c in kept_chars).strip()
            if seg_txt:
                c0 = pymupdf.Rect(kept_chars[0]["bbox"])
                fs = max(6.0, min(24.0, float(c0.height) * 0.82))
                try:
                    new_page.insert_text(
                        (float(c0.x0), float(c0.y1 - c0.height * 0.15)),
                        seg_txt,
                        fontsize=fs,
                        fontname="china-ss",
                        render_mode=3,
                    )
                except Exception:
                    pass


def _desensitize_pdf_unlocked(
    input_path: Path,
    output_path: Path,
    max_pages: int | None = None,
    tables: bool = False,
    clear_metadata: bool = False,
    *,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    manual_boxes: list[dict[str, Any]] | None = None,
    enable_ocr: bool = False,
    ocr_model_dir: str | Path | None = None,
    ocr_cache_dir: Path | None = None,
    ocr_disabled_boxes: set[str] | None = None,
    ocr_runner: Callable[[Any], list[dict[str, Any]]] | None = None,
    policy: DesensitizationPolicy | None = None,
    scan_residual: bool = False,
    progress_callback: Callable[[int, str], None] | None = None,
    safe_raster_fallback: bool = False,
) -> dict:
    try:
        import pymupdf
    except ImportError:
        try:
            import fitz as pymupdf  # type: ignore
        except ImportError as exc:
            raise SystemExit("PyMuPDF is required for PDF desensitization. Install: pip install pymupdf") from exc

    extra_words = normalize_custom_terms(custom_terms)
    extra_words_lower = tuple(w.casefold() for w in extra_words)
    pol = policy or load_policy("lab-audit-report", custom_terms=extra_words)

    manual_by_page: dict[int, list[list[float]]] = {}
    for mb in manual_boxes or []:
        if not isinstance(mb, dict):
            continue
        if not mb.get("enabled", True):
            continue
        page_no = mb.get("page")
        nb = normalize_bbox(mb.get("bbox"))
        if isinstance(page_no, int) and page_no >= 1 and nb is not None:
            manual_by_page.setdefault(page_no, []).append(nb)

    doc = pymupdf.open(str(input_path))
    try:
        stats: dict[str, Any] = {
            "file": str(input_path),
            "type": "pdf",
            "pages": doc.page_count,
            "redacted_regions": 0,
            "removed_header_images": 0,
            "redacted_signatures": 0,
            "removed_signature_widgets": 0,
            "manual_redacted_boxes": 0,
            "custom_term_hits": 0,
            "ocr_status": "disabled",
            "ocr_boxes": [],
            "page_ocr_raw": {},
            "signature_presence": [],
            "table_pages": 0,
            "skipped_corrupt_xrefs": 0,
            "metadata_cleared": False,
        }
        limit = doc.page_count if max_pages is None else min(doc.page_count, max_pages)
        ocr_statuses_seen: set[str] = set()
        safe_out_doc = pymupdf.open() if safe_raster_fallback else None
        if safe_raster_fallback:
            stats["safe_raster_fallback"] = True
        import time as _time
        last_progress_ts = 0.0

        # Pre-count repeated body images across pages WITHOUT `xrefs=True` (in LibreOffice PDFs with
        # shared /XObject dictionaries, `get_image_info(xrefs=True)` hashes all 500+ document images on
        # EVERY page -> O(P * I) minutes!). Instead, group by fast metadata signature `(w, h, cs, bpc, size)`
        # in O(P) (~0.4s for 230 pages) and compute `hashes=True` digest ONLY for repeated candidates.
        repeated_body_digests: set[Any] = set()
        repeated_digest_sensitive: dict[Any, bool] = {}
        cached_page_img_infos: dict[int, list[dict[str, Any]]] = {}
        if enable_ocr and limit >= 3:
            shape_page_indices: dict[tuple[Any, ...], list[int]] = {}
            for p_idx in range(limit):
                pg = doc[p_idx]
                ph_lim = pg.rect.height
                infos = pg.get_image_info()
                cached_page_img_infos[p_idx] = infos
                if ph_lim <= 0:
                    continue
                seen_shapes: set[tuple[Any, ...]] = set()
                for inf in infos:
                    bb = inf.get("bbox")
                    if not bb or bb[3] <= ph_lim * 0.16 or bb[1] >= ph_lim * 0.92:
                        continue
                    shp = (
                        inf.get("width"),
                        inf.get("height"),
                        inf.get("colorspace"),
                        inf.get("bpc"),
                        inf.get("size"),
                    )
                    if shp not in seen_shapes:
                        seen_shapes.add(shp)
                        shape_page_indices.setdefault(shp, []).append(p_idx)
            min_repeat = max(3, min(5, limit))
            candidate_pages = {
                p_idx
                for shp, p_list in shape_page_indices.items()
                if len(p_list) >= min_repeat
                for p_idx in p_list
            }
            if candidate_pages:
                digest_pages: dict[Any, int] = {}
                for p_idx in sorted(candidate_pages):
                    pg = doc[p_idx]
                    ph_lim = pg.rect.height
                    h_infos = pg.get_image_info(hashes=True, xrefs=False)
                    cached_page_img_infos[p_idx] = h_infos
                    seen_dig: set[Any] = set()
                    for inf in h_infos:
                        bb = inf.get("bbox")
                        dig = inf.get("digest")
                        if not dig or not bb or dig in seen_dig:
                            continue
                        if not (bb[3] <= ph_lim * 0.16 or bb[1] >= ph_lim * 0.92):
                            seen_dig.add(dig)
                            digest_pages[dig] = digest_pages.get(dig, 0) + 1
                repeated_body_digests = {dig for dig, cnt in digest_pages.items() if cnt >= min_repeat}

        for page_index in range(limit):
            page = doc[page_index]
            page_no = page_index + 1
            if progress_callback is not None:
                now_ts = _time.monotonic()
                if page_index == 0 or page_no == limit or (now_ts - last_progress_ts) >= 0.5:
                    pct = 24 + int(((page_index + 0.35) / max(1, limit)) * 54)
                    try:
                        progress_callback(pct, f"正在擦除正文与表格敏感信息（第 {page_no}/{limit} 页）…")
                    except Exception:
                        pass
                    last_progress_ts = now_ts
            rects = []

            flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
            lines = _extract_page_rawdict_lines(page, pymupdf, flags)
            labeled_sig_regions = _signature_regions_with_labels(page, lines, pymupdf) if any(
                _matches_labels(line["text"].split(":", 1)[0].split("：", 1)[0], SIGNATURE_LABELS) for line in lines
            ) else []
            for sig_label, sig_rect in labeled_sig_regions:
                present, kind = _detect_region_signature_presence(page, sig_rect, lines, pymupdf)
                _record_signature_presence(stats, field=sig_label, present=present, kind=kind, page=page_no)
            signature_regions = [rect for _lbl, rect in labeled_sig_regions]

            has_technical_header = _is_technical_header(" ".join(line["text"] for line in lines))
            technical_hints = [(line["text"], line["rect"]) for line in lines]

            def text_rect(line, start=0, end=None):
                chars = line["chars"][start:end]
                rect = pymupdf.Rect(chars[0]["bbox"])
                for char in chars[1:]:
                    rect |= pymupdf.Rect(char["bbox"])
                # Tighten vertical bounds to avoid touching glyphs on adjacent lines.
                inset = rect.height * 0.2
                return pymupdf.Rect(rect.x0, rect.y0 + inset, rect.x1, rect.y1 - inset)

            table_cells = []
            handled_cells = []
            retained_lines = set()
            cell_text_cache: dict = {}
            if tables and _page_needs_table_detection(lines, has_technical_header, technical_hints, extra_words_lower):
                try:
                    found = _find_page_tables(page)
                except Exception:
                    found = None
                if found is not None and found.tables:
                    stats["table_pages"] += 1
                    for table in found.tables:
                        headers = [
                            pymupdf.Rect(cell)
                            for cell in table.rows[0].cells
                            if cell is not None and _cell_text_from_lines(pymupdf.Rect(cell), lines, cell_text_cache)
                        ] if table.rows else []
                        header_texts = [_cell_text_from_lines(cell, lines, cell_text_cache) for cell in headers]
                        next_first_txt = ""
                        if len(table.rows) > 1:
                            first_c = next((pymupdf.Rect(c) for c in table.rows[1].cells if c is not None), None)
                            if first_c is not None:
                                next_first_txt = _cell_text_from_lines(first_c, lines, cell_text_cache)
                        sensitive_headers = []
                        if _is_column_header_row(header_texts, next_first_txt):
                            sensitive_headers = [h for h, text in zip(headers, header_texts) if _is_sensitive_column_header(text)]
                            handled_cells.extend(headers)
                        column_exempt_lines = set()
                        for row_index, row in enumerate(table.rows):
                            cells = [pymupdf.Rect(cell) for cell in row.cells if cell is not None]
                            table_cells.extend(cells)
                            for index, cell in enumerate(cells[:-1]):
                                label = _cell_text_from_lines(cell, lines, cell_text_cache)
                                sensitive = is_label(label)
                                if not (sensitive or _matches_labels(label, RETAINED_LABELS)) or (LABEL_VALUE_RE.match(label) and LABEL_VALUE_RE.match(label).group(2).strip()):
                                    continue
                                if _is_technical_dut_line(label, cell, has_technical_header, technical_hints):
                                    continue
                                target = cells[index + 1]
                                value = _cell_text_from_lines(target, lines, cell_text_cache)
                                # A time separator in a date is not an inline field label.
                                date_value = _FORM_DATE_VALUE.fullmatch("".join(value.split()))
                                if not value or value == "N/A" or (not date_value and _is_field_label(value)):
                                    continue
                                handled_cells.append(cell)
                                exempt = False
                                check_identity = False
                                if row_index and sensitive_headers and not sensitive:
                                    normalized = LABEL_SEPARATORS.sub("", label).casefold()
                                    if date_value and any(term in normalized for term in ("日期", "有效期", "date")):
                                        exempt = True
                                    elif _matches_labels(label, MATERIAL_LABELS):
                                        # A material value is free text: never exempt an aligned supplier cell.
                                        overlapping = [h for h in sensitive_headers if h.x0 < target.x1 and h.x1 > target.x0]
                                        check_identity = bool(overlapping)
                                        sensitive = any(_aligned_sensitive_value(cell, target, h) for h in overlapping)
                                        exempt = not sensitive
                                for line in lines:
                                    center = (line["rect"].tl + line["rect"].br) / 2
                                    if target.contains(center):
                                        if sensitive:
                                            rects.append(text_rect(line) & target)
                                        elif not check_identity:
                                            retained_lines.add(id(line))
                                    if exempt and (cell.contains(center) or target.contains(center)):
                                        column_exempt_lines.add(id(line))

                        for header in sensitive_headers:
                            column = pymupdf.Rect(header.x0, header.y1, header.x1, table.bbox[3])
                            for line in lines:
                                if id(line) in column_exempt_lines:
                                    continue
                                target = text_rect(line) & column
                                if not target.is_empty:
                                    rects.append(target)

            for line in lines:
                text, area = line["text"], line["rect"]
                inline_reaches_eol = False
                for start, end in _sensitive_ranges(text):
                    rects.append(text_rect(line, start, end))
                    if text[end:].strip() == "":
                        inline_reaches_eol = True
                if inline_reaches_eol and (area.x1 - area.x0) >= 200:
                    inline_cell = next((c for c in table_cells if c.contains((area.tl + area.br) / 2)), None)
                    right_margin_limit = (inline_cell.x1 - 28.0) if inline_cell is not None else (page.rect.width * 0.78)
                    if area.x1 >= right_margin_limit:
                        inline_peers = lines if inline_cell is None else [
                            other for other in lines if inline_cell.contains((other["rect"].tl + other["rect"].br) / 2)
                        ]
                        prev_inline_y1 = area.y1
                        wrapped_inline = sorted(
                            (other for other in inline_peers if other is not line and other["rect"].y0 >= area.y1 - 1.5),
                            key=lambda other: (other["rect"].y0, other["rect"].x0),
                        )
                        for cont in wrapped_inline:
                            c_txt = cont["text"].strip()
                            if (
                                cont["rect"].y0 - prev_inline_y1 > 11.0
                                or not c_txt
                                or c_txt in ("N/A", "/")
                                or ":" in c_txt
                                or "：" in c_txt
                                or _is_field_label(c_txt)
                                or is_excluded(c_txt)
                                or re.match(r"^(?:第\s*\d+\s*页|\d+[.、)）]\s|\d+\.\d+)", c_txt)
                                or cont["rect"].x0 < area.x0 - 6.0
                                or cont["rect"].x1 > area.x1 + 16.0
                            ):
                                break
                            rects.append(text_rect(cont))
                            prev_inline_y1 = max(prev_inline_y1, cont["rect"].y1)
                for start, end in _direct_pii_ranges(text, pol, include_companies=False):
                    rects.append(text_rect(line, start, end))
                sensitive = is_label(text)
                if not (sensitive or _matches_labels(text, RETAINED_LABELS)) or (LABEL_VALUE_RE.match(text) and LABEL_VALUE_RE.match(text).group(2).strip()):
                    continue
                if _is_technical_dut_line(text, area, has_technical_header, technical_hints):
                    continue
                if any(cell.contains((area.tl + area.br) / 2) for cell in handled_cells):
                    continue
                cell = next((cell for cell in table_cells if cell.contains((area.tl + area.br) / 2)), None)
                if cell is not None and _matches_labels(_cell_text_from_lines(cell, lines, cell_text_cache), FIELD_LABELS):
                    cell = None
                peers = lines if cell is None else [other for other in lines
                    if cell.contains((other["rect"].tl + other["rect"].br) / 2)]
                # A label inside a value-bearing cell cannot reach neighboring cells.
                candidates = sorted((other for other in peers if other is not line
                    and other["rect"].x0 >= area.x1
                    and min(area.y1, other["rect"].y1) > max(area.y0, other["rect"].y0)),
                    key=lambda other: other["rect"].x0)
                if candidates and not _is_field_label(candidates[0]["text"]):
                    first = candidates[0]
                    row_targets = []
                    for target in candidates:
                        if abs(target["rect"].x0 - first["rect"].x0) > 2 or _is_field_label(target["text"]):
                            break
                        row_targets.append(target)
                        if target["text"].strip() != "N/A":
                            if sensitive:
                                rects.append(text_rect(target))
                            else:
                                retained_lines.add(id(target))
                    if row_targets:
                        val_x0 = first["rect"].x0
                        prev_y1 = max(t["rect"].y1 for t in row_targets)
                        wrapped_below = sorted(
                            (other for other in peers
                             if other is not line and other not in row_targets and other["rect"].y0 >= prev_y1 - 1.5),
                            key=lambda other: (other["rect"].y0, other["rect"].x0),
                        )
                        for cont in wrapped_below:
                            c_txt = cont["text"].strip()
                            if cont["rect"].y0 - prev_y1 > 16.0:
                                break
                            has_left_peer = any(
                                p is not cont
                                and p["rect"].x0 < val_x0 - 6.0
                                and min(p["rect"].y1, cont["rect"].y1) > max(p["rect"].y0, cont["rect"].y0)
                                for p in peers
                            )
                            if (
                                has_left_peer
                                or abs(cont["rect"].x0 - val_x0) > 8.0
                                or not c_txt
                                or ":" in c_txt
                                or "：" in c_txt
                                or _is_field_label(c_txt)
                                or is_excluded(c_txt)
                            ):
                                break
                            if c_txt != "N/A":
                                if sensitive:
                                    rects.append(text_rect(cont))
                                else:
                                    retained_lines.add(id(cont))
                            prev_y1 = max(prev_y1, cont["rect"].y1)
                else:
                    # A stacked value must align with this label and precede any new field.
                    below = sorted((other for other in peers if other["rect"].y0 >= area.y1
                        and (cell is not None or abs(other["rect"].x0 - area.x0) <= 2)), key=lambda other: other["rect"].y0)
                    prev_below_y1 = area.y1
                    first_below = True
                    for target in below:
                        t_txt = target["text"].strip()
                        max_gap = 40.0 if first_below else 14.0
                        if (
                            _is_field_label(t_txt)
                            or (not first_below and (":" in t_txt or "：" in t_txt or is_excluded(t_txt)))
                            or (cell is None and target["rect"].y0 - prev_below_y1 > max_gap)
                        ):
                            break
                        if t_txt != "N/A":
                            if sensitive:
                                rects.append(text_rect(target))
                            else:
                                retained_lines.add(id(target))
                        prev_below_y1 = max(prev_below_y1, target["rect"].y1)
                        first_below = False

            # Detect company names and addresses wrapped across multiple narrow lines inside one table cell.
            # Re-join sub-cells that PyMuPDF split vertically inside a single drawn border box.
            drawn_horiz: list[tuple[float, float, float]] = []
            if table_cells:
                for drawing in page.get_drawings():
                    for item in drawing.get("items", ()):
                        segs = []
                        if item[0] == "l":
                            segs = [(item[1], item[2])]
                        elif item[0] == "re":
                            r_box = item[1]
                            segs = [(r_box.tl, r_box.tr), (r_box.bl, r_box.br)]
                        for p_a, p_b in segs:
                            if abs(p_a.y - p_b.y) < 1.5 and abs(p_b.x - p_a.x) > 12.0:
                                drawn_horiz.append((p_a.y, min(p_a.x, p_b.x), max(p_a.x, p_b.x)))
            handled_keys = {
                (round(c.x0, 1), round(c.y0, 1), round(c.x1, 1), round(c.y1, 1))
                for c in handled_cells
            }
            col_buckets: dict[tuple[float, float], list] = {}
            seen_raw_ckeys: set[tuple[float, float, float, float]] = set()
            for cell in table_cells:
                ckey = (round(cell.x0, 1), round(cell.y0, 1), round(cell.x1, 1), round(cell.y1, 1))
                if ckey in seen_raw_ckeys or ckey in handled_keys:
                    continue
                seen_raw_ckeys.add(ckey)
                col_buckets.setdefault((round(cell.x0, 1), round(cell.x1, 1)), []).append(cell)
            merged_cells: list = []
            for (_cx0, _cx1), bucket in col_buckets.items():
                bucket.sort(key=lambda c: c.y0)
                cur = pymupdf.Rect(bucket[0])
                for nxt in bucket[1:]:
                    has_border_between = any(
                        (cur.y1 - 2.5) <= hy <= (nxt.y0 + 2.5)
                        and hx0 <= cur.x0 + 6.0
                        and hx1 >= cur.x1 - 6.0
                        for hy, hx0, hx1 in drawn_horiz
                    )
                    if not has_border_between and (nxt.y0 - cur.y1) <= 12.0:
                        cur = pymupdf.Rect(min(cur.x0, nxt.x0), cur.y0, max(cur.x1, nxt.x1), max(cur.y1, nxt.y1))
                    else:
                        merged_cells.append(cur)
                        cur = pymupdf.Rect(nxt)
                merged_cells.append(cur)

            for cell in merged_cells:
                c_lines = [
                    ln for ln in lines
                    if cell.contains((ln["rect"].tl + ln["rect"].br) / 2)
                ]
                if len(c_lines) < 2 or any(id(ln) in retained_lines for ln in c_lines):
                    continue
                c_lines.sort(key=lambda ln: (round(ln["rect"].y0, 1), round(ln["rect"].x0, 1)))
                if _is_field_label("\n".join(ln["text"].strip() for ln in c_lines)):
                    continue
                seg_offsets: list[tuple[int, int, dict]] = []
                pieces: list[str] = []
                cursor = 0
                for ln in c_lines:
                    piece = ln["text"]
                    if not piece:
                        continue
                    # Ensure ASCII words across line breaks stay separated unless mid-word wrapped,
                    # while keeping CJK contiguous across line wraps.
                    if (
                        pieces
                        and not pieces[-1].endswith((" ", "\t", "-", "("))
                        and pieces[-1][-1].isascii()
                        and piece[0].isascii()
                        and piece[0].isupper()
                    ):
                        pieces.append(" ")
                        cursor += 1
                    pieces.append(piece)
                    seg_offsets.append((cursor, cursor + len(piece), ln))
                    cursor += len(piece)
                joined_cell = "".join(pieces)
                if not joined_cell.strip():
                    continue
                cell_spans: list[tuple[int, int]] = [
                    (s, e) for s, e, _org in find_sensitive_company_spans(joined_cell, pol)
                ]
                for rx in (CN_ADDRESS_RE, EN_ADDRESS_RE, EMAIL_RE, CN_MOBILE_RE, CN_LANDLINE_RE):
                    for m in rx.finditer(joined_cell):
                        cell_spans.append(m.span())
                if extra_words:
                    for cs, ce in _custom_word_ranges(joined_cell, extra_words):
                        cell_spans.append((cs, ce))
                for ms, me in cell_spans:
                    for ls, le, ln in seg_offsets:
                        ovs = max(ms, ls)
                        ove = min(me, le)
                        if ove > ovs:
                            rects.append(text_rect(ln, ovs - ls, ove - ls))

            for line in lines:
                if id(line) not in retained_lines:
                    for start, end, _org in find_sensitive_company_spans(line["text"], pol):
                        rects.append(text_rect(line, start, end))
                    for start, end in _partial_word_ranges(line["text"], (), include_builtin=True):
                        rects.append(text_rect(line, start, end))
                if extra_words:
                    for start, end in _custom_word_ranges(line["text"], extra_words):
                        rects.append(text_rect(line, start, end))
                        stats["custom_term_hits"] += 1
            if extra_words and len(lines) >= 2:
                sorted_lns = sorted(lines, key=lambda x: (round(x["rect"].x0 / 20.0), x["rect"].y0))
                for idx_l in range(len(sorted_lns) - 1):
                    l1, l2 = sorted_lns[idx_l], sorted_lns[idx_l + 1]
                    if abs(l2["rect"].x0 - l1["rect"].x0) <= 18.0 and -2.0 <= (l2["rect"].y0 - l1["rect"].y1) <= 16.0:
                        t1 = l1["text"].rstrip()
                        t2 = l2["text"].lstrip()
                        lead_ws = len(l2["text"]) - len(t2)
                        pair_txt = t1 + t2
                        for ps, pe in _custom_word_ranges(pair_txt, extra_words):
                            if ps < len(t1) < pe:
                                rects.append(text_rect(l1, ps, len(t1)))
                                rects.append(text_rect(l2, lead_ws, lead_ws + (pe - len(t1))))
                                stats["custom_term_hits"] += 1
            page_all_redactions: list[Any] = list(rects)
            if not safe_raster_fallback:
                _redact_pdf_text(page, rects, stats)
            else:
                stats["redacted_regions"] += len(rects)

            if not safe_raster_fallback:
                for widget in list(page.widgets() or []):
                    if any(region.intersects(widget.rect) for region in signature_regions):
                        page.delete_widget(widget)
                        stats["removed_signature_widgets"] += 1
                for annotation in list(page.annots() or []):
                    if any(region.intersects(annotation.rect) for region in signature_regions):
                        page.delete_annot(annotation)
                for region in signature_regions:
                    page.add_redact_annot(region, fill=(0, 0, 0))
                if signature_regions:
                    page.apply_redactions(images=1, graphics=2)
                    stats["redacted_signatures"] += len(signature_regions)
                    stats["redacted_regions"] += len(signature_regions)
            elif signature_regions:
                page_all_redactions.extend(signature_regions)
                stats["redacted_signatures"] += len(signature_regions)
                stats["redacted_regions"] += len(signature_regions)

            image_rects = []
            body_image_regions: list[tuple[float, float, float, float]] = []
            unchecked_repeated_digests: list[Any] = []
            seen_image_boxes = set()
            has_body_images = False
            # Header/footer logo images: redact images in the top/bottom bands.
            # Note: fetch fresh `get_image_info` if text/signature redactions modified page streams,
            # otherwise reuse pre-pass infos (and only pass hashes=True when repeated candidates exist).
            if (not safe_raster_fallback and (rects or signature_regions)) or page_index not in cached_page_img_infos:
                page_infos = page.get_image_info(hashes=bool(repeated_body_digests), xrefs=False)
            else:
                page_infos = cached_page_img_infos[page_index]
            for info in page_infos:
                bbox = info.get("bbox")
                if not bbox:
                    continue
                rect = pymupdf.Rect(bbox)
                if (rect.y1 <= page.rect.height * 0.16
                        or rect.y0 >= page.rect.height * 0.92):
                    key = (round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2))
                    if key not in seen_image_boxes:
                        seen_image_boxes.add(key)
                        image_rects.append(rect)
                        stats["removed_header_images"] += 1
                else:
                    dig = info.get("digest")
                    if dig and dig in repeated_body_digests:
                        known_sens = repeated_digest_sensitive.get(dig)
                        if known_sens is False:
                            continue
                        if known_sens is None:
                            unchecked_repeated_digests.append(dig)
                    has_body_images = True
                    clipped = rect & page.rect
                    if not clipped.is_empty and page.rect.width > 0 and page.rect.height > 0:
                        body_image_regions.append((
                            max(0.0, clipped.x0 / page.rect.width),
                            max(0.0, clipped.y0 / page.rect.height),
                            min(1.0, clipped.x1 / page.rect.width),
                            min(1.0, clipped.y1 / page.rect.height),
                        ))

            if not safe_raster_fallback:
                for rect in image_rects:
                    page.add_redact_annot(rect, fill=(0, 0, 0))
                if image_rects:
                    page.apply_redactions(images=2, graphics=0)
                    stats["redacted_regions"] += len(image_rects)
            elif image_rects:
                page_all_redactions.extend(image_rects)
                stats["redacted_regions"] += len(image_rects)

            # L2 Offline OCR on scanned pages (no text layer) or pages containing body images
            if enable_ocr and (not lines or has_body_images):
                if progress_callback is not None:
                    pct_ocr = 24 + int(((page_index + 0.9) / max(1, limit)) * 54)
                    try:
                        progress_callback(pct_ocr, f"正在执行嵌图视觉脱敏（第 {page_no}/{limit} 页）…")
                    except Exception:
                        pass
                page_raw_ocr: list[dict[str, Any]] = []
                ocr_boxes, ocr_st = detect_pdf_page_ocr_boxes(
                    page,
                    pol,
                    ocr_model_dir=ocr_model_dir,
                    ocr_cache_dir=ocr_cache_dir,
                    disabled_box_ids=ocr_disabled_boxes,
                    ocr_runner=ocr_runner,
                    image_regions=body_image_regions if lines else None,
                    raw_out=page_raw_ocr,
                )
                if page_raw_ocr:
                    stats["page_ocr_raw"][str(page_no)] = page_raw_ocr
                if extra_words and ocr_boxes:
                    stats["custom_term_hits"] += sum(
                        1 for ob in ocr_boxes if ob.get("enabled", True) and ob.get("category") == "custom_term"
                    )
                if unchecked_repeated_digests and ocr_st in {"ok", "cached"}:
                    if not ocr_boxes:
                        for dig in unchecked_repeated_digests:
                            repeated_digest_sensitive[dig] = False
                    elif len(unchecked_repeated_digests) == len(body_image_regions):
                        for dig in unchecked_repeated_digests:
                            repeated_digest_sensitive[dig] = True
                ocr_statuses_seen.add(ocr_st)
                if ocr_boxes:
                    stats["ocr_boxes"].extend(ocr_boxes)
                    pw, ph = page.rect.width, page.rect.height
                    ocr_rects_page = []
                    for ob in ocr_boxes:
                        if not ob.get("enabled", True):
                            continue
                        bx0, by0, bx1, by1 = ob["bbox"]
                        ocr_rects_page.append(pymupdf.Rect(bx0 * pw, by0 * ph, bx1 * pw, by1 * ph))
                    if ocr_rects_page:
                        if not safe_raster_fallback:
                            for o_rect in ocr_rects_page:
                                page.add_redact_annot(o_rect, fill=(0, 0, 0))
                            page.apply_redactions(images=2, graphics=0)
                        else:
                            page_all_redactions.extend(ocr_rects_page)
                        stats["redacted_regions"] += len(ocr_rects_page)

            # L3 User manual redaction boxes (physical pixel + text erasure)
            page_manual = manual_by_page.get(page_no)
            if page_manual:
                pw, ph = page.rect.width, page.rect.height
                man_rects = [pymupdf.Rect(bx0 * pw, by0 * ph, bx1 * pw, by1 * ph) for bx0, by0, bx1, by1 in page_manual]
                if not safe_raster_fallback:
                    for m_rect in man_rects:
                        page.add_redact_annot(m_rect, fill=(0, 0, 0))
                    page.apply_redactions(images=2, graphics=2)
                else:
                    page_all_redactions.extend(man_rects)
                stats["manual_redacted_boxes"] += len(page_manual)
                stats["redacted_regions"] += len(page_manual)

            if safe_out_doc is not None:
                _render_safe_raster_page(page, safe_out_doc, lines, page_all_redactions, pymupdf)

        if enable_ocr:
            if "ok" in ocr_statuses_seen or "cached" in ocr_statuses_seen:
                stats["ocr_status"] = "ok"
            elif "models_unavailable" in ocr_statuses_seen:
                stats["ocr_status"] = "models_unavailable"
            else:
                stats["ocr_status"] = "skipped_no_images"

        target_doc = safe_out_doc if safe_out_doc is not None else doc
        if safe_out_doc is None:
            # Tagged PDF exports can retain Office picture descriptions outside the page content.
            for xref in range(1, doc.xref_length()):
                try:
                    if doc.xref_get_key(xref, "S") != ("name", "/Figure"):
                        continue
                    for key in ("Alt", "T"):
                        kind, description = doc.xref_get_key(xref, key)
                        if kind == "string" and PICTURE_PATH_RE.search(description):
                            doc.xref_set_key(xref, key, "null")
                except Exception:
                    stats["skipped_corrupt_xrefs"] += 1
                    continue

        if clear_metadata:
            target_doc.set_metadata({})
            try:
                target_doc.del_xml_metadata()
            except Exception:
                pass
            stats["metadata_cleared"] = True

        if scan_residual:
            warnings_all: list[dict[str, Any]] = []
            for p_idx in range(target_doc.page_count if safe_out_doc is not None else limit):
                p_txt = target_doc[p_idx].get_text("text") or ""
                if p_txt.strip():
                    warnings_all.extend(
                        scan_residual_risks(p_txt, pol, location=f"第 {p_idx + 1} 页", max_warnings=10)
                    )
                if len(warnings_all) >= 50:
                    break
            stats["residual_warnings"] = warnings_all[:50]
            stats["residual_scanned"] = True

        output_path.parent.mkdir(parents=True, exist_ok=True)
        if safe_out_doc is not None:
            safe_out_doc.save(str(output_path), deflate=True)
        else:
            doc.save(str(output_path), garbage=4, deflate=True)
        return stats
    finally:
        if "safe_out_doc" in locals() and safe_out_doc is not None:
            safe_out_doc.close()
        doc.close()


def overlay_pdf_custom_redactions(
    base_desensitized_pdf: Path,
    output_path: Path,
    *,
    base_meta: dict[str, Any] | None = None,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    manual_boxes: list[dict[str, Any]] | None = None,
    page_ocr_raw: dict[str, list[dict[str, Any]]] | None = None,
    ocr_cache_dir: Path | None = None,
    ocr_model_dir: str | Path | None = None,
    scan_residual: bool = True,
) -> dict[str, Any]:
    with _PYMUPDF_LOCK:
        return _overlay_pdf_custom_redactions_unlocked(
            base_desensitized_pdf,
            output_path,
            base_meta=base_meta,
            custom_terms=custom_terms,
            manual_boxes=manual_boxes,
            page_ocr_raw=page_ocr_raw,
            ocr_cache_dir=ocr_cache_dir,
            ocr_model_dir=ocr_model_dir,
            scan_residual=scan_residual,
        )


def _overlay_pdf_custom_redactions_unlocked(
    base_desensitized_pdf: Path,
    output_path: Path,
    *,
    base_meta: dict[str, Any] | None = None,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    manual_boxes: list[dict[str, Any]] | None = None,
    page_ocr_raw: dict[str, list[dict[str, Any]]] | None = None,
    ocr_cache_dir: Path | None = None,
    ocr_model_dir: str | Path | None = None,
    scan_residual: bool = True,
) -> dict[str, Any]:
    """Fast reversible overlay of `custom_terms` and `manual_boxes` onto an already-desensitized base PDF.

    Skips LibreOffice conversion, `find_tables()`, signature border tracing, and repeated 150-DPI
    page rendering so adding/editing custom keywords completes in ~0.1–0.3s even on 60+ page reports.
    """
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf  # type: ignore

    import shutil as _shutil

    extra_words = normalize_custom_terms(custom_terms)
    pol = load_policy("lab-audit-report", custom_terms=extra_words)

    manual_by_page: dict[int, list[list[float]]] = {}
    for mb in manual_boxes or []:
        if not isinstance(mb, dict) or not mb.get("enabled", True):
            continue
        p_no = mb.get("page")
        nb = normalize_bbox(mb.get("bbox"))
        if isinstance(p_no, int) and p_no >= 1 and nb is not None:
            manual_by_page.setdefault(p_no, []).append(nb)

    meta_src = dict(base_meta or {})
    base_ocr_boxes = [dict(b) for b in (meta_src.get("ocr_boxes") or []) if isinstance(b, dict)]
    existing_box_ids = {str(b.get("box_id") or "") for b in base_ocr_boxes}

    # Fast zero-edit shortcut when user cleared all custom terms and manual boxes
    if not extra_words and not manual_by_page:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if base_desensitized_pdf.resolve() != output_path.resolve():
            _shutil.copy2(base_desensitized_pdf, output_path)
        stats = {
            **meta_src,
            "file": str(base_desensitized_pdf),
            "type": "pdf",
            "manual_redacted_boxes": 0,
            "custom_term_hits": 0,
            "ocr_boxes": base_ocr_boxes,
        }
        stats.pop("page_ocr_raw", None)
        return stats

    doc = pymupdf.open(str(base_desensitized_pdf))
    try:
        added_regions = 0
        added_manual = 0
        custom_hits = 0
        merged_ocr_boxes = list(base_ocr_boxes)
        flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES

        for page_index in range(doc.page_count):
            page_no = page_index + 1
            page = doc[page_index]
            pw, ph = page.rect.width, page.rect.height

            if extra_words:
                # Quick page text pre-filter before full rawdict character bbox parsing
                # (check required character presence too so font-fallback interleaved runs are never skipped)
                quick_txt = page.get_text("text") or ""
                quick_low = quick_txt.casefold()
                has_char_cand = bool(
                    quick_low
                    and any(
                        all(ch in quick_low for ch in set(w.casefold()) if not ch.isspace())
                        for w in extra_words
                    )
                )

                if has_char_cand:
                    lines = _extract_page_rawdict_lines(page, pymupdf, flags)

                    def _rect_for(line_obj, s_idx: int, e_idx: int):
                        sub = line_obj["chars"][s_idx:e_idx]
                        r = pymupdf.Rect(sub[0]["bbox"])
                        for c_item in sub[1:]:
                            r |= pymupdf.Rect(c_item["bbox"])
                        ins = r.height * 0.18
                        return pymupdf.Rect(r.x0, r.y0 + ins, r.x1, r.y1 - ins)

                    text_rects = []
                    for ln in lines:
                        for s_idx, e_idx in _custom_word_ranges(ln["text"], extra_words):
                            text_rects.append(_rect_for(ln, s_idx, e_idx))
                            custom_hits += 1

                    # Handle multi-line wrapped custom terms across vertically adjacent lines in the same column
                    if len(lines) >= 2:
                        sorted_lns = sorted(lines, key=lambda x: (round(x["rect"].x0 / 20.0), x["rect"].y0))
                        for idx_l in range(len(sorted_lns) - 1):
                            l1, l2 = sorted_lns[idx_l], sorted_lns[idx_l + 1]
                            if abs(l2["rect"].x0 - l1["rect"].x0) <= 18.0 and -2.0 <= (l2["rect"].y0 - l1["rect"].y1) <= 16.0:
                                t1 = l1["text"].rstrip()
                                t2 = l2["text"].lstrip()
                                lead_ws = len(l2["text"]) - len(t2)
                                pair_txt = t1 + t2
                                for ps, pe in _custom_word_ranges(pair_txt, extra_words):
                                    if ps < len(t1) < pe:
                                        text_rects.append(_rect_for(l1, ps, len(t1)))
                                        text_rects.append(_rect_for(l2, lead_ws, lead_ws + (pe - len(t1))))
                                        custom_hits += 1

                    if text_rects:
                        for r in text_rects:
                            page.add_redact_annot(r, fill=(0, 0, 0))
                        page.apply_redactions(images=0, graphics=0)
                        added_regions += len(text_rects)

                # Match custom terms against cached page OCR tokens (0 ONNX / 0 pixmap render!)
                raw_ocr_list: list[dict[str, Any]] | None = None
                if page_ocr_raw is not None:
                    raw_ocr_list = page_ocr_raw.get(str(page_no)) or []
                elif not quick_txt.strip() and ocr_cache_dir is not None:
                    # Pure scanned page without saved page_ocr_raw: check disk OCR cache
                    new_ocr_boxes, _ = detect_pdf_page_ocr_boxes(
                        page, pol, ocr_model_dir=ocr_model_dir, ocr_cache_dir=ocr_cache_dir,
                    )
                    ocr_rects = []
                    for ob in new_ocr_boxes:
                        bid = str(ob.get("box_id") or "")
                        if bid not in existing_box_ids and ob.get("enabled", True):
                            existing_box_ids.add(bid)
                            merged_ocr_boxes.append(ob)
                            bx0, by0, bx1, by1 = ob["bbox"]
                            ocr_rects.append(pymupdf.Rect(bx0 * pw, by0 * ph, bx1 * pw, by1 * ph))
                            if ob.get("category") == "custom_term":
                                custom_hits += 1
                    if ocr_rects:
                        for r in ocr_rects:
                            page.add_redact_annot(r, fill=(0, 0, 0))
                        page.apply_redactions(images=2, graphics=0)
                        added_regions += len(ocr_rects)

                if raw_ocr_list:
                    ocr_rects = []
                    for idx_o, raw_it in enumerate(raw_ocr_list):
                        o_txt = str(raw_it.get("text") or "").strip()
                        nb = normalize_bbox(raw_it.get("bbox"))
                        if not o_txt or nb is None:
                            continue
                        c_spans = find_custom_term_spans(o_txt, extra_words)
                        if not c_spans:
                            continue
                        bid = _make_box_id(f"p{page_no}", idx_o, nb)
                        if bid not in existing_box_ids:
                            existing_box_ids.add(bid)
                            merged_ocr_boxes.append({
                                "box_id": bid,
                                "page": page_no,
                                "source": "ocr",
                                "enabled": True,
                                "bbox": nb,
                                "category": "custom_term",
                                "reason": f"命中敏感词「{c_spans[0][2]}」",
                                "confidence": raw_it.get("confidence"),
                                "matched_text_masked": _mask_preview_label(o_txt),
                            })
                        bx0, by0, bx1, by1 = nb
                        ocr_rects.append(pymupdf.Rect(bx0 * pw, by0 * ph, bx1 * pw, by1 * ph))
                        custom_hits += 1
                    if ocr_rects:
                        for r in ocr_rects:
                            page.add_redact_annot(r, fill=(0, 0, 0))
                        page.apply_redactions(images=2, graphics=0)
                        added_regions += len(ocr_rects)

            page_manual = manual_by_page.get(page_no)
            if page_manual:
                for bx0, by0, bx1, by1 in page_manual:
                    page.add_redact_annot(pymupdf.Rect(bx0 * pw, by0 * ph, bx1 * pw, by1 * ph), fill=(0, 0, 0))
                page.apply_redactions(images=2, graphics=2)
                added_manual += len(page_manual)
                added_regions += len(page_manual)

        warnings_all: list[dict[str, Any]] = list(meta_src.get("residual_warnings") or [])
        if scan_residual:
            warnings_all = []
            for p_idx in range(doc.page_count):
                p_txt = doc[p_idx].get_text("text") or ""
                if p_txt.strip():
                    warnings_all.extend(
                        scan_residual_risks(p_txt, pol, location=f"第 {p_idx + 1} 页", max_warnings=10)
                    )
                if len(warnings_all) >= 50:
                    break

        output_path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(output_path), garbage=1, deflate=True)
        base_regions = int(meta_src.get("redacted_regions") or 0)
        stats = {
            **meta_src,
            "file": str(base_desensitized_pdf),
            "type": "pdf",
            "pages": doc.page_count,
            "redacted_regions": base_regions + added_regions,
            "manual_redacted_boxes": added_manual,
            "custom_term_hits": custom_hits,
            "ocr_boxes": merged_ocr_boxes,
            "residual_warnings": warnings_all[:50],
            "residual_scanned": bool(scan_residual),
            "metadata_cleared": True,
        }
        stats.pop("page_ocr_raw", None)
        return stats
    finally:
        doc.close()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Locally desensitize a PDF or DOCX report before LLM processing.")
    parser.add_argument("input", help="Input .docx or .pdf")
    parser.add_argument("--out", required=True, help="Output desensitized file")
    parser.add_argument("--report", help="Optional JSON report path")
    parser.add_argument("--max-pages", type=int, help="Limit PDF pages (testing only)")
    parser.add_argument("--tables", action="store_true", help="Also redact PDF table cells (slower)")
    parser.add_argument("--custom-terms", default="", help="Comma/newline separated extra sensitive terms")
    parser.add_argument("--ocr", action="store_true", help="Enable offline L2 OCR visual redaction on scanned/image PDF pages")
    parser.add_argument("--scan-residual", action="store_true", help="Run post-redaction residual risk scan")
    parser.add_argument("--options-json", help="JSON file with structured desensitize_pdf options")
    parser.add_argument("--progress-stdout", action="store_true", help="Emit tab-delimited PROGRESS lines to stdout")
    parser.add_argument("--safe-raster-fallback", action="store_true", help="Rebuild clean rasterized pages without MuPDF apply_redactions")
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.out)
    if not input_path.is_file():
        raise SystemExit(f"File not found: {input_path}")
    suffix = input_path.suffix.lower()
    if suffix == ".docx":
        stats = desensitize_docx(input_path, output_path, custom_terms=args.custom_terms)
    elif suffix in {".doc", ".wps"}:
        audit_scripts = Path(__file__).resolve().parents[2] / "audit-report" / "scripts"
        if str(audit_scripts) not in sys.path:
            sys.path.insert(0, str(audit_scripts))
        from extract_report import ensure_docx_file
        with tempfile.TemporaryDirectory(prefix="desens-legacy-word-") as tmp_dir:
            converted_docx = ensure_docx_file(input_path, Path(tmp_dir))
            stats = desensitize_docx(converted_docx, output_path, custom_terms=args.custom_terms)
    elif suffix == ".pdf":
        opts: dict[str, Any] = {}
        if args.options_json:
            opts = json.loads(Path(args.options_json).read_text(encoding="utf-8"))
        progress_cb: Callable[[int, str], None] | None = None
        if args.progress_stdout:
            def _emit_progress(pct: int, msg: str) -> None:
                clean_msg = str(msg or "").replace("\r", " ").replace("\n", " ").replace("\t", " ")
                print(f"__ATLAS_PROGRESS__\t{int(pct)}\t{clean_msg}", flush=True)
            progress_cb = _emit_progress
        ocr_cache_raw = opts.get("ocr_cache_dir")
        disabled_raw = opts.get("ocr_disabled_boxes")
        stats = desensitize_pdf(
            input_path,
            output_path,
            opts.get("max_pages", args.max_pages),
            bool(opts.get("tables", args.tables)),
            clear_metadata=bool(opts.get("clear_metadata", True)),
            custom_terms=opts.get("custom_terms", args.custom_terms),
            manual_boxes=opts.get("manual_boxes"),
            enable_ocr=bool(opts.get("enable_ocr", args.ocr)),
            ocr_model_dir=opts.get("ocr_model_dir"),
            ocr_cache_dir=Path(ocr_cache_raw) if ocr_cache_raw else None,
            ocr_disabled_boxes=set(disabled_raw) if isinstance(disabled_raw, list) else None,
            scan_residual=bool(opts.get("scan_residual", args.scan_residual)),
            progress_callback=progress_cb,
            safe_raster_fallback=bool(opts.get("safe_raster_fallback", args.safe_raster_fallback)),
        )
    else:
        raise SystemExit("Only .docx and .pdf are supported; use desensitize_bundle.py for all formats.")

    if args.report:
        Path(args.report).write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.progress_stdout:
        print(f"[OK] {output_path}")
        print(json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
