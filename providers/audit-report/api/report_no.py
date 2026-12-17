# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Report number extraction for the document list."""

from __future__ import annotations

import re

_INVALID_TOKENS = {"report", "no", "no.", "number", "n/a", "na", "none", "null"}

_PATTERNS = (
    re.compile(
        r"报\s*告\s*编\s*号(?:\s*Report\s*No\.?)?\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9\-/_]{3,40})",
        re.IGNORECASE,
    ),
    re.compile(
        r"报\s*告\s*号(?:\s*Report\s*No\.?)?\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9\-/_]{3,40})",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<!文件)编\s*号\s*编\s*号\s*[:：]\s*([A-Za-z0-9][A-Za-z0-9\-/_]{4,40})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bReport\s*No\.?\s*[:：]\s*([A-Za-z0-9][A-Za-z0-9\-/_]{3,40})",
        re.IGNORECASE,
    ),
    re.compile(r"\b(GDTS[A-Z]\d{5,14}[A-Z0-9]{0,6})\b"),
    re.compile(r"\b(RPT-\d{4}-\d{3,6}[A-Za-z]?)\b"),
    re.compile(r"\b(JC-\d{4}-\d{5,9}[A-Za-z]?)\b"),
    re.compile(r"\b([A-Z]{2,5}-\d{4}-\d{4,8}[A-Za-z]?)\b"),
)

_FILENAME_LEADING_DATE_RE = re.compile(r"^[\s【\[（(]*\d{6,8}[\]】）)\s\-_]*")
_FILENAME_PREFIX_PATTERNS = (
    re.compile(r"^([A-Z]{2,8}\d{5,14}[A-Z0-9]{0,6})(?=$|[\s\-_#（(【\[]|[\u4e00-\u9fff])"),
    re.compile(r"\b(GDTS[A-Z]\d{5,14}[A-Z0-9]{0,6})\b"),
    re.compile(r"\b(RPT-\d{4}-\d{3,6}[A-Za-z]?)\b"),
    re.compile(r"\b(JC-\d{4}-\d{5,9}[A-Za-z]?)\b"),
    re.compile(r"\b([A-Z]{2,5}-\d{4}-\d{4,8}[A-Za-z]?)\b"),
)


def extract_report_no_from_filename(file_name: str) -> str:
    """Extract a leading inspection/report number from a report filename if unambiguous."""
    raw = str(file_name or "").strip().strip("`")
    if not raw:
        return ""
    base = raw.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    stem = base.rsplit(".", 1)[0] if "." in base else base
    cleaned = _FILENAME_LEADING_DATE_RE.sub("", stem).strip()
    if not cleaned:
        return ""
    for pattern in _FILENAME_PREFIX_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            cand = match.group(1).strip(" -_/")
            if cand and cand.casefold() not in _INVALID_TOKENS:
                return cand
    return ""


def extract_report_no(text: str, file_name: str = "") -> str:
    """Return the first plausible report number from document text or filename fallback."""
    normalized = str(text or "")
    for pattern in _PATTERNS:
        for match in pattern.finditer(normalized):
            cand = match.group(1).strip()
            if cand and cand.casefold() not in _INVALID_TOKENS and not cand.upper().startswith(("GDTS-RD-", "GDTS-TR-")):
                return cand
    if file_name:
        return extract_report_no_from_filename(file_name)
    return ""
