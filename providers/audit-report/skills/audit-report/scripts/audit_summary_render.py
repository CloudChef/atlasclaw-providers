# -*- coding: utf-8 -*-
"""Deterministic summary Markdown + provenance renderer from compact LLM decision JSON.

Instead of asking the summary LLM to hand-transcribe a 15,000–25,000 character full
audit report (46+ rule table rows + copied finding contexts + provenance IDs), the
LLM outputs a compact `summary_decision` JSON block (~1,500–3,000 tokens). This module:
1. Parses and validates the decision JSON.
2. Extracts upstream candidate finding cards (exact quotes, page numbers, regions) so
   confirmed/review details retain pixel-accurate evidence anchors.
3. Automatically inherits and unions verified upstream `evidence_id` entries from
   accepted stage contracts so valid findings are never downgraded due to hand-copying
   omissions.
4. Deterministically renders canonical Markdown + `summary_provenance` fully compatible
   with `_check_global`, `validate_summary_provenance`, `audit_delivery`, HTML and DOCX.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from typing import Any

from finding_ids import FINDING_ID_PATTERN


_DECISION_BLOCK = re.compile(r"```summary_decision\s*\n(.*?)\n```", re.DOTALL)
_HEADING_FID = re.compile(rf"(?m)^(#{{3,6}})\s+.*?\b({FINDING_ID_PATTERN})\b.*$")
_SOURCE_REF_TOKEN = re.compile(r"(?<![A-Za-z0-9_])(REPORT|M\d{2,})(?![A-Za-z0-9_])")

_OUTCOME_LABELS = {
    "PASS": "通过",
    "通过": "通过",
    "FAIL": "不通过",
    "不通过": "不通过",
    "REVIEW": "待复核",
    "待复核": "待复核",
    "NA": "不适用",
    "N/A": "不适用",
    "不适用": "不适用",
}
_DISPOSITION_LABELS = {
    "confirmed": "成立",
    "成立": "成立",
    "review": "待复核",
    "pending": "待复核",
    "待复核": "待复核",
    "withdrawn": "撤回",
    "撤回": "撤回",
}


def has_summary_decision_block(raw: str) -> bool:
    """Return True if the model output contains a closed `summary_decision` JSON block."""
    return bool(_DECISION_BLOCK.search(str(raw or "")))


def parse_summary_decision(raw: str) -> dict[str, Any]:
    """Extract and parse a single `summary_decision` JSON block from model output."""
    matches = list(_DECISION_BLOCK.finditer(str(raw or "")))
    if len(matches) != 1:
        raise ValueError("summary_decision: expected exactly one closed summary_decision JSON block")
    try:
        parsed = json.loads(matches[0].group(1))
    except json.JSONDecodeError as exc:
        raise ValueError(f"summary_decision: invalid JSON at line {exc.lineno}, column {exc.colno}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("summary_decision: root must be a JSON object")
    if parsed.get("schema_version") not in (None, 1):
        raise ValueError("summary_decision: schema_version must be 1")
    return parsed


def _clean_cell(text: Any) -> str:
    value = str(text or "").strip()
    if not value:
        return "—"
    return re.sub(r"\s*\r?\n\s*", " ", value).replace("|", "&#124;")


def _strip_trailing_rule_suffix(text: str, known_rule_ids: set[str] | None = None) -> str:
    """Remove trailing `(Rxx)` / `（Rxx）` suffixes so headings never repeat or keep stale rule IDs."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return cleaned
    tokens = [r"R\d{2,}"]
    if known_rule_ids:
        for rid in sorted(known_rule_ids, key=len, reverse=True):
            rid_s = str(rid or "").strip()
            if rid_s:
                tokens.append(re.escape(rid_s))
    pattern = re.compile(rf"(?:\s*[（(]\s*(?:{'|'.join(tokens)})\s*[）)])+\s*$")
    return pattern.sub("", cleaned).strip()


_UPSTREAM_CONTRACT_FENCE_RE = re.compile(
    r"```(?:audit_contract|summary_provenance|summary_decision|evidence_requests)\b.*?```",
    re.DOTALL | re.IGNORECASE,
)


def _extract_field(body: str, names: tuple[str, ...]) -> str:
    for name in names:
        pattern = re.compile(
            rf"(?m)^-\s*\*\*{re.escape(name)}\*\*[：:]\s*(.+?)(?=\n-\s*\*\*|\n###|\n##|\n```|\Z)",
            re.DOTALL,
        )
        match = pattern.search(body)
        if match:
            return match.group(1).strip()
    return ""


def extract_upstream_finding_cards(
    reviews: list[dict[str, Any]],
    cross_review: str = "",
) -> dict[str, dict[str, str]]:
    """Parse existing upstream Markdown finding cards keyed by candidate finding ID."""
    cards: dict[str, dict[str, str]] = {}
    sources = [str(item.get("markdown") or "") for item in reviews]
    if cross_review:
        sources.append(str(cross_review))
    for raw_markdown in sources:
        # Strip embedded contract/provenance JSON blocks before slicing finding bodies so the
        # last finding in a project/cross review never absorbs raw audit_contract JSON.
        markdown = _UPSTREAM_CONTRACT_FENCE_RE.sub("", raw_markdown)
        matches = list(_HEADING_FID.finditer(markdown))
        for index, match in enumerate(matches):
            fid = match.group(2)
            heading_line = match.group(0).strip()
            end = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
            # Stop at next higher-level section heading if earlier
            sec_stop = re.search(r"(?m)^##\s+", markdown[match.end():end])
            if sec_stop:
                end = match.end() + sec_stop.start()
            body = markdown[match.end():end].strip()
            rule_match = re.search(r"(?<![A-Za-z0-9_])([A-Z]\d{2,})(?![A-Za-z0-9_])", heading_line)
            rule_field = _extract_field(body, ("规则号",))
            rule_id = ""
            if rule_field:
                rm = re.search(r"(?<![A-Za-z0-9_])([A-Z]\d{2,})(?![A-Za-z0-9_])", rule_field)
                rule_id = rm.group(1) if rm else ""
            if not rule_id and rule_match:
                rule_id = rule_match.group(1)
            title_clean = re.sub(r"^#{3,6}\s+", "", heading_line)
            title_clean = re.sub(rf"\b{re.escape(fid)}\b", "", title_clean).strip()
            sev_match = re.search(r"\[([ABC])\]", heading_line)
            sev_field = _extract_field(body, ("等级", "风险等级")).strip("`* ").upper()
            severity = sev_field if sev_field in {"A", "B", "C"} else (sev_match.group(1) if sev_match else "")
            title_clean = re.sub(r"^\[[ABC]\]\s*", "", title_clean).strip()
            title_clean = _strip_trailing_rule_suffix(title_clean, {rule_id} if rule_id else None)
            cards[fid] = {
                "candidate_id": fid,
                "title": title_clean,
                "rule_id": rule_id,
                "severity": severity,
                "pages": _extract_field(body, ("页码",)),
                "evidence_type": _extract_field(body, ("证据类型",)),
                "location": _extract_field(body, ("位置", "问题位置", "章节/位置")),
                "context": _extract_field(body, ("原文上下文",)),
                "comparison_basis": _extract_field(body, ("对照依据",)),
                "evidence_region": _extract_field(body, ("证据区域",)),
                "control_region": _extract_field(body, ("对照证据区域",)),
                "description": _extract_field(body, ("不规范说明", "判定依据")),
                "impact": _extract_field(body, ("影响",)),
                "remediation": _extract_field(body, ("整改建议",)),
            }
    return cards


