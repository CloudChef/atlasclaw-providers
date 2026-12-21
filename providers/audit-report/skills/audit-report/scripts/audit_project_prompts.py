#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Assemble the directory, project-review, and global-summary LLM prompts."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from finding_ids import FINDING_ID_PATTERN


SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
REFERENCE_DIR = SKILL_ROOT / "references"
RULES_DIR = SKILL_ROOT / "rules"
PROMPT_TEMPLATE_DIR = REFERENCE_DIR / "prompts"
REPORT_TEMPLATE_DIR = REFERENCE_DIR / "report"


def _render_template(directory: Path, name: str, values: dict[str, str]) -> str:
    template = (directory / name).read_text(encoding="utf-8").removesuffix("\n")
    placeholders = set(re.findall(r"\{\{([A-Z][A-Z0-9_]*)\}\}", template))
    if placeholders != set(values):
        missing = sorted(placeholders - set(values))
        unexpected = sorted(set(values) - placeholders)
        raise ValueError(f"Template {name} placeholders mismatch: missing={missing}, unexpected={unexpected}")
    return re.sub(r"\{\{([A-Z][A-Z0-9_]*)\}\}", lambda match: values[match.group(1)], template)


def render_prompt_template(name: str, **values: str) -> str:
    """Render a trusted UTF-8 prompt template with one-pass named substitutions.

    Template placeholders use ``{{NAME}}``. The supplied values are inserted as
    opaque text, so placeholder-looking content in source documents is not reprocessed.
    """
    return _render_template(PROMPT_TEMPLATE_DIR, name, values)


def render_report_template(name: str, **values: str) -> str:
    """Render a trusted UTF-8 legacy Markdown report template with opaque values."""
    return _render_template(REPORT_TEMPLATE_DIR, name, values)


def _exposure_map_text(exposure_map: dict[str, Any] | None) -> str:
    """Render compact canonical source locators exposed to one audit stage."""
    if not exposure_map:
        return "[]"
    ranges = []
    for item in exposure_map.get("exposed_ranges", []):
        locator = {
            key: item[key] for key in ("reference_id", "line_start", "line_end", "mode")
            if key in item
        }
        positions = item.get("source_position") or []
        if positions:
            unique_positions = []
            seen_positions: set[str] = set()
            for position in positions:
                compact = {key: position[key] for key in ("page", "sheet", "table", "row", "cell_range")
                           if key in position}
                key = json.dumps(compact, ensure_ascii=False, sort_keys=True)
                if compact and key not in seen_positions:
                    seen_positions.add(key)
                    unique_positions.append(compact)
            if len(unique_positions) > 2:
                sheets = {p.get("sheet") for p in unique_positions if p.get("sheet")}
                pages = {p.get("page") for p in unique_positions if p.get("page") is not None}
                if len(sheets) == 1 or len(pages) == 1:
                    unique_positions = [unique_positions[0], unique_positions[-1]]
            if unique_positions:
                locator["source_position"] = unique_positions
        ranges.append(locator)
    return json.dumps(ranges, ensure_ascii=False, separators=(",", ":"))


def _rule_source_document_ids(ruleset: Any) -> set[str]:
    source_ids: set[str] = set()
    for rule in getattr(ruleset, "rules", {}).values():
        if not isinstance(rule, dict):
            continue
        direct = rule.get("source_document_id")
        if isinstance(direct, str) and direct:
            source_ids.add(direct)
        aliases = rule.get("source_aliases")
        if isinstance(aliases, list):
            source_ids.update(
                alias["source_document_id"] for alias in aliases
                if isinstance(alias, dict) and isinstance(alias.get("source_document_id"), str)
            )
    return source_ids


def _material_catalog_with_rule_roles(catalog: list[dict[str, Any]], ruleset: Any) -> list[dict[str, Any]]:
    """Mark only audit-rule assets that match an active rule source identity."""
    source_ids = _rule_source_document_ids(ruleset)
    result = []
    for item in catalog:
        row = dict(item)
        linked_ids = {value for value in (
            row.get("standard_id"), row.get("source_document_id"), row.get("document_id"),
        ) if isinstance(value, str) and value}
        aliases = row.get("source_aliases")
        if isinstance(aliases, list):
            linked_ids.update(
                alias["source_document_id"] for alias in aliases
                if isinstance(alias, dict) and isinstance(alias.get("source_document_id"), str)
            )
        if row.get("kind") == "audit_rules" and linked_ids.intersection(source_ids):
            row["source_role"] = "authorized_rule_definition"
        result.append(row)
    return result


_PROMPT_RULE_STRIP_KEYS = frozenset({
    "source_aliases",
    "source_document_id",
    "source_document_name",
    "source_rule_id",
    "source_rule_identity",
    "source_original_rule_id",
    "source_position",
    "source_sheet_name",
    "source_sheet_drawing_fingerprint",
    "severity_defaulted",
    "severity_source",
    "doc",
    "source_row",
})


