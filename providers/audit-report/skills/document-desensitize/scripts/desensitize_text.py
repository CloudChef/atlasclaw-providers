#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local text & structured file (.txt / .md / .json / .xml / .csv) desensitization."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from desensitize_core import (
    DesensitizationPolicy,
    LABEL_SEPARATORS,
    load_policy,
    redact_direct_pii_in_text,
    scan_residual_risks,
    sha256_file,
)


def _is_sensitive_key(key: str, policy: DesensitizationPolicy) -> bool:
    cleaned = str(key or "").strip().strip('"\'`* ')
    if not cleaned:
        return False
    if any(kw in cleaned for kw in policy.exclude_keywords):
        return False
    norm = LABEL_SEPARATORS.sub("", cleaned).casefold()
    if not norm:
        return False
    if any(LABEL_SEPARATORS.sub("", r).casefold() == norm for r in policy.retained_labels):
        return False
    return any(LABEL_SEPARATORS.sub("", s).casefold() == norm for s in policy.sensitive_labels)


_JSON_KV_RE = re.compile(r'("([^"]{1,60})"\s*:\s*")([^"\n]*)(")')
_XML_TAG_RE = re.compile(r"(<([A-Za-z0-9_:\-\u4e00-\u9fff]{1,60})>)([^<\n]+)(</\2>)")


_ADDRESS_KEY_HINTS = ("地址", "address", "location", "场所", "地点")


def _is_address_key(key: str) -> bool:
    low = str(key or "").casefold()
    return any(h in low for h in _ADDRESS_KEY_HINTS)


def desensitize_text_content(
    content: str,
    *,
    policy: DesensitizationPolicy | None = None,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
) -> tuple[str, dict[str, Any]]:
    pol = policy or load_policy("lab-audit-report", custom_terms=custom_terms)
    rep = pol.replacement_token
    diff_preview: list[dict[str, Any]] = []
    out_lines: list[str] = []
    redacted_lines = 0
    redacted_hits = 0
    active_multiline_addr = False

    for line_no, line in enumerate(content.splitlines(), 1):
        new_line = line
        line_hits = 0
        stripped = line.strip()

        if active_multiline_addr:
            if (
                stripped
                and stripped not in {"N/A", rep, "/"}
                and ":" not in stripped
                and "：" not in stripped
                and "|" not in stripped
                and not stripped.startswith(("#", "- ", "* ", "<", "{", "}"))
            ):
                leading_ws = line[:len(line) - len(line.lstrip())]
                new_line = f"{leading_ws}{rep}"
                line_hits += 1
            else:
                active_multiline_addr = False

        # 1. JSON string key:value
        def _repl_json(m: re.Match) -> str:
            nonlocal line_hits
            key, val = m.group(2), m.group(3)
            if val.strip() and val.strip() not in {"N/A", rep} and _is_sensitive_key(key, pol):
                line_hits += 1
                return f"{m.group(1)}{rep}{m.group(4)}"
            return m.group(0)

        new_line = _JSON_KV_RE.sub(_repl_json, new_line)

        # 2. XML tag content
        def _repl_xml(m: re.Match) -> str:
            nonlocal line_hits
            tag, val = m.group(2), m.group(3)
            if val.strip() and val.strip() not in {"N/A", rep} and _is_sensitive_key(tag, pol):
                line_hits += 1
                return f"{m.group(1)}{rep}{m.group(4)}"
            return m.group(0)

        new_line = _XML_TAG_RE.sub(_repl_xml, new_line)

        # 3. Plain "Label: Value" or Markdown "- **Label**：Value"
        if ":" in new_line or "：" in new_line:
            left, sep, right = re.split(r"([:：])", new_line, maxsplit=1)
            left_clean = re.sub(r"^[\s\-*#>|`]+", "", left).strip().strip("*` ")
            if _is_sensitive_key(left_clean, pol) and right.strip() not in {"", "N/A", rep, "/"}:
                new_line = f"{left}{sep} {rep}"
                line_hits += 1
                active_multiline_addr = _is_address_key(left_clean)
            else:
                active_multiline_addr = False

        # 4. Direct PII (mobile, landline, email, ID card) & custom terms
        new_line, pii_hits = redact_direct_pii_in_text(new_line, pol, replacement=rep)
        line_hits += pii_hits

        if new_line != line:
            redacted_lines += 1
            redacted_hits += max(1, line_hits)
            if len(diff_preview) < 80:
                diff_preview.append({
                    "line": line_no,
                    "before": line.strip()[:120],
                    "before_len": len(line),
                    "after": new_line[:120],
                    "reason": "敏感文本行脱敏",
                })
        out_lines.append(new_line)

    result_text = "\n".join(out_lines)
    if content.endswith("\n") and not result_text.endswith("\n"):
        result_text += "\n"
    residual = scan_residual_risks(result_text, pol)
    return result_text, {
        "lines": len(out_lines),
        "redacted_lines": redacted_lines,
        "redacted_hits": redacted_hits,
        "diff_preview": diff_preview,
        "residual_warnings": residual,
    }


def desensitize_text_file(
    input_path: Path,
    output_path: Path,
    *,
    policy: DesensitizationPolicy | None = None,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
) -> dict[str, Any]:
    pol = policy or load_policy("lab-audit-report", custom_terms=custom_terms)
    source_sha = sha256_file(input_path)
    raw = input_path.read_text(encoding="utf-8", errors="replace")
    redacted, info = desensitize_text_content(raw, policy=pol)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(redacted, encoding="utf-8")
    return {
        "file": str(input_path),
        "output": str(output_path),
        "type": "text",
        "source_sha256": source_sha,
        "desensitized_sha256": sha256_file(output_path),
        **info,
    }
