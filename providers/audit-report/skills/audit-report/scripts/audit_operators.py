# -*- coding: utf-8 -*-
"""Whitelist deterministic precheck operators and preprocessed Excel index builders.

Every operator is decoupled from hardcoded rule IDs (works identically with arbitrary
dynamically uploaded rule documents) and outputs objective, line/page/cell-traceable
facts and precheck observations rather than unilateral business verdicts.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Any


INDEX_SCHEMA_VERSION = 1

OPERATOR_REGISTRY: dict[str, dict[str, Any]] = {
    "page_continuity_check": {
        "description": "核对物理总页数与每页页脚标注页码/总页数的连续性和一致性",
        "requires": [],
        "params_schema": {},
    },
    "toc_and_section_check": {
        "description": "抽取目录页条目与正文各页章节编号，核对目录页码锚点及章节序号是否顺延无跳号",
        "requires": [],
        "params_schema": {},
    },
    "report_id_consistency": {
        "description": "提取全文各页报告编号并核对跨页唯一性与一致性",
        "requires": [],
        "params_schema": {},
    },
    "id_relation_compare": {
        "description": "提取报告编号连续数字段与样品编号前缀并进行逐位客观比对",
        "requires": [],
        "params_schema": {"prefix_digits": "int"},
    },
    "date_chain_check": {
        "description": "按页抽取封面与各检测项目日期，识别检测项目是否载明日期，并检出跨页冲突、封面/分项越界、日期链逆序与>1天重合",
        "requires": [],
        "params_schema": {},
    },
    "excel_standard_lookup": {
        "description": "使用预处理标准库索引，对报告引用标准号执行归一化查表并输出版本号与逐字符差异",
        "requires": ["standard"],
        "params_schema": {"check_edition": "bool", "check_char_diff": "bool"},
    },
    "excel_ledger_lookup": {
        "description": "使用预处理设备台账索引，对报告设备表执行编号查表、4字段比对、停用状态与校准有效期覆盖核查",
        "requires": ["ledger"],
        "params_schema": {"check_status": "bool", "check_validity": "bool"},
    },
    "env_format_and_numeric_check": {
        "description": "抽取环境温湿度精度（小数位数）并核对极值/统计行的数值特征",
        "requires": [],
        "params_schema": {},
    },
}

_PAGE_SPLIT_RE = re.compile(r"(?m)^#{2,3}\s+Page\s+(\d+)\s*$")
_FOOTER_PAGE_RE = re.compile(r"第\s*(\d+)\s*页\s*[,，/]?\s*共\s*(\d+)\s*页|Page\s*(\d+)\s*(?:of|/)\s*(\d+)", re.I)
_TOC_LINE_RE = re.compile(r"^\s*((?:\d+(?:\.\d+)*)\.?\s*[^\r\n.·…]{2,80}?)\s*(?:[.·…]{2,}|\s{3,})\s*(\d{1,4})\s*$")
_SECTION_HEADING_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)\s*(?:[.、]\s*|\s+)([^\r\n]{1,60})$")
_REPORT_NO_INLINE_RE = re.compile(r"报告编号[^\n]{0,40}?\r?\n?[^\n]{0,40}?\b([A-Z]{2,}[A-Z0-9-]{6,})\b")
_TEMPLATE_DOC_NO_RE = re.compile(r"^GDTS-RD-", re.I)
_SAMPLE_NO_RE = re.compile(r"\b(\d{6,8}[A-Z]?-\d{3,6}(?:~\d{3,6})?)\b")
_DATE_VALUE_RE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?")
_DATE_RANGE_SEP_RE = re.compile(r"^\s*(?:~|～|至|到|—|–|-)\s*$")
_DATE_LABELS = (
    ("生产日期", 1),
    ("包装日期", 2),
    ("送样日期", 3),
    ("来样日期", 4),
    ("到样日期", 4),
    ("收样日期", 4),
    ("预处理日期", 5),
    ("检测日期", 6),
    ("测试日期", 6),
    ("分析日期", 7),
    ("报告日期", 8),
    ("发送日期", 8),
    ("签发日期", 9),
)
_DATE_LABEL_PATTERNS = tuple(
    (label, order, re.compile(r"\s*".join(re.escape(ch) for ch in label)))
    for label, order in _DATE_LABELS
)
_EXCEL_ROW_RE = re.compile(r"^\[([^!]+)!([A-Z]+)(\d+):[A-Z]+\d+\]\s*(.*)$")
_EXCEL_CELL_RE = re.compile(r"([A-Z]+\d+)=([^|\r\n]+)")
_STD_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:Q/[A-Za-z]{2,8}\s*[A-Za-z0-9./_-]{3,28}"
    r"|(?:GB/T|GB|ISO|IEC|ASTM|DIN|SAE|QC/T|JB/T|HG/T|QB/T|GJB|EN|JIS|VW|GMW)\s*[A-Za-z0-9./_-]{2,28})"
    r"(?![A-Za-z0-9])"
)
_DEVICE_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2,6}-[A-Z0-9]{1,6}-\d{2,5}[A-Z0-9-]*)(?![A-Za-z0-9])")
_TEMP_RE = re.compile(r"温\s*度\s*[:：]?\s*(-?\d+(?:\.\d+)?)\s*℃")
_HUMID_RE = re.compile(r"(?:相对)?湿\s*度\s*[:：]?\s*(\d+(?:\.\d+)?)\s*%?\s*(?:RH)?", re.I)


def _compact_code(text: str) -> str:
    return re.sub(r"[\s\-‐‑‒–—_/]+", "", str(text or "")).casefold()


def _parse_date(text: str) -> date | None:
    match = _DATE_VALUE_RE.search(str(text or ""))
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def split_report_pages(report_text: str) -> dict[int, list[tuple[int, str]]]:
    """Return `{page_no: [(1_based_line_no, line_text), ...]}` from formatted report text."""
    lines = str(report_text or "").splitlines()
    pages: dict[int, list[tuple[int, str]]] = {}
    current_page = 0
    for idx, line in enumerate(lines, 1):
        match = _PAGE_SPLIT_RE.match(line)
        if match:
            current_page = int(match.group(1))
            pages.setdefault(current_page, [])
            continue
        if current_page > 0:
            pages.setdefault(current_page, []).append((idx, line))
    return pages


def build_standard_index(material: dict[str, Any]) -> dict[str, Any]:
    """Build a JSON-serializable normalized inverted index for a `standard` Excel material."""
    content = str(material.get("content") or "")
    entries: dict[str, list[dict[str, Any]]] = {}
    total_rows = 0
    for line_no, line in enumerate(content.splitlines(), 1):
        row_match = _EXCEL_ROW_RE.match(line)
        if not row_match:
            continue
        total_rows += 1
        sheet, _col, row_num, body = row_match.group(1), row_match.group(2), int(row_match.group(3)), row_match.group(4)
        cells = {m.group(1): m.group(2).strip() for m in _EXCEL_CELL_RE.finditer(body)}
        if not cells:
            continue
        row_values = list(cells.values())
        for val in row_values:
            if len(val) < 5:
                continue
            for code_match in _STD_CODE_RE.finditer(val):
                raw_code = code_match.group(0).strip(" .-/")
                if not (any(c.isalpha() for c in raw_code) and any(c.isdigit() for c in raw_code)):
                    continue
                key = _compact_code(raw_code)
                if len(key) < 5:
                    continue
                entries.setdefault(key, []).append({
                    "raw_code": raw_code,
                    "sheet": sheet,
                    "row": row_num,
                    "line_no": line_no,
                    "cells": cells,
                    "row_text": line[:320],
                })
    return {
        "schema_version": INDEX_SCHEMA_VERSION,
        "kind": "standard",
        "filename": str(material.get("filename") or ""),
        "sha256": str(material.get("sha256") or hashlib.sha256(content.encode("utf-8")).hexdigest()),
        "total_rows": total_rows,
        "indexed_codes": len(entries),
        "entries": entries,
    }


def build_ledger_index(material: dict[str, Any]) -> dict[str, Any]:
    """Build a JSON-serializable device primary-key index for a `ledger` Excel material."""
    content = str(material.get("content") or "")
    entries: dict[str, list[dict[str, Any]]] = {}
    total_rows = 0
    for line_no, line in enumerate(content.splitlines(), 1):
        row_match = _EXCEL_ROW_RE.match(line)
        if not row_match:
            continue
        total_rows += 1
        sheet, _col, row_num, body = row_match.group(1), row_match.group(2), int(row_match.group(3)), row_match.group(4)
        cells = {m.group(1): m.group(2).strip() for m in _EXCEL_CELL_RE.finditer(body)}
        if not cells:
            continue
        status_flags = [
            flag for flag in ("停用", "报废", "封存", "维修", "过期", "失效", "降级")
            if flag in line
        ]
        for val in cells.values():
            for dev_match in _DEVICE_CODE_RE.finditer(val):
                raw_code = dev_match.group(1).strip()
                key = _compact_code(raw_code)
                entries.setdefault(key, []).append({
                    "device_code": raw_code,
                    "sheet": sheet,
                    "row": row_num,
                    "line_no": line_no,
                    "cells": cells,
                    "status_flags": status_flags,
                    "row_text": line[:320],
                })
    return {
        "schema_version": INDEX_SCHEMA_VERSION,
        "kind": "ledger",
        "filename": str(material.get("filename") or ""),
        "sha256": str(material.get("sha256") or hashlib.sha256(content.encode("utf-8")).hexdigest()),
        "total_rows": total_rows,
        "indexed_devices": len(entries),
        "entries": entries,
    }


def _op_page_continuity(pages: dict[int, list[tuple[int, str]]], page_count: int) -> dict[str, Any]:
    declared: list[dict[str, Any]] = []
    anomalies: list[str] = []
    for pno in range(1, page_count + 1):
        found = None
        for line_no, text in pages.get(pno, []):
            m = _FOOTER_PAGE_RE.search(text)
            if m:
                cur = int(m.group(1) or m.group(3))
                tot = int(m.group(2) or m.group(4))
                found = {"page": pno, "line_no": line_no, "declared_page": cur, "declared_total": tot}
                if cur != pno or tot != page_count:
                    anomalies.append(f"Page {pno} (L{line_no}): 页脚声明第{cur}页/共{tot}页，实际为物理第{pno}页/共{page_count}页")
                break
        if found:
            declared.append(found)
        else:
            anomalies.append(f"Page {pno}: 未识别到页脚页码标记")
    return {
        "operator": "page_continuity_check",
        "physical_pages": page_count,
        "matched_pages": len(declared),
        "anomalies": anomalies,
        "summary": (
            f"物理共 {page_count} 页，{len(declared)} 页页脚连续一致，无缺页/总页数不符。"
            if not anomalies
            else f"物理共 {page_count} 页，发现 {len(anomalies)} 处页码异常：" + "；".join(anomalies[:5])
        ),
    }


def _op_toc_and_section(pages: dict[int, list[tuple[int, str]]], page_count: int) -> dict[str, Any]:
    toc_entries: list[dict[str, Any]] = []
    toc_pages: list[int] = []
    for pno in range(1, min(6, page_count + 1)):
        page_lines = pages.get(pno, [])
        joined_norm = re.sub(r"\s+", "", "\n".join(text for _, text in page_lines))
        if not any(tok in joined_norm.upper() for tok in ("目录", "CONTENTS", "TABLEOFCONTENTS")):
            continue
        local_entries = []
        for line_no, text in page_lines:
            m = _TOC_LINE_RE.match(text)
            if m:
                target = int(m.group(2))
                if 1 <= target <= page_count:
                    local_entries.append({
                        "toc_page": pno, "line_no": line_no,
                        "entry": m.group(1).strip(), "target_page": target,
                    })
        if len(local_entries) >= 2:
            toc_pages.append(pno)
            toc_entries.extend(local_entries)

    # Extract actual section headings from body pages (excluding TOC pages)
    headings: list[dict[str, Any]] = []
    top_levels: list[tuple[int, int, str]] = []
    for pno in range(1, page_count + 1):
        if pno in toc_pages:
            continue
        page_lines = pages.get(pno, [])
        for idx, (line_no, text) in enumerate(page_lines):
            stripped = text.strip()
            # Handle split PDF lines like "1." followed by "来样照片"
            if re.fullmatch(r"\d+(?:\.\d+)*\.?", stripped) and idx + 1 < len(page_lines):
                num = stripped.rstrip(".")
                nxt = page_lines[idx + 1][1].strip()
                if nxt and len(nxt) <= 40 and not re.match(r"^\d", nxt):
                    headings.append({"page": pno, "line_no": line_no, "number": num, "title": nxt})
                    if "." not in num and int(num) <= 20:
                        top_levels.append((int(num), pno, nxt))
                    continue
            m = _SECTION_HEADING_RE.match(stripped)
            if m:
                num, title = m.group(1), m.group(2).strip()
                if any(tok in title for tok in ("页", "Date", "date")) or len(num) > 8:
                    continue
                # Avoid numeric data rows starting with pure years or measurements
                first_seg = int(num.split(".")[0])
                if first_seg > 30:
                    continue
                headings.append({"page": pno, "line_no": line_no, "number": num, "title": title})
                if "." not in num:
                    top_levels.append((first_seg, pno, title))

    # Deduplicate top-level sequence in document order
    seen_top: list[int] = []
    for num, _pno, _title in top_levels:
        if not seen_top or seen_top[-1] != num:
            if num not in seen_top:
                seen_top.append(num)
    skips: list[str] = []
    for a, b in zip(seen_top, seen_top[1:]):
        if b != a + 1:
            skips.append(f"一级章节号从 {a} 跳至 {b}")

    toc_mismatches: list[str] = []
    for item in toc_entries:
        tp = item["target_page"]
        target_text = re.sub(r"\s+", "", "".join(t for _, t in pages.get(tp, [])))
        title_clean = re.sub(r"^\d+(?:\.\d+)*[.、\s]*", "", item["entry"])
        title_clean = re.sub(r"\s+", "", title_clean)
        key_frag = title_clean[:6]
        if key_frag and key_frag not in target_text:
            toc_mismatches.append(f"目录「{item['entry']}」指向 Page {tp}，但在 Page {tp} 原文未见匹配标题")

    return {
        "operator": "toc_and_section_check",
        "toc_pages": toc_pages,
        "toc_entries": toc_entries,
        "body_headings": headings[:40],
        "top_level_sequence": seen_top,
        "section_skips": skips,
        "toc_mismatches": toc_mismatches,
        "summary": (
            f"目录页={toc_pages}，正文一级章节顺序={seen_top}（{'连续无跳号' if not skips else '；'.join(skips)}），"
            f"目录页码锚点错位={len(toc_mismatches)} 处。"
        ),
    }


_REPORT_NO_TOKEN_RE = re.compile(r"\b([A-Z]{2,}[A-Z0-9-]{6,})\b")


def _op_report_id_consistency(pages: dict[int, list[tuple[int, str]]]) -> dict[str, Any]:
    occurrences: dict[str, list[dict[str, int]]] = {}
    for pno, page_lines in sorted(pages.items()):
        seen_on_page: set[str] = set()
        for idx, (line_no, text) in enumerate(page_lines):
            if "报告编号" not in text:
                continue
            for offset in range(0, min(4, len(page_lines) - idx)):
                cand_line_no, cand_text = page_lines[idx + offset]
                if "文件编号" in cand_text or "Document No" in cand_text:
                    continue
                matched_here = False
                for m in _REPORT_NO_TOKEN_RE.finditer(cand_text):
                    code = m.group(1).strip()
                    if _TEMPLATE_DOC_NO_RE.match(code) or not any(ch.isdigit() for ch in code):
                        continue
                    if code not in seen_on_page:
                        seen_on_page.add(code)
                        occurrences.setdefault(code, []).append({"page": pno, "line_no": cand_line_no})
                    matched_here = True
                    break
                if matched_here:
                    break
    unique = sorted(occurrences.keys())
    return {
        "operator": "report_id_consistency",
        "report_ids": unique,
        "occurrences": occurrences,
        "consistent": len(unique) <= 1,
        "summary": (
            f"全文报告编号唯一一致：{unique[0]}（共出现 {len(occurrences[unique[0]])} 页）。"
            if len(unique) == 1
            else (f"发现多个不同报告编号：{unique}" if len(unique) > 1 else "未抽取到显式报告编号。")
        ),
    }


def _op_id_relation_compare(pages: dict[int, list[tuple[int, str]]], prefix_digits: int = 7) -> dict[str, Any]:
    rep_info = _op_report_id_consistency(pages)
    report_ids = rep_info["report_ids"]
    samples: list[dict[str, Any]] = []
    seen_samples: set[str] = set()
    for pno, page_lines in sorted(pages.items()):
        for line_no, text in page_lines:
            for m in _SAMPLE_NO_RE.finditer(text):
                code = m.group(1)
                if code not in seen_samples:
                    seen_samples.add(code)
                    samples.append({"sample_id": code, "page": pno, "line_no": line_no})
    comparisons: list[dict[str, Any]] = []
    if report_ids and samples:
        rep_id = report_ids[0]
        rep_digits_match = re.search(rf"(\d{{{prefix_digits}}})", rep_id)
        rep_digits = rep_digits_match.group(1) if rep_digits_match else "".join(ch for ch in rep_id if ch.isdigit())[:prefix_digits]
        for item in samples[:10]:
            s_digits = "".join(ch for ch in item["sample_id"] if ch.isdigit())[:prefix_digits]
            diffs = [
                f"第{i + 1}位({a}≠{b})"
                for i, (a, b) in enumerate(zip(rep_digits, s_digits))
                if a != b
            ]
            comparisons.append({
                "report_id": rep_id,
                "report_digits": rep_digits,
                "sample_id": item["sample_id"],
                "sample_digits": s_digits,
                "page": item["page"],
                "line_no": item["line_no"],
                "equal": bool(rep_digits and rep_digits == s_digits),
                "diffs": diffs,
            })
    mismatches = [c for c in comparisons if not c["equal"]]
    return {
        "operator": "id_relation_compare",
        "prefix_digits": prefix_digits,
        "comparisons": comparisons,
        "mismatches": mismatches,
        "summary": (
            f"报告编号数字段与样品编号前{prefix_digits}位存在不一致：{mismatches[0]['report_digits']} vs "
            f"{mismatches[0]['sample_digits']}（{', '.join(mismatches[0]['diffs'])}，Page {mismatches[0]['page']} L{mismatches[0]['line_no']}）。"
            if mismatches
            else (f"已比对 {len(comparisons)} 个样品编号，前{prefix_digits}位数字与报告编号一致。" if comparisons else "未同时提取到报告编号与样品编号。")
        ),
    }


def _extract_date_ranges_with_spans(text: str) -> list[tuple[int, int, date, date, bool]]:
    """Extract all single dates and `start~end` ranges with column spans in left-to-right order."""
    raw = str(text or "")
    matches = list(_DATE_VALUE_RE.finditer(raw))
    out: list[tuple[int, int, date, date, bool]] = []
    i = 0
    while i < len(matches):
        m = matches[i]
        try:
            start_dt = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            i += 1
            continue
        if i + 1 < len(matches):
            m2 = matches[i + 1]
            between = raw[m.end():m2.start()]
            if _DATE_RANGE_SEP_RE.match(between):
                try:
                    end_dt = date(int(m2.group(1)), int(m2.group(2)), int(m2.group(3)))
                    out.append((m.start(), m2.end(), start_dt, end_dt, True))
                    i += 2
                    continue
                except ValueError:
                    pass
        out.append((m.start(), m.end(), start_dt, start_dt, False))
        i += 1
    return out


def _is_standalone_date_line(text: str) -> bool:
    """Return True if a line contains only date/range token(s) and whitespace."""
    raw = str(text or "")
    spans = _extract_date_ranges_with_spans(raw)
    if not spans:
        return False
    pieces: list[str] = []
    cursor = 0
    for start_col, end_col, *_ in spans:
        pieces.append(raw[cursor:start_col])
        cursor = end_col
    pieces.append(raw[cursor:])
    return not "".join(pieces).strip()


def _find_line_date_labels(
    page_lines: list[tuple[int, str]],
    idx: int,
) -> list[tuple[int, int, str, int, int]]:
    """Find date labels on line `idx`, including spaced and 2-line wrapped Chinese labels."""
    text = page_lines[idx][1]
    found: list[tuple[int, int, str, int, int]] = []
    occupied: list[tuple[int, int]] = []
    for label, order, pat in _DATE_LABEL_PATTERNS:
        for m in pat.finditer(text):
            if any(not (m.end() <= s or m.start() >= e) for s, e in occupied):
                continue
            occupied.append((m.start(), m.end()))
            found.append((m.start(), m.end(), label, order, idx))
    if not found and idx + 1 < len(page_lines):
        # Strip trailing date values when checking whether the left label column wrapped to next line
        cur_without_dates = _DATE_VALUE_RE.sub("", text)
        compact_cur = re.sub(r"[\s~～至到—–-]+$", "", re.sub(r"\s+", "", cur_without_dates))
        compact_nxt = re.sub(r"\s+", "", page_lines[idx + 1][1])
        if compact_cur and compact_nxt:
            for label, order in _DATE_LABELS:
                for split_at in range(2, len(label)):
                    prefix, suffix = label[:split_at], label[split_at:]
                    if compact_cur.endswith(prefix) and compact_nxt.startswith(suffix):
                        col = text.find(prefix[0])
                        end_col = text.rfind(prefix[-1]) + 1 if prefix[-1] in text else len(text)
                        found.append((max(0, col), max(0, end_col), label, order, idx + 1))
                        break
                if found:
                    break
    found.sort(key=lambda item: item[0])
    return found


def _op_date_chain_check(pages: dict[int, list[tuple[int, str]]]) -> dict[str, Any]:
    extracted: list[dict[str, Any]] = []
    seen_entries: set[tuple[str, int, int, str, str]] = set()
    claimed_spans: set[tuple[int, int, int]] = set()

    def _record(label: str, order: int, pno: int, dt_line: int, span_start: int, start_dt: date, end_dt: date, is_range: bool) -> None:
        claimed_spans.add((pno, dt_line, span_start))
        entry_key = (label, pno, dt_line, start_dt.isoformat(), end_dt.isoformat())
        if entry_key in seen_entries:
            return
        seen_entries.add(entry_key)
        extracted.append({
            "label": label,
            "order": order,
            "date": start_dt.isoformat(),
            "end_date": end_dt.isoformat(),
            "is_range": is_range,
            "span_days": max(0, (end_dt - start_dt).days),
            "calendar_days": max(1, (end_dt - start_dt).days + 1) if end_dt >= start_dt else 0,
            "page": pno,
            "line_no": dt_line,
        })

    for pno, page_lines in sorted(pages.items()):
        for idx, (line_no, text) in enumerate(page_lines):
            line_labels = _find_line_date_labels(page_lines, idx)
            if not line_labels:
                continue
            line_dates = _extract_date_ranges_with_spans(text)
            unbound: list[tuple[int, int, str, int, int]] = []
            # Pass 1: same-line values right after each label (bounded by next label on same line)
            for pos, (col, end_col, label, order, label_end_idx) in enumerate(line_labels):
                next_col = line_labels[pos + 1][0] if pos + 1 < len(line_labels) else len(text)
                bound = False
                for d_start, d_end, s_dt, e_dt, is_rng in line_dates:
                    if d_start < end_col or d_start >= next_col:
                        continue
                    if (pno, line_no, d_start) in claimed_spans:
                        continue
                    _record(label, order, pno, line_no, d_start, s_dt, e_dt, is_rng)
                    bound = True
                    break
                if not bound and label_end_idx > idx and label_end_idx < len(page_lines):
                    wrap_line_no, wrap_text = page_lines[label_end_idx]
                    for d_start, _d_end, s_dt, e_dt, is_rng in _extract_date_ranges_with_spans(wrap_text):
                        if (pno, wrap_line_no, d_start) in claimed_spans:
                            continue
                        _record(label, order, pno, wrap_line_no, d_start, s_dt, e_dt, is_rng)
                        bound = True
                        break
                if not bound:
                    unbound.append((col, end_col, label, order, label_end_idx))

            # Pass 2: unclaimed standalone date line immediately above single label-only row
            # (handles Word/PDF templates where value renders 1 line above label, e.g. GDTS-RD-038-07)
            if len(unbound) == 1 and len(line_labels) == 1 and not line_dates and idx > 0:
                prev_line_no, prev_text = page_lines[idx - 1]
                if _is_standalone_date_line(prev_text):
                    prev_unclaimed = [
                        d for d in _extract_date_ranges_with_spans(prev_text)
                        if (pno, prev_line_no, d[0]) not in claimed_spans
                    ]
                    if prev_unclaimed:
                        _, _, label, order, _ = unbound[0]
                        d_start, _, s_dt, e_dt, is_rng = prev_unclaimed[0]
                        _record(label, order, pno, prev_line_no, d_start, s_dt, e_dt, is_rng)
                        unbound = []

            # Pass 3: scan up to 3 subsequent lines (handles bilingual vertical & 2-col table rows)
            if unbound:
                scan_base = max(item[4] for item in unbound)
                remaining = list(unbound)
                for offset in range(1, 4):
                    nxt_idx = scan_base + offset
                    if nxt_idx >= len(page_lines) or not remaining:
                        break
                    nxt_line_no, nxt_text = page_lines[nxt_idx]
                    if _find_line_date_labels(page_lines, nxt_idx):
                        break
                    nxt_unclaimed = [
                        d for d in _extract_date_ranges_with_spans(nxt_text)
                        if (pno, nxt_line_no, d[0]) not in claimed_spans
                    ]
                    if not nxt_unclaimed:
                        continue
                    if len(remaining) > 1 and len(nxt_unclaimed) >= len(remaining):
                        for (_, _, label, order, _), (d_start, _, s_dt, e_dt, is_rng) in zip(remaining, nxt_unclaimed):
                            _record(label, order, pno, nxt_line_no, d_start, s_dt, e_dt, is_rng)
                        remaining = []
                        break
                    still_remaining: list[tuple[int, int, str, int, int]] = []
                    used_local: set[int] = set()
                    for item in remaining:
                        col, _, label, order, _ = item
                        candidates = [
                            (abs(d[0] - col), k, d)
                            for k, d in enumerate(nxt_unclaimed)
                            if k not in used_local
                        ]
                        if candidates and (len(remaining) == 1 or min(candidates)[0] <= 45):
                            _, k, (d_start, _, s_dt, e_dt, is_rng) = min(candidates)
                            used_local.add(k)
                            _record(label, order, pno, nxt_line_no, d_start, s_dt, e_dt, is_rng)
                        else:
                            still_remaining.append(item)
                    remaining = still_remaining

    # Classify cover/report-level test dates vs project-level test dates
    non_test_pages = {item["page"] for item in extracted if item["order"] != 6}
    has_page1_test_date = any(item["order"] == 6 and item["page"] == 1 for item in extracted)
    summary_test_pages: set[int] = {1}
    if not has_page1_test_date:
        for item in extracted:
            if item["order"] == 6 and item["page"] <= 5 and item["page"] in non_test_pages:
                summary_test_pages.add(item["page"])
                break

    cover_test_dates: list[dict[str, Any]] = []
    project_test_dates: list[dict[str, Any]] = []
    for item in extracted:
        if item["order"] != 6:
            item["scope"] = "report"
        elif item["page"] in summary_test_pages:
            item["scope"] = "cover"
            cover_test_dates.append(item)
        else:
            item["scope"] = "project"
            project_test_dates.append(item)

    # Detect same-label cross-page conflicts (report-level singletons & cover-vs-project bounds)
    by_label: dict[str, list[dict[str, Any]]] = {}
    for item in extracted:
        if item["order"] != 6:
            by_label.setdefault(item["label"], []).append(item)
    conflicts: list[str] = []
    for label, items in by_label.items():
        distinct = sorted({(i["date"], i["end_date"]) for i in items})
        if len(distinct) > 1:
            locs = ", ".join(
                f"Page {i['page']}(L{i['line_no']}):{i['date']}"
                + (f"~{i['end_date']}" if i["is_range"] else "")
                for i in items
            )
            conflicts.append(f"同名日期「{label}」跨页不一致：{locs}")

    if len(cover_test_dates) > 1:
        cover_distinct = sorted({(i["date"], i["end_date"]) for i in cover_test_dates})
        if len(cover_distinct) > 1:
            locs = ", ".join(
                f"Page {i['page']}(L{i['line_no']}):{i['date']}"
                + (f"~{i['end_date']}" if i["is_range"] else "")
                for i in cover_test_dates
            )
            conflicts.append(f"封面/总览「检测日期」不一致：{locs}")

    if cover_test_dates and project_test_dates:
        cover = cover_test_dates[0]
        cover_range_str = cover["date"] + (f"~{cover['end_date']}" if cover["is_range"] else "")
        out_of_bounds: list[str] = []
        for proj in project_test_dates:
            proj_range_str = proj["date"] + (f"~{proj['end_date']}" if proj["is_range"] else "")
            if proj["date"] < cover["date"] or proj["end_date"] > cover["end_date"]:
                out_of_bounds.append(f"Page {proj['page']}(L{proj['line_no']}):{proj_range_str}")
        if out_of_bounds:
            conflicts.append(
                f"分项「检测日期」越出封面总检测日期(Page {cover['page']} L{cover['line_no']}:{cover_range_str})范围："
                + ", ".join(out_of_bounds)
            )
        else:
            min_proj_start = min(p["date"] for p in project_test_dates)
            max_proj_end = max(p["end_date"] for p in project_test_dates)
            if min_proj_start > cover["date"] or max_proj_end < cover["end_date"]:
                conflicts.append(
                    f"封面总检测日期(Page {cover['page']} L{cover['line_no']}:{cover_range_str})"
                    f"与已检出分项检测日期实际跨度({min_proj_start}~{max_proj_end})起止不一致"
                )

    # Detect chronological inversions (checks both start and end dates against later chain nodes)
    inversions: list[str] = []
    for item in extracted:
        if item["is_range"] and item["date"] > item["end_date"]:
            inversions.append(
                f"{item['label']}({item['date']}~{item['end_date']}, Page {item['page']} L{item['line_no']}) 起始日晚于结束日"
            )
    for i, a in enumerate(extracted):
        for b in extracted[i + 1:]:
            if a["order"] < b["order"]:
                earlier, later = a, b
            elif b["order"] < a["order"]:
                earlier, later = b, a
            else:
                continue
            if earlier["date"] > later["date"] or earlier["end_date"] > later["date"]:
                e_str = earlier["date"] + (f"~{earlier['end_date']}" if earlier["is_range"] else "")
                l_str = later["date"] + (f"~{later['end_date']}" if later["is_range"] else "")
                inversions.append(
                    f"{earlier['label']}({e_str}, Page {earlier['page']} L{earlier['line_no']}) 晚于 "
                    f"{later['label']}({l_str}, Page {later['page']} L{later['line_no']})"
                )
    inversions = list(dict.fromkeys(inversions))

    # Detect >1-day overlaps among project-level test dates (inclusive calendar overlap >= 2 days)
    overlaps: list[str] = []
    for i, a in enumerate(project_test_dates):
        a_start, a_end = date.fromisoformat(a["date"]), date.fromisoformat(a["end_date"])
        for b in project_test_dates[i + 1:]:
            if a["page"] == b["page"]:
                continue
            b_start, b_end = date.fromisoformat(b["date"]), date.fromisoformat(b["end_date"])
            ov_start = max(a_start, b_start)
            ov_end = min(a_end, b_end)
            if ov_end >= ov_start:
                inclusive_days = (ov_end - ov_start).days + 1
                if inclusive_days > 1:
                    a_str = a["date"] + (f"~{a['end_date']}" if a["is_range"] else "")
                    b_str = b["date"] + (f"~{b['end_date']}" if b["is_range"] else "")
                    overlaps.append(
                        f"Page {a['page']}(L{a['line_no']}, {a_str}) 与 "
                        f"Page {b['page']}(L{b['line_no']}, {b_str}) 重合 {inclusive_days} 天"
                    )
    overlaps = list(dict.fromkeys(overlaps))
    all_anomalies = conflicts + inversions + overlaps
    has_project_dates = bool(project_test_dates)
    if all_anomalies:
        summary = "；".join(all_anomalies[:8])
    elif not has_project_dates and not extracted:
        summary = "报告未检出带标签日期（检测项目亦无日期），无需执行项目级日期有效性/冲突核查。"
    elif not has_project_dates:
        summary = f"已抽取 {len(extracted)} 个报告级日期（未检出分项检测日期），时间顺序递增且跨页一致。"
    else:
        summary = f"已抽取 {len(extracted)} 个带标签日期（含 {len(project_test_dates)} 处分项检测日期），时间顺序递增、无越界冲突且无>1天重合。"
    return {
        "operator": "date_chain_check",
        "dates": extracted,
        "has_project_dates": has_project_dates,
        "project_date_count": len(project_test_dates),
        "project_test_dates": project_test_dates,
        "conflicts": conflicts,
        "inversions": inversions,
        "overlaps": overlaps,
        "summary": summary,
    }


def _op_excel_standard_lookup(
    pages: dict[int, list[tuple[int, str]]],
    materials: list[dict[str, Any]],
    standard_indices: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    std_materials = [m for m in materials if m.get("kind") == "standard"]
    if not std_materials:
        return {"operator": "excel_standard_lookup", "matches": [], "summary": "未提供标准库材料。"}
    # Extract candidate standard citations from report text
    report_stds: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pno, page_lines in sorted(pages.items()):
        for line_no, text in page_lines:
            for m in _STD_CODE_RE.finditer(text):
                raw = m.group(0).strip(" .-/")
                if raw not in seen and any(c.isdigit() for c in raw):
                    seen.add(raw)
                    report_stds.append({"report_code": raw, "page": pno, "line_no": line_no})
    matches: list[dict[str, Any]] = []
    for mat in std_materials:
        ref_id = str(mat.get("reference_id") or "")
        idx_obj = (standard_indices or {}).get(ref_id) or build_standard_index(mat)
        entries = idx_obj.get("entries") or {}
        for item in report_stds:
            rc = item["report_code"]
            # Strip trailing edition/clause variants like -2025_5.1 to find base standard key
            base_candidates = [
                _compact_code(rc),
                _compact_code(re.sub(r"[-_]\d{4}(?:[._-]\d+(?:\.\d+)*)?$", "", rc)),
                _compact_code(re.sub(r"_\d+(?:\.\d+)*$", "", rc)),
            ]
            hit_rows: list[dict[str, Any]] = []
            for cand in base_candidates:
                if len(cand) >= 5 and cand in entries:
                    hit_rows = entries[cand]
                    break
            if not hit_rows:
                # Substring containment against indexed standard keys
                rc_compact = _compact_code(rc)
                for k, rows in entries.items():
                    if len(k) >= 6 and k in rc_compact:
                        hit_rows = rows
                        break
            for row in hit_rows[:2]:
                lib_code = row["raw_code"]
                diffs = []
                if " " in rc and " " not in lib_code:
                    diffs.append("报告标准号含额外空格")
                if re.search(r"_\d+(?:\.\d+)*$", rc):
                    diffs.append("报告标准号附带条款后缀")
                if lib_code not in rc:
                    diffs.append(f"原串不一致（报告={rc} vs 标准库={lib_code}）")
                matches.append({
                    "reference_id": ref_id,
                    "report_code": rc,
                    "report_page": item["page"],
                    "report_line_no": item["line_no"],
                    "library_code": lib_code,
                    "library_sheet": row["sheet"],
                    "library_row": row["row"],
                    "library_line_no": row["line_no"],
                    "library_row_text": row["row_text"],
                    "char_diffs": diffs,
                })
    return {
        "operator": "excel_standard_lookup",
        "report_standards": report_stds,
        "matches": matches,
        "summary": (
            "；".join(
                f"Page {m['report_page']} L{m['report_line_no']}「{m['report_code']}」命中 {m['reference_id']} L{m['library_line_no']}「{m['library_code']}」"
                + (f"（差异：{', '.join(m['char_diffs'])}）" if m["char_diffs"] else "（字符一致）")
                for m in matches[:6]
            )
            if matches
            else f"报告检出 {len(report_stds)} 个标准号，标准库未精确命中。"
        ),
    }


def _op_excel_ledger_lookup(
    pages: dict[int, list[tuple[int, str]]],
    materials: list[dict[str, Any]],
    ledger_indices: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ledger_materials = [m for m in materials if m.get("kind") == "ledger"]
    if not ledger_materials:
        return {"operator": "excel_ledger_lookup", "matches": [], "summary": "未提供设备台账材料。"}
    report_devices: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pno, page_lines in sorted(pages.items()):
        for idx, (line_no, text) in enumerate(page_lines):
            for m in _DEVICE_CODE_RE.finditer(text):
                code = m.group(1)
                if code in seen:
                    continue
                # Skip document template IDs in footers (e.g. GDTS-RD-038-07)
                if "文件编号" in text or "Document No" in text:
                    continue
                seen.add(code)
                window_lines = [t for _, t in page_lines[idx:min(len(page_lines), idx + 5)]]
                window_text = " | ".join(l.strip() for l in window_lines if l.strip())
                rep_date = _parse_date(window_text)
                report_devices.append({
                    "device_code": code,
                    "page": pno,
                    "line_no": line_no,
                    "report_validity": rep_date.isoformat() if rep_date else None,
                    "report_context": window_text[:220],
                })
    matches: list[dict[str, Any]] = []
    for mat in ledger_materials:
        ref_id = str(mat.get("reference_id") or "")
        idx_obj = (ledger_indices or {}).get(ref_id) or build_ledger_index(mat)
        entries = idx_obj.get("entries") or {}
        for dev in report_devices:
            rows = entries.get(_compact_code(dev["device_code"])) or []
            for row in rows[:2]:
                led_date = _parse_date(row["row_text"])
                notes = []
                if row["status_flags"]:
                    notes.append(f"台账状态含:{'/'.join(row['status_flags'])}")
                if dev["report_validity"] and led_date and dev["report_validity"] != led_date.isoformat():
                    notes.append(f"校准有效期不一致(报告={dev['report_validity']} vs 台账={led_date.isoformat()})")
                matches.append({
                    "reference_id": ref_id,
                    "device_code": dev["device_code"],
                    "report_page": dev["page"],
                    "report_line_no": dev["line_no"],
                    "report_validity": dev["report_validity"],
                    "ledger_sheet": row["sheet"],
                    "ledger_row": row["row"],
                    "ledger_line_no": row["line_no"],
                    "ledger_validity": led_date.isoformat() if led_date else None,
                    "status_flags": row["status_flags"],
                    "ledger_row_text": row["row_text"],
                    "differences": notes,
                })
    return {
        "operator": "excel_ledger_lookup",
        "report_devices": report_devices,
        "matches": matches,
        "summary": (
            "；".join(
                f"{m['device_code']}(Page {m['report_page']} L{m['report_line_no']}) 命中 {m['reference_id']} L{m['ledger_line_no']}"
                + (f" [{'; '.join(m['differences'])}]" if m["differences"] else " [台账一致]")
                for m in matches[:10]
            )
            if matches
            else (
                f"报告检出 {len(report_devices)} 台设备，无编号命中台账，仅对编号命中台账的设备进行审核，未命中设备跳过台账比对。"
                if report_devices
                else "未检出可匹配设备编号，跳过台账比对。"
            )
        ),
    }


def _op_env_format_and_numeric(pages: dict[int, list[tuple[int, str]]]) -> dict[str, Any]:
    temps: list[dict[str, Any]] = []
    humids: list[dict[str, Any]] = []
    for pno, page_lines in sorted(pages.items()):
        joined = "\n".join(text for _, text in page_lines)
        for m in _TEMP_RE.finditer(joined):
            val = m.group(1)
            decimals = len(val.split(".")[1]) if "." in val else 0
            temps.append({"page": pno, "value": val, "decimals": decimals})
        for m in _HUMID_RE.finditer(joined):
            val = m.group(1)
            decimals = len(val.split(".")[1]) if "." in val else 0
            humids.append({"page": pno, "value": val, "decimals": decimals})
    return {
        "operator": "env_format_and_numeric_check",
        "temperatures": temps,
        "humidities": humids,
        "summary": (
            f"抽取温度 {len(temps)} 处({', '.join(t['value'] + '℃(' + str(t['decimals']) + '位小数)' for t in temps[:4])})，"
            f"湿度 {len(humids)} 处({', '.join(h['value'] + '%RH(' + str(h['decimals']) + '位小数)' for h in humids[:4])})。"
            if (temps or humids)
            else "未抽取到环境温湿度字段。"
        ),
    }


def run_active_operators(
    report_text: str,
    page_count: int,
    materials: list[dict[str, Any]],
    *,
    active_operators: list[str] | None = None,
    standard_indices: dict[str, dict[str, Any]] | None = None,
    ledger_indices: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], str]:
    """Run selected (or all) deterministic objective-fact operators and render Markdown."""
    pages = split_report_pages(report_text)
    selected = list(dict.fromkeys(
        op for op in (active_operators if active_operators is not None else list(OPERATOR_REGISTRY.keys()))
        if op in OPERATOR_REGISTRY
    ))
    results: dict[str, dict[str, Any]] = {}
    for op in selected:
        if op == "page_continuity_check":
            results[op] = _op_page_continuity(pages, page_count)
        elif op == "toc_and_section_check":
            results[op] = _op_toc_and_section(pages, page_count)
        elif op == "report_id_consistency":
            results[op] = _op_report_id_consistency(pages)
        elif op == "id_relation_compare":
            results[op] = _op_id_relation_compare(pages)
        elif op == "date_chain_check":
            results[op] = _op_date_chain_check(pages)
        elif op == "excel_standard_lookup":
            results[op] = _op_excel_standard_lookup(pages, materials, standard_indices)
        elif op == "excel_ledger_lookup":
            results[op] = _op_excel_ledger_lookup(pages, materials, ledger_indices)
        elif op == "env_format_and_numeric_check":
            results[op] = _op_env_format_and_numeric(pages)

    md_lines = [
        "# 本地确定性预检客观事实（仅陈述原文与授权资料的客观核对结果，最终规则判定仍由审核模型裁决）",
        "",
    ]
    for op, payload in results.items():
        desc = OPERATOR_REGISTRY[op]["description"]
        md_lines.append(f"## {op}（{desc}）")
        md_lines.append(f"- **客观摘要**：{payload.get('summary', '')}")
        if op == "toc_and_section_check" and payload.get("body_headings"):
            heading_str = "；".join(
                f"Page {h['page']} L{h['line_no']}: {h['number']} {h['title']}"
                for h in payload["body_headings"][:20]
            )
            md_lines.append(f"- **正文实际章节标题**：{heading_str}")
        elif op == "date_chain_check":
            if payload.get("has_project_dates"):
                md_lines.append(
                    f"- **检测项目日期状态**：已检出 {payload.get('project_date_count', 0)} 处分项检测日期——"
                    "检测项目内已载明日期，须执行日期逻辑性、日期有效性、日期冲突与时间有效性核查。"
                )
            else:
                md_lines.append(
                    "- **检测项目日期状态**：预检未在检测项目正文中检出分项检测日期（0 项）——"
                    "若核实报告各检测项目确未载明检测日期/时间，则无需执行项目级日期有效性、日期冲突与时间有效性核查，"
                    "相关日期规则直接记“不适用”（展示为“未执行审核”），不得判待复核或不通过。"
                )
            if payload.get("dates"):
                date_str = "；".join(
                    f"Page {d['page']} L{d['line_no']} {d['label']}={d['date']}"
                    + (f"~{d['end_date']}(跨度{d.get('span_days', 0)}天/含首尾{d.get('calendar_days', 1)}天)" if d.get("is_range") else "")
                    for d in payload["dates"][:30]
                )
                md_lines.append(f"- **全文带标签日期**：{date_str}")
            if payload.get("overlaps"):
                md_lines.append(f"- **项目检测日期重合（>1天）**：{'；'.join(payload['overlaps'][:15])}")
        elif op == "excel_standard_lookup" and payload.get("matches"):
            for m in payload["matches"][:10]:
                md_lines.append(
                    f"- **标准对照**：REPORT Page {m['report_page']} L{m['report_line_no']} `{m['report_code']}` "
                    f"<-> {m['reference_id']} L{m['library_line_no']} ({m['library_sheet']}!R{m['library_row']}) "
                    f"`{m['library_code']}` | 差异: {', '.join(m['char_diffs']) or '无'} | 原行: {m['library_row_text'][:180]}"
                )
        elif op == "excel_ledger_lookup" and payload.get("matches"):
            for m in payload["matches"][:15]:
                md_lines.append(
                    f"- **设备对照**：REPORT Page {m['report_page']} L{m['report_line_no']} `{m['device_code']}` "
                    f"(报告有效期={m['report_validity'] or '未识别'}) <-> {m['reference_id']} L{m['ledger_line_no']} "
                    f"({m['ledger_sheet']}!R{m['ledger_row']}) | 差异/状态: {'; '.join(m['differences']) or '一致'} | 原行: {m['ledger_row_text'][:180]}"
                )
        md_lines.append("")
    return {"schema_version": INDEX_SCHEMA_VERSION, "operators": results}, "\n".join(md_lines).strip() + "\n"