def inherit_valid_evidence_ids(
    rule_id: str,
    explicit_ids: list[str] | None,
    evidence_catalog: dict[str, dict[str, Any]],
    *,
    referenced_sources: set[str] | None = None,
    prefer_summary_scope: bool = False,
) -> list[str]:
    """Validate and union LLM-cited evidence IDs with verified catalog IDs for `rule_id`.

    Only IDs already verified inside `evidence_catalog` and permitted for `rule_id`
    are ever returned; no unverified evidence is ever fabricated.
    """
    valid: list[str] = []
    seen: set[str] = set()

    def _add(ev_id: str) -> None:
        if ev_id in seen:
            return
        entry = evidence_catalog.get(ev_id)
        if not entry:
            return
        allowed_rules = entry.get("rule_ids") or []
        if rule_id and allowed_rules and rule_id not in allowed_rules:
            return
        seen.add(ev_id)
        valid.append(ev_id)

    for ev_id in explicit_ids or []:
        if isinstance(ev_id, str):
            _add(ev_id.strip())

    # Deterministically bind verified catalog entries for any source (REPORT, M01, M02, ...)
    # referenced in the finding/rule text or when the LLM omitted valid inherited IDs.
    covered_sources = {
        str(evidence_catalog[ev_id].get("reference_id") or "")
        for ev_id in valid
        if ev_id in evidence_catalog
    }
    wanted_sources = set(referenced_sources or ())
    if not valid:
        # Inherit all verified catalog entries matching this rule_id.
        for ev_id, entry in evidence_catalog.items():
            allowed_rules = entry.get("rule_ids") or []
            if rule_id and rule_id not in allowed_rules:
                continue
            if prefer_summary_scope and entry.get("scope") == "summary":
                _add(ev_id)
        if not valid:
            for ev_id, entry in evidence_catalog.items():
                allowed_rules = entry.get("rule_ids") or []
                if rule_id and rule_id not in allowed_rules:
                    continue
                _add(ev_id)
    else:
        for src in sorted(wanted_sources - covered_sources):
            for ev_id, entry in evidence_catalog.items():
                if entry.get("reference_id") != src:
                    continue
                allowed_rules = entry.get("rule_ids") or []
                if rule_id and rule_id not in allowed_rules:
                    continue
                _add(ev_id)
        if prefer_summary_scope and not any(
            evidence_catalog.get(ev_id, {}).get("scope") == "summary" for ev_id in valid
        ):
            for ev_id, entry in evidence_catalog.items():
                if entry.get("scope") != "summary":
                    continue
                allowed_rules = entry.get("rule_ids") or []
                if rule_id and rule_id not in allowed_rules:
                    continue
                _add(ev_id)
    return valid


def _format_pages(pages: Any, fallback: str = "") -> str:
    if isinstance(pages, list) and pages:
        nums = [str(p).strip() for p in pages if str(p).strip()]
        if nums:
            return f"第 {'、'.join(nums)} 页"
    if isinstance(pages, str) and pages.strip():
        return pages.strip()
    return fallback or "—"


def _format_context(ctx: Any, fallback: str = "") -> str:
    if isinstance(ctx, dict):
        lines = []
        if ctx.get("before"):
            lines.append(f"  - 前文：「{str(ctx['before']).strip()}」")
        if ctx.get("issue"):
            lines.append(f"  - 问题处：「{str(ctx['issue']).strip()}」")
        if ctx.get("after"):
            lines.append(f"  - 后文：「{str(ctx['after']).strip()}」")
        if lines:
            return "\n" + "\n".join(lines)
    if isinstance(ctx, str) and ctx.strip():
        return ctx.strip()
    if fallback:
        return ("\n" + fallback) if fallback.startswith("-") else fallback
    return "无"


def _same_cited_ranges(left: list, right: list, catalog: dict, rule: str) -> bool:
    """Compare validated source spans even when stage-local evidence IDs differ."""
    if not left or not right or not all(isinstance(key, str) and key in catalog for key in [*left, *right]):
        return False
    if set(left) == set(right):
        return any(rule in catalog[key].get("rule_ids", ()) for key in left)

    def source_ranges(ids: list) -> dict:
        spans = {}
        for key in ids:
            item = catalog[key]
            ref, digest = item.get("reference_id"), item.get("content_sha256")
            start, end = item.get("line_start"), item.get("line_end")
            if not ref or not digest or type(start) is not int or type(end) is not int or not 0 < start <= end:
                return {}
            span = (ref, digest, start, end)
            spans[span] = spans.get(span, False) or rule in item.get("rule_ids", ())
        return spans

    sources, targets = source_ranges(left), source_ranges(right)
    if not sources or len(sources) != len(targets):
        return False
    authorized = set()
    for a, b in zip(sorted(sources), sorted(targets)):
        if a[:2] != b[:2]:
            return False
        same_rule = sources[a] and targets[b]
        if a != b:
            # A ledger row can include one context line on either side.
            small, large = sorted((a[2:], b[2:]), key=lambda span: span[1] - span[0])
            if not same_rule or small[0] != small[1] or large != (small[0] - 1, small[1] + 1):
                return False
        if same_rule:
            authorized.add(a[:2])
    return authorized == {span[:2] for span in sources}


def _same_fact_links(candidates: list, cards: dict, evidence_catalog: dict, rules: dict) -> dict[str, str]:
    """Carry explicit same-fact links to publication only when the cited evidence agrees."""
    items = {str(item.get("candidate_id")): item for item in candidates if isinstance(item, dict)}
    counts = Counter(str(item.get("candidate_id")) for item in candidates if isinstance(item, dict))
    targets = {str(item["merged_into"]) for item in items.values() if item.get("merged_into")}
    if not targets:
        return {}
    from audit_delivery import _finding_context_data

    links = {}
    for source, item in items.items():
        target = str(item.get("merged_into") or "")
        rule = item.get("rule_id")
        if (target not in cards or source not in cards or source in targets or counts[target] != 1
                or counts[source] != 1 or items[target].get("merged_into") or not isinstance(rule, str) or rule not in rules
                or rule != items[target].get("rule_id")):
            continue
        refs = item.get("evidence_ids")
        target_refs = items[target].get("evidence_ids")
        if not isinstance(refs, list) or not isinstance(target_refs, list) or not _same_cited_ranges(refs, target_refs, evidence_catalog, rule):
            continue
        source_card, target_card = cards[source], cards[target]
        if any(card["rule_id"] != rule or card["evidence_type"].strip("` ") != "文字"
               for card in (source_card, target_card)):
            continue
        # Distinct comparison regions can describe separate facts even when the quoted table row is identical.
        controls = [str(candidate.get("control_region") or card.get("control_region") or "").strip()
                    for card, candidate in ((source_card, item), (target_card, items[target]))]
        if controls[0] != controls[1] and not all(re.fullmatch(r"(?:无(?:[（(][^）)]*[）)])?|—|-)?", c) for c in controls):
            continue
        anchors = []
        for card, candidate in ((source_card, item), (target_card, items[target])):
            pages, quote = _finding_context_data(f"- **页码**：{card['pages']}\n- **原文上下文**：{card['context']}")
            if candidate.get("pages") or candidate.get("context") or candidate.get("evidence_type"):
                rendered_pages = _format_pages(candidate.get("pages"), card["pages"])
                rendered_context = _format_context(candidate.get("context"), card["context"])
                if (str(candidate.get("evidence_type") or "文字").strip("` ") != "文字"
                        or _finding_context_data(f"- **页码**：{rendered_pages}\n- **原文上下文**：{rendered_context}") != (pages, quote)):
                    break
            excerpt = unicodedata.normalize("NFKC", quote or "")
            excerpt = re.sub(r"」\s*[;、]?\s*「", "", excerpt)
            anchors.append((pages, re.sub(r"[\s「」]+", "", excerpt)))
        if len(anchors) != 2:
            continue
        (pages, excerpt), (target_pages, target_excerpt) = anchors
        if (len(pages) == 1 and pages[0][0] == pages[0][1] and pages == target_pages
                and min(len(excerpt), len(target_excerpt)) >= 12
                and (excerpt in target_excerpt or target_excerpt in excerpt)):
            links[source] = target
    return links


def _normalize_upstream_outcome(raw_value: str) -> str:
    cleaned = re.sub(r"[（(][^）)]*[）)]", "", str(raw_value or "").strip().strip("`*_ ")).strip()
    upper = cleaned.upper()
    if upper in {"PASS", "OK"} or cleaned in {"通过", "符合", "合格", "未发现问题"}:
        return "通过"
    if upper in {"FAIL"} or cleaned in {"不通过", "不符合", "不合格", "发现问题"}:
        return "不通过"
    if upper in {"NA", "N/A", "NOT_APPLICABLE"} or cleaned in {"不适用", "未执行审核"}:
        return "不适用"
    if upper in {"REVIEW", "PENDING"} or cleaned in {"待复核", "证据不足"}:
        return "待复核"
    return ""