def _compact_prompt_rule_entry(rule: dict[str, Any]) -> dict[str, Any]:
    """Strip bulky file-provenance metadata from prompt-facing rule definitions while preserving full rule semantics."""
    compact: dict[str, Any] = {}
    title_str = str(rule.get("title") or "")
    for key, val in rule.items():
        if key in _PROMPT_RULE_STRIP_KEYS:
            continue
        if val in (None, "", [], {}):
            continue
        if key == "source_title" and str(val) in title_str:
            continue
        if key == "check" and isinstance(val, dict):
            cleaned_check = {ck: cv for ck, cv in val.items() if cv not in (None, "", [], {})}
            if cleaned_check:
                compact[key] = cleaned_check
            continue
        compact[key] = val
    return compact


def _prompt_rule_json(ruleset: Any, rule_ids: list[str] | None = None) -> str:
    """Serialize compact rule definitions for LLM prompt consumption (keeps `"id": "Rxx"` spacing)."""
    rules = getattr(ruleset, "rules", {})
    selected = rules if rule_ids is None else {rule_id: rules[rule_id] for rule_id in rule_ids}
    packs = [{key: pack[key] for key in ("pack", "version", "status") if key in pack}
             for pack in getattr(ruleset, "packs", [])]
    compact_rules = [_compact_prompt_rule_entry(r) if isinstance(r, dict) else r for r in selected.values()]
    pack_str = json.dumps(packs, ensure_ascii=False, separators=(", ", ": "))
    rule_lines = ",\n".join(json.dumps(r, ensure_ascii=False, separators=(", ", ": ")) for r in compact_rules)
    return f'{{"packs": {pack_str}, "rules": [\n{rule_lines}\n]}}'


def _resolved_rule_json(ruleset: Any, rule_ids: list[str] | None = None) -> str:
    rules = getattr(ruleset, "rules", {})
    selected = rules if rule_ids is None else {rule_id: rules[rule_id] for rule_id in rule_ids}
    packs = [{key: pack[key] for key in ("pack", "version", "status")}
             for pack in getattr(ruleset, "packs", [])]
    return json.dumps({"packs": packs, "rules": list(selected.values())}, ensure_ascii=False, indent=2)


def rule_definition_manifest(
    ruleset: Any,
    rule_ids: list[str] | None = None,
    *,
    payload_format: str = "resolved_json",
) -> dict[str, Any]:
    """Describe the exact serialized rule payload supplied to one model stage."""
    rules = getattr(ruleset, "rules", {})
    selected_ids = list(rules) if rule_ids is None else list(rule_ids)
    selected = {rule_id: rules[rule_id] for rule_id in selected_ids}
    if payload_format == "resolved_json":
        rule_payload = _resolved_rule_json(ruleset, selected_ids)
    elif payload_format == "compact_rule_list":
        rule_payload = json.dumps(list(selected.values()), ensure_ascii=False, separators=(",", ":"))
    else:
        raise ValueError(f"Unsupported rule definition payload format: {payload_format}")
    source_refs = []
    for rule_id, rule in selected.items():
        source_refs.append({
            "rule_id": rule_id,
            **{key: rule[key] for key in (
                "source_document_id", "source_document_name", "source_position", "source_aliases",
            ) if rule.get(key) is not None},
        })
    return {
        "rule_ids": selected_ids,
        "payload_format": payload_format,
        "definitions_sha256": hashlib.sha256(rule_payload.encode("utf-8")).hexdigest(),
        "source_refs": source_refs,
    }


def _audit_contract(
    exposure_map: dict[str, Any] | None = None,
    material_catalog: list[dict[str, Any]] | None = None,
) -> str:
    """Load the required contract instructions with only stage-local locators."""
    material_ids = [
        item["reference_id"] for item in (material_catalog or [])
        if isinstance(item, dict) and isinstance(item.get("reference_id"), str)
        and item.get("reference_id") != "REPORT"
    ]
    rule_source_ids = [
        item["reference_id"] for item in (material_catalog or [])
        if isinstance(item, dict) and isinstance(item.get("reference_id"), str)
        and item.get("source_role") == "authorized_rule_definition"
    ]
    return render_prompt_template(
        "audit-contract.md", EXPOSED_EVIDENCE=_exposure_map_text(exposure_map),
        MATERIAL_IDS=json.dumps(material_ids, ensure_ascii=False, separators=(",", ":")),
        RULE_SOURCE_IDS=json.dumps(rule_source_ids, ensure_ascii=False, separators=(",", ":")),
    )


