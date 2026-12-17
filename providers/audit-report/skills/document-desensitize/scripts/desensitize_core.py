#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared desensitization policy loader, pattern matchers, and residual risk scanner."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

POLICY_VERSION = "1.2.0"
SKILL_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POLICY_PATH = SKILL_ROOT / "references" / "desensitization-policy.json"

# Direct PII / contact / detailed address regex patterns (safe for lab reports: avoid matching sample/part/report IDs)
CN_MOBILE_RE = re.compile(r"(?<!\d)(?:\+?86[-\s]?)?1[3-9]\d{9}(?!\d)")
CN_LANDLINE_RE = re.compile(
    r"(?<!\d)(?:(?:\(\+?86\)|\+86)[-\s]?[1-9]\d{1,2}|0\d{2,3})[-\s]\d{7,8}(?:-\d{1,4})?(?!\d)"
)
EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9._%+-])")
CN_ID_CARD_RE = re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")

_CN_PROVINCE_OR_MUNICIPALITY = (
    r"(?:(?:北京|天津|上海|重庆)市|"
    r"(?:河北|山西|辽宁|吉林|黑龙江|江苏|浙江|安徽|福建|江西|山东|河南|湖北|湖南|广东|海南|四川|贵州|云南|陕西|甘肃|青海|台湾)省|"
    r"(?:内蒙古|广西壮族|广西|西藏|宁夏回族|宁夏|新疆维吾尔|新疆)(?:自治区)?|"
    r"(?:香港|澳门)(?:特别行政区)?)"
)

CN_ADDRESS_RE = re.compile(
    r"(?:中国(?:[（(][\u4e00-\u9fff]{2,6}[）)])?)?(?:"
    rf"{_CN_PROVINCE_OR_MUNICIPALITY}(?:[\u4e00-\u9fff]{{2,6}}(?:市|自治州|盟))?"
    r"(?:[\u4e00-\u9fff]{1,12}(?:区|县|旗|市|镇|乡|街道|工业园区?|经济开发区|技术开发区|高新区|保税区|自由贸易试验区|自贸试验区|自贸区|新片区))+"
    r"|"
    r"(?:自由贸易试验区|自贸试验区)[\u4e00-\u9fff]{1,10}(?:新片区|片区|区|保税区)"
    r"|"
    r"(?<![公司院厂部处室科及与和在由向至到为系于])[\u4e00-\u9fff]{2,4}市"
    r"(?:[\u4e00-\u9fff]{1,8}(?:区|县|旗|镇|乡|街道|工业园区?|经济开发区|技术开发区|高新区|保税区))+"
    r")"
    r"[\u4e00-\u9fffA-Za-z0-9\-－—（）()]{1,24}(?:路|街|大道|公路|道|巷|弄|胡同)"
    r"(?:[ \t]*\d+[ \t]*(?:号|弄)?(?:[\u4e00-\u9fffA-Za-z0-9\-－—#号幢栋座室层单元 \t]{0,18}(?:号|幢|栋|座|室|层|单元))?)?"
)

EN_ADDRESS_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:(?:Building|Bldg\.?|Room|Rm\.?|Floor|Unit)\s*[A-Za-z0-9#\-]+[,\s]+){0,2}"
    r"No\.\s*\d+[A-Za-z0-9,\s.\-]{2,80}\b"
    r"(?:Road|Rd\.?|Street|St\.?|Avenue|Ave\.?|Highway|Boulevard|Blvd\.?)"
    r"[A-Za-z0-9,\s.\-]{2,95}\b(?:China|P\.?\s*R\.?\s*C\.?|Province|City|District|County)\b",
    re.IGNORECASE,
)

CN_COMPANY_RE = re.compile(
    r"[\u4e00-\u9fffA-Za-z0-9（）()·\-]{2,36}"
    r"(?:股份有限公司|有限责任公司|控股集团有限公司|集团有限公司|研究院有限公司|汽车工业有限公司|"
    r"科技有限公司|汽车有限公司|实业有限公司|制造有限公司|材料有限公司|电子有限公司|电气有限公司|"
    r"部件有限公司|系统有限公司|检测技术有限公司|检验检测有限公司|测试技术有限公司|"
    r"有限公司|控股集团|集团公司|汽车研究院|研究总院|检测中心|检验中心)"
)
_CN_COMPANY_LEADING_CLAUSE_RE = re.compile(
    r"^(?:本(?:标准|文件|规范|报告|项目|试验|检测)(?:由|系|归|属)|"
    r"(?:起草|归口|提出|发布|委托|生产|制造|受检|供应|试验|检测)单位(?:名称)?(?:为|是|系)?|"
    r"由|与|和|及|为|系|归|向|对)"
)

