# -*- coding: utf-8 -*-
"""Whitelist deterministic precheck operators and preprocessed Excel index builders.

Every operator is decoupled from hardcoded rule IDs (works identically with arbitrary
dynamically uploaded rule documents) and outputs objective, line/page/cell-traceable
facts and precheck observations rather than unilateral business verdicts.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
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
        "description": "提取报告编号连续数字段与具体样品编号前缀并进行逐位客观比对（样品组不与报告编号做映射）",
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
    "standard_consistency_check": {
        "description": "抽取全文各页引用标准号及温标/日期等写法，检出同一标准及同一报告内跨页写法不一致",
        "requires": [],
        "params_schema": {},
    },
    "excel_ledger_lookup": {
        "description": "使用预处理设备台账索引，对报告设备表执行编号查表、4字段比对、空值(N/A或/无空格)、停用状态与校准有效期覆盖核查",
        "requires": ["ledger"],
        "params_schema": {"check_status": "bool", "check_validity": "bool"},
    },
    "equipment_date_conflict_check": {
        "description": "核对各项目设备校准有效期是否覆盖检测日期范围，并检出重合检测日期（含同一天，≥1天）内跨项目重复使用同一编号设备/试验箱",
        "requires": [],
        "params_schema": {},
    },
    "env_format_and_numeric_check": {
        "description": "抽取环境温湿度精度、同表实测数字小数位数统一性（按多数数位基准）及N/A非法空格检查",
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
_DATE_EMPTY_RE = re.compile(r"N\s*[/／]?\s*A|不\s*适\s*用|无|[/／]|[-—–]+", re.I)
_DATE_SUBJECT = (
    r"(?:samples?\s+)?(?:production|manufactur(?:e|ing)|pack(?:ing|aging)|submission|receipt|received|"
    r"receiving|arrival|pretreatment|test(?:ing|ed)?|analysis|report|issue|issuance|release)"
)
_DATE_CAPTION_RE = re.compile(
    rf"\b(?:{_DATE_SUBJECT}(?:(?:\s*/\s*|\s+){_DATE_SUBJECT})?\s+date|"
    rf"date\s+(?:of\s+)?{_DATE_SUBJECT}|test(?:ing)?\s+period|date)\b\s*[:：]?", re.I
)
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
    matched = 0
    anomalies: list[str] = []
    previous = None
    for pno in range(1, page_count + 1):
        for line_no, text in pages.get(pno, []):
            match = _FOOTER_PAGE_RE.search(text)
            if match:
                break
        else:
            if previous and previous[0] < previous[1]:
                anomalies.append(f"Page {pno}: 编号段内未识别到页码")
            continue
        matched += 1
        cur = int(match[1] or match[3])
        tot = int(match[2] or match[4])
        # Covers may be unnumbered and a completed section may restart at one.
        restart = cur == 1 and (previous is None or previous[0] == previous[1])
        continuous = (cur, tot) == (previous[0] + 1, previous[1]) if previous else cur == pno
        if not 1 <= cur <= tot or not (restart or continuous):
            anomalies.append(f"Page {pno} (L{line_no}): 标注第{cur}页/共{tot}页，需核对编号范围或连续性")
        previous = (cur, tot)
    if previous and previous[0] < previous[1]:
        anomalies.append(f"最后识别到第{previous[0]}页/共{previous[1]}页，编号段可能不完整")
    summary = f"物理共 {page_count} 页，识别到 {matched} 页印刷页码。"
    if anomalies:
        summary += "以下仅为审核 PDF 中的待核对现象：" + "；".join(anomalies[:5])
    elif matched < page_count:
        summary += "未标号或未识别页不能据此判定缺页或全篇连续。"
    else:
        summary += "印刷页码连续一致。"
    return {
        "operator": "page_continuity_check",
        "physical_pages": page_count,
        "matched_pages": matched,
        "anomalies": anomalies,
        "summary": summary,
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
                if re.search(r"样品组(?:编号|代号)?\s*[：:]\s*" + re.escape(code), text):
                    continue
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


def _date_cells(text: str, columns: int = 1) -> list[tuple[int, int, date, date, bool] | None]:
    """Count empty cells, treating an intervening slash as a separator only in a complete row."""
    spans = _extract_date_ranges_with_spans(text)
    cells = []
    slashes = set()
    cursor = 0
    for span in [*spans, None]:
        gap = text[cursor:span[0] if span else None].strip()
        if gap:
            if _DATE_EMPTY_RE.sub("", gap).strip():
                return []
            for token in _DATE_EMPTY_RE.finditer(gap):
                if token.group() in {"/", "／"}:
                    slashes.add(len(cells))
                cells.append(None)
        if span:
            cells.append(span)
            cursor = span[1]
    # N/A and other explicit placeholders count as columns, even between separators.
    if slashes and len(cells) - len(slashes) == columns:
        if all(0 < i < len(cells) - 1 and i - 1 not in slashes for i in slashes):
            return [cell for i, cell in enumerate(cells) if i not in slashes]
    return cells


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
    ambiguous_rows: list[str] = []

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
        # Keep source line numbers while examining adjacent non-empty PDF rows.
        page_lines = [(ln, text) for ln, text in page_lines if text.strip()]
        labels = {i: found for i in range(len(page_lines)) if (found := _find_line_date_labels(page_lines, i))}
        # Resolve alternating value/label rows from the end. A trailing value belongs
        # to the label above it; an unrelated N/A must not hide that value.
        above = {}
        for idx in reversed(labels):
            if not idx or len(labels[idx]) != 1:
                continue
            _, _, label, _, end = labels[idx][0]
            if not page_lines[end][1].rstrip(" \t:：").endswith(label[-1]):
                continue
            below = page_lines[end + 1][1] if end + 1 < len(page_lines) else ""
            if end + 2 not in above and (_date_cells(below) or _DATE_CAPTION_RE.match(below.lstrip())):
                continue
            prev = _date_cells(page_lines[idx - 1][1])
            if len(prev) == 1:
                above[idx] = prev[0]

        for idx, line_labels in labels.items():
            line_no, text = page_lines[idx]
            line_dates = _extract_date_ranges_with_spans(text)
            unbound: list[tuple[int, int, str, int, int]] = []
            # Same-line values stop at the next label.
            for pos, (col, end_col, label, order, label_end_idx) in enumerate(line_labels):
                next_col = line_labels[pos + 1][0] if pos + 1 < len(line_labels) else len(text)
                tail = text[end_col:next_col].strip()
                if label_end_idx > idx:
                    wrap_line_no, wrap_text = page_lines[label_end_idx]
                    if label_end_idx in labels:
                        wrap_text = wrap_text[:labels[label_end_idx][0][0]]
                    tail = wrap_text.partition(label[-1])[2].strip()
                if _DATE_EMPTY_RE.fullmatch(tail.lstrip(":：").strip()):
                    # A bare slash joins headings only on a header row or before a translation.
                    header = pos + 1 < len(line_labels) and not line_dates and not text[line_labels[-1][1]:].strip()
                    following = page_lines[label_end_idx + 1][1] if label_end_idx + 1 < len(page_lines) else ""
                    if tail not in {"/", "／"} or not (header or _DATE_CAPTION_RE.match(following.lstrip())):
                        continue
                bound = False
                for d_start, d_end, s_dt, e_dt, is_rng in line_dates:
                    if d_start < end_col or d_start >= next_col:
                        continue
                    if (pno, line_no, d_start) in claimed_spans:
                        continue
                    _record(label, order, pno, line_no, d_start, s_dt, e_dt, is_rng)
                    bound = True
                    break
                if not bound and label_end_idx > idx:
                    for d_start, _d_end, s_dt, e_dt, is_rng in _extract_date_ranges_with_spans(wrap_text):
                        if (pno, wrap_line_no, d_start) in claimed_spans:
                            continue
                        _record(label, order, pno, wrap_line_no, d_start, s_dt, e_dt, is_rng)
                        bound = True
                        break
                if not bound:
                    unbound.append((col, end_col, label, order, label_end_idx))

            if not unbound:
                continue
            cells = []
            if idx in above:
                prev_line_no = page_lines[idx - 1][0]
                span = above[idx]
                # An empty row can establish layout, but cannot supply a date.
                if span and (pno, prev_line_no, span[0]) not in claimed_spans:
                    cells.append((prev_line_no, span))

            # Preserve column order, stopping at the next field even when dates are missing.
            scan_base = max(item[4] for item in unbound)
            for nxt_idx in range(scan_base + 1, min(scan_base + 4, len(page_lines))):
                if len(cells) >= len(unbound) or nxt_idx in labels:
                    break
                # In a value-first sequence, the next row belongs to the next label.
                if idx in above and nxt_idx + 1 in above:
                    break
                nxt_line_no, nxt_text = page_lines[nxt_idx]
                nxt_text = _DATE_CAPTION_RE.sub("", nxt_text).strip()
                if not nxt_text and not cells:
                    continue
                values = _date_cells(nxt_text, len(unbound) - len(cells))
                if not values:
                    break
                cells.extend((nxt_line_no, span) for span in values)

            # Do not let the next label reuse an ambiguous row or an empty cell.
            claimed_spans.update((pno, ln, span[0] if span else 0) for ln, span in cells)
            if cells and len(cells) != len(unbound):
                ambiguous_rows.append(f"Page {pno} L{line_no}")
                continue
            for (_, _, label, order, _), (value_line, span) in zip(unbound, cells):
                if span:
                    _record(label, order, pno, value_line, span[0], *span[2:])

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
    if ambiguous_rows:
        all_anomalies.insert(0, f"日期列与取值数量不一致，无法确定对应关系，请核对原表（{'、'.join(ambiguous_rows[:8])}）。")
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


def _op_standard_consistency(pages: dict[int, list[tuple[int, str]]]) -> dict[str, Any]:
    """Check whether the same base standard code is written inconsistently across report pages (R08)."""
    by_base: dict[str, list[dict[str, Any]]] = {}
    seen_loc: set[tuple[int, int, str]] = set()
    for pno, page_lines in sorted(pages.items()):
        for line_no, text in page_lines:
            if "文件编号" in text or "Document No" in text:
                continue
            for m in _STD_CODE_RE.finditer(text):
                raw = re.sub(r"\s+", " ", m.group(0)).strip(" .-/,:;，；")
                if not any(c.isdigit() for c in raw) or len(raw) < 5:
                    continue
                if _TEMPLATE_DOC_NO_RE.match(raw):
                    continue
                loc_key = (pno, line_no, raw)
                if loc_key in seen_loc:
                    continue
                seen_loc.add(loc_key)
                base_raw = re.sub(r"[-_:：]\s*(?:19|20)\d{2}(?:[._-]\d+(?:\.\d+)*)?$", "", raw)
                base_raw = re.sub(r"_\d+(?:\.\d+)*$", "", base_raw)
                base_key = _compact_code(base_raw)
                if len(base_key) < 5:
                    continue
                by_base.setdefault(base_key, []).append({
                    "raw_code": raw,
                    "page": pno,
                    "line_no": line_no,
                })
    inconsistencies: list[dict[str, Any]] = []
    for base_key, occs in sorted(by_base.items()):
        variants: dict[str, list[dict[str, Any]]] = {}
        for o in occs:
            variants.setdefault(o["raw_code"], []).append(o)
        if len(variants) > 1:
            locs = []
            for code, items in sorted(variants.items()):
                page_refs = ", ".join(f"Page {x['page']} L{x['line_no']}" for x in items[:3])
                locs.append(f"「{code}」({page_refs})")
            inconsistencies.append({
                "base_key": base_key,
                "variants": sorted(variants.keys()),
                "detail": f"基础标准 {base_key} 跨页写法不一致：" + " vs ".join(locs),
            })
    # Report-wide writing uniformity checks (R08 / R26 / R35 enhancement):
    # 1) Mixed temperature unit symbols: ℃ (U+2103) vs °C (U+00B0 + C)
    # 2) Mixed numeric date separators across explicit dates: YYYY-MM-DD vs YYYY.MM.DD vs YYYY/MM/DD
    writing_inconsistencies: list[dict[str, Any]] = []
    temp_sym_locs: dict[str, list[str]] = {}
    date_sep_locs: dict[str, list[str]] = {}
    for pno, page_lines in sorted(pages.items()):
        for line_no, text in page_lines:
            if "文件编号" in text or "Document No" in text:
                continue
            if "℃" in text and len(temp_sym_locs.setdefault("℃(U+2103)", [])) < 4:
                temp_sym_locs["℃(U+2103)"].append(f"Page {pno} L{line_no}")
            if "°C" in text and len(temp_sym_locs.setdefault("°C(U+00B0+C)", [])) < 4:
                temp_sym_locs["°C(U+00B0+C)"].append(f"Page {pno} L{line_no}")
            for dm in re.finditer(r"(?<![\w.])(?:19|20)\d{2}([-./])(?:0?[1-9]|1[0-2])\1(?:0?[1-9]|[12]\d|3[01])(?![\w.])", text):
                sep = dm.group(1)
                lbl = {"-": "YYYY-MM-DD", ".": "YYYY.MM.DD", "/": "YYYY/MM/DD"}[sep]
                locs = date_sep_locs.setdefault(lbl, [])
                loc_str = f"Page {pno} L{line_no}"
                if len(locs) < 4 and loc_str not in locs:
                    locs.append(loc_str)
    if len(temp_sym_locs) > 1:
        parts = [f"{sym}({', '.join(locs[:3])})" for sym, locs in sorted(temp_sym_locs.items())]
        writing_inconsistencies.append({
            "kind": "temperature_symbol_mixed",
            "detail": "同一报告内温度符号写法不统一：" + " vs ".join(parts),
        })
    if len(date_sep_locs) > 1:
        parts = [f"{fmt}({', '.join(locs[:3])})" for fmt, locs in sorted(date_sep_locs.items())]
        writing_inconsistencies.append({
            "kind": "date_format_mixed",
            "detail": "同一报告内日期分隔格式写法不统一：" + " vs ".join(parts),
        })

    total_refs = sum(len(v) for v in by_base.values())
    all_details = [item["detail"] for item in inconsistencies[:6]] + [item["detail"] for item in writing_inconsistencies]
    return {
        "operator": "standard_consistency_check",
        "standard_groups": len(by_base),
        "total_citations": total_refs,
        "inconsistencies": inconsistencies,
        "writing_inconsistencies": writing_inconsistencies,
        "summary": (
            "；".join(all_details[:8])
            if all_details
            else (
                f"已核对 {len(by_base)} 项检测标准（共 {total_refs} 处引用）及全文格式，跨页写法统一一致。"
                if by_base
                else "报告正文未检出可比对的标准号，全文温标与日期格式一致。"
            )
        ),
    }


def _extract_page_equipment_occurrences(pages: dict[int, list[tuple[int, str]]]) -> list[dict[str, Any]]:
    """Extract every `(page, device_code)` occurrence with optional calibration due date."""
    occurrences: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for pno, page_lines in sorted(pages.items()):
        for idx, (line_no, text) in enumerate(page_lines):
            if "文件编号" in text or "Document No" in text:
                continue
            for m in _DEVICE_CODE_RE.finditer(text):
                code = m.group(1)
                if _TEMPLATE_DOC_NO_RE.match(code) or (pno, code) in seen:
                    continue
                seen.add((pno, code))
                window_lines = [t for _, t in page_lines[idx:min(len(page_lines), idx + 4)]]
                window_text = " | ".join(l.strip() for l in window_lines if l.strip())
                cal_date = _parse_date(window_text)
                occurrences.append({
                    "device_code": code,
                    "page": pno,
                    "line_no": line_no,
                    "calibration_due": cal_date.isoformat() if cal_date else None,
                })
    return occurrences


def _op_equipment_date_conflict(
    pages: dict[int, list[tuple[int, str]]],
    date_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Check equipment calibration coverage (R21) & cross-page overlapping reuse (R22)."""
    date_info = date_payload if isinstance(date_payload, dict) else _op_date_chain_check(pages)
    proj_dates = sorted(
        [d for d in (date_info.get("project_test_dates") or []) if isinstance(d, dict)],
        key=lambda item: (item["page"], item["line_no"]),
    )
    equipments = _extract_page_equipment_occurrences(pages)
    if not equipments or not proj_dates:
        return {
            "operator": "equipment_date_conflict_check",
            "equipment_occurrences": len(equipments),
            "validity_violations": [],
            "overlap_conflicts": [],
            "summary": (
                f"检出 {len(equipments)} 处设备记录，但未检出分项检测日期，跳过设备有效期覆盖与重合冲突预检。"
                if equipments
                else "未检出带编号的仪器设备记录。"
            ),
        }

    # Associate each equipment occurrence with the nearest preceding project test date (same project section)
    bound_records: list[dict[str, Any]] = []
    for eq in equipments:
        owner = None
        for pd in proj_dates:
            if pd["page"] <= eq["page"]:
                owner = pd
            else:
                break
        if owner is None:
            continue
        bound_records.append({**eq, "test_page": owner["page"], "test_start": owner["date"], "test_end": owner["end_date"]})

    validity_violations: list[str] = []
    for rec in bound_records:
        cal_due = rec.get("calibration_due")
        if cal_due and cal_due < rec["test_end"]:
            validity_violations.append(
                f"设备 {rec['device_code']}(Page {rec['page']} L{rec['line_no']}) 校准有效期 {cal_due} "
                f"早于检测日期结束日 {rec['test_end']}（检测区间 {rec['test_start']}~{rec['test_end']}）"
            )

    by_code: dict[str, list[dict[str, Any]]] = {}
    for rec in bound_records:
        by_code.setdefault(rec["device_code"], []).append(rec)
    overlap_conflicts: list[str] = []
    for code, items in sorted(by_code.items()):
        for i, a in enumerate(items):
            a_s, a_e = date.fromisoformat(a["test_start"]), date.fromisoformat(a["test_end"])
            for b in items[i + 1:]:
                if a["test_page"] == b["test_page"]:
                    continue
                b_s, b_e = date.fromisoformat(b["test_start"]), date.fromisoformat(b["test_end"])
                ov_s, ov_e = max(a_s, b_s), min(a_e, b_e)
                if ov_e >= ov_s:
                    inc_days = (ov_e - ov_s).days + 1
                    span_label = "同一天" if inc_days == 1 else f"重合 {inc_days} 天"
                    overlap_conflicts.append(
                        f"设备 {code} 在 Page {a['page']}(检测 {a['test_start']}~{a['test_end']}) 与 "
                        f"Page {b['page']}(检测 {b['test_start']}~{b['test_end']}) {span_label}内重复使用"
                    )
    validity_violations = list(dict.fromkeys(validity_violations))
    overlap_conflicts = list(dict.fromkeys(overlap_conflicts))
    all_notes = validity_violations + overlap_conflicts
    return {
        "operator": "equipment_date_conflict_check",
        "equipment_occurrences": len(equipments),
        "validity_violations": validity_violations,
        "overlap_conflicts": overlap_conflicts,
        "summary": (
            "；".join(all_notes[:8])
            if all_notes
            else f"已核对 {len(bound_records)} 处项目设备记录，校准有效期均覆盖检测区间且无同日或跨天重合复用冲突。"
        ),
    }