def _rule_context(rules_dir: Path | None = None, ruleset: Any = None) -> tuple[str, str]:
    """Load the complete built-in and enabled rules without making audit decisions."""
    scripts = str(SCRIPT_DIR)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from _rules import load_rules

    ruleset = ruleset or load_rules(root=rules_dir)
    if not ruleset.rules:
        raise ValueError("The built-in rule JSON is empty")
    resolved_json = _prompt_rule_json(ruleset)
    builtin_json = Path(str(ruleset.packs[0].get("path", ""))) if ruleset.packs else None
    rules_markdown = builtin_json.with_name("rules.md") if builtin_json else None
    default_rule_json = RULES_DIR / "builtin" / "rules.json"
    reference_markdown = REFERENCE_DIR / "audit-rules.md"
    if getattr(ruleset, "selection_mode", "") == "authorized_documents":
        explanatory_rules = ""
    elif rules_markdown is not None and rules_markdown.is_file():
        explanatory_rules = rules_markdown.read_text(encoding="utf-8")
    elif (builtin_json is None or builtin_json.resolve() == default_rule_json.resolve()) and reference_markdown.is_file():
        explanatory_rules = reference_markdown.read_text(encoding="utf-8")
    else:
        explanatory_rules = ""
    rule_bundle = render_prompt_template(
        "rule-bundle.md", RESOLVED_JSON=resolved_json, EXPLANATORY_RULES=explanatory_rules
    )
    return rule_bundle, explanatory_rules


def _rule_checklist(ruleset: Any) -> str:
    """Render every enabled rule ID and title from the active run snapshot."""
    lines = [(PROMPT_TEMPLATE_DIR / "rule-checklist-header.md").read_text(encoding="utf-8").strip()]
    lines.extend(render_prompt_template(
        "rule-checklist-row.md", RULE_ID=rule_id,
        TITLE=str(rule.get("title", rule.get("name", "规则"))).replace("|", "&#124;"),
        STAGE="全局" if rule.get("stage") == "global" else "项目",
    ) for rule_id, rule in ruleset.rules.items())
    return "\n".join(lines)


def _dynamic_rule_table(ruleset: Any) -> str:
    """Render the report coverage table from the selected rule snapshot."""
    rows = []
    for rule_id, rule in ruleset.rules.items():
        module = str(rule.get("module") or "未分类").replace("|", "&#124;")
        title = str(rule.get("title", rule.get("name", "规则"))).replace("|", "&#124;")
        severity = str(rule.get("severity", "未定义")).replace("|", "&#124;")
        rows.append(f"| {rule_id} | {module} | {title} | {severity} | <结果> | <问题编号或无> | <证据位置/说明> |")
    return "\n".join(rows)


def _system_text(ruleset: Any = None) -> str:
    """Load generic system guidance for document-selected runs."""
    name = "dynamic-audit-system.md" if getattr(ruleset, "selection_mode", "") == "authorized_documents" else "audit-system.md"
    return (REFERENCE_DIR / name).read_text(encoding="utf-8")


def _materials_text(materials: list[dict]) -> str:
    """Serialize every supplied material body and provenance without truncation."""
    sections: list[str] = []
    for index, material in enumerate(materials, start=1):
        reference_id = str(material.get("reference_id") or f"M{index:02d}")
        sections.append(render_prompt_template(
            "material.md", REFERENCE_ID=reference_id, FILENAME=material["filename"],
            KIND=material["kind"], SHA256=material.get("sha256", "未提供"),
            EXPECTED_SHA256=material.get("expected_sha256", "未提供"),
            SOURCE=material.get("source", "legacy/unspecified"),
            ATTACHMENT_ID=material.get("attachment_id", "未提供"),
            STANDARD_ID=material.get("standard_id", "未提供"),
            READ_STATUS="读取失败" if material.get("read_error") else "已读取",
            READ_ERROR=material.get("read_error", "无"),
            CONTENT=material["content"],
        ))
    return "\n\n---\n\n".join(sections) if sections else render_prompt_template("no-materials.md")


def _current_material_manifest(materials: list[dict]) -> list[dict]:
    """Return only file identity metadata, never parsed material bodies."""
    return [
        {
            "reference_id": str(item.get("reference_id") or f"M{index:02d}"),
            "filename": item["filename"],
            "kind": item["kind"],
            "sha256": item.get("sha256", "未提供"),
            **{key: item[key] for key in (
                "source", "attachment_id", "standard_id", "read_error", "expected_sha256",
            ) if item.get(key) is not None},
        }
        for index, item in enumerate(materials, start=1)
    ]


def _text_evidence_contract(ruleset: Any = None) -> str:
    """Load evidence boundaries appropriate to the active rules snapshot."""
    name = (
        "dynamic-audit-text-evidence.md"
        if getattr(ruleset, "selection_mode", "") == "authorized_documents"
        else "audit-text-evidence.md"
    )
    return (REFERENCE_DIR / name).read_text(encoding="utf-8")