EN_COMPANY_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Z][A-Za-z0-9&'().,\-]*)"
    r"(?:[ \t]+(?:[A-Za-z][A-Za-z0-9&'().,\-]*|of|and|for|the)){0,12}"
    r"[ \t]+(?:Co[ \t]*\.?[ \t]*[,，·]?[ \t]*(?:Ltd|LTD)\.?|GmbH(?:[ \t]+&?[ \t]*Co\.?(?:[ \t]+KG)?)?|"
    r"Gmbh(?:[ \t]+Co\.?)?|Corporation|Incorporated|Corp\.?|Inc\.?|Limited|Ltd\.|LTD\.?)"
)
_EN_COMPANY_LEADING_VERB_RE = re.compile(
    r"^(?:(?:issued|published|prepared|drafted|approved|manufactured|supplied|produced|owned)[ \t]+by|"
    r"copyright(?:[ \t]+by)?|client|applicant|customer|supplier|manufacturer|by)[ \t:：]+",
    re.IGNORECASE,
)

# Backward-compatible combined alias
COMPANY_SUFFIX_RE = CN_COMPANY_RE

# Whitelist patterns that must NEVER be masked in lab reports (sample IDs, device IDs, dates, standards, metrics)
LAB_CODE_RE = re.compile(
    r"^(?:"
    r"GDTS[A-Z0-9\-]+|"
    r"DTS-[A-Z0-9\-]+|"
    r"(?:GB/T|GB|ISO|IEC|ASTM|DIN|SAE|Q/[A-Z]+)\s*[\w.\-/]+|"
    r"20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?|"
    r"[+-]?\d+(?:\.\d+)?\s*(?:℃|°C|%|%RH|mm|cm|m|kV|V|mV|A|mA|Hz|kHz|MHz|N|kN|MPa|Pa|g|kg|h|min|s|Ω|MΩ|dB)?|"
    r"(?:OK|NG|N/A|PASS|FAIL|合格|不合格|符合|不符合|不适用|无异常)|"
    r"[A-Z0-9]{2,6}-\d{2,6}(?:-[A-Z0-9]{1,6})?|"
    r"\d{4,6}[#号]?"
    r")$",
    re.IGNORECASE,
)

LABEL_SEPARATORS = re.compile(r"[\s:：/／()（）\[\]【】]")


@dataclass(frozen=True)
class DesensitizationPolicy:
    profile: str
    policy_version: str
    replacement_token: str
    table_replacement_token: str
    exclude_keywords: tuple[str, ...]
    signature_labels: tuple[str, ...]
    sensitive_label_groups: dict[str, tuple[str, ...]]
    retained_labels: tuple[str, ...]
    partial_replace_words: tuple[str, ...]
    whitelisted_lab_patterns: tuple[str, ...]
    spreadsheet_sensitive_headers: tuple[str, ...]
    spreadsheet_whitelist_headers: tuple[str, ...]
    custom_terms: tuple[str, ...] = field(default_factory=tuple)

    @property
    def sensitive_labels(self) -> tuple[str, ...]:
        seen: list[str] = []
        for group in self.sensitive_label_groups.values():
            for label in group:
                if label not in seen:
                    seen.append(label)
        return tuple(seen)

    @property
    def all_custom_and_partial_words(self) -> tuple[str, ...]:
        combined: list[str] = []
        seen_cf: set[str] = set()
        for word in (*self.partial_replace_words, *self.custom_terms):
            cleaned = str(word or "").strip()
            if not cleaned:
                continue
            cf = cleaned.casefold()
            if cf not in seen_cf:
                seen_cf.add(cf)
                combined.append(cleaned)
        return tuple(sorted(combined, key=len, reverse=True))