def run_post_project_cross_checks(
    records: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    precheck_facts: dict[str, Any] | None,
    report_text: str,
) -> tuple[dict[str, Any], str]:
    """Run deterministic cross-project date (R12), equipment (R21/R22), ID (R03) & standard (R08) checks.

    Combines exact project page spans from `records`, local operator extractions, and
    any dates confirmed in each project's review Markdown so cross-review & summary
    receive 100% project-labeled objective cross-checks in <0.05s.
    """
    pages = split_report_pages(report_text)
    ops = (precheck_facts or {}).get("operators") if isinstance(precheck_facts, dict) else {}
    if not isinstance(ops, dict):
        ops = {}
    date_op = ops.get("date_chain_check") or _op_date_chain_check(pages)
    rep_id_op = ops.get("report_id_consistency") or _op_report_id_consistency(pages)
    std_op = ops.get("standard_consistency_check") or _op_standard_consistency(pages)
    equipments = _extract_page_equipment_occurrences(pages)

    review_by_pid = {str(r.get("project_id") or ""): str(r.get("markdown") or "") for r in reviews}
    proj_date_entries = [d for d in (date_op.get("project_test_dates") or []) if isinstance(d, dict)]

    # Resolve each project's test date interval & equipment list
    project_profiles: list[dict[str, Any]] = []
    for rec in records:
        pid = str(rec.get("id") or "").strip()
        p_start = int(rec.get("page_start") or 0)
        p_end = int(rec.get("page_end") or 0)
        if not pid or p_start <= 0 or p_end < p_start:
            continue
        p_dates = [d for d in proj_date_entries if p_start <= int(d.get("page") or 0) <= p_end]
        if p_dates:
            start_iso = min(d["date"] for d in p_dates)
            end_iso = max(d["end_date"] for d in p_dates)
            date_page = p_dates[0]["page"]
            date_source = "report_text"
        else:
            # Fallback: look for explicit `检测日期... YYYY-MM-DD~YYYY-MM-DD` in the project's LLM review
            rv_md = review_by_pid.get(pid, "")
            found_rng = None
            for line in rv_md.splitlines():
                if "检测日期" in line or "测试日期" in line:
                    spans = _extract_date_ranges_with_spans(line)
                    if spans:
                        found_rng = spans[0]
                        break
            if found_rng is not None:
                start_iso, end_iso = found_rng[2].isoformat(), found_rng[3].isoformat()
                date_page = p_start
                date_source = "project_review"
            else:
                start_iso, end_iso, date_page, date_source = None, None, None, "none"
        p_eqs = [eq for eq in equipments if p_start <= eq["page"] <= p_end]
        project_profiles.append({
            "project_id": pid,
            "page_start": p_start,
            "page_end": p_end,
            "test_start": start_iso,
            "test_end": end_iso,
            "date_page": date_page,
            "date_source": date_source,
            "equipments": p_eqs,
        })

    # Deterministic project-labeled R12 (>1 day overlaps), R21 (cal due < test end),
    # and R22 (same equipment/chamber reused on overlapping dates including same day, >=1 day)
    date_overlaps: list[str] = []
    equipment_overlaps: list[str] = []
    calibration_violations: list[str] = []

    for prof in project_profiles:
        if prof["test_end"]:
            for eq in prof["equipments"]:
                cal_due = eq.get("calibration_due")
                if cal_due and cal_due < prof["test_end"]:
                    calibration_violations.append(
                        f"项目 {prof['project_id']} 设备 {eq['device_code']}(Page {eq['page']} L{eq['line_no']}) "
                        f"校准有效期 {cal_due} 未覆盖检测结束日 {prof['test_end']}"
                    )

    for i, a in enumerate(project_profiles):
        if not a["test_start"] or not a["test_end"]:
            continue
        a_s, a_e = date.fromisoformat(a["test_start"]), date.fromisoformat(a["test_end"])
        a_eq_map = {eq["device_code"]: eq for eq in a["equipments"]}
        for b in project_profiles[i + 1:]:
            if not b["test_start"] or not b["test_end"]:
                continue
            b_s, b_e = date.fromisoformat(b["test_start"]), date.fromisoformat(b["test_end"])
            ov_s, ov_e = max(a_s, b_s), min(a_e, b_e)
            if ov_e >= ov_s:
                inc_days = (ov_e - ov_s).days + 1
                if inc_days > 1:
                    date_overlaps.append(
                        f"项目 {a['project_id']}(Page {a['date_page']}, {a['test_start']}~{a['test_end']}) 与 "
                        f"项目 {b['project_id']}(Page {b['date_page']}, {b['test_start']}~{b['test_end']}) 重合 {inc_days} 天"
                    )
                b_eq_map = {eq["device_code"]: eq for eq in b["equipments"]}
                for shared_code in sorted(set(a_eq_map) & set(b_eq_map)):
                    span_label = "同一天" if inc_days == 1 else f"重合 {inc_days} 天"
                    equipment_overlaps.append(
                        f"设备 {shared_code} 在项目 {a['project_id']}(Page {a_eq_map[shared_code]['page']}, {a['test_start']}~{a['test_end']}) "
                        f"与项目 {b['project_id']}(Page {b_eq_map[shared_code]['page']}, {b['test_start']}~{b['test_end']}) {span_label}内重复使用"
                    )

    payload = {
        "schema_version": INDEX_SCHEMA_VERSION,
        "projects_with_dates": sum(1 for p in project_profiles if p["test_start"]),
        "project_profiles": [
            {
                "project_id": p["project_id"],
                "pages": f"{p['page_start']}-{p['page_end']}",
                "test_date": (
                    f"{p['test_start']}~{p['test_end']}"
                    if p["test_start"] and p["test_start"] != p["test_end"]
                    else p["test_start"]
                ),
                "equipment_count": len(p["equipments"]),
            }
            for p in project_profiles
        ],
        "report_id_summary": rep_id_op.get("summary", ""),
        "standard_consistency_summary": std_op.get("summary", ""),
        "date_overlaps": date_overlaps,
        "equipment_overlaps": equipment_overlaps,
        "calibration_violations": calibration_violations,
    }

    md_lines = [
        "# 分项完成后本地确定性跨项目比对事实（由代码按项目页码与日期精确计算，零幻觉）",
        f"- **报告编号全页唯一性（代码核对）**：{rep_id_op.get('summary', '')}",
        f"- **检测标准跨页写法一致性（代码核对）**：{std_op.get('summary', '')}",
    ]
    if project_profiles:
        proj_dt_str = "；".join(
            f"项目 {p['project_id']}(P{p['page_start']}–{p['page_end']}): {p['test_start']}~{p['test_end']}"
            if p["test_start"] else f"项目 {p['project_id']}(P{p['page_start']}–{p['page_end']}): 未载明日期"
            for p in project_profiles
        )
        md_lines.append(f"- **各项目检测日期汇总**：{proj_dt_str}")
    if date_overlaps:
        md_lines.append(f"- **跨项目检测日期重合（>1天，共 {len(date_overlaps)} 组）**：{'；'.join(date_overlaps[:20])}")
    else:
        md_lines.append("- **跨项目检测日期重合（>1天）**：未检出超过 1 天的项目检测日期重合。")
    if equipment_overlaps:
        md_lines.append(f"- **重合日期重复使用同编号设备/试验箱（含同一天，共 {len(equipment_overlaps)} 组，均须直接报明确问题并注明需人工核实排程）**：{'；'.join(equipment_overlaps[:15])}")
    else:
        md_lines.append("- **重合日期重复使用同编号设备/试验箱（含同一天）**：未检出同日或跨天跨项目重复使用同一设备编号。")
    if calibration_violations:
        md_lines.append(f"- **单项设备校准有效期未覆盖检测日期（共 {len(calibration_violations)} 项）**：{'；'.join(calibration_violations[:15])}")
    return payload, "\n".join(md_lines) + "\n"