def build_index_prompt(report_text: str, page_count: int, *, rules_dir: Path | None = None,
                       ruleset: Any = None) -> str:
    """Build a JSON-only prompt for project identification from native text."""
    active_rules = ruleset or _load_rules(rules_dir)
    rules, _ = _rule_context(rules_dir, active_rules)
    index_contract = (REFERENCE_DIR / "audit-project-index.md").read_text(encoding="utf-8")
    return render_prompt_template("index.md", SYSTEM=_system_text(active_rules), TEXT_EVIDENCE=_text_evidence_contract(active_rules),
                                  INDEX_CONTRACT=index_contract, PAGE_COUNT=str(page_count), RULES=rules,
                                  REPORT_TEXT=report_text)


def build_index_chunk_prompt(
    page_text: dict[int, str],
    formal_pages: list[int],
    context_pages: list[int],
    page_count: int,
    chunk_index: int,
    chunk_count: int,
    *,
    previous_scan_raw: str | None = None,
    ruleset: Any = None,
) -> str:
    """Build a bounded text-only chunk scan prompt without full rules or materials."""
    contract = (REFERENCE_DIR / "audit-project-index-chunk.md").read_text(encoding="utf-8")
    formal_text = "\n\n".join(page_text[page] for page in formal_pages)
    context_text = "\n\n".join(
        f"### {'前一页' if page < formal_pages[0] else '后一页'}（仅上下文）\n{page_text[page]}"
        for page in context_pages
    )
    return render_prompt_template("chunk.md", SYSTEM=_system_text(ruleset), TEXT_EVIDENCE=_text_evidence_contract(ruleset),
        CHUNK_CONTRACT=contract, PAGE_COUNT=str(page_count), CHUNK_INDEX=str(chunk_index), CHUNK_COUNT=str(chunk_count),
        FORMAL_PAGE_NUMBERS=json.dumps(formal_pages), CONTEXT_PAGE_NUMBERS=json.dumps(context_pages),
        CONTEXT_TEXT=context_text, PREVIOUS_SCAN_RAW=previous_scan_raw or "（首段，无前段扫描）", FORMAL_TEXT=formal_text)


def build_index_merge_prompt(scans: list[dict], page_count: int, *, ruleset: Any = None) -> str:
    """Build a compact text-directory merge request from validated chunk scans."""
    contract = (REFERENCE_DIR / "audit-project-index-merge.md").read_text(encoding="utf-8")
    return render_prompt_template("merge.md", SYSTEM=_system_text(ruleset), TEXT_EVIDENCE=_text_evidence_contract(ruleset),
        MERGE_CONTRACT=contract, PAGE_COUNT=str(page_count), SCANS=json.dumps(scans, ensure_ascii=False, indent=2))


def build_project_prompt(
    project: dict,
    project_text: str,
    frontmatter: str,
    materials: list[dict],
    project_index: int,
    *,
    rules_dir: Path | None = None,
    ruleset: Any = None,
    material_catalog: list[dict] | None = None,
    exposure_map: dict[str, Any] | None = None,
    backmatter: str = "",
    single_project_unified: bool = False,
    total_page_count: int | None = None,
) -> str:
    """Build a complete text-only per-project review prompt with all source materials."""
    active_rules = ruleset or _load_rules(rules_dir)
    rules, _ = _rule_context(rules_dir, active_rules)
    dynamic = active_rules.selection_mode == "authorized_documents"
    project_contract = (REFERENCE_DIR / ("dynamic-project-review.md" if dynamic else "audit-project-review.md")).read_text(encoding="utf-8")
    materials_contract = (REFERENCE_DIR / ("dynamic-uploaded-materials-audit.md" if dynamic else "uploaded-materials-audit.md")).read_text(encoding="utf-8")
    text_evidence_contract = _text_evidence_contract(active_rules)
    project_id = str(project["id"])
    title = str(project["title"])
    page_start = int(project["page_start"])
    page_end = int(project["page_end"])
    material_manifest = _current_material_manifest(materials)
    prompt_catalog = _material_catalog_with_rule_roles(material_catalog or material_manifest, active_rules)
    effective_project_text = project_text
    if single_project_unified:
        extra_blocks: list[str] = []
        if str(backmatter or "").strip():
            tail_start = page_end + 1
            tail_end = total_page_count if isinstance(total_page_count, int) and total_page_count >= tail_start else tail_start
            extra_blocks.append(
                f"\n\n---\n\n# 末尾公共页与声明页（第 {tail_start}–{tail_end} 页完整原生文本）\n"
                "<BACKMATTER>\n" + str(backmatter).strip() + "\n</BACKMATTER>"
            )
        extra_blocks.append(
            f"\n\n---\n\n# 单项目报告全页合并核查约定（全文共 {total_page_count or page_end} 页）\n"
            "本报告仅包含 1 个检测项目，封面、前置汇总页、本项目正文及末尾声明/签章页均已在本轮完整开放，后续不再单独执行跨项目阶段：\n"
            "1. 请在本轮**同时完成全部公共页规则（封面信息、目录、页码连续性、报告与样品编号映射、封面与分项日期链、签章完整性等）与当前检测项目规则**的核查，严禁将公共页规则写为“由汇总处理”；\n"
            "2. 仅针对**多个不同检测项目之间互相比较**的纯跨项目对比规则（如不同检测项目间的日期重合、不同检测项目间同设备使用冲突），因本报告仅有 1 个检测项目无跨项目对比对象，直接记为“不适用”并写明“单项目报告无跨项目对比对象”。"
        )
        effective_project_text = project_text + "".join(extra_blocks)
    return render_prompt_template("project.md", SYSTEM=_system_text(active_rules), PROJECT_ID=project_id,
        TITLE=title, PAGE_START=str(page_start), PAGE_END=str(page_end), PROJECT_INDEX=f"{project_index:03d}",
        RULES=rules, RULE_CHECKLIST=_rule_checklist(active_rules), MATERIALS=_materials_text(materials),
        FRONTMATTER=frontmatter,
        PROJECT_TEXT=effective_project_text, TEXT_EVIDENCE=text_evidence_contract,
        PROJECT_CONTRACT=project_contract, MATERIALS_CONTRACT=materials_contract,
        MATERIAL_CATALOG=json.dumps(prompt_catalog, ensure_ascii=False, separators=(", ", ": ")),
        AUDIT_CONTRACT=_audit_contract(exposure_map, prompt_catalog))