def _collect_upstream_rule_observations(
    active_rules: Any,
    reviews: list[dict[str, Any]],
    cross_review: str = "",
) -> dict[str, list[tuple[str, str, str]]]:
    """Extract `(stage_label, canonical_outcome, basis)` observations per rule across upstream stages."""
    from rule_tables import clean_cell, find_rule_tables

    ordered_ids = list(getattr(active_rules, "ids", []) or getattr(active_rules, "rules", {}).keys())
    authorized = set(ordered_ids)
    observations: dict[str, list[tuple[str, str, str]]] = {rid: [] for rid in ordered_ids}
    sources: list[tuple[str, str]] = [
        (f"项目 {r.get('project_id') or idx}", str(r.get("markdown") or ""))
        for idx, r in enumerate(reviews, 1)
    ]
    if cross_review:
        sources.append(("跨项目核查", str(cross_review)))
    for stage_label, md in sources:
        if not md.strip():
            continue
        for table in find_rule_tables(md, authorized, full_report=False):
            id_col = table.columns["rule_id"]
            res_col = table.columns["result"]
            basis_col = table.columns["basis"]
            for row in table.rows:
                if max(id_col, res_col, basis_col) >= len(row.cells):
                    continue
                rid = clean_cell(row.cells[id_col])
                if rid not in observations:
                    continue
                outcome = _normalize_upstream_outcome(row.cells[res_col])
                basis = clean_cell(row.cells[basis_col])
                if outcome:
                    observations[rid].append((stage_label, outcome, basis))
    return observations


def _synthesize_rule_reason(entries: list[tuple[str, str, str]], preferred_outcome: str) -> str:
    """Build a concise, deduplicated summary reason from upstream rule table observations."""
    chosen = [b for _, o, b in entries if o == preferred_outcome and b and b not in {"—", "-", "无"}]
    if not chosen:
        chosen = [b for _, _, b in entries if b and b not in {"—", "-", "无"}]
    deduped: list[str] = []
    seen: set[str] = set()
    for text in chosen:
        norm = re.sub(r"\s+", "", text)
        if norm in seen:
            continue
        seen.add(norm)
        deduped.append(text.rstrip("。；; "))
        if len("；".join(deduped)) >= 220 or len(deduped) >= 3:
            break
    if not deduped:
        return "各项目及跨项目核查一致通过，未发现异常。" if preferred_outcome == "通过" else "报告不涉及该规则适用前提，未执行审核。"
    joined = "；".join(deduped)
    if len(joined) > 260:
        joined = joined[:257].rstrip("；;，, ") + "…"
    return joined + "。"