_MEASURED_UNIT_VAL_RE = re.compile(
    r"(?<![±+\-/\w.~～])(\d+(?:\.\d+)?)\s*"
    r"(N/mm|MPa|kPa|Pa|mm|cm|kg|mg|g|N·m|Nm|N|kV|mV|V|mA|A|MΩ|kΩ|mΩ|Ω|kHz|Hz|kW|W|dB)\b"
)
_NUMERIC_SKIP_LINE_RE = re.compile(
    r"±|要求|限值|标准|检测方法|试验条件|气候条件|范围|文件编号|Document\s*No|页码|Page\s*No|"
    r"校准有效期|检测日期|收样日期|签发日期|生产日期|版本|Version|×|x\d",
    re.I,
)
_SPACED_NA_RE = re.compile(r"(?i)(?<![A-Za-z])(?:N\s+/\s*A|N\s*/\s+A)(?![A-Za-z])")
_NUMERIC_SERIES_LINE_RE = re.compile(r"^\s*(?:[+-]?\d+\.\d+|[+-]?\d+)(?:\s+(?:[+-]?\d+\.\d+|[+-]?\d+)){2,}\s*$")
_PRE_LABEL_RE = re.compile(r"(?:试验前|测试前|实验前|初始|Pre-?test|Initial)", re.I)
_POST_LABEL_RE = re.compile(r"(?:试验后|测试后|实验后|最终|Post-?test|After)", re.I)
_CHANGE_LABEL_RE = re.compile(r"(?:变化率|变化|衰减率|降低率|Change\s*rate|Change)", re.I)