def build_evidence_continuation_prompt(
    base_prompt: str, responses: list[dict[str, Any]],
    exposure_map: dict[str, Any] | None = None,
) -> str:
    """Continue an audit with only the evidence returned for its explicit requests."""
    return render_prompt_template(
        "evidence-continuation.md",
        BASE_PROMPT=base_prompt,
        EVIDENCE=json.dumps(responses, ensure_ascii=False, separators=(", ", ": ")),
        EXPOSURE_MAP=_exposure_map_text(exposure_map),
    )


def build_cross_review_prompt(
    reviews: list[dict],
    unassigned_pages: str,
    catalog: list[dict],
    page_count: int,
    cross_project_index: int,
    *,
    rules_dir: Path | None = None,
    ruleset: Any = None,
    exposure_map: dict[str, Any] | None = None,
) -> str:
    """Build an independent cross-project review prompt without source material bodies."""
    active_rules = ruleset or _load_rules(rules_dir)
    rules, _ = _rule_context(rules_dir, active_rules)
    contract = (REFERENCE_DIR / "audit-cross-review.md").read_text(encoding="utf-8")
    prompt_catalog = _material_catalog_with_rule_roles(catalog, active_rules)
    return render_prompt_template(
        "cross-review.md",
        SYSTEM=_system_text(active_rules),
        PAGE_COUNT=str(page_count),
        CROSS_PROJECT_INDEX=f"{cross_project_index:03d}",
        RULES=rules,
        RULE_CHECKLIST=_rule_checklist(active_rules),
        REVIEWS=json.dumps(reviews, ensure_ascii=False, indent=2),
        UNASSIGNED_PAGES=unassigned_pages or "（无未归属报告页）",
        MATERIAL_CATALOG=json.dumps(prompt_catalog, ensure_ascii=False, indent=2),
        CROSS_REVIEW_CONTRACT=contract,
        TEXT_EVIDENCE=_text_evidence_contract(active_rules),
        AUDIT_CONTRACT=_audit_contract(exposure_map, prompt_catalog),
    )


def build_cross_group_planner_prompt(
    ruleset: Any,
    projects: list[dict[str, Any]],
    facts: list[dict[str, Any]],
    unresolved_facts: list[dict[str, Any]],
    unassigned_pages: list[dict[str, Any]],
    project_rule_results: list[dict[str, Any]] | None = None,
    unavailable_project_scopes: list[dict[str, Any]] | None = None,
) -> str:
    """Ask the model to allocate validated facts, rules, and unassigned pages."""
    rules = [_compact_prompt_rule_entry(ruleset.rules[rule_id]) for rule_id in ruleset.ids]
    return render_prompt_template(
        "cross-group-planner.md",
        PROJECTS=json.dumps(projects, ensure_ascii=False, separators=(",", ":")),
        FACTS=json.dumps(facts, ensure_ascii=False, separators=(",", ":")),
        UNRESOLVED_FACTS=json.dumps(unresolved_facts, ensure_ascii=False, separators=(",", ":")),
        PROJECT_RULE_RESULTS=json.dumps(project_rule_results or [], ensure_ascii=False, separators=(",", ":")),
        UNAVAILABLE_PROJECT_SCOPES=json.dumps(
            unavailable_project_scopes or [], ensure_ascii=False, separators=(",", ":"),
        ),
        RULES=json.dumps(rules, ensure_ascii=False, separators=(",", ":")),
        UNASSIGNED_PAGES=json.dumps(unassigned_pages, ensure_ascii=False, separators=(",", ":")),
    )


