# -*- coding: utf-8 -*-
"""Normalize only vague REVIEW reasons while preserving concrete model evidence."""

from __future__ import annotations

import json
import re
from pathlib import Path

POLICY_PATH = Path(__file__).resolve().parent.parent / "references" / "review-reason-policy.json"


def _policy() -> dict:
    return json.loads(POLICY_PATH.read_text(encoding="utf-8"))


def ensure_specific_review_reason(reason: str) -> str:
    """Add transparent uncertainty to a wholly generic reason, without guessing its cause."""
    policy = _policy()
    prefixes = "|".join(re.escape(item) for item in policy["generic_prefixes"])
    generic = re.compile(
        rf"^(?:{prefixes})(?:[。；：:,，、\s]*(?:仍需|请)?(?:复核|人工核实)?)?[。；：:,，、\s]*$"
    )
    if reason.strip() and not generic.fullmatch(reason.strip()):
        return reason
    suffix = policy["fallback"]
    return f"{reason.rstrip()}；{suffix}" if reason.strip() else suffix


def normalize_review_detail_reasons(markdown: str) -> str:
    """Normalize only explicit reason fields in REVIEW finding/detail text."""
    labels = _policy()["reason_labels"]
    label_pattern = "|".join(map(re.escape, labels))
    pattern = re.compile(rf"^(\s*[-*]\s*\*\*(?:{label_pattern})\*\*[：:]\s*)(.*)$")
    lines = markdown.splitlines()
    trailing_newlines = markdown[len(markdown.rstrip("\r\n")):]
    output: list[str] = []
    block: list[str] = []

    def flush() -> None:
        if not block:
            return
        in_fence = False
        has_review_status = False
        for line in block:
            if re.match(r"^\s*(`{3,}|~{3,})", line):
                in_fence = not in_fence
                continue
            if not in_fence and re.match(
                r"^\s*[-*]\s*\*\*(?:复核状态|审核状态)\*\*[：:]\s*待复核", line
            ):
                has_review_status = True
        is_review = bool(re.search(r"^###\s+.*待复核", block[0]) or has_review_status)
        in_fence = False
        for line in block:
            if re.match(r"^\s*(`{3,}|~{3,})", line):
                in_fence = not in_fence
            if is_review and not in_fence:
                line = pattern.sub(
                    lambda match: match.group(1) + ensure_specific_review_reason(match.group(2)), line,
                )
            output.append(line)
        block.clear()

    for line in lines:
        # A level-1/2 section ends the finding detail.  Do not let a later
        # source-text section inherit the preceding finding's REVIEW status.
        if re.match(r"^#{1,2}\s+", line):
            flush()
        if re.match(r"^###\s+F-[A-Za-z0-9-]+\b", line):
            flush()
        if block or re.match(r"^###\s+F-[A-Za-z0-9-]+\b", line):
            block.append(line)
        else:
            output.append(line)
    flush()
    return "\n".join(output) + trailing_newlines


def normalize_review_coverage_reasons(markdown: str) -> str:
    """Normalize generic reasons only in recognized rule coverage tables."""
    lines = markdown.splitlines()
    trailing_newlines = markdown[len(markdown.rstrip("\r\n")):]
    start = next((index for index, line in enumerate(lines) if line.lstrip().startswith("|")), None)
    if start is None:
        return markdown
    table_lines = lines[start:]
    if len(table_lines) < 2:
        return markdown
    header = [cell.strip() for cell in table_lines[0].strip().strip("|").split("|")]
    result_index = next((i for i, cell in enumerate(header) if cell in {"结果", "结论", "复核结果"}), None)
    reason_index = next((i for i, cell in enumerate(header) if cell in {"证据位置/说明", "依据/限制", "理由/依据", "复核依据", "理由"}), None)
    if result_index is None or reason_index is None:
        return markdown
    output = lines[:start] + [table_lines[0], table_lines[1]]
    for line in table_lines[2:]:
        if not line.lstrip().startswith("|"):
            output.append(line)
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) > max(result_index, reason_index) and cells[result_index].startswith("待复核"):
            cells[reason_index] = ensure_specific_review_reason(cells[reason_index])
            output.append("| " + " | ".join(cells) + " |")
        else:
            output.append(line)
    return "\n".join(output) + trailing_newlines