def _extract_labeled_numeric_rows(page_lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """Extract horizontal multi-column numeric data rows paired with their preceding Pre/Post/Change labels."""
    rows: list[dict[str, Any]] = []
    last_numeric_idx = -1
    for idx, (line_no, text) in enumerate(page_lines):
        stripped = text.strip()
        if not stripped or not _NUMERIC_SERIES_LINE_RE.match(stripped):
            continue
        tokens = stripped.split()
        # Exclude pure integer index headers like `1 2 3 4 5 6`
        if not any("." in tok for tok in tokens):
            last_numeric_idx = idx
            continue
        try:
            values = [float(tok) for tok in tokens]
        except ValueError:
            continue
        start_k = max(last_numeric_idx + 1, idx - 4)
        ctx_parts = [
            page_lines[k][1].strip()
            for k in range(start_k, idx)
            if page_lines[k][1].strip() and not _NUMERIC_SERIES_LINE_RE.match(page_lines[k][1].strip())
        ]
        last_numeric_idx = idx
        ctx = " ".join(ctx_parts[-2:])
        role = ""
        if _CHANGE_LABEL_RE.search(ctx):
            role = "change"
        elif _POST_LABEL_RE.search(ctx):
            role = "post"
        elif _PRE_LABEL_RE.search(ctx):
            role = "pre"
        rows.append({
            "line_no": line_no,
            "tokens": tokens,
            "values": values,
            "decimals": [len(tok.split(".")[1]) if "." in tok else 0 for tok in tokens],
            "role": role,
            "context": ctx,
        })
    return rows


def _op_env_format_and_numeric(pages: dict[int, list[tuple[int, str]]]) -> dict[str, Any]:
    temps: list[dict[str, Any]] = []
    humids: list[dict[str, Any]] = []
    decimal_inconsistencies: list[dict[str, Any]] = []
    na_space_anomalies: list[dict[str, Any]] = []
    rate_change_anomalies: list[dict[str, Any]] = []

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

        by_unit: dict[str, list[dict[str, Any]]] = {}
        for line_no, text in page_lines:
            for na_m in _SPACED_NA_RE.finditer(text):
                na_space_anomalies.append({
                    "page": pno,
                    "line_no": line_no,
                    "raw": na_m.group(0),
                    "detail": f"Page {pno} L{line_no} 空值写作「{na_m.group(0)}」包含非法空格（应为无空格的 N/A 或 /）",
                })
            if _NUMERIC_SKIP_LINE_RE.search(text):
                continue
            for vm in _MEASURED_UNIT_VAL_RE.finditer(text):
                val_s, unit = vm.group(1), vm.group(2)
                dec = len(val_s.split(".")[1]) if "." in val_s else 0
                by_unit.setdefault(unit, []).append({
                    "value": val_s,
                    "decimals": dec,
                    "line_no": line_no,
                })
        for unit, items in sorted(by_unit.items()):
            if len(items) < 3 or not any(it["decimals"] > 0 for it in items):
                continue
            counts = Counter(it["decimals"] for it in items)
            if len(counts) <= 1:
                continue
            ranked = counts.most_common()
            maj_dec, maj_cnt = ranked[0]
            if maj_cnt <= ranked[1][1]:
                continue
            outliers = [it for it in items if it["decimals"] != maj_dec]
            outlier_desc = ", ".join(
                f"{o['value']}{unit}({o['decimals']}位, L{o['line_no']})" for o in outliers[:5]
            )
            decimal_inconsistencies.append({
                "page": pno,
                "unit": unit,
                "majority_decimals": maj_dec,
                "majority_count": maj_cnt,
                "total_count": len(items),
                "outliers": outliers[:8],
                "detail": (
                    f"Page {pno} 单位「{unit}」实测数据共 {len(items)} 项，大多数（{maj_cnt} 项）为 {maj_dec} 位小数，"
                    f"少数项数位不一致：{outlier_desc}"
                ),
            })

        series_rows = _extract_labeled_numeric_rows(page_lines)
        for s_row in series_rows:
            if len(s_row["tokens"]) >= 4:
                s_counts = Counter(s_row["decimals"])
                if len(s_counts) > 1:
                    s_ranked = s_counts.most_common()
                    s_maj_dec, s_maj_cnt = s_ranked[0]
                    if s_maj_cnt > s_ranked[1][1]:
                        s_outliers = [
                            f"第{col_idx + 1}项「{tok}」({dec}位)"
                            for col_idx, (tok, dec) in enumerate(zip(s_row["tokens"], s_row["decimals"]))
                            if dec != s_maj_dec
                        ]
                        decimal_inconsistencies.append({
                            "page": pno,
                            "unit": s_row["role"] or "table_row",
                            "majority_decimals": s_maj_dec,
                            "majority_count": s_maj_cnt,
                            "total_count": len(s_row["tokens"]),
                            "outliers": s_outliers[:8],
                            "detail": (
                                f"Page {pno} L{s_row['line_no']} 同行实测数据序列共 {len(s_row['tokens'])} 项，"
                                f"大多数（{s_maj_cnt} 项）为 {s_maj_dec} 位小数，少数项数位不一致：{', '.join(s_outliers[:5])}"
                            ),
                        })

        for r_idx in range(len(series_rows) - 2):
            pre_r, post_r, chg_r = series_rows[r_idx], series_rows[r_idx + 1], series_rows[r_idx + 2]
            if (
                pre_r["role"] == "pre"
                and post_r["role"] == "post"
                and chg_r["role"] == "change"
                and len(pre_r["values"]) == len(post_r["values"]) == len(chg_r["values"])
            ):
                for col_idx, (pre_v, post_v, chg_v, chg_tok) in enumerate(
                    zip(pre_r["values"], post_r["values"], chg_r["values"], chg_r["tokens"]),
                    start=1,
                ):
                    if abs(pre_v) < 1e-9:
                        continue
                    drop_pct = (pre_v - post_v) / pre_v * 100.0
                    signed_pct = (post_v - pre_v) / pre_v * 100.0
                    abs_pct = abs(drop_pct)
                    best_expected = min(
                        (drop_pct, signed_pct, abs_pct),
                        key=lambda cand: abs(cand - chg_v),
                    )
                    diff = abs(best_expected - chg_v)
                    if diff > 0.15:
                        rate_change_anomalies.append({
                            "page": pno,
                            "pre_line_no": pre_r["line_no"],
                            "post_line_no": post_r["line_no"],
                            "change_line_no": chg_r["line_no"],
                            "column": col_idx,
                            "pre": pre_v,
                            "post": post_v,
                            "reported_change": chg_tok,
                            "expected_change": round(best_expected, 2),
                            "detail": (
                                f"Page {pno} 第 {col_idx} 列（试验前 L{pre_r['line_no']}={pre_v}，"
                                f"试验后 L{post_r['line_no']}={post_v}，变化率 L{chg_r['line_no']}={chg_tok}%）："
                                f"按变化率公式复算应为 {best_expected:.2f}%，报告填写 {chg_tok}%，偏差 {diff:.2f} 个百分点"
                            ),
                        })

    summary_parts: list[str] = []
    if temps or humids:
        summary_parts.append(
            f"抽取温度 {len(temps)} 处({', '.join(t['value'] + '℃(' + str(t['decimals']) + '位小数)' for t in temps[:4])})，"
            f"湿度 {len(humids)} 处({', '.join(h['value'] + '%RH(' + str(h['decimals']) + '位小数)' for h in humids[:4])})。"
        )
    if rate_change_anomalies:
        summary_parts.append("检出变化率计算偏差：" + "；".join(r["detail"] for r in rate_change_anomalies[:6]))
    if decimal_inconsistencies:
        summary_parts.append("；".join(d["detail"] for d in decimal_inconsistencies[:6]))
    if na_space_anomalies:
        summary_parts.append("；".join(n["detail"] for n in na_space_anomalies[:6]))
    return {
        "operator": "env_format_and_numeric_check",
        "temperatures": temps,
        "humidities": humids,
        "rate_change_anomalies": rate_change_anomalies,
        "decimal_inconsistencies": decimal_inconsistencies,
        "na_space_anomalies": na_space_anomalies,
        "summary": " ".join(summary_parts) if summary_parts else "未抽取到环境温湿度、变化率计算偏差、数位不一致或空值空格异常。",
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
        elif op == "standard_consistency_check":
            results[op] = _op_standard_consistency(pages)
        elif op == "excel_ledger_lookup":
            results[op] = _op_excel_ledger_lookup(pages, materials, ledger_indices)
        elif op == "equipment_date_conflict_check":
            results[op] = _op_equipment_date_conflict(pages, results.get("date_chain_check"))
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
        elif op == "env_format_and_numeric_check":
            for item in (payload.get("rate_change_anomalies") or [])[:10]:
                md_lines.append(f"- **变化率/百分比计算复核偏差（R42/R41/R44 确定性复算）**：{item['detail']}")
            for item in (payload.get("decimal_inconsistencies") or [])[:10]:
                md_lines.append(f"- **小数位数多数基准差异（R40 增强）**：{item['detail']}")
            for item in (payload.get("na_space_anomalies") or [])[:10]:
                md_lines.append(f"- **空值非法空格异常（N/A 与 / 禁空格）**：{item['detail']}")
        elif op == "standard_consistency_check":
            for item in (payload.get("writing_inconsistencies") or [])[:6]:
                md_lines.append(f"- **全文写法不统一（R08 增强）**：{item['detail']}")
        md_lines.append("")
    return {"schema_version": INDEX_SCHEMA_VERSION, "operators": results}, "\n".join(md_lines).strip() + "\n"