def build_cross_group_prompt(
    group: dict[str, Any],
    ruleset: Any,
    projects: list[dict[str, Any]],
    facts: list[dict[str, Any]],
    unassigned_pages: list[dict[str, Any]],
    fact_evidence: list[dict[str, Any]],
    material_catalog: list[dict[str, Any]],
    visual_materials: list[dict[str, Any]],
    *,
    page_count: int,
    finding_prefix: str,
    exposure_map: dict[str, Any] | None = None,
    upstream_resolution_traces: list[dict[str, Any]] | None = None,
    project_rule_results: list[dict[str, Any]] | None = None,
    comparison_scopes: list[dict[str, Any]] | None = None,
) -> str:
    """Build one independent review prompt with only this group’s sources."""
    from _rules import RuleSet

    subset = RuleSet(
        rules={rule_id: ruleset.rules[rule_id] for rule_id in group["rule_ids"]},
        packs=getattr(ruleset, "packs", []),
        skipped_drafts=getattr(ruleset, "skipped_drafts", []),
        builtin_ids=[rule_id for rule_id in group["rule_ids"]
                     if rule_id in getattr(ruleset, "builtin_ids", [])],
        selection_mode=getattr(ruleset, "selection_mode", "builtin"),
    )
    rules_payload = [_compact_prompt_rule_entry(subset.rules[rule_id]) for rule_id in subset.ids]
    prompt_catalog = _material_catalog_with_rule_roles(material_catalog, subset)
    cross_review_contract = (REFERENCE_DIR / "audit-cross-review.md").read_text(encoding="utf-8")
    return render_prompt_template(
        "cross-group-review.md",
        SYSTEM=_system_text(subset),
        GROUP=json.dumps(group, ensure_ascii=False, separators=(",", ":")),
        COMPARISON_SCOPES=json.dumps(
            comparison_scopes or [], ensure_ascii=False, separators=(",", ":"),
        ),
        PROJECTS=json.dumps(projects, ensure_ascii=False, separators=(",", ":")),
        FACTS=json.dumps(facts, ensure_ascii=False, separators=(",", ":")),
        FACT_EVIDENCE=json.dumps(fact_evidence, ensure_ascii=False, separators=(",", ":")),
        RULES=json.dumps(rules_payload, ensure_ascii=False, separators=(",", ":")),
        RULE_CHECKLIST=_rule_checklist(subset),
        UNASSIGNED_PAGES=json.dumps(unassigned_pages, ensure_ascii=False, separators=(",", ":")),
        CROSS_REVIEW_CONTRACT=cross_review_contract,
        MATERIAL_CATALOG=json.dumps(prompt_catalog, ensure_ascii=False, separators=(",", ":")),
        VISUAL_MATERIALS=json.dumps(visual_materials, ensure_ascii=False, separators=(",", ":")),
        PAGE_COUNT=str(page_count), FINDING_PREFIX=finding_prefix,
        TEXT_EVIDENCE=_text_evidence_contract(subset),
        AUDIT_CONTRACT=_audit_contract(exposure_map, prompt_catalog),
        UPSTREAM_RESOLUTION_TRACES=json.dumps(
            upstream_resolution_traces or [], ensure_ascii=False, separators=(",", ":"),
        ),
        PROJECT_RULE_RESULTS=json.dumps(
            project_rule_results or [], ensure_ascii=False, separators=(",", ":"),
        ),
    )


_DYNAMIC_VISUAL_HINT_RE = re.compile(
    r"(?:照片|图片|图像|图示|图注|附图|曲线|图谱|截图|签名|签字|手写|印章|签章|公章|专用章|骑缝章|水印|图标|logo|二维码|条码|扫描|样件图|试验图|外观图|比例|变形|拉伸)",
    re.IGNORECASE,
)
_VISUAL_RULE_STRIP_KEYS = frozenset({
    "source_aliases",
    "source_position",
    "source_document_id",
    "source_document_name",
    "source_rule_id",
})


def _compact_visual_rule_entry(rule: dict[str, Any]) -> dict[str, Any]:
    """Strip bulky file-provenance fields from visual-stage rule JSON while retaining full rule semantics."""
    compact = {k: v for k, v in rule.items() if k not in _VISUAL_RULE_STRIP_KEYS and v not in (None, "", [], {})}
    if isinstance(compact.get("source_fields"), dict) and compact.get("title") and (
        compact.get("description") or compact.get("requirement") or compact.get("check")
    ):
        compact.pop("source_fields", None)
    return compact


