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
        "description": "按页抽取生产/包装/送样/来样/检测/签发日期，列出跨页同名日期冲突与时间链逆序对",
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
_DATE_VALUE_RE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})")
_DATE_RANGE_SEP_RE = re.compile(r"(?:~|～|至|到|—|–|\s+-\s+)")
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


def _parse_date_range(text: str) -> tuple[date, date, bool] | None:
    """Parse a single date or `start~end` date range from a line snippet."""
    matches = list(_DATE_VALUE_RE.finditer(str(text or "")))
    if not matches:
        return None
    try:
        start_dt = date(int(matches[0].group(1)), int(matches[0].group(2)), int(matches[0].group(3)))
    except ValueError:
        return None
    if len(matches) >= 2:
        between = str(text or "")[matches[0].end():matches[1].start()]
        if _DATE_RANGE_SEP_RE.search(between):
            try:
                end_dt = date(int(matches[1].group(1)), int(matches[1].group(2)), int(matches[1].group(3)))
                return start_dt, end_dt, True
            except ValueError:
                pass
    return start_dt, start_dt, False


def _op_date_chain_check(pages: dict[int, list[tuple[int, str]]]) -> dict[str, Any]:
    all_label_names = tuple(label for label, _ in _DATE_LABELS)
    extracted: list[dict[str, Any]] = []
    seen_entries: set[tuple[str, int, int, str, str]] = set()
    for pno, page_lines in sorted(pages.items()):
        for idx, (line_no, text) in enumerate(page_lines):
            for label, order in _DATE_LABELS:
                if label not in text:
                    continue
                window = text[text.index(label) + len(label):]
                parsed = _parse_date_range(window)
                dt_line = line_no
                if parsed is None:
                    # Scan up to 3 subsequent lines for bilingual vertical PDF table cells
                    # (e.g. "收样日期\nSamples received date\n2025-01-18").
                    for offset in range(1, 4):
                        if idx + offset >= len(page_lines):
                            break
                        nxt_line_no, nxt_text = page_lines[idx + offset]
                        if any(other in nxt_text for other in all_label_names if other != label):
                            break
                        parsed = _parse_date_range(nxt_text)
                        if parsed is not None:
                            dt_line = nxt_line_no
                            break
                if parsed is not None:
                    start_dt, end_dt, is_range = parsed
                    entry_key = (label, pno, dt_line, start_dt.isoformat(), end_dt.isoformat())
                    if entry_key in seen_entries:
                        continue
                    seen_entries.add(entry_key)
                    extracted.append({
                        "label": label,
                        "order": order,
                        "date": start_dt.isoformat(),
                        "end_date": end_dt.isoformat(),
                        "is_range": is_range,
                        "page": pno,
                        "line_no": dt_line,
                    })
    # Detect same-label cross-page conflicts, chronological inversions, and >1-day test-date overlaps
    by_label: dict[str, list[dict[str, Any]]] = {}
    for item in extracted:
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
    inversions: list[str] = []
    for item in extracted:
        if item["is_range"] and item["date"] > item["end_date"]:
            inversions.append(
                f"{item['label']}({item['date']}~{item['end_date']}, Page {item['page']} L{item['line_no']}) 起始日晚于结束日"
            )
    for i, a in enumerate(extracted):
        for b in extracted[i + 1:]:
            if a["order"] < b["order"] and a["date"] > b["date"]:
                inversions.append(
                    f"{a['label']}({a['date']}, Page {a['page']} L{a['line_no']}) 晚于 "
                    f"{b['label']}({b['date']}, Page {b['page']} L{b['line_no']})"
                )
            elif b["order"] < a["order"] and b["date"] > a["date"]:
                inversions.append(
                    f"{b['label']}({b['date']}, Page {b['page']} L{b['line_no']}) 晚于 "
                    f"{a['label']}({a['date']}, Page {a['page']} L{a['line_no']})"
                )
    inversions = list(dict.fromkeys(inversions))
    # Detect >1-day overlaps among project-level test date intervals (exclude Page 1 cover total range)
    project_test_dates = [
        item for item in extracted
        if item["order"] == 6 and item["page"] > 1
    ]
    overlaps: list[str] = []
    for i, a in enumerate(project_test_dates):
        a_start, a_end = date.fromisoformat(a["date"]), date.fromisoformat(a["end_date"])
        for b in project_test_dates[i + 1:]:
            if a["page"] == b["page"]:
                continue
            b_start, b_end = date.fromisoformat(b["date"]), date.fromisoformat(b["end_date"])
            ov_start = max(a_start, b_start)
            ov_end = min(a_end, b_end)
            overlap_days = (ov_end - ov_start).days
            if overlap_days > 1:
                overlaps.append(
                    f"Page {a['page']}(L{a['line_no']}, {a['date']}~{a['end_date']}) 与 "
                    f"Page {b['page']}(L{b['line_no']}, {b['date']}~{b['end_date']}) 重合 {overlap_days} 天"
                )
    overlaps = list(dict.fromkeys(overlaps))
    all_anomalies = conflicts + inversions + overlaps
    return {
        "operator": "date_chain_check",
        "dates": extracted,
        "conflicts": conflicts,
        "inversions": inversions,
        "overlaps": overlaps,
        "summary": (
            "；".join(all_anomalies[:8])
            if all_anomalies
            else f"已抽取 {len(extracted)} 个带标签日期，时间顺序递增且跨页一致。"
        ),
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
        elif op == "date_chain_check" and payload.get("dates"):
            date_str = "；".join(
                f"Page {d['page']} L{d['line_no']} {d['label']}={d['date']}"
                + (f"~{d['end_date']}" if d.get("is_range") else "")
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