def pre_aggregate_unanimous_rules(
    *,
    active_rules: Any,
    reviews: list[dict[str, Any]],
    cross_review: str,
    evidence_catalog: dict[str, dict[str, Any]],
    upstream_pending_rules: set[str] | None = None,
    required_scopes_by_rule: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Deterministically pre-resolve unanimous uncontested PASS/NA rules (Plan B).

    A rule is pre-resolved locally ONLY when:
    - It has zero upstream candidate findings;
    - It has zero upstream provenance gaps or unresolved unavailable scopes;
    - Every observed upstream verdict is strictly `通过` or `不适用` (never `不通过`/`待复核`);
    - For `通过`, at least one verified `EV-xxxx` entry exists in `evidence_catalog`.
    """
    ordered_ids = list(getattr(active_rules, "ids", []) or getattr(active_rules, "rules", {}).keys())
    pending = set(upstream_pending_rules or ())
    req_scopes = required_scopes_by_rule or {}
    upstream_cards = extract_upstream_finding_cards(reviews, cross_review)
    finding_rules = {c.get("rule_id") for c in upstream_cards.values() if c.get("rule_id")}
    observations = _collect_upstream_rule_observations(active_rules, reviews, cross_review)

    pre_resolved: dict[str, dict[str, Any]] = {}
    contested: list[str] = []
    for rid in ordered_ids:
        obs = observations.get(rid) or []
        if (
            rid in pending
            or bool(req_scopes.get(rid))
            or rid in finding_rules
            or not obs
        ):
            contested.append(rid)
            continue
        outcomes = {o for _, o, _ in obs}
        if not outcomes.issubset({"通过", "不适用"}):
            contested.append(rid)
            continue
        if outcomes == {"不适用"}:
            ev_ids = inherit_valid_evidence_ids(rid, [], evidence_catalog)
            pre_resolved[rid] = {
                "rule_id": rid,
                "outcome": "NA",
                "reason": _synthesize_rule_reason(obs, "不适用"),
                "evidence_ids": ev_ids,
                "resolved_scopes": [],
            }
        else:
            ev_ids = inherit_valid_evidence_ids(rid, [], evidence_catalog)
            if not ev_ids:
                contested.append(rid)
                continue
            pre_resolved[rid] = {
                "rule_id": rid,
                "outcome": "PASS",
                "reason": _synthesize_rule_reason(obs, "通过"),
                "evidence_ids": ev_ids,
                "resolved_scopes": [],
            }
    return pre_resolved, contested


def compact_markdown_for_summary(markdown: str, pre_resolved_rule_ids: set[str] | None = None) -> str:
    """Slim an upstream project/cross-review Markdown for compact summary prompts (Plan B).

    - Strips `## / ### 跨项目核查事实索引` and verbose `### 核查依据` scratchpads.
    - Keeps ALL finding cards (`### F-...`) and ALL contested rule table rows 100% verbatim.
    - Collapses already pre-resolved unanimous rule rows into a single summary line.
    """
    text = str(markdown or "")
    if not text.strip():
        return text
    # 1. Strip verbose cross-project fact index and scratchpad `核查依据` sections (supports ## and ### headings)
    text = re.sub(
        r"(?ms)^#{2,4}\s+(?:跨项目核查事实索引|核查依据)\b.*?(?=^#{2,3}\s+(?!F-)|\Z)",
        "",
        text,
    ).strip()
    skip_ids = set(pre_resolved_rule_ids or ())
    if not skip_ids:
        return text
    # 2. Collapse pre-resolved unanimous rows in rule tables while keeping contested rows intact
    from rule_tables import clean_cell, find_rule_tables

    tables = find_rule_tables(text, full_report=False)
    if not tables:
        return text
    out_parts: list[str] = []
    cursor = 0
    for table in tables:
        id_col = table.columns["rule_id"]
        dropped_ids: list[str] = []
        drop_spans: list[tuple[int, int]] = []
        for row in table.rows:
            if id_col < len(row.cells):
                rid = clean_cell(row.cells[id_col])
                if rid in skip_ids:
                    dropped_ids.append(rid)
                    drop_spans.append((row.start, row.end))
        if not drop_spans:
            continue
        out_parts.append(text[cursor:table.start])
        seg_cursor = table.start
        for r_start, r_end in drop_spans:
            out_parts.append(text[seg_cursor:r_start])
            # Consume trailing newline after removed row
            nxt = r_end
            if nxt < len(text) and text[nxt] == "\r":
                nxt += 1
            if nxt < len(text) and text[nxt] == "\n":
                nxt += 1
            seg_cursor = nxt
        out_parts.append(text[seg_cursor:table.end])
        out_parts.append(f"\n（本表其余 {len(dropped_ids)} 条无争议规则已由本地预汇总：{', '.join(dropped_ids)}）")
        cursor = table.end
    out_parts.append(text[cursor:])
    return re.sub(r"\n{3,}", "\n\n", "".join(out_parts)).strip()


def build_local_single_project_decision(
    *,
    active_rules: Any,
    rule_severities: dict[str, str],
    reviews: list[dict[str, Any]],
    cross_review: str,
    cross_finding_ids: set[str],
    evidence_catalog: dict[str, dict[str, Any]],
    upstream_pending_rules: set[str] | None = None,
    upstream_pending_findings: set[str] | None = None,
    required_scopes_by_rule: dict[str, list[dict[str, Any]]] | None = None,
    report_no: str = "",
) -> dict[str, Any] | None:
    """Build a complete deterministic `summary_decision` locally for clean single-project reports (Plan C).

    Returns `None` whenever ANY strict safety guard fails so the workflow seamlessly
    falls back to the LLM global review.
    """
    if len(reviews) != 1 or cross_finding_ids:
        return None
    if upstream_pending_rules or upstream_pending_findings:
        return None
    if required_scopes_by_rule and any(required_scopes_by_rule.values()):
        return None

    rules_map: dict[str, dict[str, Any]] = getattr(active_rules, "rules", {}) or {}
    ordered_ids = list(getattr(active_rules, "ids", []) or rules_map.keys())
    if not ordered_ids:
        return None

    upstream_cards = extract_upstream_finding_cards(reviews, cross_review)
    # Guard: every candidate finding must have valid rule_id, verified evidence, and no same-(rule,page) collision
    seen_rule_pages: set[tuple[str, str]] = set()
    candidate_dispositions: list[dict[str, Any]] = []
    finding_rules: set[str] = set()
    for cand_id, card in upstream_cards.items():
        rid = str(card.get("rule_id") or "").strip()
        if not rid or rid not in rules_map:
            return None
        ev_ids = inherit_valid_evidence_ids(rid, [], evidence_catalog)
        if not ev_ids:
            return None
        norm_page = re.sub(r"\s+", "", str(card.get("pages") or ""))
        if norm_page and (rid, norm_page) in seen_rule_pages:
            # Potential duplicate findings on same rule & page -> defer to LLM semantic dedup
            return None
        if norm_page:
            seen_rule_pages.add((rid, norm_page))
        sev = str(card.get("severity") or rule_severities.get(rid) or "B").strip().upper()
        if sev not in {"A", "B", "C"}:
            sev = rule_severities.get(rid, "B")
        candidate_dispositions.append({
            "candidate_id": cand_id,
            "rule_id": rid,
            "disposition": "confirmed",
            "severity": sev,
            "evidence_ids": ev_ids,
        })
        finding_rules.add(rid)

    observations = _collect_upstream_rule_observations(active_rules, reviews, cross_review)
    outcome_rank = {"不通过": 3, "待复核": 2, "通过": 1, "不适用": 0}
    to_code = {"不通过": "FAIL", "待复核": "REVIEW", "通过": "PASS", "不适用": "NA"}
    rule_verdicts: list[dict[str, Any]] = []
    has_fail = False
    has_review = False

    for rid in ordered_ids:
        obs = observations.get(rid) or []
        if not obs:
            return None
        worst_outcome = max((o for _, o, _ in obs), key=lambda o: outcome_rank.get(o, -1))
        if worst_outcome == "不通过":
            if rid not in finding_rules:
                return None
            ev_ids = inherit_valid_evidence_ids(rid, [], evidence_catalog)
            if not ev_ids:
                return None
            has_fail = True
        elif worst_outcome == "通过":
            if rid in finding_rules:
                # Contradiction between finding and PASS -> defer to LLM
                return None
            ev_ids = inherit_valid_evidence_ids(rid, [], evidence_catalog)
            if not ev_ids:
                return None
        elif worst_outcome == "待复核":
            ev_ids = inherit_valid_evidence_ids(rid, [], evidence_catalog)
            has_review = True
        else:
            if rid in finding_rules:
                return None
            ev_ids = inherit_valid_evidence_ids(rid, [], evidence_catalog)
        rule_verdicts.append({
            "rule_id": rid,
            "outcome": to_code[worst_outcome],
            "reason": _synthesize_rule_reason(obs, worst_outcome),
            "evidence_ids": ev_ids,
            "resolved_scopes": [],
        })

    overall = "不通过" if has_fail else ("待复核" if has_review else "通过")
    return {
        "schema_version": 1,
        "report_no": report_no or "—",
        "overall_verdict": overall,
        "candidate_dispositions": candidate_dispositions,
        "new_global_findings": [],
        "rule_verdicts": rule_verdicts,
    }


_DEDUP_EQUIP_RE = re.compile(r"\b[A-Z]{2,6}-[A-Z0-9]{1,6}-[A-Z0-9-]{2,}\b")
_DEDUP_SAMPLE_RE = re.compile(
    r"\b(?:\d{5,}[A-Z]?-\d{3,}|[A-Z]-\d{4,}|020\d{2}|010\d{2})\b"
)
_DEDUP_SUBSEC_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d+\.\d+(?:\.\d+)?)(?![A-Za-z0-9.℃°%])"
)
_DEDUP_UNIT_FOLLOW_RE = re.compile(r"^\s*(?:℃|°C|V|mV|A|mA|uA|μA|kPa|MPa|Pa|mm|cm|m|h|min|s|%|kg|g|N|Hz|kHz|MHz)\b", re.IGNORECASE)
_DEDUP_ROW_RE = re.compile(r"第\s*(\d+)\s*行")
_DEDUP_CJK_STOP = frozenset({"第", "页", "项", "目", "的", "与", "和", "在", "中", "及", "为", "有", "无", "不", "是", "了", "对", "表", "栏"})


def _dedup_extract_subsecs(text: str) -> set[str]:
    found: set[str] = set()
    for match in _DEDUP_SUBSEC_RE.finditer(text):
        tail = text[match.end():match.end() + 10]
        if _DEDUP_UNIT_FOLLOW_RE.match(tail):
            continue
        found.add(match.group(1))
    return found


def _dedup_subsec_relation(s1: set[str], s2: set[str]) -> tuple[bool, bool]:
    """Return `(has_conflict, has_shared_anchor)` for two subsection sets."""
    if not s1 or not s2:
        return False, False
    depth1 = max(tok.count(".") for tok in s1)
    depth2 = max(tok.count(".") for tok in s2)
    cmp_depth = min(depth1, depth2)
    d1 = {tok for tok in s1 if tok.count(".") >= cmp_depth}
    d2 = {tok for tok in s2 if tok.count(".") >= cmp_depth}
    if d1 and d2:
        matched = False
        for a in d1:
            for b in d2:
                if a == b or a.startswith(b + ".") or b.startswith(a + "."):
                    matched = True
                    break
            if matched:
                break
        if not matched:
            return True, False
        return False, True
    return False, False


def _dedup_tokens(text: str) -> set[str]:
    low = re.sub(r"\s+", " ", text or "").strip().casefold()
    tokens: set[str] = set()
    for word in re.findall(r"[a-z0-9][a-z0-9._-]{1,}", low):
        if len(word) >= 2 and not word.isdigit():
            tokens.add(word)
    cjk_runs = re.findall(r"[\u4e00-\u9fff]+", low)
    for run in cjk_runs:
        if len(run) == 1:
            continue
        for idx in range(len(run) - 1):
            bg = run[idx:idx + 2]
            if not (bg[0] in _DEDUP_CJK_STOP and bg[1] in _DEDUP_CJK_STOP):
                tokens.add(bg)
    return tokens


def _dedup_anchors(card: dict[str, Any]) -> dict[str, Any]:
    pages_str = str(card.get("pages") or "")
    pages = {int(num) for num in re.findall(r"\d+", pages_str)}
    loc = str(card.get("location") or "")
    title = str(card.get("title") or "")
    ctx = str(card.get("context") or "")
    desc = str(card.get("description") or "")
    loc_title = f"{loc} {title}"
    full = f"{loc_title} {ctx} {desc}"
    return {
        "rule_id": str(card.get("rule_id") or "").strip(),
        "pages": pages,
        "equip_ids": set(_DEDUP_EQUIP_RE.findall(full)),
        "sample_ids": set(_DEDUP_SAMPLE_RE.findall(full)),
        "subsecs": _dedup_extract_subsecs(loc_title),
        "rows": set(_DEDUP_ROW_RE.findall(loc_title)),
        "tokens": _dedup_tokens(loc_title),
        "full_tokens": _dedup_tokens(f"{loc_title} {ctx}"),
    }


def _cards_are_cross_project_duplicate(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Return True iff two candidates from DIFFERENT upstream stages describe the same finding."""
    if not a["rule_id"] or a["rule_id"] != b["rule_id"]:
        return False
    if not (a["pages"] and b["pages"] and (a["pages"] & b["pages"])):
        return False
    # Disjoint explicit identifiers mean distinct rows/equipment/samples on the same page
    if a["equip_ids"] and b["equip_ids"] and not (a["equip_ids"] & b["equip_ids"]):
        return False
    if a["sample_ids"] and b["sample_ids"] and not (a["sample_ids"] & b["sample_ids"]):
        return False
    if a["rows"] and b["rows"] and not (a["rows"] & b["rows"]):
        return False
    subsec_conflict, subsec_shared = _dedup_subsec_relation(a["subsecs"], b["subsecs"])
    if subsec_conflict:
        return False

    # Positive anchor confirmation
    if a["equip_ids"] and b["equip_ids"] and (a["equip_ids"] & b["equip_ids"]):
        return True
    if a["sample_ids"] and b["sample_ids"] and (a["sample_ids"] & b["sample_ids"]):
        return True
    if subsec_shared:
        return True
    tok_a, tok_b = a["tokens"], b["tokens"]
    if tok_a and tok_b:
        containment = len(tok_a & tok_b) / min(len(tok_a), len(tok_b))
        if containment >= 0.35:
            return True
    ft_a, ft_b = a["full_tokens"], b["full_tokens"]
    if ft_a and ft_b:
        full_containment = len(ft_a & ft_b) / min(len(ft_a), len(ft_b))
        if full_containment >= 0.45:
            return True
    return False


def deduplicate_cross_project_candidates(
    reviews: list[dict[str, Any]],
    cross_review: str,
) -> dict[str, str]:
    """Identify cross-stage duplicate candidates without ever merging findings within the same project.

    Returns `{withdrawn_candidate_id: kept_candidate_id}` (preferring project-level cards
    over cross-review cards when they represent the same `(rule_id, overlapping_page)` issue).
    """
    project_cards: list[tuple[str, str, dict[str, Any]]] = []
    for idx, review in enumerate(reviews):
        origin = f"project:{review.get('project_id') or idx}"
        for fid, card in extract_upstream_finding_cards([review], "").items():
            project_cards.append((fid, origin, _dedup_anchors(card)))

    cross_cards: list[tuple[str, str, dict[str, Any]]] = []
    for fid, card in extract_upstream_finding_cards([], cross_review).items():
        cross_cards.append((fid, "cross", _dedup_anchors(card)))

    merges: dict[str, str] = {}
    # 1. Cross-review vs project-review: withdraw cross duplicate into matching project finding
    for cross_fid, _c_origin, c_anchor in cross_cards:
        for proj_fid, _p_origin, p_anchor in project_cards:
            if _cards_are_cross_project_duplicate(c_anchor, p_anchor):
                merges[cross_fid] = proj_fid
                break

    # 2. Different project reviews overlapping on a shared page (rare boundary overlap)
    kept_projects: list[tuple[str, str, dict[str, Any]]] = []
    for proj_fid, p_origin, p_anchor in project_cards:
        matched_target = None
        for prev_fid, prev_origin, prev_anchor in kept_projects:
            if prev_origin == p_origin:
                continue  # Never merge two findings emitted by the same project review
            if _cards_are_cross_project_duplicate(p_anchor, prev_anchor):
                matched_target = prev_fid
                break
        if matched_target is not None:
            merges[proj_fid] = matched_target
        else:
            kept_projects.append((proj_fid, p_origin, p_anchor))

    return merges


def build_local_summary_decision(
    *,
    active_rules: Any,
    rule_severities: dict[str, str],
    reviews: list[dict[str, Any]],
    cross_review: str,
    evidence_catalog: dict[str, dict[str, Any]],
    upstream_pending_rules: set[str] | None = None,
    upstream_pending_findings: set[str] | None = None,
    required_scopes_by_rule: dict[str, list[dict[str, Any]]] | None = None,
    report_no: str = "",
) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Build a complete deterministic `summary_decision` locally for both single- and multi-project reports.

    Uses zero LLM calls:
    - Never merges distinct findings produced within the same project review.
    - Deterministically deduplicates cross-vs-project `(rule_id, overlapping_page)` duplicates
      anchored by subsection/equipment/sample/text similarity.
    - Aggregates all active rule verdicts directly from validated upstream observations.

    Returns `(decision, merge_targets)` or `(None, {})` if upstream observations are incomplete
    (for example in minimal synthetic unit-test fixtures lacking full rule tables).
    """
    rules_map: dict[str, dict[str, Any]] = getattr(active_rules, "rules", {}) or {}
    ordered_ids = list(getattr(active_rules, "ids", []) or rules_map.keys())
    if not ordered_ids or not reviews:
        return None, {}

    observations = _collect_upstream_rule_observations(active_rules, reviews, cross_review)
    # Require upstream rule observations to cover active rules; synthetic fixtures without rule tables
    # return None so legacy LLM summary tests keep their expected code path.
    if any(not observations.get(rid) for rid in ordered_ids):
        return None, {}

    pending_rules = set(upstream_pending_rules or ())
    pending_findings = set(upstream_pending_findings or ())
    req_scopes = required_scopes_by_rule or {}

    upstream_cards = extract_upstream_finding_cards(reviews, cross_review)
    merge_targets = deduplicate_cross_project_candidates(reviews, cross_review)

    candidate_dispositions: list[dict[str, Any]] = []
    confirmed_by_rule: dict[str, list[str]] = {}
    review_by_rule: dict[str, list[str]] = {}

    for cand_id, card in upstream_cards.items():
        rid = str(card.get("rule_id") or "").strip()
        if not rid or rid not in rules_map:
            rid = ordered_ids[0]
        sev = str(card.get("severity") or rule_severities.get(rid) or "B").strip().upper()
        if sev not in {"A", "B", "C"}:
            sev = rule_severities.get(rid, "B")
        text_for_refs = " ".join(
            str(card.get(k) or "")
            for k in ("title", "comparison_basis", "description", "context", "impact", "remediation")
        )
        cited_sources = set(_SOURCE_REF_TOKEN.findall(text_for_refs))
        ev_ids = inherit_valid_evidence_ids(
            rid, [], evidence_catalog, referenced_sources=cited_sources,
        )

        if cand_id in merge_targets:
            target_id = merge_targets[cand_id]
            candidate_dispositions.append({
                "candidate_id": cand_id,
                "rule_id": rid,
                "disposition": "withdrawn",
                "merged_into": target_id,
                "rationale": f"与问题 {target_id}（同规则 {rid}、同页重叠）指向同一事实，已本地自动合并去重。",
                "evidence_ids": ev_ids,
            })
            continue

        if cand_id in pending_findings:
            candidate_dispositions.append({
                "candidate_id": cand_id,
                "rule_id": rid,
                "disposition": "review",
                "severity": sev,
                "evidence_ids": ev_ids,
            })
            review_by_rule.setdefault(rid, []).append(cand_id)
        else:
            candidate_dispositions.append({
                "candidate_id": cand_id,
                "rule_id": rid,
                "disposition": "confirmed",
                "severity": sev,
                "evidence_ids": ev_ids,
            })
            confirmed_by_rule.setdefault(rid, []).append(cand_id)

    outcome_rank = {"不通过": 3, "待复核": 2, "通过": 1, "不适用": 0}
    to_code = {"不通过": "FAIL", "待复核": "REVIEW", "通过": "PASS", "不适用": "NA"}
    rule_verdicts: list[dict[str, Any]] = []
    has_fail = False
    has_review = False

    for rid in ordered_ids:
        obs = observations.get(rid) or []
        worst_obs = max((o for _, o, _ in obs), key=lambda o: outcome_rank.get(o, -1))
        has_confirmed = bool(confirmed_by_rule.get(rid))
        has_pending_scope = bool(req_scopes.get(rid))

        if has_confirmed:
            verdict_label = "不通过"
            has_fail = True
            fids_text = "、".join(confirmed_by_rule[rid][:8])
            if len(confirmed_by_rule[rid]) > 8:
                fids_text += f" 等 {len(confirmed_by_rule[rid])} 项"
            base_reason = _synthesize_rule_reason(obs, "不通过")
            reason = base_reason if base_reason and base_reason != "已核查。" else f"已确认问题：{fids_text}。"
        elif (
            rid in pending_rules
            or has_pending_scope
            or review_by_rule.get(rid)
            or worst_obs in {"待复核", "不通过"}
        ):
            verdict_label = "待复核"
            has_review = True
            reason = _synthesize_rule_reason(obs, "待复核")
        elif any(o == "通过" for _, o, _ in obs):
            verdict_label = "通过"
            reason = _synthesize_rule_reason(obs, "通过")
        else:
            verdict_label = "不适用"
            reason = _synthesize_rule_reason(obs, "不适用")

        reason_refs = set(_SOURCE_REF_TOKEN.findall(reason))
        ev_ids = inherit_valid_evidence_ids(
            rid, [], evidence_catalog, referenced_sources=reason_refs,
        )
        rule_verdicts.append({
            "rule_id": rid,
            "outcome": to_code[verdict_label],
            "reason": reason,
            "evidence_ids": ev_ids,
            "resolved_scopes": [],
        })

    overall = "不通过" if has_fail else ("待复核" if has_review else "通过")
    decision = {
        "schema_version": 1,
        "report_no": report_no or "—",
        "overall_verdict": overall,
        "candidate_dispositions": candidate_dispositions,
        "new_global_findings": [],
        "rule_verdicts": rule_verdicts,
    }
    return decision, merge_targets


def render_summary_from_decision(
    decision: dict[str, Any],
    *,
    active_rules: Any,
    rule_severities: dict[str, str],
    reviews: list[dict[str, Any]],
    cross_review: str,
    evidence_catalog: dict[str, dict[str, Any]],
    expected_candidate_ids: set[str],
    upstream_pending_rules: set[str] | None = None,
    upstream_pending_findings: set[str] | None = None,
    required_scopes_by_rule: dict[str, list[dict[str, Any]]] | None = None,
    report_meta: dict[str, Any] | None = None,
    verified_merge_targets: dict[str, str] | None = None,
    pre_resolved_rules: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Deterministically render full `audit.md` + `summary_provenance` from `decision` JSON."""
    upstream_cards = extract_upstream_finding_cards(reviews, cross_review)
    rules_map: dict[str, dict[str, Any]] = getattr(active_rules, "rules", {}) or {}
    ordered_rule_ids: list[str] = list(getattr(active_rules, "ids", []) or rules_map.keys())
    pending_rules = set(upstream_pending_rules or ())
    pending_findings = set(upstream_pending_findings or ())

    # 1. Normalize findings (candidate_dispositions + new_global_findings)
    table_rows: list[dict[str, Any]] = []
    detail_cards: list[dict[str, Any]] = []
    provenance_findings: dict[str, dict[str, Any]] = {}
    seen_candidates: set[str] = set()
    used_final_ids: set[str] = set()
    seq_by_rule: dict[str, int] = {}

    def _next_final_id(rule_id: str, preferred: str | None) -> str:
        if isinstance(preferred, str) and re.fullmatch(FINDING_ID_PATTERN, preferred.strip()):
            cand = preferred.strip()
            if cand not in used_final_ids:
                used_final_ids.add(cand)
                return cand
        prefix = f"F-{rule_id}" if rule_id else "F-G-000"
        while True:
            seq_by_rule[prefix] = seq_by_rule.get(prefix, 0) + 1
            cand = f"{prefix}-{seq_by_rule[prefix]:04d}"
            if cand not in used_final_ids:
                used_final_ids.add(cand)
                return cand

    raw_candidates = decision.get("candidate_dispositions")
    if not isinstance(raw_candidates, list):
        raw_candidates = []
    normalized_candidates: list[dict[str, Any]] = []
    for item in raw_candidates:
        if not isinstance(item, dict):
            continue
        cand_id = str(item.get("candidate_id") or "").strip()
        if cand_id:
            seen_candidates.add(cand_id)
        card = upstream_cards.get(cand_id, {})
        rule_id = str(item.get("rule_id") or card.get("rule_id") or "").strip()
        if rule_id not in rules_map and ordered_rule_ids:
            rule_id = ordered_rule_ids[0]
        disp = _DISPOSITION_LABELS.get(str(item.get("disposition") or "review").strip().lower(),
                                       _DISPOSITION_LABELS.get(str(item.get("disposition") or "").strip(), "待复核"))
        merged_into = str(item.get("merged_into") or "").strip() or None
        if disp == "撤回":
            final_id = (
                cand_id if cand_id and re.fullmatch(FINDING_ID_PATTERN, cand_id) and cand_id not in used_final_ids
                else merged_into or _next_final_id(rule_id, item.get("final_id"))
            )
            used_final_ids.add(final_id)
        else:
            # Preserve valid upstream candidate_id as the pre-publication final_id so
            # extract_final_finding_dispositions & validate_summary_provenance match 1:1
            # before normalize_published_finding_ids assigns canonical F-Rxx-0001 IDs.
            preferred_id = (
                cand_id if cand_id and re.fullmatch(FINDING_ID_PATTERN, cand_id)
                else item.get("final_id")
            )
            final_id = _next_final_id(rule_id, preferred_id)
        sev = str(item.get("severity") or card.get("severity") or rule_severities.get(rule_id) or "B").strip().upper()
        if sev not in {"A", "B", "C"}:
            sev = rule_severities.get(rule_id, "B")
        raw_summary_text = str(item.get("summary") or card.get("title") or f"{rule_id} 核查发现").strip()
        summary_text = _strip_trailing_rule_suffix(
            raw_summary_text,
            {rule_id, str(card.get("rule_id") or "").strip(), *rules_map.keys()},
        ) or raw_summary_text
        comparison = str(item.get("comparison_basis") or card.get("comparison_basis") or "—").strip()
        rationale = str(item.get("rationale") or card.get("description") or "依据项目核查证据综合判定。").strip()
        pages_text = _format_pages(item.get("pages"), card.get("pages", ""))
        location = str(item.get("location") or card.get("location") or "—").strip()
        context_text = _format_context(item.get("context"), card.get("context", ""))
        description_text = str(item.get("description") or rationale).strip()
        impact_text = str(item.get("impact") or card.get("impact") or "影响检测报告合规性与可追溯性。").strip()
        remediation_text = str(item.get("remediation") or card.get("remediation") or "核对原始记录并按规范整改。").strip()
        cited_sources = set(
            _SOURCE_REF_TOKEN.findall(
                f"{summary_text} {comparison} {rationale} {context_text} {description_text} {impact_text} {remediation_text}"
            )
        )
        ev_ids = inherit_valid_evidence_ids(
            rule_id,
            item.get("evidence_ids") if isinstance(item.get("evidence_ids"), list) else [],
            evidence_catalog,
            referenced_sources=cited_sources,
            prefer_summary_scope=(cand_id in pending_findings or final_id in pending_findings),
        )
        normalized_candidates.append({
            **item,
            "candidate_id": cand_id,
            "rule_id": rule_id,
            "evidence_ids": ev_ids,
        })
        row = {
            "candidate_id": cand_id or "—",
            "final_id": final_id,
            "rule_id": rule_id,
            "disposition": disp,
            "severity": sev if disp == "成立" else "—",
            "pages": pages_text,
            "location": location,
            "summary": summary_text,
            "comparison_basis": comparison,
            "rationale": rationale,
            "rule_source": "内置" if getattr(active_rules, "selection_mode", "builtin") == "builtin" else "授权规范",
            "evidence_ids": ev_ids,
        }
        table_rows.append(row)
        if disp in {"成立", "待复核"} and final_id not in {c["final_id"] for c in detail_cards}:
            detail_cards.append({
                **row,
                "evidence_type": str(item.get("evidence_type") or card.get("evidence_type") or "文字").strip(),
                "context": context_text,
                "evidence_region": str(item.get("evidence_region") or card.get("evidence_region") or "无").strip(),
                "control_region": str(item.get("control_region") or card.get("control_region") or "无").strip(),
                "description": description_text,
                "impact": impact_text,
                "remediation": remediation_text,
            })
        provenance_findings[final_id] = {
            "finding_id": final_id,
            "rule_id": rule_id,
            "disposition": disp,
            "reason": rationale,
            "evidence_ids": ev_ids,
        }

    # Ensure every upstream candidate_id is accounted for (never dropped silently)
    for missing_cand in sorted(expected_candidate_ids - seen_candidates):
        card = upstream_cards.get(missing_cand, {})
        rule_id = card.get("rule_id") or (ordered_rule_ids[0] if ordered_rule_ids else "R01")
        if rule_id not in rules_map and ordered_rule_ids:
            rule_id = ordered_rule_ids[0]
        final_id = _next_final_id(rule_id, missing_cand)
        rationale = "上游候选在全局裁决中未明确处置，暂保留待复核。"
        ev_ids = inherit_valid_evidence_ids(rule_id, [], evidence_catalog)
        raw_missing_summary = str(card.get("title") or f"{rule_id} 待复核候选").strip()
        missing_summary = _strip_trailing_rule_suffix(
            raw_missing_summary,
            {rule_id, str(card.get("rule_id") or "").strip(), *rules_map.keys()},
        ) or raw_missing_summary
        row = {
            "candidate_id": missing_cand,
            "final_id": final_id,
            "rule_id": rule_id,
            "disposition": "待复核",
            "severity": "—",
            "pages": card.get("pages") or "—",
            "location": card.get("location") or "—",
            "summary": missing_summary,
            "comparison_basis": card.get("comparison_basis") or "—",
            "rationale": rationale,
            "rule_source": "内置" if getattr(active_rules, "selection_mode", "builtin") == "builtin" else "授权规范",
            "evidence_ids": ev_ids,
        }
        table_rows.append(row)
        detail_cards.append({
            **row,
            "evidence_type": card.get("evidence_type") or "文字",
            "context": _format_context(None, card.get("context", "")),
            "evidence_region": card.get("evidence_region") or "无",
            "control_region": card.get("control_region") or "无",
            "description": rationale,
            "impact": card.get("impact") or "需人工复核确认影响。",
            "remediation": card.get("remediation") or "请核对原始报告与参考资料。",
        })
        for fid_key in {missing_cand, final_id}:
            provenance_findings.setdefault(fid_key, {
                "finding_id": fid_key, "rule_id": rule_id,
                "disposition": "待复核", "reason": rationale, "evidence_ids": ev_ids,
            })

    # New global findings
    raw_new = decision.get("new_global_findings")
    if not isinstance(raw_new, list):
        raw_new = []
    for item in raw_new:
        if not isinstance(item, dict):
            continue
        rule_id = str(item.get("rule_id") or "").strip()
        if rule_id not in rules_map:
            continue
        disp = _DISPOSITION_LABELS.get(str(item.get("disposition") or "confirmed").strip().lower(),
                                       _DISPOSITION_LABELS.get(str(item.get("disposition") or "").strip(), "成立"))
        final_id = _next_final_id(rule_id, item.get("final_id"))
        sev = str(item.get("severity") or rule_severities.get(rule_id) or "B").strip().upper()
        if sev not in {"A", "B", "C"}:
            sev = rule_severities.get(rule_id, "B")
        raw_new_summary = str(item.get("summary") or f"{rule_id} 全局核查发现").strip()
        summary_text = _strip_trailing_rule_suffix(
            raw_new_summary,
            {rule_id, *rules_map.keys()},
        ) or raw_new_summary
        comparison = str(item.get("comparison_basis") or "—").strip()
        rationale = str(item.get("rationale") or item.get("description") or "全局跨页核查确认。").strip()
        cited_sources = set(_SOURCE_REF_TOKEN.findall(f"{summary_text} {comparison} {rationale}"))
        ev_ids = inherit_valid_evidence_ids(
            rule_id,
            item.get("evidence_ids") if isinstance(item.get("evidence_ids"), list) else [],
            evidence_catalog,
            referenced_sources=cited_sources,
            prefer_summary_scope=True,
        )
        row = {
            "candidate_id": "—",
            "final_id": final_id,
            "rule_id": rule_id,
            "disposition": disp,
            "severity": sev if disp == "成立" else "—",
            "pages": _format_pages(item.get("pages")),
            "location": str(item.get("location") or "—").strip(),
            "summary": summary_text,
            "comparison_basis": comparison,
            "rationale": rationale,
            "rule_source": "内置" if getattr(active_rules, "selection_mode", "builtin") == "builtin" else "授权规范",
            "evidence_ids": ev_ids,
        }
        table_rows.append(row)
        if disp in {"成立", "待复核"}:
            detail_cards.append({
                **row,
                "evidence_type": str(item.get("evidence_type") or "文字").strip(),
                "context": _format_context(item.get("context")),
                "evidence_region": str(item.get("evidence_region") or "无").strip(),
                "control_region": str(item.get("control_region") or "无").strip(),
                "description": str(item.get("description") or rationale).strip(),
                "impact": str(item.get("impact") or "影响检测报告合规性与一致性。").strip(),
                "remediation": str(item.get("remediation") or "核对并更正相关内容。").strip(),
            })
        provenance_findings[final_id] = {
            "finding_id": final_id, "rule_id": rule_id,
            "disposition": disp, "reason": rationale, "evidence_ids": ev_ids,
        }

    # Deduplicate authoritative final rows by final_id (prefer 成立 > 待复核 > 撤回)
    _disp_rank = {"成立": 0, "待复核": 1, "撤回": 2}
    authoritative_by_id: dict[str, dict[str, Any]] = {}
    authoritative_order: list[str] = []
    for row in table_rows:
        fid = row["final_id"]
        if fid not in authoritative_by_id:
            authoritative_by_id[fid] = row
            authoritative_order.append(fid)
        elif _disp_rank.get(row["disposition"], 9) < _disp_rank.get(authoritative_by_id[fid]["disposition"], 9):
            authoritative_by_id[fid] = row
    authoritative_rows = [authoritative_by_id[fid] for fid in authoritative_order]

    confirmed_rows = [r for r in authoritative_rows if r["disposition"] == "成立"]
    review_finding_rows = [r for r in authoritative_rows if r["disposition"] == "待复核"]
    withdrawn_rows = [r for r in authoritative_rows if r["disposition"] == "撤回"]
    confirmed_by_rule: dict[str, list[str]] = {}
    for row in confirmed_rows:
        confirmed_by_rule.setdefault(row["rule_id"], []).append(row["final_id"])
    review_reasons_by_rule: dict[str, list[tuple[str, str, str, str]]] = {}
    for row in review_finding_rows:
        page_note = f"（{row['pages']}）" if row.get("pages") and row["pages"] != "—" else ""
        detail_note = f"{row['final_id']}{page_note}：{row['rationale']}"
        review_reasons_by_rule.setdefault(row["rule_id"], []).append(
            (row["final_id"], row.get("candidate_id", ""), row["rationale"].rstrip("。；; "), detail_note)
        )

    # 2. Normalize rule verdicts (100% coverage of active_rules.ids; inherit pre-resolved unanimous rules)
    raw_rules = decision.get("rule_verdicts")
    verdict_by_rule: dict[str, dict[str, Any]] = {}
    if isinstance(raw_rules, list):
        for item in raw_rules:
            if isinstance(item, dict) and isinstance(item.get("rule_id"), str):
                verdict_by_rule[item["rule_id"].strip()] = item
    pre_resolved_map = pre_resolved_rules or {}

    rendered_rule_rows: list[str] = []
    provenance_rules: list[dict[str, Any]] = []
    review_rule_count = 0

    for rule_id in ordered_rule_ids:
        meta = rules_map.get(rule_id, {})
        module = _clean_cell(meta.get("module") or meta.get("category") or "通用")
        title = _clean_cell(meta.get("title") or meta.get("item") or rule_id)
        sev = _clean_cell(rule_severities.get(rule_id) or meta.get("severity") or "B")
        item = verdict_by_rule.get(rule_id)
        if item is None:
            if rule_id in confirmed_by_rule:
                item = {"rule_id": rule_id, "outcome": "FAIL", "reason": f"全局复核确认问题：{'、'.join(confirmed_by_rule[rule_id])}。", "evidence_ids": []}
            elif rule_id in review_reasons_by_rule:
                item = {"rule_id": rule_id, "outcome": "REVIEW", "reason": "", "evidence_ids": []}
            elif rule_id in pre_resolved_map:
                item = pre_resolved_map[rule_id]
            else:
                item = {}
        raw_outcome = str(item.get("outcome") or "REVIEW").strip()
        outcome = _OUTCOME_LABELS.get(raw_outcome.upper(), _OUTCOME_LABELS.get(raw_outcome, "待复核"))
        reason = str(item.get("reason") or "").strip() or (
            "本规则尚未给出明确结论，暂列待复核。" if outcome == "待复核" else f"已按 {rule_id} 核查完毕。"
        )
        cited_sources = set(_SOURCE_REF_TOKEN.findall(reason))
        ev_ids = inherit_valid_evidence_ids(
            rule_id,
            item.get("evidence_ids") if isinstance(item.get("evidence_ids"), list) else [],
            evidence_catalog,
            referenced_sources=cited_sources,
            prefer_summary_scope=(rule_id in pending_rules),
        )
        # Never emit a PASS/FAIL without validated evidence (or PASS over an unresolved
        # upstream gap without fresh summary evidence) — safely preserve REVIEW upfront
        # so summary provenance validates cleanly on Attempt 1 without empty-evidence loops.
        has_fresh_summary_ev = any(
            evidence_catalog.get(eid, {}).get("scope") == "summary" for eid in ev_ids
        )
        if outcome in {"通过", "不通过"} and not ev_ids:
            outcome = "待复核"
            reason = f"{reason}（原拟结论缺少已校验来源证据ID，暂列待复核。）"
        elif outcome == "通过" and rule_id in pending_rules and not has_fresh_summary_ev:
            outcome = "待复核"
            reason = f"{reason}（上游阶段存在未完成核对范围且本轮未新取证，暂列待复核。）"
        if outcome == "待复核":
            review_rule_count += 1
            for fid, cand_id, raw_rationale, detail_note in review_reasons_by_rule.get(rule_id, []):
                already_cited = (
                    detail_note in reason
                    or (raw_rationale and raw_rationale in reason)
                    or (fid and fid in reason and len(reason) >= 20)
                    or (cand_id and cand_id != "—" and cand_id in reason and len(reason) >= 20)
                )
                if not already_cited:
                    reason = f"{reason.rstrip('。；; ')}；{detail_note}"
        related_ids = confirmed_by_rule.get(rule_id, []) if outcome == "不通过" else []
        related_cell = "、".join(related_ids) if related_ids else "无"
        rendered_rule_rows.append(
            f"| {rule_id} | {module} | {title} | {sev} | {outcome} | {related_cell} | {_clean_cell(reason)} |"
        )
        prov_entry: dict[str, Any] = {
            "rule_id": rule_id,
            "outcome": outcome,
            "reason": reason,
            "evidence_ids": ev_ids,
        }
        # Attach resolved_scopes when passing a previously required scope
        req_scopes = (required_scopes_by_rule or {}).get(rule_id, [])
        if outcome == "通过" and req_scopes:
            declared_scopes = item.get("resolved_scopes")
            if isinstance(declared_scopes, list) and declared_scopes:
                prov_entry["resolved_scopes"] = [
                    {
                        "scope_id": str(sc) if isinstance(sc, str) else str(sc.get("scope_id") or ""),
                        "evidence_ids": ev_ids,
                    }
                    for sc in declared_scopes
                    if (isinstance(sc, str) and sc.strip()) or (isinstance(sc, dict) and sc.get("scope_id"))
                ]
        provenance_rules.append(prov_entry)

    # 3. Compute exact grade summary & overall verdict (from deduplicated authoritative rows)
    by_grade = {g: [r["final_id"] for r in confirmed_rows if r["severity"] == g] for g in ("A", "B", "C")}
    if confirmed_rows:
        overall = "不通过"
    elif review_finding_rows or review_rule_count > 0:
        overall = "待复核"
    else:
        overall = str(decision.get("overall_verdict") or "通过").strip()
        if overall not in {"通过", "不通过", "待复核"}:
            overall = "通过"

    exec_summary = str(decision.get("executive_summary") or "").strip()
    if not exec_summary:
        a_cnt, b_cnt, c_cnt = len(by_grade["A"]), len(by_grade["B"]), len(by_grade["C"])
        if confirmed_rows:
            exec_summary = (
                f"共发现问题 {len(confirmed_rows)} 项（重点问题：A 级严重 {a_cnt} 项、B 级主要 {b_cnt} 项；"
                f"一般问题：C 级次要 {c_cnt} 项），请结合问题详情逐项人工核实。总评：{overall}。"
            )
        else:
            exec_summary = f"未发现明确问题。总评：{overall}。"

    meta_info = report_meta or {}
    file_name = str(meta_info.get("file_name") or "report").strip()
    raw_report_no = str(meta_info.get("report_no") or decision.get("report_no") or "").strip()
    if raw_report_no in {"", "—", "-", "未提供", "无", "N/A"} and file_name and file_name != "report":
        stem = re.sub(r"^[\s【\[（(]*\d{6,8}[\]】）)\s\-_]*", "", Path(file_name).stem).strip()
        fn_match = re.match(r"^([A-Z]{2,8}\d{5,14}[A-Z0-9]{0,6})(?=$|[\s\-_#（(【\[]|[\u4e00-\u9fff])", stem)
        if fn_match:
            raw_report_no = fn_match.group(1)
    report_no = raw_report_no if raw_report_no not in {"", "—", "-", "未提供", "无", "N/A"} else "—"
    report_heading = f"# {report_no}审核报告" if report_no != "—" else "# 检测报告审核报告"

    # 4. Assemble canonical Markdown aligned with references/report-template.md,
    #    audit_service._llm_report_metadata, and report_presentation.
    parts: list[str] = [
        report_heading,
        "",
        f"文件名：`{file_name}`　报告编号：`{report_no}`",
        "",
        "## 1. 审核结论",
        "",
        f"**总评：{overall}**",
        "",
        "| 等级 | 数量 | 问题编号 |",
        "| --- | --- | --- |",
        f"| A · 严重 | {len(by_grade['A'])} | {', '.join(by_grade['A']) or '—'} |",
        f"| B · 主要 | {len(by_grade['B'])} | {', '.join(by_grade['B']) or '—'} |",
        f"| C · 次要 | {len(by_grade['C'])} | {', '.join(by_grade['C']) or '—'} |",
        "",
        exec_summary,
        "",
        "## 2. 已确认问题",
        "",
    ]
    # Keep internal candidate->final ID mapping in its own table so finding_ids /
    # audit_workflow retain traceability while report_presentation strips it cleanly
    # and audit_service recognizes the authoritative **问题总表** below.
    mapping_rows = [r for r in table_rows if r["candidate_id"] not in {"", "—"}]
    if mapping_rows:
        parts.extend([
            "| 原候选编号 | 最终问题编号 | 处置 | 规则号 | 说明 |",
            "| --- | --- | --- | --- | --- |",
        ])
        for row in mapping_rows:
            parts.append(
                f"| {_clean_cell(row['candidate_id'])} | {_clean_cell(row['final_id'])} | "
                f"{row['disposition']} | {row['rule_id']} | {_clean_cell(row['rationale'])} |"
            )
        parts.append("")
    if verified_merge_targets is not None:
        verified_merge_targets.update(_same_fact_links(
            normalized_candidates, upstream_cards, evidence_catalog, rules_map,
        ))

    parts.extend([
        "**问题总表**",
        "",
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 位置 | 问题摘要 | 对照依据 | 理由/依据 | 规则来源 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    if authoritative_rows:
        for row in authoritative_rows:
            parts.append(
                f"| {_clean_cell(row['final_id'])} | {row['rule_id']} | "
                f"{row['disposition']} | {row['severity']} | {_clean_cell(row['pages'])} | "
                f"{_clean_cell(row['location'])} | {_clean_cell(row['summary'])} | "
                f"{_clean_cell(row['comparison_basis'])} | {_clean_cell(row['rationale'])} | {row['rule_source']} |"
            )
    else:
        parts.append("| — | — | 无 | — | — | — | 无已确认问题 | — | — | — |")

    if detail_cards:
        parts.extend(["", "**问题详情**", ""])
        for card in detail_cards:
            if card["disposition"] == "成立":
                parts.append(f"### {card['final_id']} [{card['severity']}] {card['summary']}（{card['rule_id']}）")
            else:
                parts.append(f"### {card['final_id']} {card['summary']}（{card['rule_id']}）")
                parts.append("")
                parts.append(f"- **审核状态**：待复核。原因：{card['rationale']}")
            parts.extend([
                "",
                f"- **规则号**：`{card['rule_id']}`",
                f"- **规则来源**：{card['rule_source']}",
                f"- **等级**：`{card['severity']}`",
                f"- **页码**：{card['pages']}",
                f"- **证据类型**：`{card['evidence_type']}`",
                f"- **位置**：{card['location']}",
                f"- **原文上下文**：{card['context']}",
                f"- **对照依据**：{card['comparison_basis']}",
                f"- **证据区域**：{card['evidence_region']}",
                f"- **对照证据区域**：{card['control_region']}",
                f"- **不规范说明**：{card['description']}",
                f"- **影响**：{card['impact']}",
                f"- **整改建议**：{card['remediation']}",
                "",
            ])

    parts.extend([
        "",
        "## 3. 检查详情",
        "",
        "| # | 模块 | 检查项 | 等级 | 结果 | 关联问题 | 证据位置/说明 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
        *rendered_rule_rows,
        "",
    ])

    summary_provenance = {
        "schema_version": 1,
        "rules": provenance_rules,
        "findings": list(provenance_findings.values()),
    }
    parts.extend([
        "```summary_provenance",
        json.dumps(summary_provenance, ensure_ascii=False, separators=(",", ":")),
        "```",
        "",
    ])
    return "\n".join(parts)


def render_zero_project_report(
    *,
    active_rules: Any,
    rule_severities: dict[str, str],
    no_projects_reason: str = "",
    report_no: str = "",
    file_name: str = "report",
) -> str:
    """Deterministically render a complete, provenance-valid report when 0 test projects exist."""
    rules_map: dict[str, dict[str, Any]] = getattr(active_rules, "rules", {}) or {}
    ordered_ids: list[str] = list(getattr(active_rules, "ids", []) or rules_map.keys())
    reason_suffix = f"（{no_projects_reason.strip()}）" if str(no_projects_reason or "").strip() else ""
    decision = {
        "schema_version": 1,
        "report_no": report_no or "—",
        "overall_verdict": "通过",
        "executive_summary": f"本报告未识别到检测项目章节{reason_suffix}，无需执行分项检测与跨项目一致性核查。总评：通过。",
        "candidate_dispositions": [],
        "new_global_findings": [],
        "rule_verdicts": [
            {
                "rule_id": rid,
                "outcome": "NA",
                "reason": "报告未识别到检测项目章节，无需执行分项及跨项目核查。",
                "evidence_ids": [],
                "resolved_scopes": [],
            }
            for rid in ordered_ids
        ],
    }
    return render_summary_from_decision(
        decision,
        active_rules=active_rules,
        rule_severities=rule_severities,
        reviews=[],
        cross_review="",
        evidence_catalog={},
        expected_candidate_ids=set(),
        report_meta={
            "file_name": file_name or "report",
            **({"report_no": report_no} if report_no else {}),
        },
    )