def _select_dynamic_visual_rules(all_rules: list[dict[str, Any]], rules_dir: Path | None) -> list[dict[str, Any]]:
    """Select visual-relevant rules for dynamic rule packs using execution_plan.json + keyword safety net."""
    plan_visual_ids: set[str] = set()
    if rules_dir is not None:
        for cand in (Path(rules_dir) / "selected" / "execution_plan.json", Path(rules_dir) / "execution_plan.json"):
            if cand.is_file():
                try:
                    plan = json.loads(cand.read_text(encoding="utf-8"))
                    for entry in (plan.get("rules") or []) if isinstance(plan, dict) else []:
                        if isinstance(entry, dict) and entry.get("audit_track") == "llm_visual" and entry.get("rule_id"):
                            plan_visual_ids.add(str(entry["rule_id"]))
                except (OSError, ValueError):
                    pass
                break
    selected: list[dict[str, Any]] = []
    for rule in all_rules:
        rid = str(rule.get("id") or "")
        if rid in plan_visual_ids:
            selected.append(rule)
            continue
        if (rule.get("check") or {}).get("type") == "visual" or "image" in (rule.get("requires") or []):
            selected.append(rule)
            continue
        blob = json.dumps(
            {k: rule.get(k) for k in ("title", "name", "module", "description", "requirement", "source_fields")},
            ensure_ascii=False,
        )
        if _DYNAMIC_VISUAL_HINT_RE.search(blob):
            selected.append(rule)
    return selected if selected else all_rules