def normalize_custom_terms(custom_terms: list[str] | tuple[str, ...] | str | None) -> tuple[str, ...]:
    if not custom_terms:
        return ()
    if isinstance(custom_terms, str):
        raw = [part.strip() for part in re.split(r"[\r\n,;，；、]+", custom_terms)]
    else:
        raw = [str(part or "").strip() for part in custom_terms]
    deduped: list[str] = []
    seen: set[str] = set()
    for term in raw:
        if len(term) < 2 and not (len(term) == 1 and ord(term) > 127):
            continue
        cf = term.casefold()
        if cf not in seen:
            seen.add(cf)
            deduped.append(term)
    return tuple(deduped)


def load_policy(
    profile: str = "lab-audit-report",
    *,
    custom_terms: list[str] | tuple[str, ...] | str | None = None,
    policy_path: Path | None = None,
) -> DesensitizationPolicy:
    path = policy_path or DEFAULT_POLICY_PATH
    raw = json.loads(path.read_text(encoding="utf-8"))
    profiles = raw.get("profiles") or {}
    if profile not in profiles:
        raise ValueError(f"Unknown desensitization profile: {profile!r} (available: {sorted(profiles)})")
    cfg = profiles[profile]
    groups = {
        str(k): tuple(str(x) for x in v)
        for k, v in (cfg.get("sensitive_label_groups") or {}).items()
    }
    return DesensitizationPolicy(
        profile=profile,
        policy_version=str(raw.get("policy_version") or POLICY_VERSION),
        replacement_token=str(cfg.get("replacement_token") or "[已脱敏]"),
        table_replacement_token=str(cfg.get("table_replacement_token") or "N/A"),
        exclude_keywords=tuple(str(x) for x in (cfg.get("exclude_keywords") or ())),
        signature_labels=tuple(str(x) for x in (cfg.get("signature_labels") or ())),
        sensitive_label_groups=groups,
        retained_labels=tuple(str(x) for x in (cfg.get("retained_labels") or ())),
        partial_replace_words=tuple(str(x) for x in (cfg.get("partial_replace_words") or ())),
        whitelisted_lab_patterns=tuple(str(x) for x in (cfg.get("whitelisted_lab_patterns") or ())),
        spreadsheet_sensitive_headers=tuple(str(x) for x in (cfg.get("spreadsheet_sensitive_headers") or ())),
        spreadsheet_whitelist_headers=tuple(str(x) for x in (cfg.get("spreadsheet_whitelist_headers") or ())),
        custom_terms=normalize_custom_terms(custom_terms),
    )


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_bundle_sha256(items: list[dict[str, Any]]) -> str:
    """Compute a deterministic aggregate SHA-256 over all included desensitized items."""
    canonical_rows = []
    for item in items:
        if item.get("excluded"):
            continue
        canonical_rows.append({
            "item_id": str(item.get("item_id") or ""),
            "category": str(item.get("category") or ""),
            "desensitized_sha256": str(item.get("desensitized_sha256") or ""),
        })
    canonical_rows.sort(key=lambda r: (r["category"], r["item_id"]))
    payload = json.dumps(canonical_rows, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def is_whitelisted_lab_org(text: str, policy: DesensitizationPolicy) -> bool:
    if not policy.whitelisted_lab_patterns:
        return False
    folded = text.casefold()
    return any(pat.casefold() in folded for pat in policy.whitelisted_lab_patterns)


def find_sensitive_company_spans(
    text: str,
    policy: DesensitizationPolicy,
) -> list[tuple[int, int, str]]:
    """Locate non-whitelisted Chinese and English enterprise/organization names in `text`.

    Shared as the single source of truth across L1 digital text redaction (PDF, DOCX,
    XLSX, TXT/MD/CSV/JSON), L2 image OCR classification, and post-redaction residual
    verification so redaction criteria and residual checks never diverge.
    """
    if not text:
        return []

    spans: list[tuple[int, int, str]] = []
    for m in CN_COMPANY_RE.finditer(text):
        s, e = m.span()
        cand = text[s:e]
        pm = _CN_COMPANY_LEADING_CLAUSE_RE.match(cand)
        if pm and len(cand) - pm.end() >= 4:
            s += pm.end()
            cand = text[s:e]
        if not is_whitelisted_lab_org(cand, policy):
            spans.append((s, e, cand))

    for m in EN_COMPANY_RE.finditer(text):
        s, e = m.span()
        cand = text[s:e]
        pm = _EN_COMPANY_LEADING_VERB_RE.match(cand)
        if pm and len(cand) - pm.end() >= 4:
            s += pm.end()
            cand = text[s:e]
        if not is_whitelisted_lab_org(cand, policy):
            spans.append((s, e, cand))

    if not spans:
        return []
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    merged: list[tuple[int, int, str]] = []
    for s, e, cand in spans:
        if merged and s < merged[-1][1]:
            if e > merged[-1][1]:
                merged[-1] = (merged[-1][0], e, text[merged[-1][0]:e])
        else:
            merged.append((s, e, cand))
    return merged


def is_whitelisted_technical_token(text: str, policy: DesensitizationPolicy) -> bool:
    cleaned = str(text or "").strip()
    if not cleaned:
        return True
    if LAB_CODE_RE.fullmatch(cleaned):
        return True
    if any(kw in cleaned for kw in policy.exclude_keywords):
        return True
    if is_whitelisted_lab_org(cleaned, policy):
        return True
    return False


def find_custom_term_spans(text: str, terms: tuple[str, ...]) -> list[tuple[int, int, str]]:
    if not text or not terms:
        return []
    folded = text.casefold()
    spans: list[tuple[int, int, str]] = []
    for term in terms:
        needle = term.casefold()
        start = 0
        while True:
            pos = folded.find(needle, start)
            if pos < 0:
                break
            spans.append((pos, pos + len(term), term))
            start = pos + len(term)
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    merged: list[tuple[int, int, str]] = []
    for s, e, term in spans:
        if merged and s < merged[-1][1]:
            if e > merged[-1][1]:
                merged[-1] = (merged[-1][0], e, merged[-1][2])
        else:
            merged.append((s, e, term))
    return merged


def redact_direct_pii_in_text(
    text: str,
    policy: DesensitizationPolicy,
    *,
    replacement: str | None = None,
) -> tuple[str, int]:
    """Redact direct PII patterns (mobile, landline, email, ID card) and custom/partial words."""
    if not text:
        return text, 0
    rep = replacement if replacement is not None else policy.replacement_token
    hits = 0
    out = text

    for regex in (EMAIL_RE, CN_ID_CARD_RE, CN_MOBILE_RE, CN_LANDLINE_RE):
        out, n = regex.subn(rep, out)
        hits += n

    company_spans = find_sensitive_company_spans(out, policy)
    if company_spans:
        parts_co: list[str] = []
        cursor = 0
        for s, e, _org in company_spans:
            parts_co.append(out[cursor:s])
            parts_co.append(rep)
            cursor = e
            hits += 1
        parts_co.append(out[cursor:])
        out = "".join(parts_co)

    for regex in (CN_ADDRESS_RE, EN_ADDRESS_RE):
        out, n = regex.subn(rep, out)
        hits += n

    words = policy.all_custom_and_partial_words
    if words:
        spans = find_custom_term_spans(out, words)
        if spans:
            parts: list[str] = []
            cursor = 0
            for s, e, _term in spans:
                parts.append(out[cursor:s])
                parts.append(rep)
                cursor = e
                hits += 1
            parts.append(out[cursor:])
            out = "".join(parts)

    return out, hits


def classify_ocr_text_sensitivity(
    text: str,
    policy: DesensitizationPolicy,
) -> tuple[bool, str, str]:
    """Decide whether an OCR text box contains sensitive data to auto-mask.

    Returns `(is_sensitive, category, reason)`. Strictly preserves whitelisted lab IDs,
    sample codes, dates, standard numbers, and numeric test readings.
    """
    cleaned = str(text or "").strip()
    if not cleaned:
        return False, "", ""

    # Custom/partial words ALWAYS override unless identical to a protected standard/sample code
    custom_spans = find_custom_term_spans(cleaned, policy.all_custom_and_partial_words)
    if custom_spans:
        return True, "custom_term", f"命中敏感词「{custom_spans[0][2]}」"

    if EMAIL_RE.search(cleaned):
        return True, "contact_and_address", "命中电子邮箱"
    if CN_ID_CARD_RE.search(cleaned):
        return True, "personal_and_signature", "命中身份证号"
    if CN_MOBILE_RE.search(cleaned):
        return True, "contact_and_address", "命中手机号码"
    if CN_LANDLINE_RE.search(cleaned):
        return True, "contact_and_address", "命中固定电话"
    if CN_ADDRESS_RE.search(cleaned) or EN_ADDRESS_RE.search(cleaned):
        return True, "contact_and_address", "命中详细地址"

    # Protect lab codes, sample numbers, standards, and testing laboratories
    if is_whitelisted_technical_token(cleaned, policy):
        return False, "", ""

    # Sensitive company name (non-whitelisted testing lab)
    if find_sensitive_company_spans(cleaned, policy):
        return True, "client_identity", "命中疑似委托方/企业名称"

    # Label + non-empty value inside image (e.g., "委托单位：XXX" or "联系人：张三")
    if ":" in cleaned or "：" in cleaned:
        left, right = re.split(r"[:：]", cleaned, maxsplit=1)
        left_norm = LABEL_SEPARATORS.sub("", left).casefold()
        right_clean = right.strip()
        if right_clean and right_clean not in {"N/A", "/", "-", "[已脱敏]"}:
            if not any(kw in left for kw in policy.exclude_keywords):
                for cat, labels in policy.sensitive_label_groups.items():
                    for lbl in labels:
                        if LABEL_SEPARATORS.sub("", lbl).casefold() == left_norm:
                            return True, cat, f"命中敏感字段「{lbl}」"

    return False, "", ""


def _mask_snippet(snippet: str) -> str:
    s = re.sub(r"\s+", " ", str(snippet or "")).strip()
    if len(s) <= 4:
        return s[:1] + "***"
    if len(s) <= 12:
        return s[:2] + "***" + s[-2:]
    return s[:4] + "***" + s[-4:]


def scan_residual_risks(
    text: str,
    policy: DesensitizationPolicy,
    *,
    location: str = "",
    max_warnings: int = 50,
) -> list[dict[str, Any]]:
    """Scan already-desensitized text for potential residual sensitive strings."""
    if not text:
        return []
    warnings: list[dict[str, Any]] = []
    index_by_key: dict[tuple[str, str, str], int] = {}

    def _add(category: str, reason: str, raw_match: str, line_no: int | None = None) -> None:
        loc_scope = location or (f"第 {line_no} 行" if line_no else "")
        key = (category, raw_match.casefold(), loc_scope)
        if key in index_by_key:
            entry = warnings[index_by_key[key]]
            occ = int(entry.get("occurrences") or 1) + 1
            entry["occurrences"] = occ
            base_reason = str(entry.get("_base_reason") or reason)
            entry["reason"] = f"{base_reason}（共 {occ} 处）"
            return
        if len(warnings) >= max_warnings:
            return
        index_by_key[key] = len(warnings)
        warnings.append({
            "category": category,
            "reason": reason,
            "_base_reason": reason,
            "occurrences": 1,
            "location": loc_scope,
            "line": line_no,
            "snippet": _mask_snippet(raw_match),
            "suggested_term": raw_match if len(raw_match) <= 60 else raw_match[:60],
        })

    for line_no, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        for m in EMAIL_RE.finditer(stripped):
            _add("contact_and_address", "疑似残留电子邮箱", m.group(0), line_no)
        for m in CN_ID_CARD_RE.finditer(stripped):
            _add("personal_and_signature", "疑似残留身份证号", m.group(0), line_no)
        for m in CN_MOBILE_RE.finditer(stripped):
            _add("contact_and_address", "疑似残留手机号", m.group(0), line_no)
        for m in CN_LANDLINE_RE.finditer(stripped):
            _add("contact_and_address", "疑似残留固定电话", m.group(0), line_no)
        for m in CN_ADDRESS_RE.finditer(stripped):
            _add("contact_and_address", "疑似残留详细地址", m.group(0), line_no)
        for m in EN_ADDRESS_RE.finditer(stripped):
            _add("contact_and_address", "疑似残留详细地址", m.group(0), line_no)
        for _s, _e, term in find_custom_term_spans(stripped, policy.all_custom_and_partial_words):
            _add("custom_term", f"疑似残留敏感词「{term}」", term, line_no)
        for _s, _e, org in find_sensitive_company_spans(stripped, policy):
            _add("client_identity", "疑似残留企业/客户名称", org, line_no)

    for entry in warnings:
        entry.pop("_base_reason", None)
    return warnings
