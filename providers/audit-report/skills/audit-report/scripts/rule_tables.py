# -*- coding: utf-8 -*-
"""Discover rule-result Markdown tables from their column schema."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Collection


@dataclass(frozen=True)
class RuleTableRow:
    """A data row and its source offsets within the original Markdown."""

    start: int
    end: int
    cells: tuple[str, ...]


@dataclass(frozen=True)
class RuleTable:
    """A rule-result table discovered by its semantic column headers."""

    start: int
    end: int
    header_start: int
    headers: tuple[str, ...]
    columns: dict[str, int]
    rows: tuple[RuleTableRow, ...]
    full_report: bool


_HEADER_ALIASES = {
    "rule_id": {"#", "规则号", "规则id", "规则", "编号", "rule id", "rule", "rule no."},
    "result": {
        "结果", "本项目结果", "审核结果", "核查结果", "判定结果", "本组结果",
        "检查结果", "结论", "已有结论", "复核结果", "result", "outcome", "status",
    },
    "basis": {"证据位置/说明", "检查说明", "证据/限制", "依据/限制", "依据/说明", "复核依据", "理由/依据", "理由", "依据", "说明", "证据", "basis", "evidence", "reason", "evidence location", "evidence / basis"},
    "module": {"模块", "module"},
    "item": {"检查项", "检查内容", "规则项", "check item", "rule item", "check"},
    "severity": {"等级", "级别", "severity", "grade"},
    "related_findings": {"关联问题", "关联问题编号", "related findings"},
}
_APPENDIX = re.compile(r"(?m)^#\s+附录：分项目审核原文\s*$")
_FINDING_ID_HEADERS = {
    "问题编号", "问题id", "fid", "原候选编号", "最终问题编号", "最终fid", "序号/fid",
    "最终问题id", "finding id", "final finding id", "candidate id", "original candidate id",
    "issue id", "serial/fid",
}


def find_rule_tables(
    markdown: str,
    rule_ids: Collection[str] = (),
    *,
    full_report: bool = False,
) -> list[RuleTable]:
    """Return rule-result tables with source offsets, excluding examples and unrelated tables.

    When ``full_report`` is true, require module, check-item, severity, result, basis,
    and rule-identity columns and stop at the code-owned project appendix marker.
    ``rule_ids`` is accepted for call-site clarity; table discovery does not reject a
    schema-valid table when its rows contain unknown or no authorized IDs.
    """
    authorized_ids = set(rule_ids)
    source = markdown
    limit = len(source)
    if full_report and (appendix := _APPENDIX.search(source)):
        limit = appendix.start()
    lines: list[tuple[int, int, str]] = []
    offset = 0
    in_fence = False
    fence_marker = ""
    fence_length = 0
    for line in source[:limit].splitlines(keepends=True):
        content = line.rstrip("\r\n")
        stripped = content.lstrip()
        fence = re.match(r"(`{3,}|~{3,})", stripped)
        if fence:
            marker = fence.group(1)
            if not in_fence:
                in_fence, fence_marker, fence_length = True, marker[0], len(marker)
            elif marker[0] == fence_marker and len(marker) >= fence_length:
                in_fence, fence_marker, fence_length = False, "", 0
            lines.append((offset, offset + len(content), ""))
        elif in_fence or stripped.startswith(">"):
            lines.append((offset, offset + len(content), ""))
        else:
            lines.append((offset, offset + len(content), content))
        offset += len(line)

    tables: list[RuleTable] = []
    index = 0
    while index + 1 < len(lines):
        start, _end, header_line = lines[index]
        if not header_line.lstrip().startswith("|") or not lines[index + 1][2].lstrip().startswith("|"):
            index += 1
            continue
        headers = split_cells(header_line)
        separator = split_cells(lines[index + 1][2])
        if len(headers) != len(separator) or not all(re.fullmatch(r":?-{3,}:?", cell.strip())
                                                       for cell in separator):
            index += 1
            continue
        normalized_headers = {re.sub(r"\s+", " ", cell.strip().strip("`*_ ")).casefold()
                              for cell in headers}
        if normalized_headers & _FINDING_ID_HEADERS:
            index += 1
            continue
        columns = _columns(headers)
        required = {"rule_id", "result", "basis"}
        if full_report:
            required |= {"module", "item", "severity"}
        if not required.issubset(columns):
            index += 1
            continue
        rows: list[RuleTableRow] = []
        table_end = lines[index + 1][1]
        row_index = index + 2
        while row_index < len(lines) and lines[row_index][2].lstrip().startswith("|"):
            row_start, row_end, row_line = lines[row_index]
            cells = split_cells(row_line)
            id_index = columns["rule_id"]
            if len(cells) > id_index:
                row_id = cells[columns["rule_id"]].strip("`*_ ")
                if row_id and (not authorized_ids or row_id in authorized_ids):
                    rows.append(RuleTableRow(row_start, row_end, tuple(cells)))
            table_end = row_end
            row_index += 1
        is_full_report = {"module", "item", "severity"}.issubset(columns)
        tables.append(RuleTable(start, table_end, start, tuple(headers), columns, tuple(rows), is_full_report))
        index = row_index
    return tables


def _columns(headers: list[str]) -> dict[str, int]:
    normalized = [re.sub(r"\s+", " ", cell.strip().strip("`*_ ")).casefold() for cell in headers]
    columns: dict[str, int] = {}
    for canonical, aliases in _HEADER_ALIASES.items():
        index = next((position for position, value in enumerate(normalized) if value in aliases), None)
        if index is not None:
            columns[canonical] = index
    return columns


def split_cells(line: str) -> list[str]:
    """Split a Markdown table row while respecting escaped vertical bars."""
    cells: list[str] = []
    current: list[str] = []
    escaped = False
    for char in line.strip():
        if char == "|" and not escaped:
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        if char == "\\" and not escaped:
            escaped = True
        else:
            escaped = False
    if current or line.rstrip().endswith("|"):
        cells.append("".join(current).strip())
    if cells and not cells[0]:
        cells.pop(0)
    if cells and not cells[-1]:
        cells.pop()
    return cells


def clean_cell(value: str) -> str:
    """Remove common Markdown emphasis and code delimiters around a cell value."""
    return value.strip().strip("`*_ ")