def build_visual_prompt(
    page_text: str,
    pages: list[int],
    context_pages: list[int],
    *,
    page_count: int = 0,
    rules_dir: Path | None = None,
) -> str:
    """Build a page-image visual review prompt for the image-capable model."""
    from _rules import load_rules

    ruleset = load_rules(root=rules_dir)
    dynamic = ruleset.selection_mode == "authorized_documents"
    raw_rules = list(ruleset.rules.values())
    visual_rules = _select_dynamic_visual_rules(raw_rules, rules_dir) if dynamic else [
        rule for rule in raw_rules
        if (rule.get("check") or {}).get("type") == "visual" or "image" in (rule.get("requires") or [])
    ]
    if not visual_rules:
        raise ValueError("No visual rules are enabled")
    compact_rules = [_compact_visual_rule_entry(rule) for rule in visual_rules]
    resolved = json.dumps(
        {
            "packs": [{key: pack[key] for key in ("pack", "version", "status")} for pack in ruleset.packs],
            "rules": compact_rules,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    contract = (REFERENCE_DIR / ("dynamic-visual-review.md" if dynamic else "audit-visual-review.md")).read_text(encoding="utf-8")
    return render_prompt_template(
        "visual.md",
        SYSTEM=_system_text(ruleset),
        PAGES=json.dumps(pages),
        CONTEXT_PAGES=json.dumps(context_pages),
        PAGE_COUNT=str(page_count or max(pages or [0])),
        RULES=resolved,
        PAGE_TEXT=page_text,
        VISUAL_CONTRACT=contract,
    )


def build_visual_retry_prompt(base_prompt: str, format_error: str, previous_response: str = "") -> str:
    """Append the reference-backed correction request after a visual format error."""
    retry = render_prompt_template(
        "visual-repair.md", FORMAT_ERROR=format_error, PREVIOUS_RESPONSE=previous_response,
    )
    return f"{base_prompt}\n\n{retry}"


def build_material_image_prompt(images: list[dict[str, Any]]) -> str:
    """Build a source-image transcription prompt without making audit findings."""
    locations = [
        {
            "location": str(item.get("identifier") or f"{item.get('sheet', '')}!{item.get('cell', '')}".strip("!")),
            **{key: item.get(key) for key in ("source_filename", "source_reference_id", "source_document_id", "sheet", "cell", "row", "column", "sha256") if item.get(key)},
        }
        for item in images
    ]
    return render_prompt_template("material-images.md", LOCATIONS=json.dumps(locations, ensure_ascii=False, indent=2))


def _summary_catalog_json(entries: list[dict]) -> str:
    """Render large, uniform evidence catalogs with one ordered header for all rows."""
    standard = json.dumps(entries, ensure_ascii=False, separators=(",", ":"))
    if len(standard) < 16_000 or len(entries) < 2:
        return standard
    columns = entries[0].keys()
    if any(entry.keys() != columns for entry in entries):
        return standard
    table = {"columns": list(columns), "rows": [[entry[key] for key in columns] for entry in entries]}
    return json.dumps(table, ensure_ascii=False, separators=(",", ":"))


def build_summary_prompt(
    report_text: str,
    materials: list[dict],
    page_count: int,
    reviews: list[dict],
    *,
    rules_dir: Path | None = None,
    ruleset: Any = None,
    cross_review: str = "",
    coverage: dict[str, Any] | None = None,
    material_catalog: list[dict] | None = None,
    summary_provenance_catalog: list[dict] | None = None,
    summary_scope_catalog: dict[str, Any] | None = None,
    compact_decision_mode: bool = False,
    pre_resolved_rules: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Build a text-only global review prompt with complete source and project responses."""
    active_rules = ruleset or _load_rules(rules_dir)
    rules, _ = _rule_context(rules_dir, active_rules)
    dynamic = active_rules.selection_mode == "authorized_documents"
    summary_contract = (REFERENCE_DIR / ("dynamic-project-summary.md" if dynamic else "audit-project-summary.md")).read_text(encoding="utf-8")
    materials_contract = (REFERENCE_DIR / "summary-material-evidence.md").read_text(encoding="utf-8")
    if compact_decision_mode:
        template = "（已启用结构化增量裁决快速模式，下游将自动渲染完整报告模板，本阶段只需输出 `summary_decision` JSON 代码块。）"
    else:
        template = (REFERENCE_DIR / ("dynamic-report-template.md" if dynamic else "report-template.md")).read_text(encoding="utf-8")
        if dynamic:
            template = template.replace("{{DYNAMIC_RULE_TABLE}}", _dynamic_rule_table(active_rules))
    text_evidence_contract = (REFERENCE_DIR / "prompts" / "summary-text-evidence.md").read_text(encoding="utf-8")
    runtime_timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    pre_resolved_map = pre_resolved_rules or {}
    pre_resolved_ids = set(pre_resolved_map.keys())
    if compact_decision_mode:
        from audit_summary_render import compact_markdown_for_summary
        review_sections = [
            render_prompt_template(
                "review.md", INDEX=str(index), PROJECT_ID=str(review["project_id"]),
                PROJECT_INDEX=str(review["project_index"]),
                MARKDOWN=compact_markdown_for_summary(review["markdown"], pre_resolved_ids),
            )
            for index, review in enumerate(reviews, start=1)
        ]
        rendered_cross_review = (
            compact_markdown_for_summary(cross_review, pre_resolved_ids)
            if cross_review
            else "（未提供独立跨项目核查结果。）"
        )
    else:
        review_sections = [
            render_prompt_template("review.md", INDEX=str(index), PROJECT_ID=str(review["project_id"]),
                                   PROJECT_INDEX=str(review["project_index"]), MARKDOWN=review["markdown"])
            for index, review in enumerate(reviews, start=1)
        ]
        rendered_cross_review = cross_review or "（未提供独立跨项目核查结果。）"
    accepted_finding_index = [
        {
            "project_id": review["project_id"],
            "project_index": review["project_index"],
            "finding_ids_from_headings": re.findall(
                rf"(?m)^#{{3,6}}\s+.*?\b({FINDING_ID_PATTERN})\b", review["markdown"]
            ),
        }
        for review in reviews
    ]
    if cross_review:
        accepted_finding_index.append({
            "project_id": "跨项目独立核查",
            "project_index": len(reviews) + 1,
            "finding_ids_from_headings": re.findall(
                rf"(?m)^#{{3,6}}\s+.*?\b({FINDING_ID_PATTERN})\b", cross_review
            ),
        })
    rendered = render_prompt_template("summary.md", SYSTEM=_system_text(active_rules), PAGE_COUNT=str(page_count),
        RUNTIME_TIMESTAMP=render_prompt_template("runtime_timestamp.md", TIMESTAMP=runtime_timestamp),
        RULES=rules, RULE_CHECKLIST=_rule_checklist(active_rules), REPORT_TEMPLATE=template,
        REVIEWS="\n\n---\n\n".join(review_sections) if review_sections else render_prompt_template("no-reviews.md"),
        CROSS_REVIEW=rendered_cross_review,
        COVERAGE=json.dumps(coverage or {}, ensure_ascii=False, separators=(", ", ": ")),
        TEXT_EVIDENCE=text_evidence_contract, SUMMARY_CONTRACT=summary_contract,
        MATERIALS_CONTRACT=materials_contract,
        MATERIAL_MANIFEST=json.dumps(
            material_catalog or _current_material_manifest(materials),
            ensure_ascii=False,
            separators=(", ", ": "),
        ),
        FINDING_INDEX=json.dumps(accepted_finding_index, ensure_ascii=False, separators=(", ", ": ")),
        SUMMARY_PROVENANCE_CATALOG=_summary_catalog_json(summary_provenance_catalog or []),
        SUMMARY_SCOPE_CATALOG=json.dumps(
            summary_scope_catalog or {}, ensure_ascii=False, separators=(",", ":"),
        ))
    if compact_decision_mode and pre_resolved_map:
        pre_lines = [
            f"- `{rid}`: {info.get('outcome')}（{str(info.get('reason') or '')[:80]}）"
            for rid, info in pre_resolved_map.items()
        ]
        contested_ids = [rid for rid in getattr(active_rules, "ids", []) if rid not in pre_resolved_ids]
        rendered += (
            "\n\n## 已由本地预汇总的无争议规则（无须在 rule_verdicts 中重复输出，仅发现跨项目新异常时覆盖）\n"
            + "\n".join(pre_lines)
            + f"\n\n**本轮 `rule_verdicts` 必审规则列表（共 {len(contested_ids)} 条）**：`{', '.join(contested_ids) or '无'}`\n"
        )
    return rendered


def _load_rules(rules_dir: Path | None) -> Any:
    from _rules import load_rules
    return load_rules(root=rules_dir)
