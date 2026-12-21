#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orchestrate LLM project identification, project reviews, and global synthesis."""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import inspect
import json
import os
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

from _bg_pool import run_bg_audit
from audit_index import ValidatedIndexArtifact
from audit_project_prompts import (
    build_cross_group_planner_prompt,
    build_cross_group_prompt,
    build_cross_review_prompt,
    build_evidence_continuation_prompt,
    render_prompt_template,
    render_report_template,
    rule_definition_manifest,
)
from audit_summary_provenance import (
    append_prompt_catalog,
    build_inherited_catalog,
    extend_summary_catalog,
    extract_final_finding_dispositions,
    prompt_catalog,
    required_project_scopes,
    summary_evidence_findings,
    summary_evidence_rules,
    summary_validation_notice,
    validate_summary_provenance,
)
from audit_summary_render import (
    build_local_single_project_decision,
    build_local_summary_decision,
    has_summary_decision_block,
    parse_summary_decision,
    pre_aggregate_unanimous_rules,
    render_summary_from_decision,
    render_zero_project_report,
)
from finding_ids import FINDING_ID_PATTERN, _explicit_candidate_mappings, normalize_published_finding_ids
from review_reason import ensure_specific_review_reason, normalize_review_detail_reasons
from rule_tables import clean_cell, find_rule_tables
_ensure_specific_review_reason = ensure_specific_review_reason
normalize_review_reasons = normalize_review_detail_reasons

Submit = Callable[[str], Awaitable[str]]
Progress = Callable[[dict[str, Any]], Awaitable[None]]
CURRENT_AUDIT_STAGE: contextvars.ContextVar[str] = contextvars.ContextVar(
    "audit_report_stage", default="",
)
_CONTRACT_ONLY_REPAIR_HINT = (
    "\n\n[FAST REPAIR OPTION] The Markdown body in your previous response already passed structural validation. "
    "If your audit conclusions did not change, you may return ONLY the single corrected ```audit_contract``` "
    "fenced JSON block without rewriting the Markdown body (or return the complete Markdown + ```audit_contract``` "
    "if any conclusion changed)."
)
_PROVENANCE_ONLY_REPAIR_HINT = (
    "\n\n[FAST REPAIR OPTION] The main Markdown report in your previous response already passed structural validation. "
    "If your final conclusions and findings did not change, you may return ONLY the single corrected "
    "```summary_provenance``` fenced JSON block without rewriting the full report (or return the complete report + "
    "```summary_provenance``` if any conclusion changed)."
)


def _splice_only_fenced_block(raw: str, previous_markdown: str | None, fence_name: str) -> str:
    """Splice a repaired contract/provenance JSON block onto already-validated Markdown.

    Accepts exact ```` ```<fence_name> ```` blocks as well as ```` ```json ```` / plain
    ```` ``` ```` / bare JSON objects (with ``schema_version``) when no Markdown body
    surrounds them, normalizing the output fence to ```` ```<fence_name> ````.
    """
    if not previous_markdown or not isinstance(raw, str):
        return raw
    exact_pattern = re.compile(rf"```{re.escape(fence_name)}\s*\n(.*?)\n```", re.DOTALL)
    matches = list(exact_pattern.finditer(raw))
    if len(matches) == 1 and not exact_pattern.sub("", raw).strip():
        return previous_markdown.rstrip() + "\n\n" + matches[0].group(0)
    generic_pattern = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```", re.DOTALL | re.IGNORECASE)
    g_matches = list(generic_pattern.finditer(raw))
    if len(g_matches) == 1 and not generic_pattern.sub("", raw).strip():
        body = g_matches[0].group(1).strip()
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict) and "schema_version" in parsed:
            return previous_markdown.rstrip() + f"\n\n```{fence_name}\n{body}\n```"
    stripped = raw.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict) and "schema_version" in parsed:
            return previous_markdown.rstrip() + f"\n\n```{fence_name}\n{stripped}\n```"
    return raw


def _merge_repaired_provenance_fence(
    raw: str, previous_raw: str | None, fence_name: str = "summary_provenance",
) -> str:
    """Merge a partial repaired provenance JSON block onto the previous attempt's block.

    On large reports (e.g. 300+ findings), a provenance-repair LLM reply may omit
    already-valid `findings` or `rules` entries due to output truncation or incremental
    repair. Preserving untouched entries from `previous_raw` prevents a single-finding
    repair from wiping out hundreds of valid findings.
    """
    if not previous_raw or not isinstance(raw, str):
        return raw
    pattern = re.compile(rf"```{re.escape(fence_name)}\s*\n(.*?)\n```", re.DOTALL)
    prev_matches = list(pattern.finditer(previous_raw))
    curr_matches = list(pattern.finditer(raw))
    if not prev_matches or not curr_matches:
        return raw
    try:
        prev_obj = json.loads(prev_matches[-1].group(1))
        curr_obj = json.loads(curr_matches[-1].group(1))
    except (json.JSONDecodeError, TypeError, ValueError):
        return raw
    if not isinstance(prev_obj, dict) or not isinstance(curr_obj, dict):
        return raw
    merged = dict(prev_obj)
    for k, v in curr_obj.items():
        if k not in {"rules", "findings"}:
            merged[k] = v
    changed = False
    for list_key, id_key in (("rules", "rule_id"), ("findings", "finding_id")):
        prev_list = prev_obj.get(list_key)
        curr_list = curr_obj.get(list_key)
        if not isinstance(prev_list, list) or not prev_list:
            if isinstance(curr_list, list):
                merged[list_key] = curr_list
            continue
        if not isinstance(curr_list, list) or not curr_list:
            merged[list_key] = prev_list
            changed = True
            continue
        curr_by_id: dict[str, dict[str, Any]] = {}
        curr_extra: list[Any] = []
        for item in curr_list:
            if isinstance(item, dict) and isinstance(item.get(id_key), str) and item[id_key].strip():
                curr_by_id[item[id_key].strip()] = item
            else:
                curr_extra.append(item)
        if len(curr_by_id) < len(prev_list):
            combined: list[Any] = []
            seen_ids: set[str] = set()
            for item in prev_list:
                if isinstance(item, dict) and isinstance(item.get(id_key), str) and item[id_key].strip():
                    ident = item[id_key].strip()
                    seen_ids.add(ident)
                    combined.append(curr_by_id.get(ident, item))
                else:
                    combined.append(item)
            for ident, item in curr_by_id.items():
                if ident not in seen_ids:
                    combined.append(item)
            combined.extend(curr_extra)
            merged[list_key] = combined
            changed = True
        else:
            merged[list_key] = curr_list
    if not changed:
        return raw
    target = curr_matches[-1]
    serialized = json.dumps(merged, ensure_ascii=False, separators=(",", ":"))
    return raw[:target.start()] + f"```{fence_name}\n{serialized}\n```" + raw[target.end():]


def _summary_candidate_score(
    affected_rules: set[str], affected_findings: set[str], errors: list[str],
) -> tuple[int, int]:
    """Lower is better: minimize affected rules+findings, then total error count."""
    return (len(affected_rules) + len(affected_findings), len(errors))


def _build_rule_id_alias_map(expected_rule_ids: Iterable[str] | None) -> dict[str, str]:
    """Build an unambiguous alias lookup (e.g. '22' -> 'R22', 'r22' -> 'R22') for expected rule IDs."""
    if not expected_rule_ids:
        return {}
    canonical = [str(r).strip() for r in expected_rule_ids if isinstance(r, str) and str(r).strip()]
    canonical_set = set(canonical)
    candidates: dict[str, set[str]] = {}
    for rid in canonical:
        candidates.setdefault(rid.casefold(), set()).add(rid)
        m = re.fullmatch(r"[Rr](\d+)", rid)
        if m:
            raw_digits = m.group(1)
            stripped_digits = str(int(raw_digits))
            for alias in (raw_digits, stripped_digits):
                if alias not in canonical_set:
                    candidates.setdefault(alias, set()).add(rid)
    return {
        alias: next(iter(targets))
        for alias, targets in candidates.items()
        if len(targets) == 1 and alias not in canonical_set
    }


def _normalize_contract_json_safe(
    raw: str,
    fence_name: str = "audit_contract",
    *,
    expected_rule_ids: Iterable[str] | None = None,
) -> str:
    """Apply whitelist-only structural type normalization to a fenced JSON contract.

    Never alters semantic verdicts, material statuses, or cited line ranges;
    only normalizes mechanical type typos (such as `evidence: null` on a
    `not_applicable` material or bare numeric `'22'` for expected `'R22'`)
    to avoid unnecessary 200s+ LLM repair roundtrips.
    """
    if not isinstance(raw, str):
        return raw
    pattern = re.compile(rf"(```{re.escape(fence_name)}\s*\n)(.*?)(\n```)", re.DOTALL)
    matches = list(pattern.finditer(raw))
    if len(matches) != 1:
        return raw
    match = matches[0]
    try:
        parsed = json.loads(match.group(2))
    except json.JSONDecodeError:
        return raw
    if not isinstance(parsed, dict):
        return raw
    rule_alias_map = _build_rule_id_alias_map(expected_rule_ids)

    def _canon_rid(val: Any) -> tuple[Any, bool]:
        if not rule_alias_map or not isinstance(val, str):
            return val, False
        s = val.strip()
        mapped = rule_alias_map.get(s) or rule_alias_map.get(s.casefold())
        if mapped and mapped != val:
            return mapped, True
        return val, False

    changed = False
    if fence_name == "audit_contract":
        if parsed.get("facts") is None and "facts" in parsed:
            parsed["facts"] = []
            changed = True
        for item in parsed.get("rules") if isinstance(parsed.get("rules"), list) else []:
            if not isinstance(item, dict):
                continue
            if "rule_id" in item:
                new_rid, did_map = _canon_rid(item.get("rule_id"))
                if did_map:
                    item["rule_id"] = new_rid
                    changed = True
            ev = item.get("evidence")
            if "evidence" not in item or ev in (None, ""):
                item["evidence"] = []
                changed = True
            elif isinstance(ev, dict):
                item["evidence"] = [ev]
                changed = True
        for item in parsed.get("materials") if isinstance(parsed.get("materials"), list) else []:
            if not isinstance(item, dict):
                continue
            ev = item.get("evidence")
            if isinstance(ev, dict):
                item["evidence"] = [ev]
                changed = True
            rids = item.get("rule_ids")
            if isinstance(rids, str) and rids.strip():
                rids = [rids.strip()]
                item["rule_ids"] = rids
                changed = True
            if isinstance(rids, list) and rule_alias_map:
                mapped_rids = []
                for elem in rids:
                    nr, dm = _canon_rid(elem)
                    if dm:
                        changed = True
                    mapped_rids.append(nr)
                item["rule_ids"] = mapped_rids
            if item.get("status") in {"not_applicable", "unreadable", "unavailable", "no_match", "no_matches", "read_failure"}:
                if "evidence" not in item or item.get("evidence") in (None, ""):
                    item["evidence"] = []
                    changed = True
                if "rule_ids" not in item or item.get("rule_ids") in (None, ""):
                    item["rule_ids"] = []
                    changed = True
        for item in parsed.get("facts") if isinstance(parsed.get("facts"), list) else []:
            if not isinstance(item, dict):
                continue
            if isinstance(item.get("evidence"), dict):
                item["evidence"] = [item["evidence"]]
                changed = True
            rids = item.get("rule_ids")
            if isinstance(rids, str) and rids.strip():
                rids = [rids.strip()]
                item["rule_ids"] = rids
                changed = True
            if isinstance(rids, list) and rule_alias_map:
                mapped_rids = []
                for elem in rids:
                    nr, dm = _canon_rid(elem)
                    if dm:
                        changed = True
                    mapped_rids.append(nr)
                item["rule_ids"] = mapped_rids
    elif fence_name == "summary_provenance":
        for section, status_key, optional_values in (
            ("rules", "outcome", {"待复核", "不适用", "REVIEW", "NA", "review", "na"}),
            ("findings", "disposition", {"待复核", "撤回", "review", "withdrawn"}),
        ):
            for item in parsed.get(section) if isinstance(parsed.get(section), list) else []:
                if not isinstance(item, dict):
                    continue
                if "rule_id" in item:
                    new_rid, did_map = _canon_rid(item.get("rule_id"))
                    if did_map:
                        item["rule_id"] = new_rid
                        changed = True
                eids = item.get("evidence_ids")
                if isinstance(eids, str) and eids.strip():
                    item["evidence_ids"] = [eids.strip()]
                    changed = True
                elif item.get(status_key) in optional_values and eids in (None, ""):
                    item["evidence_ids"] = []
                    changed = True
    if not changed:
        return raw
    replaced = match.group(1) + json.dumps(parsed, ensure_ascii=False, separators=(",", ":")) + match.group(3)
    return raw[:match.start()] + replaced + raw[match.end():]


def _autofill_pass_rule_report_evidence(
    raw: str,
    rule_results: dict[str, Any],
    stage_evidence: Any,
    *,
    rule_responses: dict[str, dict[str, Any]] | None = None,
    ruleset: Any = None,
    expected_rule_ids: Iterable[str] | None = None,
) -> str:
    """Bind an already-exposed REPORT span to clean PASS/NA rules when the LLM omits REPORT line numbers or NA/PASS boilerplate rows.

    Never alters FAIL/REVIEW rules, external-material-dependent PASS rules, external material (`Mxx`) citations, or cross-project facts.
    """
    if not isinstance(raw, str) or not isinstance(rule_results, dict):
        return raw
    pattern = re.compile(r"(```audit_contract\s*\n)(.*?)(\n```)", re.DOTALL)
    matches = list(pattern.finditer(raw))
    if len(matches) != 1:
        return raw
    match = matches[0]
    try:
        parsed = json.loads(match.group(2))
    except json.JSONDecodeError:
        return raw
    if not isinstance(parsed, dict) or not isinstance(parsed.get("rules"), list):
        return raw

    exposed_ranges = (stage_evidence.catalog() or {}).get("exposed_ranges") or []
    report_ranges = [
        (int(item["line_start"]), int(item["line_end"]))
        for item in exposed_ranges
        if isinstance(item, dict)
        and item.get("reference_id") == "REPORT"
        and type(item.get("line_start")) is int
        and type(item.get("line_end")) is int
        and 1 <= item["line_start"] <= item["line_end"]
    ]
    default_citation: dict[str, Any] | None = None
    if report_ranges:
        first_start, first_end = min(report_ranges, key=lambda pair: pair[0])
        default_citation = {
            "reference_id": "REPORT",
            "line_start": first_start,
            "line_end": min(first_end, first_start + 15),
        }

    def _is_exposed_report_span(start: Any, end: Any) -> bool:
        if type(start) is not int or type(end) is not int or start < 1 or end < start:
            return False
        cursor = start
        for r_start, r_end in sorted(report_ranges):
            if r_end < cursor:
                continue
            if r_start > cursor:
                return False
            cursor = max(cursor, r_end + 1)
            if cursor > end:
                return True
        return False

    rules_meta = getattr(ruleset, "rules", None)
    if not isinstance(rules_meta, dict):
        rules_meta = {}

    def _requires_external_material(rule_id: str) -> bool:
        meta = rules_meta.get(rule_id)
        if not isinstance(meta, dict):
            return False
        raw_req = meta.get("requires") or []
        req_set = {raw_req} if isinstance(raw_req, str) else set(raw_req)
        return bool(req_set & {"standard", "ledger", "materials"})

    changed = False
    present_rids: set[str] = set()
    for item in parsed["rules"]:
        if not isinstance(item, dict):
            continue
        rid = item.get("rule_id")
        if not isinstance(rid, str):
            continue
        present_rids.add(rid)
        outcome = _normalized_rule_outcome(rule_results.get(rid))
        if outcome == "PASS" and default_citation is not None and not _requires_external_material(rid):
            ev = item.get("evidence")
            if not isinstance(ev, list) or not ev:
                item["evidence"] = [default_citation]
                changed = True
            elif all(isinstance(c, dict) and c.get("reference_id") == "REPORT" for c in ev):
                if any(not _is_exposed_report_span(c.get("line_start"), c.get("line_end")) for c in ev):
                    item["evidence"] = [default_citation]
                    changed = True
            if not str(item.get("reason") or "").strip():
                basis = str(((rule_responses or {}).get(rid) or {}).get("basis") or "").strip()
                item["reason"] = (basis or "已核对提交报告原文")[:160]
                changed = True

    if isinstance(rule_responses, dict) and expected_rule_ids:
        for rid in expected_rule_ids:
            if not isinstance(rid, str) or rid in present_rids:
                continue
            resp = rule_responses.get(rid)
            if not isinstance(resp, dict) or resp.get("status") != "responded":
                continue
            outcome = _normalized_rule_outcome(resp.get("result"))
            basis = str(resp.get("basis") or "").strip()
            if not basis:
                continue
            if outcome in {"NA", "REVIEW"}:
                parsed["rules"].append({"rule_id": rid, "evidence": [], "reason": basis[:160]})
                present_rids.add(rid)
                changed = True
            elif outcome == "PASS" and default_citation is not None and not _requires_external_material(rid):
                parsed["rules"].append({"rule_id": rid, "evidence": [default_citation], "reason": basis[:160]})
                present_rids.add(rid)
                changed = True

    if isinstance(parsed.get("materials"), list):
        cited_mids: set[str] = set()
        for section_key in ("rules", "facts"):
            for entry in parsed.get(section_key) if isinstance(parsed.get(section_key), list) else []:
                if not isinstance(entry, dict):
                    continue
                for cit in entry.get("evidence") if isinstance(entry.get("evidence"), list) else []:
                    if isinstance(cit, dict) and isinstance(cit.get("reference_id"), str):
                        cited_mids.add(cit["reference_id"])
        for m_item in parsed["materials"]:
            if not isinstance(m_item, dict):
                continue
            mid = m_item.get("reference_id")
            rids = m_item.get("rule_ids")
            ev_list = m_item.get("evidence")
            if (
                isinstance(mid, str)
                and m_item.get("status") == "used"
                and not (isinstance(rids, list) and rids)
                and mid not in cited_mids
                and not (isinstance(ev_list, list) and ev_list)
            ):
                m_item["status"] = "not_applicable"
                m_item["rule_ids"] = []
                m_item["evidence"] = []
                if not str(m_item.get("reason") or "").strip():
                    m_item["reason"] = "本阶段未引用该资料作为规则或事实证据"
                changed = True

    if not changed:
        return raw
    replaced = match.group(1) + json.dumps(parsed, ensure_ascii=False, separators=(",", ":")) + match.group(3)
    return raw[:match.start()] + replaced + raw[match.end():]


def _build_incremental_json_repair_prompt(
    fence_name: str,
    errors: list[str] | str,
    previous_raw: str,
    exposure_payload: Any,
) -> str | None:
    """Build a compact JSON-only repair prompt that never invites full Markdown rewrites."""
    pattern = re.compile(rf"```{re.escape(fence_name)}\s*\n(.*?)\n```", re.DOTALL)
    matches = list(pattern.finditer(str(previous_raw or "")))
    if len(matches) != 1:
        return None
    err_text = "\n".join(f"- {e}" for e in errors) if isinstance(errors, list) else str(errors)
    if fence_name == "summary_provenance":
        from audit_project_prompts import _summary_catalog_json
        from rule_tables import split_cells
        finding_ids = set(re.findall(rf"finding:({FINDING_ID_PATTERN}):", err_text))
        rows = [line for line in previous_raw[:matches[0].start()].splitlines()
                if line.lstrip().startswith("|") and (cells := split_cells(line))
                and cells[0].strip("`* ") in finding_ids]
        if rows:
            err_text += "\n\nMatch the rule and disposition to these accepted main-report rows:\n" + "\n".join(rows)
        exposure_json = _summary_catalog_json(exposure_payload)
    else:
        from audit_project_prompts import _exposure_map_text
        exposure_json = _exposure_map_text(exposure_payload) if isinstance(exposure_payload, dict) else json.dumps(exposure_payload, ensure_ascii=False, separators=(",", ":"))
    return render_prompt_template(
        "contract-json-repair.md",
        FENCE_NAME=fence_name,
        ERRORS=err_text,
        PREVIOUS_JSON=matches[0].group(1).strip(),
        EXPOSURE_MAP=exposure_json,
    )
PAGE_MARKER = re.compile(r"(?m)^## Page (\d+)\s*$")
FINDING = re.compile(rf"(?m)^###\s+({FINDING_ID_PATTERN})\b.*$")
FINDING_HEADING = re.compile(rf"(?m)^(#{{1,6}})[ \t]+(?=.*\b{FINDING_ID_PATTERN}\b).*$")
FINDING_METADATA_LABEL = re.compile(
    r"\*\*(页码|规则号|等级|位置|原文上下文|影响|整改建议|关联问题)\*\*[：:]"
)
SECTIONS = ("核查依据", "数值核查", "设备台账", "项目问题")
DYNAMIC_SECTIONS = ("核查依据", "规则核查", "项目问题")


def _parse_json_object(raw: str, label: str) -> dict[str, Any]:
    text = raw.strip()
    fence = chr(96) * 3
    if text.startswith(fence):
        text = re.sub(r"^" + re.escape(fence) + r"(?:json)?\s*|\s*" + re.escape(fence) + r"$", "", text, flags=re.I).strip()
    try:
        result = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label} is not valid JSON: {exc.msg}") from exc
    if not isinstance(result, dict):
        raise ValueError(f"{label} must be a JSON object")
    return result


def _parse_evidence_requests(raw: str) -> list[dict[str, Any]] | None:
    """Return requested locators when the model emits the evidence protocol JSON."""
    try:
        value = _parse_json_object(raw, "evidence request")
    except ValueError:
        if re.match(r'^\s*(?:```(?i:json)?\s*)?\{\s*"evidence_requests"\s*:', raw):
            raise
        return None
    if "evidence_requests" not in value:
        return None
    requests = value["evidence_requests"]
    if not isinstance(requests, list) or not requests:
        raise ValueError("Evidence request response must contain a non-empty evidence_requests array")
    for index, request in enumerate(requests, 1):
        if (not isinstance(request, dict) or not isinstance(request.get("reference_id"), str)
                or not request["reference_id"].strip()):
            raise ValueError(f"Evidence request {index} must identify a reference_id")
        if request.get("operation") not in ("search", "read"):
            raise ValueError(f"Evidence request {index} operation must be search or read")
    return requests


def _compressed_integer_ranges(values: list[int]) -> list[list[int]]:
    """Compact sorted page/line numbers without dropping any value."""
    ordered = sorted(set(values))
    ranges: list[list[int]] = []
    for value in ordered:
        if ranges and value == ranges[-1][1] + 1:
            ranges[-1][1] = value
        else:
            ranges.append([value, value])
    return ranges


def _prefix_index_workflow_paths(index_record: dict[str, Any]) -> dict[str, Any]:
    """Map index-stage-relative response paths to workflow-root-relative paths."""
    result = json.loads(json.dumps(index_record, ensure_ascii=False))

    def prefix(record: dict[str, Any], key: str) -> None:
        value = record.get(key)
        if isinstance(value, str) and value and not value.replace("\\", "/").startswith("index/"):
            record[key] = "index/" + value.replace("\\", "/")

    for attempt in result.get("attempts", []) if isinstance(result.get("attempts"), list) else []:
        if isinstance(attempt, dict):
            prefix(attempt, "response_file")
    for chunk in result.get("chunks", []) if isinstance(result.get("chunks"), list) else []:
        if not isinstance(chunk, dict):
            continue
        prefix(chunk, "completed_response_file")
        for attempt in chunk.get("attempts", []) if isinstance(chunk.get("attempts"), list) else []:
            if isinstance(attempt, dict):
                prefix(attempt, "response_file")
    for attempt in result.get("merge_attempts", []) if isinstance(result.get("merge_attempts"), list) else []:
        if isinstance(attempt, dict):
            prefix(attempt, "response_file")
    prefix(result, "merge_response_file")
    return result


def _project_request_matches(request: dict[str, Any], project_id: str) -> bool:
    """Match an explicit project scope without prefix-colliding IDs such as A and A:B."""
    explicit_project_id = request.get("project_id")
    if isinstance(explicit_project_id, str):
        return explicit_project_id == project_id
    base_stage = f"project-review:{project_id}"
    scope_id = request.get("scope_id")
    if isinstance(scope_id, str):
        return scope_id == base_stage or scope_id.startswith(base_stage + ":")
    stage = request.get("stage")
    return isinstance(stage, str) and (stage == base_stage or stage.startswith(base_stage + ":"))


def _coverage_ledger(page_count: int, projects: list[dict[str, Any]], ruleset: Any,
                     evidence_snapshot: dict[str, Any], cross_review: str = "",
                     requests: list[dict[str, Any]] | None = None,
                     cross_review_record: dict[str, Any] | None = None,
                     stage_provenance: dict[str, Any] | None = None) -> dict[str, Any]:
    """Record planned, submitted, returned, and validated work from execution records."""
    requests = requests or []
    def request_pages(request: dict[str, Any]) -> set[int]:
        source_pages = request.get("source_pages") or []
        return {page for page in source_pages if type(page) is int and 1 <= page <= page_count}

    def covers_page(request: dict[str, Any], page: int) -> bool:
        return page in request_pages(request)
    page_owners: dict[int, list[str]] = {}
    for project in projects:
        for page in range(int(project["page_start"]), int(project["page_end"]) + 1):
            page_owners.setdefault(page, []).append(str(project["id"]))
    project_rules = {}
    for project in projects:
        responses = project.get("rule_responses", {})
        project_rules[str(project["id"])] = {
            rule_id: responses.get(rule_id, {"status": "missing", "result": "待复核"})
            for rule_id in ruleset.ids
        }
    cross_responses = (cross_review_record or {}).get("rule_responses", {})
    cross_requests = [request for request in requests
                      if request.get("stage") == "cross-review"
                      or (isinstance(request.get("stage"), str)
                          and re.match(r"^cross-group-\d{3,}(?::|$)", request["stage"]))]
    project_ranges = {str(project["id"]): range(int(project["page_start"]),
                                                   int(project["page_end"]) + 1)
                      for project in projects}
    group_records = (cross_review_record or {}).get("groups", [])
    project_ids = list(project_ranges)
    project_requests_by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    project_requests_by_page: dict[int, list[dict[str, Any]]] = defaultdict(list)
    project_id_by_request: dict[int, str] = {}
    cross_requests_by_page: dict[int, list[dict[str, Any]]] = defaultdict(list)
    cross_requests_by_scope: dict[str, list[dict[str, Any]]] = defaultdict(list)
    cross_request_objects = {id(request) for request in cross_requests}
    for request in requests:
        stage = request.get("stage")
        if isinstance(stage, str) and stage.startswith("project-review:"):
            project_id = request.get("project_id")
            if not isinstance(project_id, str):
                project_id = next((candidate for candidate in project_ids
                                   if _project_request_matches(request, candidate)), None)
            if project_id in project_ranges:
                project_requests_by_id[project_id].append(request)
                project_id_by_request[id(request)] = project_id
                scope_id = request.get("scope_id")
                actual_pages = request_pages(request)
                for page in actual_pages:
                    if type(page) is int and 1 <= page <= page_count:
                        project_requests_by_page[page].append(request)
        elif id(request) in cross_request_objects:
            scope_id = request.get("scope_id")
            if isinstance(scope_id, str):
                cross_requests_by_scope[scope_id].append(request)
            actual_pages = request_pages(request)
            for page in actual_pages:
                if type(page) is int and 1 <= page <= page_count:
                    cross_requests_by_page[page].append(request)

    group_records_by_page: dict[int, list[dict[str, Any]]] = defaultdict(list)
    group_submitted_pages: dict[str, set[int]] = defaultdict(set)
    group_requests_by_scope: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in group_records:
        if not isinstance(record, dict):
            continue
        stage_id = record.get("stage_id")
        if isinstance(stage_id, str):
            group_requests_by_scope[stage_id] = cross_requests_by_scope.get(stage_id, [])
        group = record.get("group", {})
        planned_pages = set(group.get("unassigned_pages", []))
        for project_id in group.get("project_ids", []):
            planned_pages.update(project_ranges.get(str(project_id), ()))
        submitted_pages = set()
        for request in group_requests_by_scope.get(stage_id, []):
            scope_id = request.get("scope_id")
            submitted_pages.update(request_pages(request))
        planned_pages.update(submitted_pages)
        for page in planned_pages:
            if type(page) is int and 1 <= page <= page_count:
                group_records_by_page[page].append(record)
        group_submitted_pages[stage_id] = submitted_pages

    pages = []
    for page in range(1, page_count + 1):
        project_requests = project_requests_by_page.get(page, [])
        page_project_ids = list(dict.fromkeys(
            project_id_by_request[id(request)] for request in project_requests
        ))
        page_cross_requests = cross_requests_by_page.get(page, [])
        page_groups = group_records_by_page.get(page, [])
        page_group_statuses = [group.get("status") for group in page_groups]
        validated_group_ids = [group.get("group", {}).get("id") for group in page_groups
                               if group.get("status") == "complete"
                               and page in group_submitted_pages.get(group.get("stage_id"), set())]
        failed_group_ids = [group.get("group", {}).get("id") for group in page_groups
                            if group.get("status") != "complete"
                            or page not in group_submitted_pages.get(group.get("stage_id"), set())]
        cross_status = "not_submitted"
        if page_cross_requests:
            statuses = {request.get("status") for request in page_cross_requests}
            cross_status = ("response_received" if "received" in statuses else
                            "failed" if "failed" in statuses else
                            "cancelled" if "cancelled" in statuses else "submitted")
        elif page_groups:
            cross_status = "planned_not_submitted"
        pages.append({
            "page": page,
            "owner": page_owners.get(page) or ["global"],
            "planned_for_project": page_owners.get(page, []),
            "project_requests": [{"sequence": request.get("sequence"),
                                  "stage": request.get("stage"), "status": request.get("status")}
                                 for request in project_requests],
            "submitted_to_project": list(dict.fromkeys(page_project_ids)),
            "submitted_to_cross": bool(page_cross_requests),
            "cross_requests": [{"sequence": request.get("sequence"),
                                "stage": request.get("stage"), "status": request.get("status")}
                               for request in page_cross_requests],
            "cross_review": {
                "status": cross_status,
                "validated": bool(page_group_statuses) and all(
                    group.get("status") == "complete"
                    and page in group_submitted_pages.get(group.get("stage_id"), set())
                    for group in page_groups
                ),
                "needs_review": any(status == "needs_review" for status in page_group_statuses),
                "validated_group_ids": validated_group_ids,
                "failed_group_ids": failed_group_ids,
            },
        })
    return {
        "page_count": page_count,
        "pages": pages,
        "projects": project_rules,
        "cross_rules": {
            rule_id: cross_responses.get(rule_id, {"status": "missing", "result": "待复核"})
            for rule_id in ruleset.ids
        },
        "rule_ids": list(ruleset.ids),
        "evidence_retrieval": evidence_snapshot,
        "requests": [{key: request.get(key) for key in (
            "sequence", "stage", "scope_id", "project_id", "status", "source_pages",
            "source_materials", "error_type", "error_code",
        ) if key in request} for request in requests],
        "unavailable_project_scopes": [project["failure_scope"] for project in projects
                                       if isinstance(project.get("failure_scope"), dict)],
        "project_stages": {str(project["id"]): {
            "status": project.get("status", "pending"),
            "planned_pages": [project.get("page_start"), project.get("page_end")],
            "request_sequences": [request.get("sequence") for request in
                                  project_requests_by_id.get(str(project["id"]), [])],
            "rule_responses": project.get("rule_responses", {}),
            "request_statuses": [request.get("status") for request in
                                 project_requests_by_id.get(str(project["id"]), [])],
            "returned": any(request.get("status") == "received" for request in
                            project_requests_by_id.get(str(project["id"]), [])),
            "failure_kind": project.get("failure_kind"),
            "validated": (project.get("status") == "complete"
                          and not project.get("provenance", {}).get("contract_errors")),
            "contract_validated": (project.get("status") == "complete"
                                   and not project.get("provenance", {}).get("contract_errors")),
            "error_type": project.get("error_type"),
        } for project in projects},
        "cross_groups": [{"group_id": group.get("group", {}).get("id"),
                          "status": group.get("status"),
            "request_sequences": [request.get("sequence") for request in group_requests_by_scope.get(
                group.get("stage_id"), [],
            )]}
                         for group in (cross_review_record or {}).get("groups", [])],
    }


def _project_failure_scope(project: dict[str, Any], record: dict[str, Any],
                           ruleset: Any, requests: list[dict[str, Any]]) -> dict[str, Any]:
    """Describe the exact project scope that did not produce a validated result."""
    project_id = str(project["id"])
    stage = f"project-review:{project_id}"
    return {
        "project_id": project_id,
        "scope_id": f"project:{project_id}",
        "title": str(project.get("title", "")),
        "page_ranges": [[int(project["page_start"]), int(project["page_end"])]],
        "rule_ids": list(ruleset.ids),
        "material_ids": list(record.get("source_materials", [])),
        "request_sequences": [request.get("sequence") for request in requests
                              if _project_request_matches(request, project_id)],
        "status": record.get("status", "failed"),
        "error_type": record.get("error_type"),
        "error_code": record.get("error_code"),
        "reason": record.get("failure_reason", "本项目审核执行未完成，未取得有效结果"),
    }


def _project_failure_reason(failure_kind: str, project_id: str,
                           requests: list[dict[str, Any]]) -> str:
    """Return safe user-facing failure detail without exposing raw provider errors."""
    if failure_kind == "invalid_return":
        return "模型响应未满足报告格式或结构要求"
    if failure_kind == "cancelled":
        return "本项目审核已取消，未取得有效结果"
    error_codes = [request.get("error_code") for request in requests
                   if request.get("project_id") == project_id and request.get("error_code")]
    if "text_model_empty" in error_codes:
        return "模型返回空内容，未能完成本项目审核"
    if "text_model_incomplete" in error_codes:
        return "模型响应未完成，未能完成本项目审核"
    return "模型调用未完成，未返回具体原因"


def _extract_rule_responses(markdown: str, ruleset: Any,
                            warnings: list[str] | None = None,
                            full_report: bool | None = None) -> dict[str, dict[str, str]]:
    """Capture model-returned dynamic rule rows without interpreting verdicts."""
    active_ids = set(ruleset.rules)
    full_tables = find_rule_tables(markdown, active_ids, full_report=True)
    if full_report is True:
        tables = full_tables
    elif full_report is False:
        tables = find_rule_tables(markdown, active_ids)
    else:
        tables = full_tables or find_rule_tables(markdown, active_ids)
    responses: dict[str, dict[str, str]] = {}
    for table in tables:
        for row in table.rows:
            cells = [clean_cell(cell) for cell in row.cells]
            rule_id = clean_cell(cells[table.columns["rule_id"]])
            if rule_id in active_ids:
                if rule_id in responses:
                    responses[rule_id] = {
                        "status": "malformed", "result": "待复核",
                        "basis": (Path(__file__).resolve().parent.parent / "references" / "prompts"
                                  / "coverage-duplicate.md").read_text(encoding="utf-8").strip(),
                    }
                    continue
                if len(cells) != len(table.headers):
                    responses[rule_id] = {
                        "status": "malformed", "result": "待复核",
                        "basis": "规则行列数与表头不一致，无法可靠读取结果",
                    }
                    continue
                warning = any(value.startswith(f"project_rule_{kind}:{rule_id}:")
                              or value == f"project_rule_{kind}:{rule_id}"
                              for kind in ("missing", "malformed") for value in (warnings or []))
                result_index = table.columns["result"]
                basis_index = table.columns["basis"]
                raw_result = cells[result_index].strip("`*_ ") if result_index < len(cells) else ""
                result_match = re.fullmatch(
                    r"(不通过|通过|不适用|待复核|证据不足|N/?A)(?:[（(][^（）()]*[）)])?",
                    raw_result, re.IGNORECASE,
                )
                result = result_match.group(1) if result_match else raw_result
                if result.upper() in {"NA", "N/A"}:
                    result = "不适用"
                basis = cells[basis_index] if basis_index < len(cells) else ""
                responses[rule_id] = {
                    "status": ("missing_or_malformed" if warning else
                               "responded" if result_match else "malformed"),
                    "result": result, "basis": basis,
                }
    return responses


def _compact_evidence_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Compress contiguous retrieval indexes to ranges without losing coverage."""
    result = {key: value for key, value in snapshot.items() if key != "sources"}
    result["sources"] = []
    for source in snapshot.get("sources", []):
        item = {key: value for key, value in source.items() if key not in {
            "retrieved_lines", "unread_lines", "retrieved_pages", "unread_pages",
            "partially_retrieved_pages",
        }}
        item["range_encoding"] = "inclusive_start_end"
        for key in ("retrieved_lines", "unread_lines", "retrieved_pages", "unread_pages",
                    "partially_retrieved_pages"):
            item[key.replace("_lines", "_line_ranges").replace("_pages", "_page_ranges")] = (
                _compressed_integer_ranges(source.get(key, []))
            )
        result["sources"].append(item)
    return result


def _compact_location_for_prompt(loc: Any) -> Any:
    if not isinstance(loc, dict):
        return loc
    out = {k: v for k, v in loc.items() if k not in {"columns", "source_position"}}
    positions = loc.get("source_position")
    if isinstance(positions, list) and positions:
        slim_pos = []
        seen: set[str] = set()
        for p in positions:
            if not isinstance(p, dict):
                continue
            cp = {k: p[k] for k in ("page", "sheet", "table", "row", "cell_range", "document") if k in p}
            sig = json.dumps(cp, ensure_ascii=False, sort_keys=True)
            if cp and sig not in seen:
                seen.add(sig)
                slim_pos.append(cp)
        if len(slim_pos) > 2:
            sheets = {p.get("sheet") for p in slim_pos if p.get("sheet")}
            pages = {p.get("page") for p in slim_pos if p.get("page") is not None}
            if len(sheets) == 1 or len(pages) == 1:
                slim_pos = [slim_pos[0], slim_pos[-1]]
        if slim_pos:
            out["source_position"] = slim_pos
    return out


def _model_evidence(responses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep retrieved evidence and compact source locators while removing workflow bookkeeping."""
    allowed = {"reference_id", "operation", "content", "locations", "matched_locations",
               "content_sha256", "status", "error", "request", "context_status", "contexts",
               "context_unavailable_sheets"}
    compacted: list[dict[str, Any]] = []
    for item in responses:
        entry = {key: value for key, value in item.items() if key in allowed}
        if isinstance(entry.get("locations"), list):
            entry["locations"] = [_compact_location_for_prompt(loc) for loc in entry["locations"]]
        if isinstance(entry.get("matched_locations"), list):
            entry["matched_locations"] = [_compact_location_for_prompt(loc) for loc in entry["matched_locations"]]
        compacted.append(entry)
    return compacted


def _force_missing_cross_rules_pending(markdown: str, missing_rule_ids: set[str]) -> str:
    """Keep rules with no independent cross-review response from being reported as passed."""
    if not missing_rule_ids:
        return markdown
    notice = (Path(__file__).resolve().parent.parent / "references" / "prompts"
              / "cross-coverage-missing.md").read_text(encoding="utf-8").strip()
    replacements: list[tuple[int, int, str]] = []
    for table in find_rule_tables(markdown, missing_rule_ids, full_report=True):
        id_index = table.columns["rule_id"]
        result_index = table.columns["result"]
        basis_index = table.columns["basis"]
        for row in table.rows:
            cells = list(row.cells)
            rule_id = cells[id_index].strip("`*_ ")
            if rule_id not in missing_rule_ids or result_index >= len(cells) or cells[result_index] == "不通过":
                continue
            cells[result_index] = "待复核"
            if basis_index < len(cells) and notice not in cells[basis_index]:
                cells[basis_index] = (cells[basis_index].rstrip("；。") + "；" + notice).strip("；")
            replacements.append((row.start, row.end, "| " + " | ".join(cells) + " |"))
    for start, end, replacement in reversed(replacements):
        markdown = markdown[:start] + replacement + markdown[end:]
    return markdown


def _load_builders() -> tuple[Callable, Callable, Callable]:
    """Load prompt builders kept in their separately owned module."""
    from audit_project_prompts import build_index_prompt, build_project_prompt, build_summary_prompt
    return build_index_prompt, build_project_prompt, build_summary_prompt


def _load_chunk_index_builders() -> tuple[Callable, Callable]:
    """Load bounded directory scan and merge prompt builders."""
    from audit_project_prompts import build_index_chunk_prompt, build_index_merge_prompt
    return build_index_chunk_prompt, build_index_merge_prompt


def _save_json(path: Path, value: Any) -> None:
    """Atomically persist JSON-safe technical state."""
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    temp.replace(path)


def _save_stage_evidence(output_dir: Path, stage_evidence: Any,
                         manifest: dict[str, Any],
                         rule_definitions: dict[str, Any] | None = None) -> str:
    """Persist one stage's exposure and resolution ledger and update the manifest."""
    snapshot = stage_evidence.snapshot()
    if rule_definitions is not None:
        snapshot["rule_definitions"] = rule_definitions
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", stage_evidence.stage_id).strip("-")
    path = output_dir / "stage-evidence" / f"{slug}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    _save_json(path, snapshot)
    relative = str(path.relative_to(output_dir))
    stage_ledger = manifest.setdefault("stage_provenance", {}).setdefault(stage_evidence.stage_id, {})
    stage_ledger.update({"evidence_file": relative, "snapshot": snapshot})
    if rule_definitions is not None:
        stage_ledger["rule_definitions"] = rule_definitions
    return relative


def _record_related_upstream_failures(
    stage_evidence: Any, manifest: dict[str, Any], project_ids: set[str],
) -> list[str]:
    """Carry only real failure/no-match traces from projects represented in one group."""
    failures: list[str] = []
    stages = manifest.get("stage_provenance", {})
    for project_id in sorted(project_ids):
        source_stage = f"project-review:{project_id}"
        snapshot = stages.get(source_stage, {}).get("snapshot", {})
        resolutions = snapshot.get("resolutions", []) if isinstance(snapshot, dict) else []
        for response in resolutions:
            if not isinstance(response, dict) or response.get("status") not in {
                "no_match", "error", "unreadable",
            }:
                continue
            try:
                stage_evidence.record_upstream_resolution(source_stage, response)
            except ValueError as exc:
                failures.append(f"{source_stage}: {exc}")
    return failures


def _contract_coverage_summary(
    provenance: dict[str, Any],
    evidence: dict[str, Any],
    *,
    include_facts: bool = True,
    include_materials: bool = True,
) -> dict[str, Any]:
    """Keep only contract status and compact evidence accounting for summary input."""
    snapshot = evidence.get("snapshot", {})
    resolutions = snapshot.get("resolutions", [])
    status_counts: dict[str, int] = {}
    for item in resolutions:
        status = str(item.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
    summary = {
        "status": provenance.get("status", "missing"),
        "contract_file": provenance.get("contract_file"),
        "affected_rule_ids": provenance.get("affected_rule_ids", []),
        "affected_finding_ids": provenance.get("affected_finding_ids", []),
        "pending_reason": _contract_pending_reason(provenance.get("contract_errors", []))
        if provenance.get("contract_errors") else None,
        "exposed_range_count": len(snapshot.get("exposed_ranges", [])),
        "resolution_status_counts": status_counts,
    }
    if include_materials:
        summary["material_dispositions"] = provenance.get("material_dispositions", [])
    if include_facts:
        summary["facts"] = provenance.get("facts", [])
    return summary


def _contract_indices(contract: dict[str, Any] | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep model material dispositions and fact source references for later stages."""
    if not isinstance(contract, dict):
        return [], []
    materials = [
        {key: item[key] for key in ("reference_id", "status", "rule_ids", "reason") if key in item}
        for item in contract.get("materials", []) if isinstance(item, dict)
    ] if isinstance(contract.get("materials"), list) else []
    facts = []
    for item in contract.get("facts", []) if isinstance(contract.get("facts"), list) else []:
        if not isinstance(item, dict):
            continue
        evidence = item.get("evidence")
        if not isinstance(evidence, list):
            evidence = []
        facts.append({
            key: item[key] for key in ("id", "rule_ids", "group_key", "value") if key in item
        } | {"evidence": [
            {key: citation[key] for key in ("reference_id", "line_start", "line_end") if key in citation}
            for citation in evidence if isinstance(citation, dict)
        ]})
    return materials, facts


def _summary_coverage(coverage: dict[str, Any], records: list[dict[str, Any]],
                      cross_review: dict[str, Any], cross_markdown: str = "") -> dict[str, Any]:
    """Build a compact summary prompt view while full provenance remains persisted."""
    raw_pages = coverage.get("pages") if isinstance(coverage.get("pages"), list) else []
    covered_pages = [
        int(item["page"]) for item in raw_pages
        if isinstance(item, dict) and isinstance(item.get("page"), int)
        and (item.get("submitted_to_project") or item.get("submitted_to_cross"))
    ]
    uncovered_pages = [
        int(item["page"]) for item in raw_pages
        if isinstance(item, dict) and isinstance(item.get("page"), int)
        and not (item.get("submitted_to_project") or item.get("submitted_to_cross"))
    ]
    failed_request_pages = [
        int(item["page"]) for item in raw_pages
        if isinstance(item, dict) and isinstance(item.get("page"), int)
        and any(
            isinstance(req, dict) and req.get("status") not in {"received", "complete"}
            for req in [*(item.get("project_requests") or []), *(item.get("cross_requests") or [])]
        )
    ]
    compact_projects = []
    for record in records:
        rule_responses = record.get("rule_responses") if isinstance(record.get("rule_responses"), dict) else {}
        non_ok_rules = {
            rule_id: {"status": resp.get("status"), "result": resp.get("result")}
            for rule_id, resp in rule_responses.items()
            if isinstance(resp, dict)
            and (resp.get("status") != "responded" or resp.get("result") in {"待复核", "不通过"})
        }
        compact_projects.append({
            "id": str(record.get("id") or ""),
            "status": record.get("status"),
            "page_start": record.get("page_start"),
            "page_end": record.get("page_end"),
            "issue_ids": record.get("issue_ids", []),
            "rule_warnings": record.get("rule_warnings", []),
            "flagged_or_pending_rules": non_ok_rules,
        })
    raw_cross_rules = coverage.get("cross_rules") if isinstance(coverage.get("cross_rules"), dict) else {}
    flagged_cross_rules = {
        rule_id: {
            "status": item.get("status"),
            "result": item.get("result"),
            **({"basis": item.get("basis")} if item.get("status") != "responded" or item.get("result") == "待复核" else {}),
        }
        for rule_id, item in raw_cross_rules.items()
        if isinstance(item, dict)
        and (item.get("status") != "responded" or item.get("result") in {"待复核", "不通过"})
    }
    cross_rows = set(cross_markdown.partition("\n### 分组核查结果")[0].splitlines())
    for rule_id, row in flagged_cross_rules.items():
        basis = row.get("basis")
        if isinstance(basis, str) and len(basis) > 32 and f"| {rule_id} | {row['result']} | {basis} |" in cross_rows:
            del row["basis"]
            row["basis_ref"] = f"跨项目覆盖/{rule_id}"
    raw_plan = coverage.get("cross_group_plan") if isinstance(coverage.get("cross_group_plan"), dict) else {}
    compact_plan = {
        key: raw_plan[key]
        for key in (
            "status", "group_count", "fact_count", "unresolved_fact_count",
            "unresolved_facts", "unassigned_page_count",
            "unavailable_project_scopes", "unavailable_project_acknowledgements",
        )
        if key in raw_plan
    }
    raw_index = coverage.get("index") if isinstance(coverage.get("index"), dict) else {}
    compact_index = {
        key: raw_index[key] for key in ("status", "error_type", "error_code", "reason")
        if key in raw_index
    }
    provenance = cross_review.get("provenance", {})
    result: dict[str, Any] = {
        "page_count": coverage.get("page_count", len(raw_pages)),
        "pages_summary": {
            "covered_page_ranges": _compressed_integer_ranges(covered_pages),
            "uncovered_pages": _compressed_integer_ranges(uncovered_pages),
            "failed_request_pages": _compressed_integer_ranges(failed_request_pages),
        },
        "index": compact_index,
        "projects": compact_projects,
        "cross_rules_summary": {
            "total": len(raw_cross_rules),
            "flagged_or_pending": flagged_cross_rules,
        },
        "cross_review_pages": coverage.get("cross_review_pages", []),
        "cross_group_plan": compact_plan,
        "unavailable_project_scopes": coverage.get("unavailable_project_scopes", []),
        "evidence_retrieval": coverage.get("evidence_retrieval", {}),
        "stage_provenance": {
            stage_id: _contract_coverage_summary(
                stage_prov,
                {"snapshot": stage_prov.get("snapshot", {})},
                include_facts=False,
                include_materials=False,
            )
            for stage_id, stage_prov in coverage.get("stage_provenance", {}).items()
            if isinstance(stage_prov, dict)
        },
        "project_provenance": {
            str(record["id"]): {
                **{key: record.get("provenance", {}).get(key) for key in (
                    "status", "contract_file", "affected_rule_ids", "affected_finding_ids",
                    "material_dispositions",
                )},
                "pending_reason": _contract_pending_reason(
                    record.get("provenance", {}).get("contract_errors", []),
                ) if record.get("provenance", {}).get("contract_errors") else None,
            }
            for record in records
        },
        "cross_review_provenance": {
            **_contract_coverage_summary(
                provenance,
                coverage.get("stage_provenance", {}).get("cross-review", {}),
                include_facts=False,
                include_materials=False,
            ),
            "unresolved_facts": provenance.get("unresolved_facts", []),
        },
    }
    return result


async def _emit(callback: Progress | None, stage: str, completed: int, total: int, message: str) -> None:
    """Send technical progress only."""
    if callback is not None:
        result = callback({"stage": stage, "completed": completed, "total": total, "message": message})
        if inspect.isawaitable(result):
            await result


def _pages(report_text: str, page_count: int) -> dict[int, str]:
    """Split the full report only at its existing one-based page markers."""
    matches = list(PAGE_MARKER.finditer(report_text))
    pages: dict[int, str] = {}
    for index, match in enumerate(matches):
        number = int(match.group(1))
        if number in pages or number < 1 or number > page_count:
            raise ValueError(f"Invalid or duplicate PDF page marker: {number}")
        end = matches[index + 1].start() if index + 1 < len(matches) else len(report_text)
        pages[number] = report_text[match.start():end].rstrip()
    missing = [number for number in range(1, page_count + 1) if number not in pages]
    if missing:
        raise ValueError("Report is missing PDF page markers: " + ", ".join(map(str, missing[:10])))
    return pages


def _parse_index(raw: str, page_count: int) -> dict[str, Any]:
    """Parse only the LLM-produced project index and validate its container."""
    text = raw.strip()
    fence = chr(96) * 3
    if text.startswith(fence):
        text = re.sub(r"^" + re.escape(fence) + r"(?:json)?\s*|\s*" + re.escape(fence) + r"$", "", text, flags=re.I).strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Directory response is not valid JSON: {exc.msg}") from exc
    if not isinstance(value, dict) or not isinstance(value.get("projects"), list):
        raise ValueError("Directory response must contain a projects array")
    reason = value.get("no_projects_reason")
    projects = []
    seen: set[str] = set()
    for index, item in enumerate(value["projects"], 1):
        if not isinstance(item, dict):
            raise ValueError(f"Project {index} must be an object")
        project_id, title = item.get("id"), item.get("title")
        start, end = item.get("page_start"), item.get("page_end")
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValueError(f"Project {index} has an empty id")
        project_id = project_id.strip()
        if project_id in seen:
            raise ValueError(f"Duplicate project id: {project_id}")
        seen.add(project_id)
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"Project {project_id} has an empty title")
        if (not isinstance(start, int) or isinstance(start, bool)
                or not isinstance(end, int) or isinstance(end, bool)):
            raise ValueError(f"Project {project_id} page range must use integer page numbers")
        if start < 1 or end < start or end > page_count:
            raise ValueError(f"Project {project_id} page range is outside the PDF")
        projects.append({"id": project_id, "title": title.strip(), "page_start": start, "page_end": end})
    if not projects and (not isinstance(reason, str) or not reason.strip()):
        raise ValueError("An empty project directory requires no_projects_reason")
    result = {"projects": projects}
    if isinstance(reason, str):
        result["no_projects_reason"] = reason.strip()
    return result


def _contract_error_rules(
    errors: list[str], contract: dict[str, Any] | None, rule_ids: list[str] | None,
    rule_results: dict[str, Any],
) -> dict[str, list[str]]:
    """Map structural errors to exact affected rules for targeted pending demotion."""
    expected_rules = set(rule_ids or [])
    if not isinstance(rule_results, dict):
        rule_results = {}
    if not isinstance(contract, dict):
        contract = {}
    raw_materials = contract.get("materials")
    raw_facts = contract.get("facts")
    affected: dict[str, list[str]] = {}

    def add(rule_id: str, error: str) -> None:
        if rule_id in expected_rules:
            affected.setdefault(rule_id, []).append(error)

    contract_materials = {
        str(item.get("reference_id")): item for item in (raw_materials if isinstance(raw_materials, list) else [])
        if isinstance(item, dict) and isinstance(item.get("reference_id"), str)
    }
    facts = [item for item in (raw_facts if isinstance(raw_facts, list) else []) if isinstance(item, dict)]
    for error in errors:
        match = re.match(r"rule:([^:]+):", error)
        if match:
            add(match.group(1), error)
            continue
        match = re.match(r"material:([^:]+):", error)
        if match:
            material = contract_materials.get(match.group(1), {})
            linked = material.get("rule_ids", [])
            if isinstance(linked, list):
                for value in linked:
                    if isinstance(value, str):
                        add(value, error)
            continue
        fact = next((item for item in facts
                     if isinstance(item.get("id"), str)
                     and error.startswith(f"fact:{item['id']}:")), {})
        if fact:
            linked = fact.get("rule_ids", [])
            if isinstance(linked, list):
                for value in linked:
                    if isinstance(value, str):
                        add(value, error)

    if any(error.startswith("contract:") for error in errors):
        for rule_id in expected_rules:
            if _normalized_rule_outcome(rule_results.get(rule_id)) in {"PASS", "FAIL"}:
                for error in errors:
                    if error.startswith("contract:"):
                        add(rule_id, error)
    # Malformed material/fact scope data cannot reliably identify a narrower rule set.
    for error in errors:
        scope_id = error.split(":", 1)[0]
        if scope_id not in {"material", "fact"}:
            continue
        if not any(rule_id for rule_id, rule_errors in affected.items() if error in rule_errors):
            for rule_id in expected_rules:
                if _normalized_rule_outcome(rule_results.get(rule_id)) in {"PASS", "FAIL"}:
                    add(rule_id, error)
    return affected


def _normalized_rule_outcome(value: Any) -> str:
    """Normalize a model rule row for structural pending demotion only."""
    if isinstance(value, dict):
        value = value.get("result", value.get("status", ""))
    result = str(value or "").strip().casefold()
    if result in {"通过", "pass"}:
        return "PASS"
    if result in {"不通过", "fail"}:
        return "FAIL"
    if result in {"不适用", "na", "n/a", "not_applicable", "not applicable"}:
        return "NA"
    return "REVIEW"


def _contract_pending_reason(errors: list[str]) -> str:
    """Render a user-facing review reason from structural source-validation errors."""
    if any("requires evidence" in error for error in errors):
        template = "provenance-pending-missing-evidence.md"
    elif any("not exposed to stage" in error for error in errors):
        template = "provenance-pending-unexposed.md"
    elif any("invalid or unknown evidence range" in error or "source content hash mismatch" in error
             for error in errors):
        template = "provenance-pending-invalid-range.md"
    elif any(error.startswith("material:") for error in errors):
        template = "provenance-pending-material.md"
    elif any(error.startswith("fact:") for error in errors):
        template = "provenance-pending-fact.md"
    else:
        template = "provenance-pending-general.md"
    rendered = render_prompt_template(template).strip()
    return re.sub(r"^>\s*", "", rendered)


def _finding_rule_ids(markdown: str) -> dict[str, set[str]]:
    """Read each finding's explicit rule metadata, including headings without rule IDs."""
    headings = list(FINDING_HEADING.finditer(markdown))
    result: dict[str, set[str]] = {}
    rule_label = re.compile(r"(?m)^\s*[-*]\s*\*\*规则号\*\*[：:]\s*`?([A-Z]\d+)`?")
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(markdown)
        block = markdown[heading.start():end]
        finding_match = re.search(rf"\b({FINDING_ID_PATTERN})\b", heading.group(0))
        if not finding_match:
            continue
        rule_ids = set(re.findall(r"(?<![A-Za-z0-9_])[A-Z]\d{2,}(?![A-Za-z0-9_])", heading.group(0)))
        rule_ids.update(match.group(1) for match in rule_label.finditer(block))
        result[finding_match.group(1)] = rule_ids
    return result


def _demote_contract_affected(
    markdown: str, affected_rule_errors: dict[str, list[str]], errors: list[str], stage: str,
) -> str:
    """Mark structurally ungrounded rules and findings pending without changing facts."""
    pending_reason = _contract_pending_reason(errors)
    if not affected_rule_errors:
        return markdown.rstrip() + f"\n\n### 审核范围状态\n{pending_reason}"
    affected_rules = set(affected_rule_errors)
    finding_rules = _finding_rule_ids(markdown)
    finding_rule_by_heading = {}
    for match in FINDING_HEADING.finditer(markdown):
        finding_match = re.search(rf"\b({FINDING_ID_PATTERN})\b", match.group(0))
        if finding_match:
            finding_rule_by_heading[match.group(0)] = finding_rules.get(finding_match.group(1), set())
    lines = markdown.splitlines()
    result: list[str] = []
    in_rule_table = False
    for line in lines:
        if line.lstrip().startswith("|"):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if cells and any(value in {"结果", "复核结果"} for value in cells):
                in_rule_table = any(value in {"规则号", "规则ID", "规则"} for value in cells)
                result.append(line)
                continue
            if in_rule_table and cells:
                matched = set(re.findall(r"(?<![A-Za-z0-9_])[A-Z]\d{2,}(?![A-Za-z0-9_])", cells[0])) & affected_rules
                if matched and len(cells) >= 3 and not re.fullmatch(r"[:|\-\s]+", "".join(cells)):
                    old = cells[1]
                    cells[1] = "待复核"
                    reasons = [_contract_pending_reason(affected_rule_errors[rule_id])
                               for rule_id in sorted(matched)]
                    row_reason = "；".join(dict.fromkeys(reasons))
                    cells[2] = (cells[2] + f"（原结果：{old}；{row_reason}）")
                    line = "| " + " | ".join(cells) + " |"
                result.append(line)
                continue
        else:
            in_rule_table = False
        if FINDING_HEADING.match(line):
            finding_rules = finding_rule_by_heading.get(line, set())
            if finding_rules & affected_rules:
                line += " [待复核：来源位置尚未核实]"
                result.append(line)
                reasons = [
                    _contract_pending_reason(affected_rule_errors[rule_id])
                    for rule_id in sorted(finding_rules & affected_rules)
                ]
                result.append(f"- **待复核说明**：{'；'.join(dict.fromkeys(reasons))}")
                continue
        result.append(line)
    result.append("")
    result.append("### 审核范围状态")
    result.append(pending_reason)
    return "\n".join(result).rstrip()


def _contract_affected_finding_ids(markdown: str) -> list[str]:
    """Collect finding IDs explicitly marked pending by provenance validation."""
    return list(dict.fromkeys(
        finding.group(1)
        for heading in FINDING_HEADING.finditer(markdown)
        if "[待复核：来源位置尚未核实]" in heading.group(0)
        if (finding := re.search(rf"\b({FINDING_ID_PATTERN})\b", heading.group(0)))
    ))


def _preserve_upstream_pending(
    markdown: str, rule_ids: set[str], finding_ids: set[str], reasons: list[str] | None = None,
) -> str:
    """Prevent summary output from promoting source-contract failures to settled results."""
    if not rule_ids and not finding_ids:
        return markdown
    rule_replacements: list[tuple[int, int, str]] = []
    for table in find_rule_tables(markdown, rule_ids, full_report=True):
        id_index = table.columns["rule_id"]
        result_index = table.columns["result"]
        basis_index = table.columns["basis"]
        for row in table.rows:
            cells = list(row.cells)
            row_id = cells[id_index].strip("`*_ ")
            if row_id not in rule_ids:
                continue
            while len(cells) <= max(result_index, basis_index):
                cells.append("")
            cells[result_index] = "待复核"
            row_errors = [reason for reason in reasons or []
                          if reason.startswith(f"rule:{row_id}:")
                          or reason.startswith("summary_provenance:")]
            if row_errors or not cells[basis_index]:
                notice = summary_validation_notice(row_errors)
                if notice not in cells[basis_index]:
                    cells[basis_index] = (cells[basis_index] + " " + notice).strip()
            rule_replacements.append((row.start, row.end, "| " + " | ".join(cells) + " |"))
    for start, end, replacement in reversed(rule_replacements):
        markdown = markdown[:start] + replacement + markdown[end:]

    lines = markdown.splitlines()
    active_table = False
    headers: list[str] = []
    result_index: int | None = None
    basis_index: int | None = None
    for index, line in enumerate(lines):
        if re.match(r"^#{1,6}[ \t]+", line):
            active_table = False
            headers = []
            result_index = None
            basis_index = None
            continue
        if not line.lstrip().startswith("|"):
            if not line.strip():
                active_table = False
                headers = []
                result_index = None
                basis_index = None
            continue
        cells = [cell.strip().strip("`*_ ") for cell in line.strip().strip("|").split("|")]
        if "复核结果" in cells and any(value in cells for value in ("FID", "问题编号")):
            active_table = True
            headers = cells
            result_index = cells.index("复核结果")
            basis_index = next((i for i, value in enumerate(cells)
                                if value in {"理由/依据", "证据/限制", "依据/限制", "理由", "Basis"}), None)
            continue
        if active_table and any(value in {"复核结果", "最终处置"} for value in cells):
            headers = cells
            result_index = next(i for i, value in enumerate(cells)
                                if value in {"复核结果", "最终处置"})
            basis_index = next((i for i, value in enumerate(cells)
                                if value in {"理由/依据", "证据/限制", "依据/限制", "理由", "Basis"}), None)
            continue
        if not headers or result_index is None or result_index >= len(cells):
            continue
        if not active_table:
            continue
        row_id = cells[0].strip("`*_ ") if cells else ""
        affected = row_id in finding_ids
        if not affected or (cells and re.fullmatch(r"[:|\-\s]+", "".join(cells))):
            continue
        cells[result_index] = "待复核"
        if basis_index is not None and basis_index < len(cells):
            row_errors = [reason for reason in reasons or []
                          if reason.startswith(f"rule:{row_id}:") or reason.startswith(f"finding:{row_id}:")
                          or reason.startswith("summary_provenance:")]
            if row_errors or not cells[basis_index]:
                notice = summary_validation_notice(row_errors)
                if notice not in cells[basis_index]:
                    cells[basis_index] = (cells[basis_index] + " " + notice).strip()
        lines[index] = "| " + " | ".join(cells) + " |"
    updated = "\n".join(lines)
    if markdown.endswith("\n"):
        updated += "\n"
    note = []
    if rule_ids:
        note.append("规则：" + ", ".join(sorted(rule_ids)))
    if finding_ids:
        note.append("问题：" + ", ".join(sorted(finding_ids)))
    return updated.rstrip() + "\n\n## 来源核对状态\n" + render_prompt_template(
        "summary-provenance-pending.md",
    ).strip() + (" 涉及 " + "；".join(note) + "。" if note else "") + "\n"


def _validate_index_chunk(
    raw: str,
    formal_pages: list[int],
    page_count: int,
    page_map: dict[int, str],
    known_project_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Validate a chunk scan's schema and exact structural page coverage."""
    value = _parse_json_object(raw, "directory chunk response")
    segments = value.get("segments", [])
    non_project_pages = value.get("non_project_pages", [])
    if not isinstance(segments, list) or not isinstance(non_project_pages, list):
        raise ValueError("Directory chunk must contain segments and non_project_pages arrays")

    covered: set[int] = set()
    segment_ids: set[str] = set()
    seen_project_ids = {project_id.strip() for project_id in (known_project_ids or set())}
    for index, segment in enumerate(segments, 1):
        if not isinstance(segment, dict):
            raise ValueError(f"Directory chunk segment {index} must be an object")
        project_id, title = segment.get("id"), segment.get("title")
        start, end = segment.get("page_start"), segment.get("page_end")
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValueError(f"Directory chunk segment {index} has an empty id")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"Directory chunk segment {index} has an empty title")
        if (not isinstance(start, int) or isinstance(start, bool)
                or not isinstance(end, int) or isinstance(end, bool)):
            raise ValueError(f"Directory chunk segment {index} page range must use integers")
        if start < formal_pages[0] or end < start or end > formal_pages[-1] or end > page_count:
            raise ValueError(f"Directory chunk segment {index} is outside its formal pages")
        project_id = project_id.strip()
        if project_id not in seen_project_ids:
            start_quote = segment.get("start_quote")
            if not isinstance(start_quote, str) or not start_quote.strip():
                raise ValueError(f"Directory chunk segment {index} has a new ID without a literal start_quote")
            normalize_ws = lambda text: re.sub(r"\s+", "", text)
            normalized_quote = normalize_ws(start_quote)
            if not normalized_quote or normalized_quote not in normalize_ws(page_map.get(start, "")):
                raise ValueError(
                    f"Directory chunk segment {index} start_quote is not present on its declared start page {start}"
                )
            seen_project_ids.add(project_id)
        segment_ids.add(project_id)
        covered.update(range(start, end + 1))

    non_project: set[int] = set()
    for index, item in enumerate(non_project_pages, 1):
        if not isinstance(item, dict):
            raise ValueError(f"Directory chunk non_project_pages item {index} must be an object")
        page, reason = item.get("page"), item.get("reason")
        if not isinstance(page, int) or isinstance(page, bool) or page not in formal_pages:
            raise ValueError(f"Directory chunk non-project page {index} is outside its formal pages")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"Directory chunk non-project page {page} requires a reason")
        if page in non_project:
            raise ValueError(f"Directory chunk non-project page {page} is duplicated")
        non_project.add(page)
    conflict = covered & non_project
    if conflict:
        raise ValueError(f"Directory chunk pages cannot be both project and non-project: {sorted(conflict)}")
    expected = set(formal_pages)
    missing = expected - covered - non_project
    if missing:
        raise ValueError(f"Directory chunk leaves formal pages unclassified: {sorted(missing)}")
    result = {
        "segments": segments,
        "non_project_pages": non_project_pages,
        "project_ids": sorted(segment_ids),
    }
    return result


def resolve_chunk_project_bounds(
    chunk_segment_lists: list[list[dict[str, Any]]],
) -> tuple[list[list[dict[str, Any]]], set[str], dict[str, list[int]], list[dict[str, Any]]]:
    """Derive contiguous project bounds across chunk scans.

    When a project's pages are split solely by pages belonging to other detected
    projects (interleaved photo/visual-inspection sections in long test reports),
    assign deterministic ``-partN`` suffix IDs per contiguous run so downstream
    review neither drops pages nor swallows intervening projects. Genuine gaps
    containing non-project or unclassified pages still raise ``ValueError``.
    """
    pages_by_id: dict[str, set[int]] = {}
    all_project_pages: set[int] = set()
    for segments in chunk_segment_lists:
        for segment in segments:
            project_id = segment["id"].strip()
            page_range = range(segment["page_start"], segment["page_end"] + 1)
            pages_by_id.setdefault(project_id, set()).update(page_range)
            all_project_pages.update(page_range)

    used_ids = set(pages_by_id)
    run_id_map: dict[tuple[str, int, int], str] = {}
    splits: list[dict[str, Any]] = []
    for project_id in sorted(pages_by_id):
        ordered = sorted(pages_by_id[project_id])
        runs: list[tuple[int, int]] = []
        run_start = run_end = ordered[0]
        for page in ordered[1:]:
            if page == run_end + 1:
                run_end = page
            else:
                runs.append((run_start, run_end))
                run_start = run_end = page
        runs.append((run_start, run_end))
        if len(runs) == 1:
            run_id_map[(project_id, runs[0][0], runs[0][1])] = project_id
            continue
        gap_pages = set(range(runs[0][0], runs[-1][1] + 1)) - pages_by_id[project_id]
        if gap_pages - all_project_pages:
            raise ValueError(
                f"Directory scan segments for project {project_id} have a gap; refusing to merge across unclassified pages"
            )
        assigned_runs: list[dict[str, Any]] = []
        suffix_num = 2
        for idx, (r_start, r_end) in enumerate(runs):
            if idx == 0:
                assigned = project_id
            else:
                assigned = f"{project_id}-part{suffix_num}"
                while assigned in used_ids:
                    suffix_num += 1
                    assigned = f"{project_id}-part{suffix_num}"
                suffix_num += 1
                used_ids.add(assigned)
            run_id_map[(project_id, r_start, r_end)] = assigned
            assigned_runs.append({"id": assigned, "page_start": r_start, "page_end": r_end})
        splits.append({"original_id": project_id, "parts": assigned_runs})

    def _map_id(project_id: str, start: int, end: int) -> str:
        for (orig_id, r_start, r_end), assigned in run_id_map.items():
            if orig_id == project_id and r_start <= start and end <= r_end:
                return assigned
        return project_id

    normalized_chunks: list[list[dict[str, Any]]] = []
    project_ids: set[str] = set()
    project_bounds: dict[str, list[int]] = {}
    for segments in chunk_segment_lists:
        norm_list: list[dict[str, Any]] = []
        for segment in segments:
            orig_id = segment["id"].strip()
            start, end = segment["page_start"], segment["page_end"]
            mapped_id = _map_id(orig_id, start, end)
            norm_seg = {**segment, "id": mapped_id} if mapped_id != orig_id else dict(segment)
            norm_list.append(norm_seg)
            project_ids.add(mapped_id)
            bounds = project_bounds.setdefault(mapped_id, [start, end])
            bounds[0] = min(bounds[0], start)
            bounds[1] = max(bounds[1], end)
        normalized_chunks.append(norm_list)
    return normalized_chunks, project_ids, project_bounds, splits


async def _run_chunked_index(
    page_map: dict[int, str],
    page_count: int,
    build_chunk_prompt: Callable,
    build_merge_prompt: Callable,
    send: Callable[[str, str, Path, list[int], list[str]], Awaitable[str]],
    output_dir: Path,
    manifest: dict[str, Any],
    manifest_path: Path,
    on_progress: Progress | None,
    ruleset: Any = None,
) -> dict[str, Any]:
    """Scan long reports sequentially in bounded chunks, then ask the LLM to merge."""
    chunk_size = 32
    ranges = [
        list(range(start, min(start + chunk_size, page_count + 1)))
        for start in range(1, page_count + 1, chunk_size)
    ]
    index_record = manifest["index"]
    index_record["status"] = "running"
    index_record["chunks"] = []
    index_record["merge_attempts"] = []
    scans: list[dict[str, Any]] = []
    previous_scan_raw: str | None = None
    project_ids: set[str] = set()
    project_segment_pages: dict[str, set[int]] = {}
    project_bounds: dict[str, list[int]] = {}

    for chunk_index, formal_pages in enumerate(ranges, 1):
        context_pages = ([formal_pages[0] - 1] if formal_pages[0] > 1 else [])
        if formal_pages[-1] < page_count:
            context_pages.append(formal_pages[-1] + 1)
        chunk_record: dict[str, Any] = {
            "chunk_index": chunk_index,
            "formal_pages": formal_pages,
            "context_pages": context_pages,
            "status": "pending",
            "attempts": [],
        }
        index_record["chunks"].append(chunk_record)
        _save_json(manifest_path, manifest)
        page_text = {page: page_map[page] for page in context_pages + formal_pages}
        chunk_kwargs = {"previous_scan_raw": previous_scan_raw}
        if getattr(ruleset, "selection_mode", "") == "authorized_documents":
            chunk_kwargs["ruleset"] = ruleset
        base_prompt = build_chunk_prompt(
            page_text, formal_pages, context_pages, page_count, chunk_index, len(ranges),
            **chunk_kwargs,
        )
        scan: dict[str, Any] | None = None
        raw: str | None = None
        last_error: ValueError | None = None
        chunk_record["status"] = "running"
        for attempt in range(2):
            name = f"index-chunks/{chunk_index:03d}-raw.json.txt" if not attempt else (
                f"index-chunks/{chunk_index:03d}-retry-raw.json.txt"
            )
            attempt_record = {"response_file": name, "status": "pending"}
            chunk_record["attempts"].append(attempt_record)
            prompt = base_prompt
            if attempt:
                prompt += "\n\n" + render_prompt_template("index-scan-retry.md", ERROR=str(last_error), RAW=str(raw))
            try:
                await _emit(on_progress, "index", chunk_index - 1, len(ranges),
                            f"目录扫描第 {chunk_index}/{len(ranges)} 段（物理页 {formal_pages[0]}–{formal_pages[-1]}）")
                raw = await send(
                    f"index-chunk:{chunk_index:03d}", prompt, output_dir / name, formal_pages, [],
                )
                attempt_record["status"] = "received"
                attempt_record["prompt_sha256"] = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
                attempt_record["prompt_characters"] = len(prompt)
                attempt_record["response_sha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
                scan = _validate_index_chunk(
                    raw, formal_pages, page_count, page_map, known_project_ids=project_ids
                )
                attempt_record["status"] = "complete"
                break
            except asyncio.CancelledError:
                attempt_record["status"] = "cancelled"
                chunk_record["status"] = "cancelled"
                _save_json(manifest_path, manifest)
                raise
            except ValueError as exc:
                attempt_record["status"] = "invalid_format"
                attempt_record["error"] = str(exc)
                last_error = exc
                _save_json(manifest_path, manifest)
                if attempt:
                    chunk_record.update(status="failed", error=str(exc))
                    index_record["status"] = "failed"
                    _save_json(manifest_path, manifest)
                    raise
            except Exception as exc:
                attempt_record.update(status="failed", error_type=type(exc).__name__)
                chunk_record.update(status="failed", error_type=type(exc).__name__)
                index_record["status"] = "failed"
                _save_json(manifest_path, manifest)
                raise
        if scan is None or raw is None:
            chunk_record["status"] = "failed"
            index_record["status"] = "failed"
            _save_json(manifest_path, manifest)
            raise ValueError(f"Directory chunk {chunk_index} could not be validated")
        chunk_record.update(
            status="complete",
            completed_response_file=chunk_record["attempts"][-1]["response_file"],
            response_sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            project_ids=scan["project_ids"],
        )
        project_ids.update(scan["project_ids"])
        for segment in scan["segments"]:
            project_id = segment["id"].strip()
            start, end = segment["page_start"], segment["page_end"]
            project_segment_pages.setdefault(project_id, set()).update(range(start, end + 1))
            bounds = project_bounds.setdefault(project_id, [start, end])
            bounds[0] = min(bounds[0], start)
            bounds[1] = max(bounds[1], end)
        scans.append({
            "chunk_index": chunk_index,
            "formal_pages": formal_pages,
            "context_pages": context_pages,
            "response_file": chunk_record["completed_response_file"],
            "scan": scan,
            "raw_response": raw,
        })
        previous_scan_raw = raw
        _save_json(manifest_path, manifest)
        await _emit(on_progress, "index", chunk_index, len(ranges),
                    f"目录扫描第 {chunk_index}/{len(ranges)} 段完成")

    try:
        normalized_chunks, project_ids, project_bounds, interleaved_splits = resolve_chunk_project_bounds(
            [item["scan"]["segments"] for item in scans]
        )
    except ValueError:
        index_record["status"] = "failed"
        _save_json(manifest_path, manifest)
        raise
    if interleaved_splits:
        index_record["interleaved_splits"] = interleaved_splits
        for item, norm_segments in zip(scans, normalized_chunks):
            item["scan"] = {
                **item["scan"],
                "segments": norm_segments,
                "project_ids": sorted({seg["id"].strip() for seg in norm_segments}),
            }
            raw_obj = _parse_json_object(item["raw_response"], "directory chunk response")
            raw_obj["segments"] = norm_segments
            item["raw_response"] = json.dumps(raw_obj, ensure_ascii=False)
        _save_json(manifest_path, manifest)

    merge_base = (
        build_merge_prompt(scans, page_count, ruleset=ruleset)
        if getattr(ruleset, "selection_mode", "") == "authorized_documents"
        else build_merge_prompt(scans, page_count)
    )
    last_error: ValueError | None = None
    raw: str | None = None
    for attempt in range(2):
        name = "index-merge-raw.txt" if not attempt else "index-merge-retry-raw.txt"
        entry = {"response_file": name, "status": "pending"}
        index_record["merge_attempts"].append(entry)
        _save_json(manifest_path, manifest)
        prompt = merge_base
        if attempt:
            prompt += "\n\n" + render_prompt_template("index-merge-retry.md", ERROR=str(last_error), RAW=str(raw))
        try:
            raw = await send("index-merge", prompt, output_dir / name, [], [])
            entry["status"] = "received"
            index = _parse_index(raw, page_count)
            index_ids = {project["id"] for project in index["projects"]}
            if index_ids != project_ids:
                missing, extra = sorted(project_ids - index_ids), sorted(index_ids - project_ids)
                raise ValueError(f"Merged directory project IDs differ from chunk scans; missing={missing}, extra={extra}")
            for project in index["projects"]:
                expected_bounds = project_bounds[project["id"]]
                if [project["page_start"], project["page_end"]] != expected_bounds:
                    raise ValueError(
                        f"Merged directory range for project {project['id']} must match its scanned segment boundaries"
                    )
            entry["status"] = "complete"
            index_record["status"] = "complete"
            index_record["merge_response_file"] = name
            index_record["chunk_project_ids"] = sorted(project_ids)
            _save_json(manifest_path, manifest)
            return index
        except asyncio.CancelledError:
            entry["status"] = "cancelled"
            index_record["status"] = "cancelled"
            _save_json(manifest_path, manifest)
            raise
        except ValueError as exc:
            entry["status"] = "invalid_format"
            entry["error"] = str(exc)
            last_error = exc
            _save_json(manifest_path, manifest)
            if attempt:
                index_record["status"] = "failed"
                _save_json(manifest_path, manifest)
                raise
        except Exception as exc:
            entry.update(status="failed", error_type=type(exc).__name__)
            index_record["status"] = "failed"
            _save_json(manifest_path, manifest)
            raise
    index_record["status"] = "failed"
    _save_json(manifest_path, manifest)
    raise ValueError("Merged directory could not be validated")


def _markdown(raw: Any, label: str) -> str:
    """Normalize an optional outer Markdown fence without altering its content."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{label} response is empty")
    text = raw.strip()
    outer_fence = re.match(
        r"^(`{3,}|~{3,})(?:markdown|md)?[ \t]*\r?\n([\s\S]*?)\r?\n\1[ \t]*$",
        text,
        re.IGNORECASE,
    )
    if outer_fence:
        text = outer_fence.group(2).strip()
    # Agent responses may include a short preface before the report. Preserve
    # the complete response and require a Markdown heading anywhere in it.
    visible_markdown = re.sub(
        r"(?ms)^[ \t]{0,3}(```|~~~)[^\n]*\n.*?^[ \t]{0,3}\1[ \t]*$",
        "",
        text,
    )
    if not re.search(r"(?m)^#{1,6}[ \t]+\S", visible_markdown):
        raise ValueError(f"{label} response must be Markdown")
    return _normalize_finding_markdown(text)


def _format_retry_prompt(base_prompt: str, error: Exception | str, raw: str, stage: str) -> str:
    """Retry a technical format failure while preserving the original model output."""
    return base_prompt + "\n\n" + render_prompt_template(
        "format-retry.md", STAGE=stage, ERROR=str(error), RAW=raw, TAG=stage.upper().replace("-", "_"),
    )


def _normalize_finding_markdown(markdown: str) -> str:
    """Normalize only finding heading levels and explicit metadata list structure.

    This is formatting-only: source words and values are retained. The original
    model response is persisted separately before this function is called.
    """
    lines = markdown.splitlines(keepends=True)
    normalized: list[str] = []
    in_finding = False
    fence_char: str | None = None

    for original_line in lines:
        line = original_line
        content = line.rstrip("\r\n")
        newline = line[len(content):]
        fence = re.match(r"^[ \t]{0,3}(```|~~~)", content)
        if fence_char is not None:
            normalized.append(line)
            if fence and fence.group(1)[0] == fence_char:
                fence_char = None
            continue
        if fence:
            fence_char = fence.group(1)[0]
            normalized.append(line)
            continue

        bold_finding = re.match(
            rf"^[ \t]*\*\*({FINDING_ID_PATTERN}[ \t]+\[[ABC]\][ \t]+[^*\r\n]+)\*\*[ \t]*$",
            content,
        )
        if bold_finding:
            content = "### " + bold_finding.group(1)

        heading = re.match(r"^(#{1,6})([ \t]+.*)$", content)
        if heading:
            hashes, tail = heading.groups()
            is_finding = re.search(rf"\b{FINDING_ID_PATTERN}\b", tail) is not None
            if is_finding:
                if len(hashes) != 3:
                    content = "###" + tail
                in_finding = True
            elif len(hashes) <= 3:
                in_finding = False

        if in_finding:
            labels = list(FINDING_METADATA_LABEL.finditer(content))
            if labels:
                first = labels[0]
                prefix = content[:first.start()]
                has_list_prefix = re.fullmatch(r"[ \t]*[-*+][ \t]*", prefix) is not None
                chunks = [content[label.start():labels[index + 1].start()]
                          for index, label in enumerate(labels[:-1])]
                chunks.append(content[labels[-1].start():])
                if prefix.strip() and not has_list_prefix:
                    pieces = [prefix + "\n- " + chunks[0]]
                else:
                    # The evidence parser expects these fields at column zero
                    # with a dash, so normalize list syntax only for known fields.
                    pieces = ["- " + chunks[0]]
                # Split subsequent explicit metadata labels onto list lines. Keep
                # delimiters and every source character on the preceding segment.
                pieces.extend("- " + chunk for chunk in chunks[1:])
                content = "\n".join(pieces)
                if newline:
                    content = content.replace("\n", newline)
        normalized.append(content + newline)
    return "".join(normalized)


def _check_finding_heading_levels(markdown: str) -> None:
    """Require every Markdown heading that defines an F-ID to use level three."""
    visible = re.sub(
        r"(?ms)^[ \t]{0,3}(```|~~~)[^\n]*\n.*?^[ \t]{0,3}\1[ \t]*$",
        "",
        markdown,
    )
    invalid = [match for match in FINDING_HEADING.finditer(visible) if len(match.group(1)) != 3]
    if invalid:
        raise ValueError(
            "Finding headings that define F-IDs must use exactly three # characters (###); "
            "please return the Markdown with each finding heading at level ###"
        )


def _check_project(markdown: str, project_index: int, materials: list[dict[str, Any]],
                   rule_severities: dict[str, str] | None = None, *,
                   selected_rules: bool = False,
                   contract_materials: set[str] | None = None) -> list[str]:
    """Check required section content, source mentions, and ID namespace only."""
    _check_finding_heading_levels(markdown)
    if not re.search(r"(?m)^##[ \t]*项目(?:[ \t]*.*)$", markdown):
        raise ValueError("Project response is missing its project heading")
    section_matches: dict[str, re.Match[str]] = {}
    required_sections = DYNAMIC_SECTIONS if selected_rules else SECTIONS
    for section in required_sections:
        match = re.search(rf"(?m)^###[ \t]+{re.escape(section)}[ \t]*$", markdown)
        if not match:
            raise ValueError(f"Project response is missing section {section}")
        section_matches[section] = match
    section_positions = [match.start() for match in section_matches.values()]
    for section in required_sections:
        match = section_matches[section]
        next_positions = [position for position in section_positions if position > match.start()]
        end = min(next_positions, default=len(markdown))
        if not markdown[match.end():end].strip():
            raise ValueError(f"Project response section has empty content: {section}")
    for material in materials:
        reference_id = material["reference_id"]
        filename = material["filename"]
        if contract_materials and reference_id in contract_materials:
            continue
        identified = re.search(rf"(?<![A-Za-z0-9_]){re.escape(reference_id)}(?![A-Za-z0-9_])", markdown)
        if not identified and filename not in markdown:
            raise ValueError(f"Project response must identify material {reference_id} or filename {filename}")
    identifiers = [match.group(1) for match in FINDING.finditer(markdown)]
    numbers: list[int] = []
    for value in identifiers:
        separated = re.fullmatch(r"F-(\d+)-(\d+)", value)
        legacy = re.fullmatch(r"F-(\d{3})(\d{3})", value)
        if separated and int(separated.group(1)) == project_index:
            numbers.append(int(separated.group(2)))
        elif legacy and project_index <= 999 and int(legacy.group(1)) == project_index:
            numbers.append(int(legacy.group(2)))
        else:
            raise ValueError(
                f"Project finding IDs must use namespace F-{project_index:03d}-<sequence>"
            )
    if len(numbers) != len(set(numbers)):
        raise ValueError("Project finding IDs must be unique")
    return identifiers


def normalize_project_rule_table(markdown: str, ruleset: Any,
                                 materials: list[dict[str, Any]] | None = None) -> tuple[str, list[str]]:
    """Add pending display rows for structurally missing or input-blocked rule answers."""
    from audit_materials import material_availability

    section = re.search(r"(?m)^###[ \t]+核查依据[ \t]*$", markdown)
    if not section:
        return markdown, []
    following = re.search(r"(?m)^###[ \t]+", markdown[section.end():])
    end = section.end() + following.start() if following else len(markdown)
    body = markdown[section.end():end]
    availability = material_availability(materials)
    rows: dict[str, list[tuple[str, list[str], bool]]] = {}
    rule_ids = set(ruleset.rules)
    rule_indices: list[int] = []
    # Support explicitly header-declared multi-column tables (e.g. | 规则号 | 检查项 | 阶段 | 结果 | 依据/限制 |)
    # while keeping headerless extra-column rows strictly marked malformed.
    header_col_map: tuple[int, int, int, int] | None = None
    _ID_HEADER_NAMES = {"规则号", "规则ID", "规则id", "规则", "编号", "#"}
    _RESULT_HEADER_NAMES = {
        "结果", "本项目结果", "审核结果", "核查结果", "判定结果", "本组结果",
        "检查结果", "结论", "已有结论", "复核结果",
    }
    for line in body.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        hcells = [c.strip().strip("`* ") for c in line.strip().strip("|").split("|")]
        if len(hcells) >= 3:
            id_idx = next((i for i, c in enumerate(hcells) if c in _ID_HEADER_NAMES), None)
            res_idx = next((i for i, c in enumerate(hcells) if c in _RESULT_HEADER_NAMES), None)
            basis_idx = next((i for i, c in enumerate(hcells) if "依据" in c or "限制" in c or "说明" in c), None)
            if id_idx is not None and res_idx is not None and basis_idx is not None:
                if len({id_idx, res_idx, basis_idx}) == 3:
                    header_col_map = (len(hcells), id_idx, res_idx, basis_idx)
                    break
    for index, line in enumerate(body.splitlines()):
        if not line.lstrip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        if header_col_map is not None and len(cells) == header_col_map[0] and len(cells) > 3:
            _expected_len, id_idx, res_idx, basis_idx = header_col_map
            id_cell = cells[id_idx]
            all_ids = set(re.findall(
                r"(?<![A-Za-z0-9_])[A-Z]\d{2,}(?![A-Za-z0-9_])", id_cell
            ))
            found_ids = all_ids & rule_ids
            if not found_ids:
                continue
            projected = [cells[id_idx], cells[res_idx], cells[basis_idx]]
            projected_line = "| " + " | ".join(projected) + " |"
            rule_indices.append(index)
            for rule_id in found_ids:
                rows.setdefault(rule_id, []).append((projected_line, projected, len(all_ids) == 1))
            continue
        all_ids = set(re.findall(
            r"(?<![A-Za-z0-9_])[A-Z]\d{2,}(?![A-Za-z0-9_])", cells[0]
        ))
        found_ids = all_ids & rule_ids
        if not found_ids:
            continue
        rule_indices.append(index)
        # A row naming multiple rules is retained as malformed for each named rule;
        # it is never interpreted as separate answers.
        for rule_id in found_ids:
            rows.setdefault(rule_id, []).append((line, cells, len(all_ids) == 1))
    warnings: list[str] = []
    rendered: dict[str, str] = {}
    for rule_id, rule in ruleset.rules.items():
        supplied = rows.get(rule_id, [])
        result_cell = (supplied[0][1][1].strip("`*_")
                       if supplied and len(supplied[0][1]) > 1 else "")
        result_match = (re.fullmatch(
            r"(通过|不通过|不适用|待复核)(?:[（(][^（）()]*[）)])?", result_cell
        ) if len(supplied) == 1 and len(supplied[0][1]) > 1 else None)
        valid = (len(supplied) == 1 and len(supplied[0][1]) == 3
                 and supplied[0][2]
                 and result_match is not None
                 and bool(supplied[0][1][2]))
        raw_requires = rule.get("requires") or []
        required = {raw_requires} if isinstance(raw_requires, str) else set(raw_requires)
        missing = (sorted(required & {"standard", "ledger", "materials"} - availability["kinds"])
                   if materials is not None else [])
        input_blocked = valid and result_match.group(1) == "通过" and bool(missing)
        if valid and not input_blocked:
            if result_match.group(1) == "待复核":
                cells = supplied[0][1]
                cells = list(cells)
                cells[2] = _ensure_specific_review_reason(cells[2])
                rendered[rule_id] = "| " + " | ".join(cells) + " |"
            else:
                rendered[rule_id] = supplied[0][0]
            continue
        if not supplied:
            warnings.append(f"project_rule_missing:{rule_id}")
        elif not input_blocked:
            warnings.append(f"project_rule_malformed:{rule_id}")
        if input_blocked:
            warnings.append(f"project_rule_input_missing:{rule_id}:{','.join(missing)}")
            input_labels = {"standard": "检测标准", "ledger": "设备台账", "materials": "配套材料"}
            original_title = supplied[0][1][0]
            original_result = supplied[0][1][1]
            original_details = []
            if original_title.strip("`*_") != rule_id:
                original_details.append(f"模型原规则号/标题：{original_title}")
            if original_result != "通过":
                original_details.append(f"模型结论：{original_result}")
            original_basis = supplied[0][1][2]
            if original_details:
                original_basis += "（" + "；".join(original_details) + "）"
            basis = _project_rule_reason(
                "input", BASIS=original_basis,
                INPUTS=", ".join(input_labels.get(kind, kind) for kind in missing),
            )
        elif supplied:
            originals = " / ".join(" / ".join(cells).replace("|", "&#124;")
                                   for _line, cells, _single_id in supplied)
            basis = _project_rule_reason("malformed", SOURCE_ROWS=originals)
        else:
            basis = _project_rule_reason("missing")
        rendered[rule_id] = _project_rule_row(rule_id, "待复核", basis)

    body_lines = body.splitlines()
    header_index = next((i for i, line in enumerate(body_lines)
                         if "规则号" in line and "结果" in line and "依据/限制" in line), None)
    remove_indices = set(rule_indices)
    if header_index is not None:
        remove_indices.add(header_index)
        if header_index + 1 < len(body_lines) and re.fullmatch(r"\|?\s*[:|\-\s]+\|?", body_lines[header_index + 1]):
            remove_indices.add(header_index + 1)
    anchor = min([i for i in (header_index, *rule_indices) if i is not None], default=len(body_lines))
    remaining = [line for i, line in enumerate(body_lines) if i not in remove_indices]
    insertion = sum(1 for i in range(min(anchor, len(body_lines))) if i not in remove_indices)
    table_rows = [rendered[rule_id] for rule_id in ruleset.rules]
    table_lines = [*_project_rule_table_header().splitlines(), *table_rows]
    remaining[insertion:insertion] = table_lines
    normalized_body = "\n" + "\n".join(remaining).strip() + "\n\n"
    return markdown[:section.end()] + normalized_body + markdown[end:], warnings


def _project_rule_table_header() -> str:
    return render_report_template("project-rule-table-header.md").strip()


def _project_rule_row(rule_id: str, result: str, basis: str) -> str:
    return render_report_template(
        "project-rule-table-row.md", RULE_ID=rule_id, RESULT=result,
        BASIS=basis.replace("|", "&#124;"),
    )


def _project_rule_reason(kind: str, **values: str) -> str:
    return render_report_template(
        f"project-rule-reason-{kind}.md",
        **{key: value.replace("|", "&#124;") for key, value in values.items()},
    )




def _check_global(markdown: str, rule_ids: list[str] | None,
                  rule_severities: dict[str, str] | None = None,
                  project_finding_ids: set[str] | None = None,
                  ruleset: Any = None) -> str:
    """Normalize incomplete dispositions as pending, then check global namespaces."""
    _check_finding_heading_levels(markdown)
    expected_details = (project_finding_ids or set()) | {match.group(1) for match in FINDING.finditer(markdown)}
    lines = markdown.splitlines()
    disposition_header = re.compile(r"复核结果(?:[（(][^）)]*[）)])?")
    disposition_tables: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        if not lines[index].lstrip().startswith("|"):
            index += 1
            continue
        start = index
        table_lines: list[int] = []
        while index < len(lines) and lines[index].lstrip().startswith("|"):
            table_lines.append(index)
            index += 1
        if len(table_lines) < 2:
            continue
        header = [cell.strip().strip("`* ") for cell in lines[start].strip().strip("|").split("|")]
        decision_column = next((i for i, cell in enumerate(header)
                                if disposition_header.fullmatch(cell)), None)
        if decision_column is None:
            continue
        candidate_table = "原候选编号" in header and "最终问题编号" in header
        candidate_column = header.index("原候选编号") if candidate_table else None
        identity_column = next(
            (header.index(label) for label in ("最终问题编号", "最终FID", "序号/FID", "FID",
                                                "问题编号", "问题ID", "候选编号", "原候选编号", "序号")
             if label in header), None,
        )
        if identity_column is None:
            continue
        grade_column = next((i for i, label in enumerate(header)
                             if label in {"最终等级", "等级"}), None)
        reason_column = next((i for i, label in enumerate(header)
                              if label in {"理由/依据", "复核依据", "理由"}), None)
        table_rows: dict[str, tuple[int, str, str, str]] = {}
        raw_decisions: dict[str, tuple[str, str]] = {}
        candidate_states: dict[str, tuple[str, str]] = {}
        seen_candidate_ids: set[str] = set()
        for row_index in table_lines[2:]:
            cells = [cell.strip().strip("`* ") for cell in lines[row_index].strip().strip("|").split("|")]
            if identity_column >= len(cells):
                continue
            match = re.search(rf"\b({FINDING_ID_PATTERN})\b", cells[identity_column])
            source_finding_id = None
            if candidate_column is not None and candidate_column < len(cells):
                source_match = re.search(rf"\b({FINDING_ID_PATTERN})\b", cells[candidate_column])
                source_finding_id = source_match.group(1) if source_match else None
                if source_finding_id:
                    if source_finding_id in seen_candidate_ids:
                        raise ValueError(f"Duplicate final disposition: {source_finding_id}")
                    seen_candidate_ids.add(source_finding_id)
                if match is None:
                    match = source_match
            if not match:
                continue
            finding_id = match.group(1)
            if finding_id in table_rows and not candidate_table:
                raise ValueError(f"Duplicate final disposition: {finding_id}")
            disposition = cells[decision_column] if decision_column < len(cells) else ""
            grade = cells[grade_column] if grade_column is not None and grade_column < len(cells) else ""
            if (reason_column is not None and reason_column < len(cells)
                    and disposition.startswith("待复核")):
                normalized_reason = _ensure_specific_review_reason(cells[reason_column])
                if normalized_reason != cells[reason_column]:
                    cells[reason_column] = normalized_reason
                    lines[row_index] = "| " + " | ".join(cells) + " |"
            table_rows.setdefault(finding_id, (row_index, lines[row_index], disposition, grade))
            decision_match = re.match(r"^(成立|待复核|撤回)(?:$|[（(:：,，\s])", disposition)
            normalized_decision = decision_match.group(1) if decision_match else disposition.strip()
            grade_match = re.match(r"^\s*([ABC])(?:级|(?:\s|·|$))", grade)
            normalized_grade = (grade_match.group(1) if grade_match
                                else grade.strip("—- \t"))
            current_decision = (normalized_decision, normalized_grade)
            if candidate_table:
                previous_decision = candidate_states.get(finding_id)
                if previous_decision is not None and previous_decision != current_decision:
                    if previous_decision[0] != current_decision[0]:
                        raise ValueError(f"Conflicting final dispositions for merged candidates: {finding_id}")
                    raise ValueError(f"Conflicting final grades for merged candidates: {finding_id}")
                candidate_states[finding_id] = current_decision
            if decision_match:
                raw_decisions[finding_id] = current_decision
        disposition_tables.append({"header": header, "rows": table_rows,
                                   "table_end": table_lines[-1], "candidate": candidate_table,
                                   "decisions": raw_decisions, "decision_column": decision_column,
                                   "identity_column": identity_column})

    if disposition_tables:
        # The candidate-to-final mapping table is the canonical write target.
        # Other purpose tables can repeat the same decision as a reference.
        authority = next((table for table in disposition_tables if table["candidate"]),
                         disposition_tables[0])
        header = authority["header"]
        rows: dict[str, tuple[int, str, str]] = {
            finding_id: (row[0], row[1], row[2]) for finding_id, row in authority["rows"].items()
        }
        table_end = authority["table_end"]
        disposition_column = authority["decision_column"]
        valid_dispositions = {
            finding_id for table in disposition_tables for finding_id, (decision, _grade) in table["decisions"].items()
        }
        all_disposition_ids = {finding_id for table in disposition_tables for finding_id in table["rows"]}
        decision_refs: dict[str, set[str]] = {}
        grade_refs: dict[str, set[str]] = {}
        for table in disposition_tables:
            for finding_id, (decision, grade) in table["decisions"].items():
                decision_refs.setdefault(finding_id, set()).add(decision)
                if grade:
                    grade_refs.setdefault(finding_id, set()).add(grade)
        for finding_id, decisions in decision_refs.items():
            if len(decisions) > 1:
                raise ValueError(f"Conflicting final dispositions across tables: {finding_id}")
        for finding_id, grades in grade_refs.items():
            if len(grades) > 1:
                raise ValueError(f"Conflicting final grades across tables: {finding_id}")
        table_seen = True
    else:
        rows = {}
        valid_dispositions = set()
        all_disposition_ids = set()
        table_seen = False
        header = None
        disposition_column = None
        table_end = None

    markdown = "\n".join(lines) + ("\n" if markdown.endswith("\n") else "")
    explicit_mappings, mapping_conflicts = _explicit_candidate_mappings(markdown)
    if mapping_conflicts:
        raise ValueError("Conflicting candidate mappings: " + ", ".join(sorted(mapping_conflicts)))
    mapped_project_ids = {
        source for source, target in explicit_mappings.items()
        if source not in mapping_conflicts and target in valid_dispositions
    }
    unresolved = sorted(expected_details - valid_dispositions - mapped_project_ids)
    if unresolved:
        resource = Path(__file__).resolve().parent.parent / "references" / "prompts" / "missing-dispositions.md"
        resource_lines = resource.read_text(encoding="utf-8").splitlines()
        incomplete_notice = next(line for line in resource_lines if line.startswith(">"))
        template_lines = [line for line in resource_lines if line.startswith("|")]
        fallback_header = [cell.strip() for cell in template_lines[0].strip("|").split("|")]
        fallback_cells = [cell.strip() for cell in template_lines[2].replace("{{FID}}", "").strip("|").split("|")]
        fallback_values = dict(zip(fallback_header, fallback_cells))

        def pending_row(finding_id: str, columns: list[str], id_col: int, result_col: int,
                        existing: str | None = None) -> str:
            values = ([cell.strip().strip("`* ") for cell in existing.strip().strip("|").split("|")]
                      if existing is not None else [""] * len(columns))
            values.extend([""] * max(0, len(columns) - len(values)))
            values[id_col] = finding_id
            values[result_col] = fallback_values["复核结果"]
            for col, name in enumerate(columns):
                if name == "最终等级":
                    values[col] = fallback_values["最终等级"]
                elif name in {"理由/依据", "复核依据", "理由"}:
                    values[col] = fallback_values["理由/依据"]
            return "| " + " | ".join(values[:len(columns)]) + " |"

        if not table_seen or header is None or disposition_column is None:
            # The prompt/resource owns the wording. Missing or malformed
            # dispositions become visible uncertainty, never an inferred pass.
            separator = "\n\n" if markdown.strip() else ""
            markdown = markdown.rstrip() + separator + "\n".join(
                template_lines[:2] + [template_lines[2].replace("{{FID}}", fid) for fid in unresolved]
            ) + "\n"
        else:
            id_col = next(
                (header.index(label) for label in ("最终问题编号", "最终FID", "序号/FID", "FID",
                                                    "问题编号", "问题ID", "候选编号", "原候选编号", "序号")
                 if label in header), 0,
            )
            additions: list[str] = []
            for finding_id in unresolved:
                existing = rows.get(finding_id)
                if existing:
                    row_index, old_line, _ = existing
                    lines[row_index] = pending_row(finding_id, header, id_col, disposition_column, old_line)
                else:
                    additions.append(pending_row(finding_id, header, id_col, disposition_column))
            if additions:
                insert_at = (table_end + 1) if table_end is not None else len(lines)
                lines[insert_at:insert_at] = additions
            markdown = "\n".join(lines) + ("\n" if markdown.endswith("\n") else "")
        if "模型未提供部分候选处置结论" not in markdown:
            markdown = incomplete_notice + "\n\n" + markdown.lstrip()

    disposition_ids = (all_disposition_ids if table_seen else set()) | set(unresolved)
    unknown = sorted(disposition_ids - expected_details)
    if unknown:
        raise ValueError("Global report has final dispositions without detailed evidence: " + ", ".join(unknown))
    if project_finding_ids:
        # A same-ID detail with a valid final disposition is authoritative. Keep its
        # exact page/context/coordinates; only project-only details are archival.
        detailed_ids = {match.group(1) for match in FINDING.finditer(markdown)}
        legacy_marker = re.compile(
            rf"(?m)^\*\*分项问题复核：(?P<heading>({FINDING_ID_PATTERN})\s+[^*\n]+)\*\*$"
        )
        legacy_ids = {match.group(2) for match in legacy_marker.finditer(markdown)}
        authoritative_ids = (detailed_ids | legacy_ids) & valid_dispositions & project_finding_ids

        # Older regenerated reports may already contain the archival marker. Promote
        # it back when this exact ID now has a valid final disposition; this is an
        # explicit-ID operation, never a title or semantic match.
        markdown = legacy_marker.sub(
            lambda match: "### " + match.group("heading")
            if match.group(2) in authoritative_ids else match.group(0),
            markdown,
        )

        # Keep repeated review prose without creating a second finding heading for
        # the same source candidate in the project appendix.
        markdown = FINDING.sub(
            lambda match: match.group(0)
            if match.group(1) in authoritative_ids else
            "**分项问题复核：" + match.group(0).removeprefix("### ") + "**"
            if match.group(1) in project_finding_ids else match.group(0),
            markdown,
        )
    markdown = normalize_review_reasons(markdown)
    from run_document_audit import normalize_publishable_report
    normalized = normalize_publishable_report(
        markdown, required_rule_ids=rule_ids, ruleset=ruleset,
    )
    identifiers = [match.group(1) for match in FINDING.finditer(normalized)]
    numbers: list[int | str] = []
    for value in identifiers:
        separated = re.fullmatch(r"F-(\d+)-(\d+)", value)
        legacy = re.fullmatch(r"F-000(\d{3})", value)
        canonical = re.fullmatch(r"F-(R\d{2,})-(\d{4,})", value)
        if separated and int(separated.group(1)) == 0:
            numbers.append(int(separated.group(2)))
        elif legacy:
            numbers.append(int(legacy.group(1)))
        elif canonical and (rule_ids is None or canonical.group(1) in set(rule_ids)):
            # Regeneration may receive a previously normalized final report.
            # Preserve its rule-scoped stable ID; do not force it back to the
            # temporary F-000 namespace.
            numbers.append(value)
        elif value in (project_finding_ids or set()):
            # The summary may repeat a project candidate's detailed block so
            # the explicit disposition mapping can be preserved.  It is
            # validated against the project namespace and canonicalized later;
            # it is not a new global finding.
            numbers.append(value)
        else:
            raise ValueError(
                "Global finding IDs must use F-000-<sequence>, F-Rxx-<sequence>, "
                "or an explicitly supplied project finding ID"
            )
    if len(numbers) != len(set(numbers)):
        raise ValueError("Global finding IDs must be unique")
    return normalized


def canonicalize_combined_report(markdown: str) -> str:
    """Keep authoritative main details and demote only duplicate appendix headings."""
    marker = re.search(r"(?m)^#\s+附录：分项目审核原文\s*$", markdown)
    main, appendix = (markdown[:marker.start()], markdown[marker.start():]) if marker else (markdown, "")
    main = _remove_stale_pending_disposition_rows(main)
    valid_ids: set[str] = set()
    in_table = False
    id_col = decision_col = None
    for line in main.splitlines():
        if not line.lstrip().startswith("|"):
            in_table = False
            continue
        cells = [cell.strip().strip("`* ") for cell in line.strip().strip("|").split("|")]
        if "复核结果" in cells:
            in_table = True
            id_col = next(
                (cells.index(label) for label in ("最终问题编号", "最终FID", "序号/FID", "FID", "问题编号", "问题ID", "候选编号")
                 if label in cells),
                None,
            )
            decision_col = next((cells.index(cell) for cell in cells if re.fullmatch(r"复核结果(?:[（(][^）)]*[）)])?", cell)), None)
            continue
        if in_table and id_col is not None and decision_col is not None and max(id_col, decision_col) < len(cells):
            finding = re.search(rf"\b({FINDING_ID_PATTERN})\b", cells[id_col])
            if finding and re.match(r"^(?:成立|待复核|撤回)(?:$|[（(：:\s])", cells[decision_col]):
                valid_ids.add(finding.group(1))
    legacy_marker = re.compile(
        rf"(?m)^\*\*分项问题复核：(?P<heading>({FINDING_ID_PATTERN})\s+[^*\n]+)\*\*$"
    )
    main = legacy_marker.sub(
        lambda match: "### " + match.group("heading")
        if match.group(2) in valid_ids else match.group(0), main,
    )
    appendix = FINDING.sub(
        lambda match: "**分项问题复核：" + match.group(0).removeprefix("### ") + "**"
        if match.group(1) in valid_ids and re.search(rf"(?m)^###\s+{re.escape(match.group(1))}\b", main)
        else match.group(0),
        appendix,
    )
    return main + appendix


def _remove_stale_pending_disposition_rows(markdown: str) -> str:
    """Drop generated pending rows superseded by an exact-ID final disposition.

    ``_check_global`` preserves project candidates by adding pending rows before
    the explicit candidate-to-final mapping is available.  After mapping, those
    rows can share an ID with the authoritative final row.  Only the generated
    blank/placeholder form is removable; substantive pending or conflicting
    rows must remain visible for review.
    """
    lines = markdown.splitlines()
    trailing_newline = markdown.endswith("\n")
    removals: set[int] = set()
    for start, stop in _markdown_table_regions(lines):
        header = [cell.strip().strip("`* ") for cell in lines[start].strip().strip("|").split("|")]
        id_col = next((i for i, cell in enumerate(header) if cell in {"FID", "问题编号", "问题ID", "序号/FID"}), None)
        decision_col = next((i for i, cell in enumerate(header) if cell == "复核结果"), None)
        reason_col = next((i for i, cell in enumerate(header) if cell in {"理由/依据", "复核依据", "理由"}), None)
        if id_col is None or decision_col is None or reason_col is None:
            continue
        rows: list[tuple[int, list[str], str]] = []
        for index in range(start + 2, stop):
            cells = [cell.strip().strip("`* ") for cell in lines[index].strip().strip("|").split("|")]
            if max(id_col, decision_col) >= len(cells):
                continue
            finding = re.search(rf"\b({FINDING_ID_PATTERN})\b", cells[id_col])
            if finding:
                rows.append((index, cells, finding.group(1)))
        final_ids = {
            finding_id for _index, cells, finding_id in rows
            if re.match(r"^(?:成立|撤回)(?:$|[（(：:,，\s])", cells[decision_col])
        }
        for index, cells, finding_id in rows:
            if finding_id not in final_ids or not re.match(r"^待复核(?:$|[（(：:,，\s])", cells[decision_col]):
                continue
            reason = cells[reason_col].strip()
            placeholder_columns = {
                "", "—", "-", "未提供", "无", "N/A", "待补充",
            }
            other_cells_are_placeholders = all(
                index in {id_col, decision_col, reason_col}
                or index >= len(cells)
                or cells[index].strip() in placeholder_columns
                for index in range(len(header))
            )
            generated_reason = reason == "模型未给出明确处置；保留待复核，不推断成立或撤回。"
            if generated_reason and other_cells_are_placeholders:
                removals.add(index)
    cleaned = "\n".join(line for index, line in enumerate(lines) if index not in removals)
    return cleaned + ("\n" if trailing_newline else "")


def _markdown_table_regions(lines: list[str]) -> list[tuple[int, int]]:
    """Return contiguous Markdown table ranges, including header and separator."""
    regions: list[tuple[int, int]] = []
    index = 0
    while index < len(lines):
        if not lines[index].lstrip().startswith("|"):
            index += 1
            continue
        start = index
        while index < len(lines) and lines[index].lstrip().startswith("|"):
            index += 1
        if index - start >= 2:
            regions.append((start, index))
    return regions


def canonicalize_combined_report_after_id_mapping(markdown: str) -> str:
    """Canonicalize explicit candidate mappings without rewriting ordinary IDs."""
    has_mapping_table = bool(re.search(
        r"(?m)^\|[^\n]*(?:原候选|原候选编号)[^\n]*\|[^\n]*"
        r"(?:最终问题编号|最终问题ID|最终编号)[^\n]*\|", markdown,
    ))
    if has_mapping_table:
        markdown = _demote_explicitly_merged_appendix_details(markdown)
        markdown, _ = normalize_published_finding_ids(markdown)
    return canonicalize_combined_report(markdown)


def _demote_explicitly_merged_appendix_details(markdown: str) -> str:
    """Keep one active appendix detail for candidates explicitly mapped to one FID.

    Mapping is the only basis for treating multiple candidate details as one
    finding. Prefer a detail whose source ID is the mapped target. A single
    mapped source detail can stand for a pure rename; multiple mapped sources
    without a target detail remain archival because the workflow cannot choose
    one source block as authoritative.
    """
    mappings, conflicts = _explicit_candidate_mappings(markdown)
    if not mappings:
        return markdown
    appendix_marker = re.search(r"(?m)^#\s+附录：分项目审核原文\s*$", markdown)
    if appendix_marker is None:
        return markdown
    appendix = markdown[appendix_marker.start():]
    headings = list(FINDING.finditer(appendix))
    if len(headings) < 2:
        return markdown

    def endpoint(finding_id: str) -> str | None:
        current = finding_id
        seen: set[str] = set()
        while current in mappings:
            if current in conflicts or current in seen:
                return None
            seen.add(current)
            next_id = mappings[current]
            if next_id == current:
                return current
            current = next_id
        return current

    mapped_targets = {
        target for source, target in mappings.items()
        if source not in conflicts and source != target
    }
    appendix_ids = [match.group(1) for match in headings]
    groups: dict[str, list[tuple[int, str]]] = {}
    for position, finding_id in enumerate(appendix_ids):
        final_id = endpoint(finding_id)
        if final_id is not None and final_id in mapped_targets:
            groups.setdefault(final_id, []).append((position, finding_id))

    demote_positions: set[int] = set()
    for final_id, details in groups.items():
        if len(details) < 2:
            continue
        target_positions = [position for position, finding_id in details if finding_id == final_id]
        if target_positions:
            if len(target_positions) > 1:
                # Multiple target details may describe distinct pages or issues;
                # an explicit alias mapping does not authorize choosing one.
                continue
            preferred = target_positions[0]
        else:
            # Multiple merged sources without the target candidate's own detail
            # do not establish which source block is authoritative. Keep them
            # archival so delivery can report the missing final detail.
            distinct_sources = {finding_id for _position, finding_id in details}
            if len(distinct_sources) > 1:
                demote_positions.update(position for position, _finding_id in details)
                continue
            # A repeated source ID can still represent separate page-level
            # findings. Without the target's own detail, keep the duplicate
            # gate visible instead of choosing one source block arbitrarily.
            continue
        demote_positions.update(position for position, _finding_id in details if position != preferred)
    if not demote_positions:
        return markdown
    occurrence = 0

    def archival_heading(match: re.Match[str]) -> str:
        nonlocal occurrence
        current = occurrence
        occurrence += 1
        return ("**分项问题复核：" + match.group(0).removeprefix("### ") + "**"
                if current in demote_positions else match.group(0))

    appendix = FINDING.sub(archival_heading, appendix)
    return markdown[:appendix_marker.start()] + appendix


def _materials_state(materials: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Record source identifiers and hashes without copying material contents."""
    result = []
    for index, item in enumerate(materials, 1):
        content_hash = hashlib.sha256(str(item.get("content", "")).encode("utf-8")).hexdigest()
        result.append({
            "reference_id": str(item.get("reference_id") or f"M{index:02d}"),
            "filename": item.get("filename"),
            "kind": item.get("kind"),
            "sha256": item.get("sha256"),
            "content_sha256": content_hash,
            **{key: item[key] for key in (
                "source", "attachment_id", "standard_id", "read_error",
            ) if item.get(key) is not None},
        })
    return result


def _materials_for_project(
    materials: list[dict[str, Any]], page_start: int, page_end: int,
) -> list[dict[str, Any]]:
    """Keep page-specific visual evidence and rule-derived transcription eager."""
    selected: list[dict[str, Any]] = []
    for item in materials:
        if item.get("kind") == "docx-table-supplement":
            # Larger supplements are available through the existing evidence catalog.
            if len(item["content"]) <= 3500:
                selected.append(item)
            continue
        if item.get("kind") == "visual-facts":
            group_hits = _materials_for_group(
                [item], set(range(page_start, page_end + 1)), [],
            )
            if group_hits:
                selected.extend(group_hits)
            else:
                raw_content = str(item.get("content") or "")
                if (
                    raw_content.strip()
                    and len(raw_content) <= 6000
                    and not re.search(r"(?:第\s*\d+\s*页|\bPage\s*\d+\b)", raw_content, re.IGNORECASE)
                ):
                    selected.append(item)
            continue
        if item.get("kind") != "visual":
            continue
        content = str(item.get("content") or "")
        parts = re.split(r"(?m)^### Page (\d+)\s*$", content)
        header = parts[0].strip()
        sections: list[str] = []
        for index in range(1, len(parts) - 1, 2):
            page = int(parts[index])
            if page_start <= page <= page_end:
                sections.append(f"### Page {page}\n{parts[index + 1].strip()}")
        if sections:
            selected.append({**item, "content": header + "\n\n" + "\n\n".join(sections)})
        elif len(parts) == 1 and content.strip():
            # When visual review failed or was skipped without per-page headings,
            # eagerly expose the compact status notice so every project stage sees
            # the visual unavailability without an extra evidence roundtrip.
            selected.append({**item, "content": content.strip()})
    return selected


def _materials_for_group(
    materials: list[dict[str, Any]], pages: set[int], facts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Select visual source snippets that overlap this group’s report pages/facts."""
    cited: dict[str, list[dict[str, int]]] = {}
    for fact in facts:
        for citation in fact.get("evidence", []):
            if not isinstance(citation, dict) or not isinstance(citation.get("reference_id"), str):
                continue
            start, end = citation.get("line_start"), citation.get("line_end")
            if type(start) is int and type(end) is int:
                cited.setdefault(citation["reference_id"], []).append({"start": start, "end": end})

    selected: list[dict[str, Any]] = []
    page_ref = re.compile(r"(?:第\s*(\d+)\s*页|\bPage\s*(\d+)\b)", re.IGNORECASE)
    for item in materials:
        kind = item.get("kind")
        if kind not in {"visual", "visual-facts"}:
            continue
        content = str(item.get("content") or "")
        reference_id = str(item.get("reference_id") or "")
        if kind == "visual":
            parts = re.split(r"(?m)^### Page (\d+)\s*$", content)
            header = parts[0].strip()
            sections = [f"### Page {parts[index]}\n{parts[index + 1].strip()}"
                        for index in range(1, len(parts) - 1, 2)
                        if int(parts[index]) in pages]
            if sections:
                selected.append({**item, "content": header + "\n\n" + "\n\n".join(sections)})
            elif len(parts) == 1 and content.strip():
                selected.append({**item, "content": content.strip()})
            continue

        lines = content.splitlines()
        if reference_id in cited:
            selected_lines = sorted({line for span in cited[reference_id]
                                     for line in range(span["start"], span["end"] + 1)
                                     if 1 <= line <= len(lines)})
            text = "\n".join(lines[line - 1] for line in selected_lines)
            if text:
                selected.append({**item, "content": text})
            continue
        page_lines = []
        active_heading = ""
        for line in lines:
            if line.startswith("## "):
                active_heading = line
                continue
            found_pages = {int(a or b) for a, b in page_ref.findall(line)}
            if found_pages & pages:
                if active_heading and (not page_lines or page_lines[-1] != active_heading):
                    page_lines.append(active_heading)
                page_lines.append(line)
        if page_lines:
            selected.append({**item, "content": "\n".join(page_lines)})
    return selected


def _expose_material_body(stage_evidence: Any, evidence_store: Any, material: dict[str, Any]) -> None:
    """Expose only canonical source lines retained in the eager material body."""
    reference_id = str(material.get("reference_id") or "")
    submitted = str(material.get("content") or "")
    if not reference_id or not submitted:
        return
    source_lines = evidence_store.source_text(reference_id).splitlines()
    submitted_lines = submitted.splitlines()
    matched_lines: list[int] = []
    cursor = 0
    previous_match: int | None = None
    pending_blank_lines = 0
    for line in submitted_lines:
        if not line.strip():
            pending_blank_lines += 1
            continue
        match_index = next((index for index in range(cursor, len(source_lines))
                            if source_lines[index] == line), None)
        if match_index is None:
            pending_blank_lines = 0
            continue
        if (previous_match is not None and pending_blank_lines
                and all(not source_line.strip() for source_line in source_lines[previous_match + 1:match_index])
                and match_index - previous_match - 1 <= pending_blank_lines):
            matched_lines.extend(range(previous_match + 2, match_index + 1))
        matched_lines.append(match_index + 1)
        cursor = match_index + 1
        previous_match = match_index
        pending_blank_lines = 0
    for start, end in _integer_runs(matched_lines):
        stage_evidence.expose(reference_id, start, end, "eager")


def _integer_runs(values: list[int]) -> list[tuple[int, int]]:
    """Group only adjacent canonical line numbers without widening exposure."""
    runs: list[tuple[int, int]] = []
    for value in sorted(set(values)):
        if runs and value == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], value)
        else:
            runs.append((value, value))
    return runs


def _completed_project_replay(run_dir: Path | None) -> dict[tuple[str, str, str], tuple[Path, str] | None]:
    """Index immutable model responses from complete projects in the previous frozen run."""
    if run_dir is None:
        return {}
    try:
        workflow = json.loads((run_dir / "workflow.json").read_bytes())
    except (OSError, ValueError):
        return {}
    if not isinstance(workflow, dict) or workflow.get("project_replay_version") != 1:
        return {}
    completed = {str(item["id"]) for item in workflow.get("projects", [])
                 if isinstance(item, dict) and item.get("id") and item.get("status") == "complete"}
    results: dict[tuple[str, str, str], tuple[Path, str] | None] = {}
    raw_dir = (run_dir / "raw-responses").resolve()
    if raw_dir.parent != run_dir.resolve():
        return {}
    for item in workflow.get("requests", []):
        if not isinstance(item, dict) or item.get("status") != "received":
            continue
        project, stage, digest = (str(item.get(key) or "") for key in ("project_id", "stage", "prompt_sha256"))
        if project not in completed or not (stage == f"project-review:{project}" or stage.startswith(f"project-review:{project}:")):
            continue
        target = (run_dir / str(item.get("raw_response_file") or "")).resolve()
        response_hash = str(item.get("response_sha256") or "")
        if target.parent != raw_dir or not re.fullmatch(r"[0-9a-f]{64}", response_hash):
            continue
        key = (project, stage, digest)
        if key not in results:
            results[key] = (target, response_hash)
        elif results[key] is not None and results[key][1] != response_hash:
            results[key] = None
    return results


async def execute_audit(
    report_text: str,
    materials: list[dict[str, Any]],
    page_count: int,
    submit: Submit,
    output_dir: Path,
    on_progress: Progress | None = None,
    *,
    rules_dir: Path | None = None,
    ruleset: Any = None,
    index_artifact: ValidatedIndexArtifact | None = None,
    retry_project_run_dir: Path | None = None,
) -> str:
    """Identify projects, review them concurrently, and request global synthesis.

    All business findings and judgments come from the LLM responses. Local logic
    only slices marked pages, validates response containers, saves originals, and
    assembles the final Markdown.
    """
    if not isinstance(page_count, int) or isinstance(page_count, bool) or page_count < 1:
        raise ValueError("page_count must be a positive integer")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    project_dir = output_dir / "projects"
    project_dir.mkdir(exist_ok=True)
    from audit_evidence import EvidenceStore
    from audit_provenance import StageEvidence

    evidence_store = EvidenceStore(materials, report_text, page_count)
    evidence_catalog = evidence_store.catalog()
    material_catalog = [item for item in evidence_catalog if item.get("reference_id") != "REPORT"]
    material_ids = [item["reference_id"] for item in material_catalog]
    _index_builder, project_builder, summary_builder = _load_builders()
    llm_materials = [
        {**item, "reference_id": material_ids[index - 1]}
        for index, item in enumerate(materials, 1)
    ]
    material_identity = {item["reference_id"]: item for item in llm_materials}
    for catalog_item in evidence_catalog:
        source = material_identity.get(catalog_item.get("reference_id"))
        if source:
            for key in ("source", "standard_id", "source_document_id", "document_id"):
                if source.get(key) is not None:
                    catalog_item[key] = source[key]
    material_state = _materials_state(llm_materials)
    validation_materials = llm_materials
    from audit_materials import material_availability
    availability = material_availability(materials)
    from _rules import load_rules
    active_rules = ruleset or load_rules(Path(rules_dir) if rules_dir is not None else None)
    manifest: dict[str, Any] = {
        "status": "running", "page_count": page_count, "materials": material_state,
        "project_replay_version": 1,
        "material_availability": {"kinds": sorted(availability["kinds"]),
                                  "supports_materials": availability["supports_materials"],
                                  "supporting_files": availability["supporting_files"],
                                  "unreadable_supporting_files": availability["unreadable_supporting_files"]},
        "index": {"status": "pending", "attempts": []},
        "projects": [], "summary": {"status": "pending", "attempts": []}, "requests": [],
        "stage_provenance": {}, "rule_ids": list(active_rules.ids),
        "unavailable_project_scopes": [], "coverage_file": "coverage.json",
    }
    manifest_path = output_dir / "workflow.json"
    coverage_path = output_dir / "coverage.json"
    replay = _completed_project_replay(retry_project_run_dir)

    def persist_coverage() -> None:
        coverage = _coverage_ledger(
            page_count, manifest.get("projects", []), active_rules,
            _compact_evidence_snapshot(evidence_store.snapshot()),
            requests=manifest.get("requests", []),
            cross_review_record=manifest.get("cross_review", {}),
            stage_provenance=manifest.get("stage_provenance", {}),
        )
        coverage["stage_provenance"] = manifest.get("stage_provenance", {})
        coverage["index"] = manifest.get("index", {"status": "missing"})
        coverage["cross_group_plan"] = manifest.get("cross_group_plan", {"status": "pending"})
        coverage["project_provenance"] = {
            str(record["id"]): record.get("provenance", {"status": "missing"})
            for record in manifest.get("projects", [])
        }
        coverage["summary_stage"] = {
            "status": manifest.get("summary", {}).get("status", "missing"),
            "request_sequences": [request.get("sequence") for request in manifest.get("requests", [])
                                  if request.get("stage") == "summary"
                                  or (isinstance(request.get("stage"), str)
                                      and request["stage"].startswith("summary:"))],
        }
        coverage["cross_review_provenance"] = manifest.get("cross_review", {}).get(
            "provenance", {"status": "missing"},
        )
        _save_json(coverage_path, coverage)

    persist_coverage()
    _save_json(manifest_path, manifest)

    async def send(
        stage: str, prompt: str, response_path: Path, source_pages: list[int],
        source_materials: list[str], *, scope_id: str | None = None,
        project_id: str | None = None,
        stage_hint: str | None = None,
    ) -> str:
        prompt_sha256 = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        retryable_error_codes = {"text_model_incomplete", "text_model_empty"}
        for attempt in (1, 2):
            started_at = datetime.now(timezone.utc).isoformat()
            started_clock = time.perf_counter()
            request_record = {
                "stage": stage,
                "attempt": attempt,
                "source_pages": source_pages,
                "scope_id": scope_id,
                "project_id": project_id,
                "response_file": str(response_path.relative_to(output_dir)),
                "source_materials": source_materials,
                "prompt_sha256": prompt_sha256,
                "prompt_characters": len(prompt),
                "started_at": started_at,
                "status": "running",
            }
            manifest["requests"].append(request_record)
            request_sequence = len(manifest["requests"])
            request_record["sequence"] = request_sequence
            _save_json(manifest_path, manifest)
            try:
                raw = None
                saved = replay.get((project_id or "", stage, prompt_sha256))
                if saved is not None and attempt == 1:
                    try:
                        original = saved[0].read_bytes()
                        if hashlib.sha256(original).hexdigest() == saved[1]:
                            raw = original.decode("utf-8")
                            request_record["reused"] = True
                    except (OSError, UnicodeDecodeError):
                        pass
                if raw is None:
                    stage_token = CURRENT_AUDIT_STAGE.set(stage_hint or stage)
                    try:
                        raw = await submit(prompt)
                    finally:
                        CURRENT_AUDIT_STAGE.reset(stage_token)
                if not isinstance(raw, str):
                    raise TypeError("submit callback must return a string")
                response_sha256 = hashlib.sha256(raw.encode("utf-8")).hexdigest()
                raw_response_path = output_dir / "raw-responses" / (
                    f"{request_sequence:05d}-attempt-{attempt:02d}{response_path.suffix or '.txt'}"
                )
                raw_response_path.parent.mkdir(parents=True, exist_ok=True)
                raw_response_path.write_bytes(raw.encode("utf-8"))
                request_record["raw_response_file"] = str(raw_response_path.relative_to(output_dir))
                request_record["response_sha256"] = response_sha256
                request_record["response_characters"] = len(raw)
                if not raw.strip():
                    request_record.update(
                        status="failed", error_code="text_model_empty",
                    )
                    if attempt == 1:
                        continue
                    raise RuntimeError("Text model returned an empty response after retry")
                response_path.parent.mkdir(parents=True, exist_ok=True)
                response_path.write_bytes(raw.encode("utf-8"))
                request_record["status"] = "received"
                request_record["completed_at"] = datetime.now(timezone.utc).isoformat()
                request_record["duration_seconds"] = round(time.perf_counter() - started_clock, 3)
                return raw
            except asyncio.CancelledError:
                request_record["status"] = "cancelled"
                request_record["completed_at"] = datetime.now(timezone.utc).isoformat()
                request_record["duration_seconds"] = round(time.perf_counter() - started_clock, 3)
                raise
            except Exception as exc:
                error_code = getattr(exc, "code", None)
                retryable = isinstance(error_code, str) and error_code in retryable_error_codes
                if retryable:
                    request_record["error_code"] = error_code
                request_record["status"] = "failed"
                request_record["error_type"] = type(exc).__name__
                if attempt == 1 and retryable:
                    continue
                raise
            finally:
                request_record.setdefault("completed_at", datetime.now(timezone.utc).isoformat())
                request_record.setdefault("duration_seconds", round(time.perf_counter() - started_clock, 3))
                _save_json(manifest_path, manifest)
                persist_coverage()
        raise RuntimeError("Text model request exhausted its retry budget")

    evidence_repairs: set[tuple[str, str]] = set()

    async def run_evidence_stage(
        stage: str, base_prompt: str, response_stem: str, canonical_path: Path,
        source_pages: list[int], source_materials: list[str], evidence_store: Any,
        stage_evidence: Any, summary_catalog_state: dict[str, dict[str, Any]] | None = None,
        project_id: str | None = None,
        stage_hint: str | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Resolve successive evidence requests with one format correction per audit stage."""
        collected: list[dict[str, Any]] = []
        collected_keys: set[tuple[str, str, str, str, str]] = set()
        seen_requests: set[str] = set()
        repeated_without_progress: set[str] = set()
        round_index = 0
        prompt = base_prompt
        request_source_pages = set(source_pages)
        while True:
            raw_path = output_dir / f"{response_stem}-round-{round_index:03d}-raw.md"
            raw = await send(stage if round_index == 0 else f"{stage}:evidence-{round_index:03d}",
                             prompt, raw_path, sorted(request_source_pages), source_materials,
                             scope_id=stage_evidence.stage_id, project_id=project_id,
                             stage_hint=stage_hint if round_index == 0 else None)
            for repair_response in (False, True):
                try:
                    requests = _parse_evidence_requests(raw)
                    if repair_response and requests is None:
                        raise ValueError("Correction must return an evidence_requests object")
                    break
                except ValueError as exc:
                    manifest.setdefault("evidence_protocol_errors", []).append({
                        "stage": stage, "error": str(exc),
                        "response_file": str(raw_path.relative_to(output_dir)),
                    })
                    _save_json(manifest_path, manifest)
                    repair_key = (stage, hashlib.sha256(raw.encode("utf-8")).hexdigest())
                    if repair_response or repair_key in evidence_repairs:
                        raise RuntimeError(f"Evidence request correction exhausted for {stage}: {exc}") from exc
                    evidence_repairs.add(repair_key)
                    repair_prompt = render_prompt_template("evidence-request-repair.md", ERROR=str(exc), RAW=raw)
                    raw_path = output_dir / f"{response_stem}-round-{round_index:03d}-evidence-repair.md"
                    raw = await send(f"{stage}:evidence-repair", repair_prompt, raw_path,
                                     [], [], scope_id=stage_evidence.stage_id, project_id=project_id)
            if requests is None:
                canonical_path.parent.mkdir(parents=True, exist_ok=True)
                canonical_path.write_bytes(raw.encode("utf-8"))
                return raw, collected
            resolved_round = []
            for request in requests:
                request_key = json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                resolve_started = time.perf_counter()
                if request_key in seen_requests:
                    if request_key in repeated_without_progress:
                        manifest.setdefault("evidence_protocol_errors", []).append({
                            "stage": stage, "request": request,
                            "error": "model_repeated_request_after_no_new_content_notice",
                        })
                        _save_json(manifest_path, manifest)
                        raise RuntimeError("evidence protocol repeated the same request without progress")
                    repeated_without_progress.add(request_key)
                    response = {
                        "reference_id": request["reference_id"], "operation": request["operation"],
                        "content": "", "locations": [], "error": "no_new_content_for_repeated_request",
                    }
                else:
                    seen_requests.add(request_key)
                    response = evidence_store.resolve(request)
                response = dict(response)
                response["request"] = request
                stage_evidence.record_resolution(response)
                stage_ledger = manifest.setdefault("stage_provenance", {}).setdefault(
                    stage_evidence.stage_id, {},
                )
                resolved_pages = set(stage_ledger.get("resolved_source_pages", []))
                if request.get("reference_id") == "REPORT" and response.get("status") == "ok":
                    for location in [*(response.get("locations") or []),
                                     *(response.get("matched_locations") or [])]:
                        for position in location.get("source_position", []):
                            page = position.get("page") if isinstance(position, dict) else None
                            if type(page) is int:
                                resolved_pages.add(page)
                                request_source_pages.add(page)
                stage_ledger["resolved_source_pages"] = sorted(resolved_pages)
                _save_stage_evidence(
                    output_dir, stage_evidence, manifest, stage_ledger.get("rule_definitions"),
                )
                response["request_sha256"] = hashlib.sha256(request_key.encode("utf-8")).hexdigest()
                response["resolved_at"] = datetime.now(timezone.utc).isoformat()
                response["resolve_duration_seconds"] = round(time.perf_counter() - resolve_started, 6)
                digest = response.get("content_sha256")
                response_key = (request_key, str(digest or ""), str(response.get("content") or ""),
                                json.dumps(response.get("locations") or [], sort_keys=True, ensure_ascii=False),
                                str(response.get("error") or ""))
                if response_key not in collected_keys:
                    collected_keys.add(response_key)
                    response_path = output_dir / "evidence" / f"{response_stem}-{round_index + 1:03d}-{len(resolved_round) + 1:03d}.json"
                    response_path.parent.mkdir(parents=True, exist_ok=True)
                    response["response_file"] = str(response_path.relative_to(output_dir))
                    response_path.write_text(json.dumps(response, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    collected.append(response)
                resolved_round.append({key: value for key, value in response.items() if key != "_key"})
            round_index += 1
            prompt_evidence = _model_evidence(collected)
            prompt = build_evidence_continuation_prompt(
                base_prompt, prompt_evidence, stage_evidence.catalog(),
            )
            if summary_catalog_state is not None:
                updated = extend_summary_catalog(
                    summary_catalog_state, "summary", collected, evidence_store, rule_ids,
                )
                summary_catalog_state.clear()
                summary_catalog_state.update(updated)
                prompt = append_prompt_catalog(prompt, summary_catalog_state)
            if any(item.get("error") == "no_new_content_for_repeated_request" for item in resolved_round):
                prompt += "\n\n" + (Path(__file__).resolve().parent.parent / "references" / "prompts" / "evidence-no-new-content.md").read_text(encoding="utf-8").strip()
            manifest.setdefault("evidence_rounds", []).append({
                "stage": stage, "round": round_index, "request_count": len(requests),
                "evidence_files": [item.get("response_file") for item in collected if item.get("response_file")],
                "requested_at": datetime.now(timezone.utc).isoformat(),
            })
            _save_json(manifest_path, manifest)
            persist_coverage()

    try:
        page_map = _pages(report_text, page_count)
        rule_ids = active_rules.ids
        rule_severities = active_rules.severity
        manifest["rule_ids"] = rule_ids
        from audit_index import build_index_artifact, validate_index_artifact

        if index_artifact is None:
            try:
                index_artifact = await build_index_artifact(
                    report_text, page_count, submit, output_dir, on_progress,
                    rules_dir=rules_dir, ruleset=active_rules,
                    **({"retry_run_dir": retry_project_run_dir} if retry_project_run_dir else {}),
                )
            except BaseException:
                stage_manifest_path = output_dir / "index" / "index-stage.json"
                if stage_manifest_path.is_file():
                    try:
                        stage_manifest = json.loads(stage_manifest_path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        stage_manifest = {}
                    if isinstance(stage_manifest.get("index"), dict):
                        manifest["index"] = _prefix_index_workflow_paths(stage_manifest["index"])
                    if isinstance(stage_manifest.get("requests"), list):
                        manifest["requests"].extend(stage_manifest["requests"])
                _save_json(manifest_path, manifest)
                persist_coverage()
                raise
        index = validate_index_artifact(
            index_artifact, report_text, page_count, active_rules, output_dir,
        )
        artifact_requests = json.loads(json.dumps(index_artifact.requests, ensure_ascii=False))
        manifest["requests"].extend(artifact_requests)
        manifest["index"] = _prefix_index_workflow_paths(index_artifact.index_manifest)
        manifest["index"]["status"] = "complete"
        _save_json(output_dir / "index.json", index)
        _save_json(manifest_path, manifest)

        projects = index["projects"]
        first_project_page = min((item["page_start"] for item in projects), default=page_count + 1)
        frontmatter = "\n\n".join(page_map[number] for number in range(1, first_project_page))
        attachment_part_rows = evidence_store.prefetch_attachment_part_rows(frontmatter or page_map.get(1, ""))
        records = []
        for project_index, project in enumerate(projects, 1):
            records.append({
                **project, "project_index": project_index,
                "source_pages": [project["page_start"], project["page_end"]],
                "source_materials": [item["reference_id"] for item in validation_materials],
                "response_file": f"projects/{project_index:03d}-raw.md",
                "status": "pending", "attempts": [],
            })
        manifest["projects"] = records
        _save_json(manifest_path, manifest)
        persist_coverage()

        # P1-1b: Dynamic precheck execution using active rules' execution plan & preprocessed indices
        precheck_started = time.perf_counter()
        active_execution_plan: dict[str, Any] = {}
        precheck_facts_payload: dict[str, Any] = {}
        precheck_facts_markdown = ""
        try:
            def _execute_local_precheck_sync() -> tuple[dict[str, Any], dict[str, Any], str, int]:
                from audit_operators import run_active_operators
                from rule_analyzer import analyze_rules_heuristic_baseline

                plan_candidate = (Path(rules_dir) / "selected" / "execution_plan.json") if rules_dir else None
                if plan_candidate is not None and plan_candidate.is_file():
                    exec_plan = json.loads(plan_candidate.read_text(encoding="utf-8"))
                else:
                    exec_plan = analyze_rules_heuristic_baseline(list(active_rules.rules.values()))
                std_indices: dict[str, dict[str, Any]] = {}
                led_indices: dict[str, dict[str, Any]] = {}
                for mat in llm_materials:
                    idx_path_str = mat.get("preprocessed_index")
                    if isinstance(idx_path_str, str) and Path(idx_path_str).is_file():
                        try:
                            loaded_idx = json.loads(Path(idx_path_str).read_text(encoding="utf-8"))
                            if loaded_idx.get("kind") == "standard":
                                std_indices[mat["reference_id"]] = loaded_idx
                            elif loaded_idx.get("kind") == "ledger":
                                led_indices[mat["reference_id"]] = loaded_idx
                        except Exception:
                            pass
                facts_payload, facts_md = run_active_operators(
                    report_text,
                    page_count,
                    llm_materials,
                    active_operators=exec_plan.get("active_operators") or None,
                    standard_indices=std_indices or None,
                    ledger_indices=led_indices or None,
                )
                _save_json(output_dir / "precheck-facts.json", facts_payload)
                (output_dir / "precheck-facts.md").write_text(facts_md, encoding="utf-8")
                return exec_plan, facts_payload, facts_md, len(std_indices) + len(led_indices)

            (
                active_execution_plan,
                precheck_facts_payload,
                precheck_facts_markdown,
                reused_idx_cnt,
            ) = await run_bg_audit(_execute_local_precheck_sync)
            manifest["precheck"] = {
                "status": "complete",
                "duration_seconds": round(time.perf_counter() - precheck_started, 3),
                "active_operators": list((precheck_facts_payload.get("operators") or {}).keys()),
                "execution_plan_summary": active_execution_plan.get("summary", {}),
                "reused_preprocessed_indices": reused_idx_cnt,
            }
        except Exception as _precheck_exc:
            manifest["precheck"] = {"status": "skipped", "error": type(_precheck_exc).__name__}

        precheck_prompt_block = (
            "\n\n---\n\n# 本地确定性预检客观事实（供复核参考，最终规则判定仍以原文及授权资料为准）\n"
            + precheck_facts_markdown
            if precheck_facts_markdown.strip()
            else ""
        )
        admin_direct_rules: dict[str, dict[str, Any]] = {
            str(item.get("rule_id")): item
            for item in active_execution_plan.get("rules", [])
            if isinstance(item, dict) and item.get("audit_track") == "code_direct" and item.get("admin_approved_direct")
        }
        if admin_direct_rules:
            manifest["precheck"]["admin_direct_rule_ids"] = sorted(admin_direct_rules)
            direct_note_lines = [
                "\n\n## 管理员已审批启用确定性直判的规则（可直接采信上述客观预检结论，无需重复推理）"
            ]
            for rid, rinfo in sorted(admin_direct_rules.items()):
                ops = [op["name"] for op in rinfo.get("operators", []) if isinstance(op, dict) and op.get("name")]
                summaries = [
                    str((precheck_facts_payload.get("operators") or {}).get(op, {}).get("summary") or "")
                    for op in ops
                ]
                direct_note_lines.append(f"- `{rid}`（算子 {', '.join(ops)}）：{'；'.join(s for s in summaries if s)}")
            precheck_prompt_block += "\n".join(direct_note_lines) + "\n"

        is_prod_prompts = getattr(project_builder, "__module__", "") == "audit_project_prompts"
        zero_project_fast_enabled = (
            os.environ.get("AUDIT_ZERO_PROJECT_FAST_PASS", "1").strip().lower() not in {"0", "false", "no"}
        )
        single_skip_cross_enabled = (
            os.environ.get("AUDIT_SINGLE_PROJECT_SKIP_CROSS", "1").strip().lower() not in {"0", "false", "no"}
        )
        is_single_project_unified = is_prod_prompts and single_skip_cross_enabled and len(projects) == 1

        # Fast exit for 0-project documents: skip project-review, cross-review, and summary LLM calls completely
        if is_prod_prompts and zero_project_fast_enabled and len(projects) == 0:
            zero_t0 = time.monotonic()
            local_report_no = str(
                (precheck_facts_payload.get("operators") or {})
                .get("report_id_consistency", {})
                .get("primary_id") or ""
            ).strip()
            no_proj_reason = str(index.get("no_projects_reason") or "未识别到检测项目章节").strip()
            zero_raw = render_zero_project_report(
                active_rules=active_rules,
                rule_severities=rule_severities,
                no_projects_reason=no_proj_reason,
                report_no=local_report_no,
            )
            checked_zero = _check_global(
                _markdown(zero_raw, "Global summary"),
                rule_ids,
                rule_severities,
                project_finding_ids=set(),
                ruleset=active_rules,
            )
            zero_rule_resps = _extract_rule_responses(checked_zero, active_rules, full_report=True)
            zero_find_disps = extract_final_finding_dispositions(checked_zero)
            clean_zero, _, _, zero_prov_errors = validate_summary_provenance(
                checked_zero,
                rule_ids,
                set(),
                zero_rule_resps,
                zero_find_disps,
                {},
                {},
                set(),
                set(),
                available_source_ids={"REPORT", *(item["reference_id"] for item in validation_materials)},
            )
            if not zero_prov_errors:
                (output_dir / "audit-main-raw.md").write_bytes(zero_raw.encode("utf-8"))
                skipped_cross_rows = {
                    rid: {
                        "status": "responded",
                        "result": "不适用",
                        "basis": "报告未识别到检测项目章节，无需执行分项及跨项目核查。",
                    }
                    for rid in rule_ids
                }
                manifest["projects"] = []
                manifest["cross_group_plan"] = {
                    "status": "skipped",
                    "mode": "zero_projects_skip",
                    "duration_seconds": 0.0,
                    "group_count": 0,
                    "fact_count": 0,
                    "unassigned_page_count": page_count,
                    "plan_file": None,
                    "errors": [],
                    "attempts": [],
                }
                manifest["cross_groups"] = []
                manifest["cross_review"] = {
                    "status": "skipped",
                    "mode": "zero_projects_skip",
                    "response_file": None,
                    "finding_ids": [],
                    "duration_seconds": 0.0,
                    "rule_responses": skipped_cross_rows,
                    "rule_warnings": [],
                    "group_plan_file": None,
                    "group_count": 0,
                    "groups": [],
                    "attempts": [],
                    "provenance": {
                        "status": "complete",
                        "contract_file": None,
                        "contract_errors": [],
                        "pending_reason": None,
                        "attempts": [],
                        "groups": [],
                        "affected_rule_ids": [],
                        "affected_finding_ids": [],
                        "material_dispositions": [],
                        "facts": [],
                        "unresolved_facts": [],
                        "evidence_file": None,
                    },
                }
                manifest["summary"] = {
                    "status": "complete",
                    "mode": "local_zero_project_fast_path",
                    "duration_seconds": round(time.monotonic() - zero_t0, 3),
                    "dedup_merged_count": 0,
                    "completed_response_file": "audit-main-raw.md",
                    "attempts": [{
                        "response_file": "audit-main-raw.md",
                        "status": "complete",
                        "mode": "local_zero_project_fast_path",
                    }],
                }
                manifest["project_rule_warnings"] = []
                manifest["warnings"] = []
                manifest["status"] = "complete"
                manifest["report_file"] = "audit.md"
                combined_zero = (
                    clean_zero.rstrip()
                    + "\n\n# 附录：分项目审核原文\n\n本报告未识别到检测项目章节，已直接跳过分项及跨项目核查。\n"
                )
                target = output_dir / "audit.md"
                temp = output_dir / "audit.md.tmp"
                temp.write_text(combined_zero, encoding="utf-8")
                temp.replace(target)
                coverage = _coverage_ledger(
                    page_count, [], active_rules, _compact_evidence_snapshot(evidence_store.snapshot()),
                    cross_review="", requests=manifest.get("requests", []),
                    cross_review_record=manifest["cross_review"],
                    stage_provenance=manifest.get("stage_provenance", {}),
                )
                coverage["index"] = manifest.get("index", {"status": "complete"})
                coverage["unavailable_project_scopes"] = []
                coverage["cross_group_plan"] = manifest["cross_group_plan"]
                coverage["cross_rule_dispositions"] = []
                coverage["cross_review_pages"] = []
                coverage["project_provenance"] = {}
                coverage["cross_review_provenance"] = manifest["cross_review"]["provenance"]
                coverage["summary_rules"] = zero_rule_resps
                coverage["summary_stage"] = {"status": "complete", "request_sequences": []}
                _save_json(coverage_path, coverage)
                manifest["coverage_file"] = "coverage.json"
                _save_json(manifest_path, manifest)
                await _emit(on_progress, "summary", 1, 1, "未识别到检测项目，已快速生成审核结论")
                await _emit(on_progress, "complete", 1, 1, "审核完成")
                return combined_zero

        completed = 0

        async def review_one(project_index: int, project: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
            nonlocal completed
            review_started = time.perf_counter()
            project_pages = list(range(project["page_start"], project["page_end"] + 1))
            selected_text = "\n\n".join(page_map[number] for number in project_pages)
            trailing_pages = (
                list(range(project["page_end"] + 1, page_count + 1))
                if is_single_project_unified
                else []
            )
            backmatter_text = "\n\n".join(page_map[number] for number in trailing_pages) if trailing_pages else ""
            eager_project_materials = _materials_for_project(
                llm_materials,
                1 if is_single_project_unified else project["page_start"],
                page_count if is_single_project_unified else project["page_end"],
            )
            stage_id = f"project-review:{project['id']}"
            project_rule_definitions = rule_definition_manifest(active_rules)
            manifest.setdefault("stage_provenance", {}).setdefault(stage_id, {})[
                "rule_definitions"
            ] = project_rule_definitions
            _save_json(manifest_path, manifest)
            stage_evidence = StageEvidence(stage_id, evidence_store)
            eager_pages = (
                list(range(1, page_count + 1))
                if is_single_project_unified
                else sorted(set(range(1, first_project_page)) | set(project_pages))
            )
            if is_single_project_unified:
                record["source_pages"] = [1, page_count]
            try:
                for span in evidence_store.source_ranges("REPORT", eager_pages):
                    stage_evidence.expose("REPORT", span["line_start"], span["line_end"], "eager")
            except (KeyError, ValueError):
                # Report text without canonical page spans remains unproven for citations.
                pass
            for material in eager_project_materials:
                try:
                    _expose_material_body(stage_evidence, evidence_store, material)
                except KeyError:
                    # A transformed or non-canonical body cannot authorize source citations.
                    continue
            prefetch_text = report_text if is_single_project_unified else selected_text
            prefetched_evidence = evidence_store.prefetch_excel_matches(
                prefetch_text,
                [item["reference_id"] for item in llm_materials if item.get("kind") in {"standard", "ledger"}],
            )
            supplement_refs = [item["reference_id"] for item in llm_materials if item.get("kind") == "supplement"]
            if supplement_refs:
                prefetched_evidence.extend(
                    evidence_store.prefetch_supplement_matches(
                        str(project.get("title") or project.get("name") or ""),
                        supplement_refs,
                    )
                )
            for prefetched_item in prefetched_evidence:
                stage_evidence.record_resolution(prefetched_item)
            if is_single_project_unified and attachment_part_rows:
                for part_row in attachment_part_rows:
                    stage_evidence.record_resolution(part_row)
            record["source_materials"] = [item["reference_id"] for item in validation_materials]
            extra_builder_kwargs: dict[str, Any] = {}
            if rules_dir is not None:
                extra_builder_kwargs["rules_dir"] = rules_dir
            if is_single_project_unified:
                extra_builder_kwargs["backmatter"] = backmatter_text
                extra_builder_kwargs["single_project_unified"] = True
                extra_builder_kwargs["total_page_count"] = page_count
            prompt = project_builder(
                project, selected_text, frontmatter, eager_project_materials, project_index,
                ruleset=active_rules,
                material_catalog=evidence_catalog,
                exposure_map=stage_evidence.catalog(),
                **extra_builder_kwargs,
            )
            if precheck_prompt_block and is_prod_prompts:
                prompt += precheck_prompt_block
            last_error: ValueError | None = None
            previous_raw: str | None = None
            previous_valid_markdown: str | None = None
            normalized: str | None = None
            prior_evidence: list[dict[str, Any]] = list(prefetched_evidence)
            contract_attempts: list[dict[str, Any]] = []
            try:
                for attempt in range(2):
                    name = f"{project_index:03d}-raw.md" if attempt == 0 else f"{project_index:03d}-retry-raw.md"
                    entry = {"response_file": f"projects/{name}", "status": "pending"}
                    record["attempts"].append(entry)
                    contract_only_retry = bool(attempt == 1 and previous_valid_markdown)
                    incremental_prompt = (
                        _build_incremental_json_repair_prompt(
                            "audit_contract",
                            str(last_error or "格式不符合要求"),
                            previous_raw or "",
                            stage_evidence.catalog(),
                        )
                        if (contract_only_retry and getattr(project_builder, "__module__", "") == "audit_project_prompts")
                        else None
                    )
                    if incremental_prompt is not None:
                        request_prompt = incremental_prompt
                    else:
                        request_prompt = prompt if attempt == 0 else _format_retry_prompt(
                            prompt, last_error or "格式不符合要求", previous_raw or "", "project-review"
                        )
                        if contract_only_retry:
                            request_prompt += _CONTRACT_ONLY_REPAIR_HINT
                        if prior_evidence:
                            request_prompt = build_evidence_continuation_prompt(
                                request_prompt, _model_evidence(prior_evidence), stage_evidence.catalog(),
                            )
                    await _emit(
                        on_progress, "project-review", completed, max(1, len(projects)),
                        f"审核检测项目 {project['id']}（{'增量修复' if contract_only_retry else f'第{attempt + 1}次'}）",
                    )
                    raw, evidence_rounds = await run_evidence_stage(
                        f"project-review:{project['id']}", request_prompt,
                        str(Path("projects") / (f"{project_index:03d}" + ("" if attempt == 0 else "-retry"))),
                        project_dir / name,
                        eager_pages,
                        [item["reference_id"] for item in validation_materials], evidence_store,
                        stage_evidence, project_id=str(project["id"]),
                        stage_hint=f"project-review:{project['id']}:contract-repair" if contract_only_retry else None,
                    )
                    if contract_only_retry:
                        raw = _splice_only_fenced_block(raw, previous_valid_markdown, "audit_contract")
                        (project_dir / name).write_bytes(raw.encode("utf-8"))
                    raw = _normalize_contract_json_safe(raw, "audit_contract", expected_rule_ids=rule_ids)
                    prior_evidence.extend(evidence_rounds)
                    entry["status"] = "received"
                    try:
                        clean_raw = re.sub(r"```audit_contract\s*\n.*?\n```", "", raw, flags=re.DOTALL).strip()
                        normalized = _markdown(clean_raw, f"Project {project['id']}")
                        normalized, rule_warnings = normalize_project_rule_table(
                            normalized, active_rules, validation_materials,
                        )
                        normalized = normalize_review_reasons(normalized)
                        current_responses = _extract_rule_responses(normalized, active_rules, rule_warnings)
                        rule_results = {rule_id: response.get("result", "REVIEW")
                                        for rule_id, response in current_responses.items()}
                        if is_prod_prompts:
                            raw = _autofill_pass_rule_report_evidence(
                                raw,
                                rule_results,
                                stage_evidence,
                                rule_responses=current_responses,
                                ruleset=active_rules,
                                expected_rule_ids=rule_ids,
                            )
                        clean_raw, parsed_contract, contract_errors = stage_evidence.validate_contract(
                            raw, rule_ids, material_ids, rule_results,
                        )
                        normalized = _markdown(clean_raw, f"Project {project['id']}")
                        normalized, rule_warnings = normalize_project_rule_table(
                            normalized, active_rules, validation_materials,
                        )
                        normalized = normalize_review_reasons(normalized)
                        declared_contract_materials: set[str] = set()
                        if isinstance(parsed_contract, dict):
                            used_contract_materials: set[str] = set()
                            if isinstance(parsed_contract.get("materials"), list):
                                for item in parsed_contract["materials"]:
                                    if (
                                        isinstance(item, dict)
                                        and isinstance(item.get("reference_id"), str)
                                        and item.get("status") in {
                                            "used", "not_applicable", "unavailable",
                                            "no_match", "no_matches", "read_failure", "unreadable",
                                        }
                                        and str(item.get("reason") or "").strip()
                                    ):
                                        declared_contract_materials.add(item["reference_id"])
                                        if item.get("status") == "used":
                                            used_contract_materials.add(item["reference_id"])
                            # Unused materials do not require forced prose mention in project Markdown.
                            for material_id in material_ids:
                                if material_id not in used_contract_materials:
                                    declared_contract_materials.add(material_id)
                        identifiers = _check_project(
                            normalized, project_index, validation_materials, rule_severities,
                            selected_rules=getattr(active_rules, "selection_mode", "builtin") == "authorized_documents",
                            contract_materials=declared_contract_materials or None,
                        )
                        contract_file = None
                        if parsed_contract is not None:
                            contract_path = output_dir / "contracts" / f"project-{project_index:03d}-attempt-{attempt + 1:02d}.json"
                            contract_path.parent.mkdir(parents=True, exist_ok=True)
                            _save_json(contract_path, parsed_contract)
                            contract_file = str(contract_path.relative_to(output_dir))
                        contract_attempts.append({
                            "attempt": attempt + 1, "contract_file": contract_file,
                            "errors": contract_errors, "evidence": stage_evidence.snapshot(),
                        })
                        if contract_errors and attempt == 0:
                            entry.update(status="invalid_contract", contract_errors=contract_errors)
                            last_error = ValueError("Audit contract validation failed: " + "; ".join(contract_errors))
                            previous_raw = raw
                            previous_valid_markdown = clean_raw
                            record["provenance"] = {
                                "status": "repair_pending", "contract_file": contract_file,
                                "contract_errors": contract_errors, "attempts": contract_attempts,
                                "rule_definitions": project_rule_definitions,
                                "evidence_file": _save_stage_evidence(
                                    output_dir, stage_evidence, manifest, project_rule_definitions,
                                ),
                            }
                            _save_json(manifest_path, manifest)
                            continue
                        provenance_status = "complete"
                        affected_rule_errors: dict[str, list[str]] = {}
                        if contract_errors:
                            affected_rule_errors = _contract_error_rules(
                                contract_errors, parsed_contract, rule_ids, rule_results,
                            )
                            normalized = _demote_contract_affected(
                                normalized, affected_rule_errors, contract_errors, "项目审核",
                            )
                            provenance_status = "needs_review"
                        contract_material_dispositions, contract_facts = _contract_indices(parsed_contract)
                        entry["status"] = "complete" if provenance_status == "complete" else "needs_review"
                        record.update(
                            status=provenance_status,
                            response_file=f"projects/{name}",
                            completed_response_file=f"projects/{name}",
                            final_sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                            issue_ids=identifiers,
                            markdown=normalized,
                            rule_warnings=rule_warnings,
                            rule_responses=_extract_rule_responses(normalized, active_rules, rule_warnings),
                            evidence_round_count=len(evidence_rounds),
                            provenance={
                                "status": provenance_status, "contract_file": contract_file,
                                "contract_errors": contract_errors, "attempts": contract_attempts,
                                "pending_reason": _contract_pending_reason(contract_errors) if contract_errors else None,
                                "affected_rule_ids": sorted(affected_rule_errors),
                                "affected_finding_ids": _contract_affected_finding_ids(normalized),
                                "material_dispositions": contract_material_dispositions,
                                "facts": contract_facts,
                                "rule_definitions": project_rule_definitions,
                                "evidence_file": _save_stage_evidence(
                                    output_dir, stage_evidence, manifest, project_rule_definitions,
                                ),
                            },
                            duration_seconds=round(time.perf_counter() - review_started, 3),
                        )
                        _save_json(manifest_path, manifest)
                        persist_coverage()
                        await _emit(
                            on_progress, "project-review",
                            min(len(projects), completed + 1), max(1, len(projects)),
                            f"项目 {project['id']} 审核完成",
                        )
                        return {"project_id": project["id"], "project_index": project_index,
                                "markdown": normalized}
                    except ValueError as exc:
                        entry["status"] = "invalid_format"
                        entry["error_type"] = type(exc).__name__
                        entry["error"] = str(exc)
                        last_error = exc
                        previous_raw = raw
                        _save_json(manifest_path, manifest)
                        if attempt:
                            raise
                raise ValueError(f"Project {project['id']} response failed validation")
            except asyncio.CancelledError:
                record["status"] = "cancelled"
                record["error_type"] = "CancelledError"
                record["failure_kind"] = "cancelled"
                record["failure_reason"] = _project_failure_reason(
                    record["failure_kind"], str(project["id"]), manifest["requests"],
                )
                record["failure_scope"] = _project_failure_scope(
                    project, record, active_rules, manifest["requests"],
                )
                manifest["unavailable_project_scopes"].append(record["failure_scope"])
                _save_json(manifest_path, manifest)
                persist_coverage()
                raise
            except Exception as exc:
                record["status"] = "failed"
                record["error_type"] = type(exc).__name__
                record["duration_seconds"] = round(time.perf_counter() - review_started, 3)
                error_code = getattr(exc, "code", None)
                if isinstance(error_code, str):
                    record["error_code"] = error_code
                record["internal_error"] = str(exc)
                if isinstance(exc, ValueError):
                    record["error"] = str(exc)
                record["failure_kind"] = (
                    "invalid_return" if any(item.get("status") == "invalid_format"
                                             for item in record.get("attempts", []))
                    else "execution_error"
                )
                record["failure_reason"] = _project_failure_reason(
                    record["failure_kind"], str(project["id"]), manifest["requests"],
                )
                record["failure_scope"] = _project_failure_scope(
                    project, record, active_rules, manifest["requests"],
                )
                manifest["unavailable_project_scopes"].append(record["failure_scope"])
                record["markdown"] = render_report_template(
                    "project-execution-failure.md", PROJECT_ID=project["id"],
                    PROJECT_TITLE=str(project.get("title", "")).replace("|", "&#124;").replace("\n", " "),
                    FAILURE_REASON=record["failure_reason"],
                    PAGE_RANGE=f"{project['page_start']}–{project['page_end']}",
                    RULE_IDS=", ".join(active_rules.ids) or "无",
                )
                _save_json(manifest_path, manifest)
                persist_coverage()
                return {"project_id": project["id"], "project_index": project_index,
                        "markdown": record["markdown"], "status": "failed"}
            finally:
                completed += 1
                await _emit(on_progress, "projects", completed, len(projects), f"项目 {project['id']} 技术处理结束")

        try:
            max_concurrency = max(1, int(os.environ.get("AUDIT_MAX_CONCURRENCY", "8")))
        except ValueError:
            max_concurrency = 8
        stage_semaphore = asyncio.Semaphore(max_concurrency)

        async def _run_project_bounded(i: int, project: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
            async with stage_semaphore:
                return await review_one(i, project, record)

        await _emit(on_progress, "projects", 0, len(projects), "开始处理项目")
        project_tasks = [
            asyncio.create_task(_run_project_bounded(i, project, record))
            for i, (project, record) in enumerate(zip(projects, records), 1)
        ]
        try:
            results = await asyncio.gather(*project_tasks, return_exceptions=True)
        except asyncio.CancelledError:
            for task in project_tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*project_tasks, return_exceptions=True)
            for task, record in zip(project_tasks, records):
                if task.cancelled() and record["status"] == "pending":
                    record.update(status="cancelled", error_type="CancelledError")
                    record["failure_kind"] = "cancelled"
                    record["failure_reason"] = _project_failure_reason(
                        record["failure_kind"], str(record["id"]), manifest["requests"],
                    )
                    record["failure_scope"] = _project_failure_scope(
                        record, record, active_rules, manifest["requests"],
                    )
                    manifest["unavailable_project_scopes"].append(record["failure_scope"])
            manifest["status"] = "cancelled"
            manifest["failure_stage"] = "projects"
            _save_json(manifest_path, manifest)
            persist_coverage()
            raise

        failures = [result for result in results
                    if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError)]
        cancellations = [result for result in results if isinstance(result, asyncio.CancelledError)]
        if failures:
            for index, (result, record, project) in enumerate(zip(results, records, projects)):
                if not isinstance(result, BaseException) or isinstance(result, asyncio.CancelledError):
                    continue
                record.update(status="failed", error_type=type(result).__name__,
                              failure_kind="execution_error")
                record["internal_error"] = str(result)
                record["failure_reason"] = _project_failure_reason(
                    record["failure_kind"], str(project["id"]), manifest["requests"],
                )
                record.setdefault("source_materials", [item["reference_id"] for item in validation_materials])
                if not record.get("failure_scope"):
                    record["failure_scope"] = _project_failure_scope(
                        project, record, active_rules, manifest["requests"],
                    )
                    manifest["unavailable_project_scopes"].append(record["failure_scope"])
                record["markdown"] = render_report_template(
                    "project-execution-failure.md", PROJECT_ID=project["id"],
                    PROJECT_TITLE=str(project.get("title", "")).replace("|", "&#124;").replace("\n", " "),
                    FAILURE_REASON=record["failure_reason"],
                    PAGE_RANGE=f"{project['page_start']}–{project['page_end']}",
                    RULE_IDS=", ".join(active_rules.ids) or "无",
                )
                results[index] = {"project_id": project["id"], "project_index": index + 1,
                                  "markdown": record["markdown"], "status": "failed"}
            _save_json(manifest_path, manifest)
            persist_coverage()
        if cancellations:
            manifest["status"] = "cancelled"
            manifest["failure_stage"] = "projects"
            _save_json(manifest_path, manifest)
            persist_coverage()
            raise cancellations[0]
        reviews = [result for result in results if isinstance(result, dict)]

        from audit_cross_groups import (
            _fact_key,
            build_lean_cross_group_plan,
            build_single_project_fast_group_plan,
            parse_and_validate_group_plan,
        )
        from audit_operators import run_post_project_cross_checks

        project_pages_owned = {
            page for project in projects
            for page in range(project["page_start"], project["page_end"] + 1)
        }
        unassigned_pages = [page for page in range(1, page_count + 1) if page not in project_pages_owned]
        project_summaries = [{key: project[key] for key in ("id", "title", "page_start", "page_end")}
                             for project in projects]
        fact_index: dict[str, dict[str, Any]] = {}
        planner_facts = []
        unresolved_facts = []
        unresolved_fact_rules: set[str] = set()
        for project in projects:
            project_id = str(project["id"])
            record = next(item for item in records if str(item["id"]) == project_id)
            provenance = record.get("provenance", {})
            fact_errors = [str(error) for error in provenance.get("contract_errors", [])]
            for fact in provenance.get("facts", []):
                if not isinstance(fact, dict) or not isinstance(fact.get("id"), str):
                    continue
                item = {**fact, "project_id": project_id}
                key = _fact_key(project_id, fact["id"])
                if any(error.startswith(f"fact:{fact['id']}:") for error in fact_errors):
                    linked_rules = item.get("rule_ids")
                    if not isinstance(linked_rules, list):
                        linked_rules = []
                    unresolved_facts.append({
                        "project_id": project_id, "id": fact["id"],
                        "rule_ids": linked_rules,
                    })
                    unresolved_fact_rules.update(
                        rule_id for rule_id in linked_rules if isinstance(rule_id, str)
                    )
                    continue
                fact_index[key] = item
                locator_rows = []
                for citation in item.get("evidence", []):
                    if not isinstance(citation, dict):
                        continue
                    locator = {name: citation[name] for name in ("reference_id", "line_start", "line_end")
                               if name in citation}
                    try:
                        span = evidence_store.validate_range(
                            citation.get("reference_id"), citation.get("line_start"), citation.get("line_end"),
                        )
                    except (KeyError, ValueError, TypeError):
                        span = {}
                    positions = span.get("source_position") or []
                    unique_positions = []
                    seen_positions: set[str] = set()
                    for position in positions:
                        if not isinstance(position, dict):
                            continue
                        compact_position = {name: position[name] for name in ("page", "sheet", "table", "row", "cell_range")
                                            if name in position}
                        position_key = json.dumps(compact_position, ensure_ascii=False, sort_keys=True)
                        if compact_position and position_key not in seen_positions:
                            seen_positions.add(position_key)
                            unique_positions.append(compact_position)
                    locator["source_position"] = [
                        position for position in unique_positions
                    ]
                    locator_rows.append(locator)
                planner_facts.append({
                    key_name: item[key_name] for key_name in ("id", "project_id", "rule_ids", "group_key", "value")
                    if key_name in item
                } | {"evidence": locator_rows})
        unassigned_page_rows = [{"page": page, "text": page_map[page]} for page in unassigned_pages]
        project_rule_results = []
        for record in records:
            source_rows = record.get("rule_responses", {})
            project_rule_results.append({
                "project_id": str(record["id"]),
                "rule_results": [
                    {
                        "rule_id": rule_id,
                        "status": (source_rows.get(rule_id, {}).get("status", "missing")
                                   if isinstance(source_rows, dict) else "missing"),
                        "result": (source_rows.get(rule_id, {}).get("result", "待复核")
                                   if isinstance(source_rows, dict) else "待复核"),
                    }
                    for rule_id in rule_ids
                ],
            })
        planner_prompt = build_cross_group_planner_prompt(
            active_rules, project_summaries, planner_facts, unresolved_facts, unassigned_page_rows,
            project_rule_results,
            unavailable_project_scopes=manifest.get("unavailable_project_scopes", []),
        )
        manifest["cross_group_plan"] = {
            "status": "running", "attempts": [],
            "rule_definitions": rule_definition_manifest(
                active_rules, payload_format="compact_rule_list",
            ),
        }
        post_project_cross_payload: dict[str, Any] = {}
        post_project_cross_md = ""
        try:
            post_project_cross_payload, post_project_cross_md = run_post_project_cross_checks(
                records, reviews, precheck_facts_payload, report_text,
            )
            _save_json(output_dir / "post-project-cross-facts.json", post_project_cross_payload)
        except Exception:
            post_project_cross_md = ""

        plan_started = time.perf_counter()
        group_plan: dict[str, Any] | None = None
        plan_errors: list[str] = []
        planner_request_failed = False
        prior_plan_raw = ""
        lean_cross_enabled = os.environ.get("AUDIT_LEAN_CROSS_PLANNER", "1").strip().lower() not in {"0", "false", "no"}
        fast_path_enabled = os.environ.get("AUDIT_SINGLE_PROJECT_FAST_PATH", "1").strip().lower() not in {"0", "false", "no"}
        has_report_attachments = any(m.get("source") == "report_attachment" for m in validation_materials)
        has_standard_library = any(m.get("kind") == "standard" for m in validation_materials)
        skip_cross_for_single_project = (
            is_single_project_unified
            and not manifest.get("unavailable_project_scopes")
        )
        use_lean_cross_planner = (
            not skip_cross_for_single_project
            and lean_cross_enabled
            and is_prod_prompts
        )
        use_single_project_fast_path = (
            not skip_cross_for_single_project
            and not use_lean_cross_planner
            and fast_path_enabled
            and is_prod_prompts
            and len(projects) <= 1
            and page_count <= 12
            and not has_report_attachments
        )
        if skip_cross_for_single_project:
            group_plan = {
                "schema_version": 2,
                "groups": [],
                "comparison_scopes": [],
                "rule_dispositions": [
                    {
                        "rule_id": rid,
                        "disposition": "project_only",
                        "reason": "单项目报告：封面、封底及公共页已并入单项目阶段全页合并核查，无需跨项目一致性核查。",
                    }
                    for rid in rule_ids
                ],
                "excluded_fact_rules": [],
                "unavailable_project_scopes": [],
                "unavailable_project_acknowledgements": [],
            }
            plan_errors = []
            manifest["cross_group_plan"]["mode"] = "single_project_skip_cross"
            manifest["cross_group_plan"]["attempts"].append({
                "attempt": 1, "response_file": None, "status": "skipped",
                "mode": "single_project_skip_cross", "duration_seconds": 0.0,
            })
        elif use_lean_cross_planner:
            group_plan, plan_errors = build_lean_cross_group_plan(
                [str(item["id"]) for item in projects],
                planner_facts, rule_ids, unassigned_pages,
                manifest.get("unavailable_project_scopes", []),
                rules_map=active_rules.rules,
                has_report_attachments=has_report_attachments,
                has_standard_library=has_standard_library,
                max_rules_per_group=24 if len(unassigned_pages) <= 10 else 12,
            )
            plan_mode_name = "single_project_fast_path" if len(projects) <= 1 else "deterministic_lean_plan"
            manifest["cross_group_plan"]["mode"] = plan_mode_name
            manifest["cross_group_plan"]["attempts"].append({
                "attempt": 1, "response_file": None, "status": "complete",
                "mode": plan_mode_name, "duration_seconds": 0.0,
            })
        elif use_single_project_fast_path:
            group_plan, plan_errors = build_single_project_fast_group_plan(
                [str(item["id"]) for item in projects],
                planner_facts, rule_ids, unassigned_pages,
                manifest.get("unavailable_project_scopes", []),
            )
            if not plan_errors and group_plan is not None:
                manifest["cross_group_plan"]["mode"] = "single_project_fast_path"
                manifest["cross_group_plan"]["attempts"].append({
                    "attempt": 1, "response_file": None, "status": "complete",
                    "mode": "single_project_fast_path", "duration_seconds": 0.0,
                })
            else:
                use_single_project_fast_path = False
        if not skip_cross_for_single_project and not use_lean_cross_planner and not use_single_project_fast_path:
            repairable_scope_ids: list[str] = []
            for attempt in range(2):
                prompt = planner_prompt
                scope_repair = (prior_plan_raw, repairable_scope_ids) if attempt and repairable_scope_ids else None
                if attempt:
                    template = "cross-group-plan-retry.md"
                    retry_fields = {"ERRORS": json.dumps(plan_errors, ensure_ascii=False, separators=(",", ":")),
                                    "PREVIOUS_PLAN": prior_plan_raw}
                    if scope_repair:
                        template = "cross-group-scope-repair.md"
                        retry_fields["SCOPE_IDS"] = json.dumps(repairable_scope_ids, ensure_ascii=False)
                    prompt += "\n\n" + render_prompt_template(template, **retry_fields)
                request_started = time.perf_counter()
                response_file = f"cross-group-plan-attempt-{attempt + 1:02d}.txt"
                entry = {"attempt": attempt + 1, "response_file": response_file, "status": "running"}
                if scope_repair:
                    entry["requested_scope_updates"] = list(repairable_scope_ids)
                manifest["cross_group_plan"]["attempts"].append(entry)
                try:
                    prior_plan_raw = await send(
                        "cross-group-plan", prompt, output_dir / response_file, unassigned_pages, [],
                    )
                except asyncio.CancelledError:
                    entry.update(status="cancelled", duration_seconds=round(
                        time.perf_counter() - request_started, 3,
                    ))
                    manifest["cross_group_plan"].update(status="cancelled", errors=[])
                    _save_json(manifest_path, manifest)
                    persist_coverage()
                    raise
                except Exception as exc:
                    planner_request_failed = True
                    details = [type(exc).__name__]
                    for field, attribute in (("code", "code"), ("http_status", "status_code")):
                        value = getattr(exc, attribute, None)
                        if isinstance(value, (str, int)) and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", str(value)):
                            details.append(f"{field}={value}")
                    diagnostic = f"Planner request failed ({'; '.join(details)})"
                    entry.update(status="failed", error_type=type(exc).__name__, error=diagnostic,
                                 duration_seconds=round(time.perf_counter() - request_started, 3))
                    plan_errors = [diagnostic]
                    group_plan = None
                    break
                entry["duration_seconds"] = round(time.perf_counter() - request_started, 3)
                entry["response_sha256"] = hashlib.sha256(prior_plan_raw.encode("utf-8")).hexdigest()
                group_plan, plan_errors = parse_and_validate_group_plan(
                    prior_plan_raw, [str(item["id"]) for item in projects],
                    planner_facts, rule_ids, unassigned_pages,
                    manifest.get("unavailable_project_scopes", []),
                    repairable_scope_ids=repairable_scope_ids if not attempt else None, scope_repair=scope_repair,
                )
                if not plan_errors:
                    entry["status"] = "complete"
                    break
                entry.update(status="invalid_format", errors=plan_errors)
                _save_json(manifest_path, manifest)
        plan_duration = round(time.perf_counter() - plan_started, 3)
        plan_valid = group_plan is not None and not plan_errors
        manifest["cross_group_plan"].update(
            status=(
                "skipped" if skip_cross_for_single_project else
                "complete" if plan_valid else
                "failed" if planner_request_failed else "needs_review"
            ),
            duration_seconds=plan_duration,
            group_count=len(group_plan["groups"]) if group_plan else 0,
            fact_count=len(planner_facts),
            unassigned_page_count=0 if skip_cross_for_single_project else len(unassigned_pages),
            plan_file=("cross-group-plan.json" if (plan_valid and not skip_cross_for_single_project) else None),
            errors=plan_errors,
        )
        if plan_valid and not skip_cross_for_single_project:
            _save_json(output_dir / "cross-group-plan.json", group_plan)
        _save_json(manifest_path, manifest)
        persist_coverage()

        manifest["cross_review"] = {"status": "skipped" if skip_cross_for_single_project else "running", "attempts": [], "groups": []}
        persist_coverage()
        cross_started = time.perf_counter()
        cross_group_results: list[dict[str, Any]] = []
        cross_rule_errors: dict[str, list[str]] = {}
        if not skip_cross_for_single_project:
            for rule_id in unresolved_fact_rules:
                cross_rule_errors[rule_id] = [f"fact:{rule_id}: an associated project fact failed source validation"]
        cross_affected_findings: set[str] = set()
        group_contract_errors: list[str] = []
        if plan_valid and not skip_cross_for_single_project:
            comparison_scope_index = {
                scope["id"]: scope for scope in group_plan["comparison_scopes"]
            }

            async def review_group(group_number: int, group: dict[str, Any]) -> dict[str, Any]:
                from _rules import RuleSet

                group_index = group_number + 1
                stage_id = f"cross-group-{group_index:03d}"
                group_rule_definitions = rule_definition_manifest(
                    active_rules, group["rule_ids"], payload_format="compact_rule_list",
                )
                manifest.setdefault("stage_provenance", {}).setdefault(stage_id, {})[
                    "rule_definitions"
                ] = group_rule_definitions
                group_record = {
                    "group": group, "stage_id": stage_id, "status": "running", "attempts": [],
                    "rule_definitions": group_rule_definitions,
                }
                manifest["cross_review"]["groups"].append(group_record)
                _save_json(manifest_path, manifest)
                stage_evidence = StageEvidence(stage_id, evidence_store)
                group_comparison_scopes = [
                    comparison_scope_index[scope_id] for scope_id in group["scope_ids"]
                ]
                group_record["comparison_scopes"] = group_comparison_scopes
                group_facts = [fact_index[fact_id] for fact_id in group["fact_ids"] if fact_id in fact_index]
                group_projects = [project for project in project_summaries if project["id"] in group["project_ids"]]
                related_project_ids = set(group["project_ids"])
                related_project_ids.update(str(fact.get("project_id")) for fact in group_facts
                                           if fact.get("project_id") is not None)
                upstream_errors = _record_related_upstream_failures(
                    stage_evidence, manifest, related_project_ids,
                )
                if upstream_errors:
                    group_record["upstream_resolution_errors"] = upstream_errors
                page_scope = set(group["unassigned_pages"])
                fact_report_pages: set[int] = set()
                fact_pages: set[int] = set()
                for page in group["unassigned_pages"]:
                    try:
                        span = evidence_store.source_ranges("REPORT", [page])[0]
                        stage_evidence.expose("REPORT", span["line_start"], span["line_end"], "eager")
                    except (KeyError, ValueError):
                        continue
                from audit_cross_groups import is_visual_cross_rule

                visual_group_rule_ids = {
                    rid for rid in group["rule_ids"]
                    if is_visual_cross_rule(active_rules.rules.get(rid))
                }
                visual_fact_pages: set[int] = set()
                fact_excerpt_map: dict[tuple[str, int, int], dict[str, Any]] = {}
                for fact_id in group["fact_ids"]:
                    fact = fact_index.get(fact_id)
                    if fact is None:
                        continue
                    fact_is_visual = bool(set(fact.get("rule_ids") or []) & visual_group_rule_ids)
                    excerpts = []
                    for citation in fact.get("evidence", []):
                        if not isinstance(citation, dict):
                            continue
                        reference_id = citation.get("reference_id")
                        start, end = citation.get("line_start"), citation.get("line_end")
                        if not isinstance(reference_id, str) or type(start) is not int or type(end) is not int:
                            continue
                        try:
                            span = evidence_store.validate_range(reference_id, start, end)
                            stage_evidence.expose(reference_id, start, end, "fact")
                        except (KeyError, ValueError):
                            continue
                        span_pages = {
                            int(position["page"]) for position in span.get("source_position", [])
                            if isinstance(position, dict) and type(position.get("page")) is int
                        }
                        if reference_id == "REPORT":
                            fact_report_pages.update(span_pages)
                        fact_pages.update(span_pages)
                        if fact_is_visual:
                            visual_fact_pages.update(span_pages)
                        citation_key = (reference_id, start, end)
                        if citation_key not in fact_excerpt_map:
                            raw_lines = evidence_store.source_text(reference_id).splitlines()[start - 1:end]
                            if len(raw_lines) > 80:
                                omitted = len(raw_lines) - 70
                                excerpt_text = "\n".join(
                                    raw_lines[:40]
                                    + [f"... [中间省略 {omitted} 行；完整范围 {reference_id}:{start}-{end} 已在当前阶段开放，可按需 read] ..."]
                                    + raw_lines[-30:]
                                )
                            else:
                                excerpt_text = "\n".join(raw_lines)
                            fact_excerpt_map[citation_key] = {
                                "citation": {"reference_id": reference_id,
                                              "line_start": start, "line_end": end},
                                "source_position": [], "fact_ids": [],
                                "text": excerpt_text,
                            }
                        citation_row = fact_excerpt_map[citation_key]
                        citation_row["fact_ids"].append(fact_id)
                        seen_positions = {json.dumps(position, ensure_ascii=False, sort_keys=True)
                                           for position in citation_row["source_position"]}
                        for position in span.get("source_position", []):
                            if not isinstance(position, dict):
                                continue
                            compact = {name: position[name] for name in ("page", "sheet", "table", "row", "cell_range")
                                       if name in position}
                            position_key = json.dumps(compact, ensure_ascii=False, sort_keys=True)
                            if compact and position_key not in seen_positions:
                                seen_positions.add(position_key)
                                citation_row["source_position"].append(compact)
                fact_evidence = list(fact_excerpt_map.values())
                # Only pull Vision LLM page transcripts for unassigned cover/public pages (when visual rules
                # exist in this group) and project fact pages tied to visual rules, avoiding 150+ KB Vision
                # markdown dumps into pure-text date/equipment/wording cross-review groups.
                visual_eager_page_scope = (page_scope if visual_group_rule_ids else set()) | visual_fact_pages
                group_visuals = _materials_for_group(llm_materials, visual_eager_page_scope, group_facts)
                for material in group_visuals:
                    try:
                        _expose_material_body(stage_evidence, evidence_store, material)
                    except KeyError:
                        continue
                group_part_rows = attachment_part_rows if any(
                    (active_rules.rules[rule_id].get("check") or {}).get("type") == "cross_file"
                    or "交叉验证" in str(active_rules.rules[rule_id].get("module") or "")
                    for rule_id in group["rule_ids"]
                ) else []
                for row in group_part_rows:
                    stage_evidence.record_resolution(row)
                group_record.update(evidence_file=_save_stage_evidence(
                    output_dir, stage_evidence, manifest, group_rule_definitions,
                ))
                _save_json(manifest_path, manifest)
                group_ruleset = RuleSet(
                    rules={rule_id: active_rules.rules[rule_id] for rule_id in group["rule_ids"]},
                    packs=getattr(active_rules, "packs", []),
                    skipped_drafts=getattr(active_rules, "skipped_drafts", []),
                    builtin_ids=[rule_id for rule_id in group["rule_ids"]
                                 if rule_id in getattr(active_rules, "builtin_ids", [])],
                    selection_mode=getattr(active_rules, "selection_mode", "builtin"),
                )
                pages_for_prompt = [{"page": page, "text": page_map[page]}
                                    for page in group["unassigned_pages"]]
                visual_materials = [{key: material[key] for key in (
                    "reference_id", "filename", "kind", "content",
                ) if key in material} for material in group_visuals]
                group_rule_id_set = set(group["rule_ids"])
                filtered_project_rule_results = [
                    {
                        "project_id": item["project_id"],
                        "rule_results": [
                            rr for rr in (item.get("rule_results") or [])
                            if isinstance(rr, dict) and rr.get("rule_id") in group_rule_id_set
                        ],
                    }
                    for item in project_rule_results
                    if item.get("project_id") in related_project_ids
                ]
                base_prompt = build_cross_group_prompt(
                    group, active_rules, group_projects, group_facts, pages_for_prompt, fact_evidence,
                    evidence_catalog, visual_materials,
                    page_count=page_count, finding_prefix=f"F-{len(projects) + group_index:03d}-",
                    exposure_map=stage_evidence.catalog(),
                    upstream_resolution_traces=stage_evidence.catalog().get("upstream_resolutions", []),
                    project_rule_results=filtered_project_rule_results,
                    comparison_scopes=group_comparison_scopes,
                )
                if precheck_prompt_block:
                    base_prompt += precheck_prompt_block
                if post_project_cross_md:
                    base_prompt += "\n\n---\n\n" + post_project_cross_md
                if group_part_rows:
                    base_prompt = build_evidence_continuation_prompt(
                        base_prompt, _model_evidence(group_part_rows), stage_evidence.catalog(),
                    )
                group_attempts = []
                group_errors: list[str] = []
                group_contract = None
                candidate = None
                raw = ""
                previous_valid_group_markdown: str | None = None
                evidence_history: list[dict[str, Any]] = []
                for attempt in range(2):
                    name = (f"cross-groups/{group_index:03d}-raw.md" if attempt == 0
                            else f"cross-groups/{group_index:03d}-retry-raw.md")
                    entry = {"attempt": attempt + 1, "response_file": name, "status": "running"}
                    group_attempts.append(entry)
                    group_record.update(status="running", attempts=group_attempts)
                    _save_json(manifest_path, manifest)
                    contract_only_retry = bool(attempt == 1 and previous_valid_group_markdown)
                    incremental_prompt = (
                        _build_incremental_json_repair_prompt(
                            "audit_contract",
                            group_errors,
                            raw,
                            stage_evidence.catalog(),
                        )
                        if (contract_only_retry and getattr(project_builder, "__module__", "") == "audit_project_prompts")
                        else None
                    )
                    if incremental_prompt is not None:
                        prompt = incremental_prompt
                    else:
                        prompt = base_prompt if attempt == 0 else _format_retry_prompt(
                            base_prompt, ValueError("Audit contract validation failed: " + "; ".join(group_errors)),
                            raw, stage_id,
                        )
                        if contract_only_retry:
                            prompt += _CONTRACT_ONLY_REPAIR_HINT
                    raw, evidence_rounds = await run_evidence_stage(
                        stage_id, prompt, f"{stage_id}-attempt-{attempt + 1}", output_dir / name,
                        sorted(page_scope | fact_report_pages),
                        [item["reference_id"] for item in validation_materials],
                        evidence_store, stage_evidence,
                        stage_hint=f"{stage_id}:contract-repair" if contract_only_retry else None,
                    )
                    if contract_only_retry:
                        raw = _splice_only_fenced_block(raw, previous_valid_group_markdown, "audit_contract")
                        (output_dir / name).write_bytes(raw.encode("utf-8"))
                    raw = _normalize_contract_json_safe(raw, "audit_contract", expected_rule_ids=group["rule_ids"])
                    evidence_history.extend(evidence_rounds)
                    raw_group_responses = _extract_rule_responses(raw, group_ruleset)
                    raw_group_results = {
                        rule_id: response.get("result", "REVIEW")
                        for rule_id, response in raw_group_responses.items()
                    }
                    if is_prod_prompts:
                        raw = _autofill_pass_rule_report_evidence(
                            raw,
                            raw_group_results,
                            stage_evidence,
                            rule_responses=raw_group_responses,
                            ruleset=group_ruleset,
                            expected_rule_ids=group["rule_ids"],
                        )
                    clean, group_contract, group_errors = stage_evidence.validate_contract(
                        raw, group["rule_ids"], material_ids, raw_group_results,
                    )
                    candidate = _markdown(clean, "Cross-group review")
                    _check_finding_heading_levels(candidate)
                    coverage_errors = []
                    response_rows = _extract_rule_responses(candidate, group_ruleset)
                    for rule_id in group["rule_ids"]:
                        response = response_rows.get(rule_id)
                        if response is None:
                            coverage_errors.append(f"rule:{rule_id}: missing Markdown coverage row")
                        elif response.get("status") != "responded":
                            coverage_errors.append(f"rule:{rule_id}: missing or duplicate Markdown coverage row")
                    if not coverage_errors:
                        previous_valid_group_markdown = clean
                    else:
                        previous_valid_group_markdown = None
                    group_errors = list(dict.fromkeys(group_errors + coverage_errors))
                    group_record.update(
                        evidence_file=_save_stage_evidence(
                            output_dir, stage_evidence, manifest, group_rule_definitions,
                        ),
                        attempts=group_attempts,
                    )
                    contract_file = None
                    if group_contract is not None:
                        contract_path = output_dir / "contracts" / f"cross-group-{group_index:03d}-attempt-{attempt + 1:02d}.json"
                        contract_path.parent.mkdir(parents=True, exist_ok=True)
                        _save_json(contract_path, group_contract)
                        contract_file = str(contract_path.relative_to(output_dir))
                    entry.update(
                        status="invalid_contract" if group_errors else "complete",
                        contract_file=contract_file, contract_errors=group_errors,
                        evidence_round_count=len(evidence_rounds),
                    )
                    if group_errors and attempt == 0:
                        _save_json(manifest_path, manifest)
                        continue
                    group_affected_rules: dict[str, list[str]] = {}
                    if group_errors:
                        group_affected_rules = _contract_error_rules(
                            group_errors, group_contract, group["rule_ids"],
                            {rule_id: response.get("result", "REVIEW")
                             for rule_id, response in _extract_rule_responses(candidate, group_ruleset).items()},
                        )
                        candidate = _demote_contract_affected(candidate, group_affected_rules, group_errors, stage_id)
                    findings = [match.group(1) for match in FINDING.finditer(candidate)]
                    expected_prefix = f"F-{len(projects) + group_index:03d}-"
                    invalid_ids = [identifier for identifier in findings if not identifier.startswith(expected_prefix)]
                    if invalid_ids:
                        raise ValueError(f"Cross-group findings must use namespace {expected_prefix.rstrip('-')}: "
                                         + ", ".join(invalid_ids))
                    responses = _extract_rule_responses(candidate, group_ruleset)
                    stage_evidence_file = _save_stage_evidence(
                        output_dir, stage_evidence, manifest, group_rule_definitions,
                    )
                    group_material_dispositions, parsed_facts = _contract_indices(group_contract)
                    result = {
                        "group": group, "status": "needs_review" if group_errors else "complete",
                        "markdown": candidate, "rule_responses": responses,
                        "affected_rule_ids": sorted(group_affected_rules),
                        "affected_finding_ids": _contract_affected_finding_ids(candidate),
                        "attempts": group_attempts, "contract_errors": group_errors,
                        "contract_file": contract_file, "findings": findings,
                        "facts": parsed_facts, "material_dispositions": group_material_dispositions,
                        "evidence_round_count": len(evidence_history),
                        "evidence_file": stage_evidence_file,
                        "rule_definitions": group_rule_definitions,
                    }
                    group_record.update({key: value for key, value in result.items() if key != "markdown"})
                    _save_json(manifest_path, manifest)
                    persist_coverage()
                    return result
                raise ValueError(f"Cross-group response failed validation for {group['id']}")

            async def _run_group_bounded(index: int, group: dict[str, Any]) -> dict[str, Any]:
                async with stage_semaphore:
                    return await review_group(index, group)

            await _emit(on_progress, "cross-review", 0, len(group_plan["groups"]), "按分组核查跨项目关系")
            group_tasks = [asyncio.create_task(_run_group_bounded(index, group))
                           for index, group in enumerate(group_plan["groups"])]
            try:
                group_results_raw = await asyncio.gather(*group_tasks, return_exceptions=True)
            except asyncio.CancelledError:
                for task in group_tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*group_tasks, return_exceptions=True)
                for group in manifest["cross_review"]["groups"]:
                    if group.get("status") == "running":
                        group.update(status="cancelled", error_type="CancelledError")
                _save_json(manifest_path, manifest)
                raise
            cross_group_results = []
            for group_result_index, result in enumerate(group_results_raw):
                if isinstance(result, asyncio.CancelledError):
                    for task in group_tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*group_tasks, return_exceptions=True)
                    for group_record in manifest["cross_review"]["groups"]:
                        if group_record.get("status") == "running":
                            group_record.update(status="cancelled", error_type="CancelledError")
                    _save_json(manifest_path, manifest)
                    raise result
                if isinstance(result, BaseException):
                    group = group_plan["groups"][group_result_index]
                    existing_group_record = next((item for item in manifest["cross_review"]["groups"]
                                                   if item.get("group", {}).get("id") == group["id"]), {})
                    failure_attempts = existing_group_record.get("attempts", [])
                    for attempt_record in failure_attempts:
                        if attempt_record.get("status") == "running":
                            attempt_record.update(status="failed", error_type=type(result).__name__)
                    group_failure = {
                        "group": group, "status": "needs_review", "markdown": "",
                        "rule_responses": {}, "affected_rule_ids": list(group["rule_ids"]),
                        "affected_finding_ids": [], "attempts": failure_attempts,
                        "contract_errors": [f"group:{group['id']}: review failed ({type(result).__name__})"],
                        "contract_file": None, "findings": [], "facts": [],
                        "material_dispositions": [], "evidence_round_count": 0,
                        "evidence_file": existing_group_record.get("evidence_file"),
                        "failure_type": type(result).__name__, "failure_message": str(result),
                    }
                    cross_group_results.append(group_failure)
                    group_record = next((item for item in manifest["cross_review"]["groups"]
                                         if item.get("group", {}).get("id") == group["id"]), None)
                    if group_record is not None:
                        group_record.update({key: value for key, value in group_failure.items()
                                             if key not in {"markdown", "rule_responses"}})
                    _save_json(manifest_path, manifest)
                    continue
                cross_group_results.append(result)
        else:
            cross_group_results = []

        if plan_valid:
            dispositions = {item["rule_id"]: item for item in group_plan["rule_dispositions"]}
            response_rows: dict[str, list[tuple[str, dict[str, str]]]] = {}
            for result in cross_group_results:
                group_id = result["group"]["id"]
                for rule_id, response in result["rule_responses"].items():
                    response_rows.setdefault(rule_id, []).append((group_id, response))
                for rule_id in result["affected_rule_ids"]:
                    cross_rule_errors.setdefault(rule_id, []).extend(result["contract_errors"])
                cross_affected_findings.update(result["affected_finding_ids"])
                group_contract_errors.extend(result["contract_errors"])
            failed_group_rules = {rule_id for result in cross_group_results
                                  if result.get("failure_type")
                                  for rule_id in result.get("affected_rule_ids", [])}
            cross_rows: dict[str, dict[str, str]] = {}
            cross_warnings = []
            for rule_id in rule_ids:
                disposition = dispositions.get(rule_id, {})
                if rule_id in cross_rule_errors:
                    cross_rows[rule_id] = {
                        "status": "missing_or_malformed", "result": "待复核",
                        "basis": (re.sub(r"^>\s*", "", render_prompt_template(
                            "provenance-pending-group-failure.md",
                        ).strip()) if rule_id in failed_group_rules
                                  else _contract_pending_reason(cross_rule_errors[rule_id])),
                    }
                    cross_warnings.append(f"cross_review_rule_missing:{rule_id}")
                    continue
                rows = response_rows.get(rule_id, [])
                if disposition.get("disposition") == "project_only" and not rows:
                    cross_rows[rule_id] = {
                        "status": "responded", "result": "不适用",
                        "basis": "分组规划：" + disposition.get("reason", "项目内核查规则"),
                    }
                    continue
                affected = rule_id in cross_rule_errors
                outcomes = {item[1].get("result", "待复核") for item in rows}
                outcome = next(iter(outcomes)) if len(outcomes) == 1 else "待复核"
                if not rows:
                    outcome = "待复核"
                basis = "；".join(f"分组 {group_id}：{response.get('basis', '')}" for group_id, response in rows)
                if len(outcomes) > 1:
                    basis = "分组结论不一致，需要复核；" + basis
                if not basis:
                    basis = "未收到该规则的有效分组核查结果。"
                if affected or not rows:
                    outcome = "待复核"
                    cross_warnings.append(f"cross_review_rule_missing:{rule_id}")
                cross_rows[rule_id] = {
                    "status": "missing_or_malformed" if affected or not rows else "responded",
                    "result": outcome, "basis": basis,
                }
        else:
            dispositions = {}
            planner_pending_reason = re.sub(
                r"^>\s*", "", render_prompt_template("provenance-pending-group-plan.md").strip(),
            )
            cross_rows = {
                rule_id: {"status": "missing_or_malformed", "result": "待复核",
                          "basis": planner_pending_reason}
                for rule_id in rule_ids
            }
            cross_warnings = [f"cross_review_rule_missing:{rule_id}" for rule_id in rule_ids]
            for rule_id in rule_ids:
                cross_rule_errors[rule_id] = list(plan_errors)

        cross_rule_responses = cross_rows
        if skip_cross_for_single_project:
            cross_markdown = (
                "## 独立跨项目核查\n\n"
                "本报告仅含 1 个检测项目，封面、封底等公共页已并入单项目阶段统一完成核查，无需执行跨项目一致性核查。"
            )
        else:
            cross_review_lines = [
                "## 独立跨项目核查", "", "### 跨项目覆盖", "| 规则号 | 结果 | 依据/限制 |",
                "| --- | --- | --- |",
            ]
            for rule_id in rule_ids:
                response = cross_rows[rule_id]
                basis = response["basis"].replace("|", "／")
                cross_review_lines.append(f"| {rule_id} | {response['result']} | {basis} |")
            cross_review_lines.extend(["", "### 分组核查结果"])
            if cross_group_results:
                for result in cross_group_results:
                    cross_review_lines.extend(["", f"#### 分组 {result['group']['id']}"])
                    if result.get("markdown"):
                        cross_review_lines.append(result["markdown"])
                    else:
                        cross_review_lines.append(
                            re.sub(r"^>\s*", "", render_prompt_template(
                                "provenance-pending-group-failure.md",
                            ).strip())
                        )
            elif not plan_valid:
                cross_review_lines.extend(["", planner_pending_reason])
            else:
                cross_review_lines.extend(["", "没有需要进行跨项目核查的规则或事实。"])
            cross_markdown = "\n".join(cross_review_lines)
        cross_ids = [match.group(1) for match in FINDING.finditer(cross_markdown)]
        cross_material_dispositions = [
            {**disposition, "group_id": result["group"]["id"]}
            for result in cross_group_results
            for disposition in result.get("material_dispositions", [])
        ]
        combined_contract_errors = list(plan_errors) + group_contract_errors
        cross_review_needs_review = bool(combined_contract_errors or cross_rule_errors or any(
            result["status"] == "needs_review" for result in cross_group_results
        ))
        if not plan_valid:
            plan_pending_reason = re.sub(
                r"^>\s*", "", render_prompt_template("provenance-pending-group-plan.md").strip(),
            )
        else:
            plan_pending_reason = None
        group_failed = any(result.get("failure_type") for result in cross_group_results)
        if group_failed:
            plan_pending_reason = re.sub(
                r"^>\s*", "", render_prompt_template("provenance-pending-group-failure.md").strip(),
            )
        cross_provenance = {
            "status": "needs_review" if cross_review_needs_review else "complete",
            "contract_file": None,
            "contract_errors": combined_contract_errors,
            "pending_reason": plan_pending_reason or (
                _contract_pending_reason(combined_contract_errors) if combined_contract_errors else None
            ),
            "attempts": manifest["cross_group_plan"]["attempts"],
            "groups": [{key: result.get(key) for key in (
                "group", "status", "affected_rule_ids", "affected_finding_ids", "contract_file",
                "contract_errors", "attempts", "evidence_file",
                "rule_definitions",
            )} for result in cross_group_results],
            "affected_rule_ids": sorted(cross_rule_errors),
            "affected_finding_ids": sorted(cross_affected_findings),
            "material_dispositions": cross_material_dispositions,
            "facts": planner_facts,
            "unresolved_facts": unresolved_facts,
            "evidence_file": None,
        }
        manifest["cross_groups"] = [
            {key: result.get(key) for key in (
                "group", "status", "affected_rule_ids", "affected_finding_ids", "contract_file",
                "contract_errors", "attempts", "evidence_file", "evidence_round_count",
            )}
            for result in cross_group_results
        ]
        manifest["cross_review"].update(
            status=(
                "skipped" if skip_cross_for_single_project else
                "needs_review" if cross_review_needs_review else "complete"
            ),
            mode="single_project_skip_cross" if skip_cross_for_single_project else manifest["cross_group_plan"].get("mode"),
            response_file=None,
            finding_ids=cross_ids,
            duration_seconds=round(time.perf_counter() - cross_started, 3),
            rule_responses=cross_rule_responses,
            rule_warnings=cross_warnings,
            group_plan_file=manifest["cross_group_plan"].get("plan_file"),
            group_count=len(cross_group_results),
            provenance=cross_provenance,
        )
        manifest["cross_review"]["attempts"] = [
            {"response_file": attempt["response_file"], "status": attempt["status"],
             "errors": attempt.get("errors", []), "duration_seconds": attempt.get("duration_seconds")}
            for attempt in manifest["cross_group_plan"]["attempts"]
        ]
        coverage_group_plan = {
            "status": manifest["cross_group_plan"]["status"],
            "duration_seconds": plan_duration,
            "group_count": manifest["cross_group_plan"]["group_count"],
            "fact_count": len(planner_facts),
            "unresolved_fact_count": len(unresolved_facts),
            "unresolved_facts": unresolved_facts,
            "comparison_scopes": group_plan["comparison_scopes"] if group_plan else [],
            "excluded_fact_rule_count": len(group_plan["excluded_fact_rules"]) if group_plan else 0,
            "excluded_fact_rules": group_plan["excluded_fact_rules"] if group_plan else [],
            "unavailable_project_scopes": group_plan["unavailable_project_scopes"] if group_plan else [],
            "unavailable_project_acknowledgements": (
                group_plan["unavailable_project_acknowledgements"] if group_plan else []
            ),
            "unassigned_page_count": len(unassigned_pages),
            "groups": [{key: group[key] for key in (
                "id", "rule_ids", "scope_ids", "fact_ids", "project_ids", "unassigned_pages",
            )}
                       for group in group_plan["groups"]] if group_plan else [],
        }
        manifest["cross_group_plan"]["coverage"] = coverage_group_plan
        _save_json(manifest_path, manifest)
        persist_coverage()
        await _emit(on_progress, "cross-review", len(cross_group_results),
                    max(1, len(cross_group_results)), "跨项目分组核查完成")

        coverage = _coverage_ledger(
            page_count, records, active_rules, _compact_evidence_snapshot(evidence_store.snapshot()),
            cross_review=cross_markdown, requests=manifest.get("requests", []),
            cross_review_record=manifest.get("cross_review", {}),
            stage_provenance=manifest.get("stage_provenance", {}),
        )
        coverage["index"] = manifest.get("index", {"status": "missing"})
        coverage["unavailable_project_scopes"] = manifest.get("unavailable_project_scopes", [])
        coverage["cross_group_plan"] = coverage_group_plan
        coverage["cross_rule_dispositions"] = [
            {key: item[key] for key in ("rule_id", "disposition", "reason")}
            for item in group_plan["rule_dispositions"]
        ] if group_plan else []
        coverage["cross_review_pages"] = _compressed_integer_ranges(unassigned_pages)
        coverage["stage_provenance"] = manifest.get("stage_provenance", {})
        coverage["project_provenance"] = {
            str(record["id"]): record.get("provenance", {"status": "missing"}) for record in records
        }
        coverage["cross_review_provenance"] = manifest["cross_review"].get("provenance", {"status": "missing"})
        _save_json(coverage_path, coverage)
        manifest["coverage_file"] = "coverage.json"
        _save_json(manifest_path, manifest)

        await _emit(on_progress, "summary", 0, 1, "汇总全局审核")
        project_rule_warnings = [
            {"project_id": record["id"], "warnings": record.get("rule_warnings", [])}
            for record in records if record.get("rule_warnings")
        ]
        if manifest["cross_review"].get("rule_warnings"):
            project_rule_warnings.append({
                "project_id": "跨项目独立核查",
                "warnings": manifest["cross_review"]["rule_warnings"],
            })
        manifest["project_rule_warnings"] = project_rule_warnings
        manifest["warnings"] = [warning for item in project_rule_warnings for warning in item["warnings"]]
        summary_required_scopes = required_project_scopes(
            coverage.get("unavailable_project_scopes", []), records, evidence_store,
        )
        inherited_summary_catalog = build_inherited_catalog(
            output_dir,
            [
                {
                    "stage_id": f"project-review:{record['id']}",
                    "status": record.get("provenance", {}).get("status"),
                    "contract_file": record.get("provenance", {}).get("contract_file"),
                    "contract_errors": record.get("provenance", {}).get("contract_errors", []),
                    "affected_rule_ids": record.get("provenance", {}).get("affected_rule_ids", []),
                    "snapshot": manifest.get("stage_provenance", {}).get(
                        f"project-review:{record['id']}", {},
                    ).get("snapshot", {}),
                }
                for record in records
            ] + [
                {
                    "stage_id": group.get("stage_id"),
                    "status": group.get("status"),
                    "contract_file": group.get("contract_file"),
                    "contract_errors": group.get("contract_errors", []),
                    "affected_rule_ids": group.get("affected_rule_ids", []),
                    "snapshot": manifest.get("stage_provenance", {}).get(
                        group.get("stage_id"), {},
                    ).get("snapshot", {}),
                }
                for group in manifest["cross_review"].get("groups", [])
            ],
            evidence_store,
        )
        summary_render_mode = os.environ.get("AUDIT_SUMMARY_RENDER_MODE", "structured_json").strip().lower()
        use_structured_summary = (
            summary_render_mode == "structured_json"
            and getattr(summary_builder, "__module__", "") == "audit_project_prompts"
        )
        upstream_candidate_ids = (
            {match.group(1) for review in reviews for match in FINDING.finditer(review["markdown"])}
            | set(cross_ids)
        )
        missing_cross_rules_init = {
            rule_id for rule_id in rule_ids
            if manifest["cross_review"].get("rule_responses", {}).get(rule_id, {}).get("status") != "responded"
        }
        upstream_pending_rules_init = {
            rule_id for item in [*(record.get("provenance", {}) for record in records),
                                 manifest["cross_review"].get("provenance", {})]
            for rule_id in item.get("affected_rule_ids", [])
        } | missing_cross_rules_init
        upstream_pending_findings_init = {
            finding_id for item in [*(record.get("provenance", {}) for record in records),
                                    manifest["cross_review"].get("provenance", {})]
            for finding_id in item.get("affected_finding_ids", [])
        }
        pre_resolved_rules: dict[str, dict[str, Any]] = {}
        if use_structured_summary and projects:
            pre_resolved_rules, _ = pre_aggregate_unanimous_rules(
                active_rules=active_rules,
                reviews=reviews,
                cross_review=cross_markdown,
                evidence_catalog=inherited_summary_catalog,
                upstream_pending_rules=upstream_pending_rules_init,
                required_scopes_by_rule=summary_required_scopes,
            )

        summary_error: Exception | None = None
        previous_summary_raw: str | None = None
        main_markdown: str | None = None
        local_summary_completed = False
        summary_provenance_pending = False
        summary_attempt_index = 0
        format_corrections = 0
        provenance_corrections = 0
        summary_evidence_history: list[dict[str, Any]] = []
        summary_catalog_state = dict(inherited_summary_catalog)
        validated_summary_fallback: dict[str, Any] | None = None
        summary_evidence_stage = StageEvidence("summary", evidence_store)
        summary_rule_definitions = rule_definition_manifest(active_rules)
        manifest.setdefault("stage_provenance", {}).setdefault("summary", {})[
            "rule_definitions"
        ] = summary_rule_definitions
        _save_json(manifest_path, manifest)

        # Plan C + Multi-project pure-local deterministic summary (0 LLM calls)
        local_single_enabled = (
            os.environ.get("AUDIT_SUMMARY_LOCAL_SINGLE_PROJECT", "1").strip().lower()
            not in {"0", "false", "no"}
        )
        local_all_enabled = (
            os.environ.get("AUDIT_SUMMARY_LOCAL_ALL_PROJECTS", "1").strip().lower()
            not in {"0", "false", "no"}
        )
        if use_structured_summary and projects and (local_all_enabled or (local_single_enabled and len(projects) == 1)):
            local_summ_t0 = time.monotonic()
            local_report_no = str(
                (precheck_facts_payload.get("operators") or {})
                .get("report_id_consistency", {})
                .get("primary_id") or ""
            ).strip()
            local_decision: dict[str, Any] | None = None
            local_merge_targets: dict[str, str] = {}
            local_mode = "local_deterministic_summary"
            if local_single_enabled and len(projects) == 1:
                local_decision = build_local_single_project_decision(
                    active_rules=active_rules,
                    rule_severities=rule_severities,
                    reviews=reviews,
                    cross_review=cross_markdown,
                    cross_finding_ids=set(cross_ids),
                    evidence_catalog=summary_catalog_state,
                    upstream_pending_rules=upstream_pending_rules_init,
                    upstream_pending_findings=upstream_pending_findings_init,
                    required_scopes_by_rule=summary_required_scopes,
                    report_no=local_report_no,
                )
                if local_decision is not None:
                    local_mode = "local_single_project_fast_path"
            if local_decision is None and local_all_enabled:
                local_decision, local_merge_targets = build_local_summary_decision(
                    active_rules=active_rules,
                    rule_severities=rule_severities,
                    reviews=reviews,
                    cross_review=cross_markdown,
                    evidence_catalog=summary_catalog_state,
                    upstream_pending_rules=upstream_pending_rules_init,
                    upstream_pending_findings=upstream_pending_findings_init,
                    required_scopes_by_rule=summary_required_scopes,
                    report_no=local_report_no,
                )
                local_mode = "local_deterministic_summary"
            if local_decision is not None:
                try:
                    merged_targets_combined = dict(local_merge_targets)
                    local_raw = render_summary_from_decision(
                        local_decision,
                        active_rules=active_rules,
                        rule_severities=rule_severities,
                        reviews=reviews,
                        cross_review=cross_markdown,
                        evidence_catalog=summary_catalog_state,
                        expected_candidate_ids=upstream_candidate_ids,
                        upstream_pending_rules=upstream_pending_rules_init,
                        upstream_pending_findings=upstream_pending_findings_init,
                        required_scopes_by_rule=summary_required_scopes,
                        verified_merge_targets=merged_targets_combined or None,
                        report_meta={
                            "file_name": str(report_file_name or "report"),
                            **({"report_no": local_report_no} if local_report_no else {}),
                        } if "report_file_name" in locals() else None,
                    )
                    checked_local = _check_global(
                        _markdown(local_raw, "Global summary"), rule_ids, rule_severities,
                        project_finding_ids=upstream_candidate_ids,
                        ruleset=active_rules,
                    )
                    local_rule_resps = _extract_rule_responses(checked_local, active_rules, full_report=True)
                    local_find_disps = extract_final_finding_dispositions(checked_local)
                    local_expected_findings = upstream_candidate_ids | {
                        match.group(1) for match in FINDING.finditer(checked_local)
                    }
                    clean_local, local_prov_rules, local_prov_findings, local_prov_errors = (
                        validate_summary_provenance(
                            checked_local, rule_ids, local_expected_findings,
                            local_rule_resps, local_find_disps, summary_catalog_state,
                            summary_required_scopes,
                            upstream_pending_rules_init,
                            upstream_pending_findings_init,
                            available_source_ids={
                                "REPORT", *(item["reference_id"] for item in validation_materials),
                            },
                        )
                    )
                    # Accept local deterministic summary whenever clean, OR in multi-project local mode
                    # when any residual provenance notice is isolated (not a systemic failure).
                    isolated_local_errors = bool(local_prov_errors) and (
                        local_mode == "local_deterministic_summary"
                        and len(local_prov_rules) < max(1, len(rule_ids) // 2)
                        and (
                            not upstream_candidate_ids
                            or len(local_prov_findings) < max(1, len(upstream_candidate_ids) // 2)
                        )
                    )
                    if not local_prov_errors or isolated_local_errors:
                        _save_json(output_dir / "summary-decision.json", local_decision)
                        (output_dir / "audit-main-raw.md").write_bytes(local_raw.encode("utf-8"))
                        if isolated_local_errors:
                            summary_provenance_pending = True
                            main_markdown = _preserve_upstream_pending(
                                clean_local,
                                local_prov_rules | upstream_pending_rules_init,
                                local_prov_findings | upstream_pending_findings_init,
                                local_prov_errors,
                            )
                        else:
                            main_markdown = clean_local
                        local_summary_completed = True
                        if merged_targets_combined:
                            from finding_ids import published_merge_targets
                            manifest["summary"]["verified_merge_targets"] = published_merge_targets(
                                clean_local, merged_targets_combined,
                            )
                        local_status = "needs_review" if summary_provenance_pending else "complete"
                        manifest["summary"].update({
                            "status": local_status,
                            "mode": local_mode,
                            "duration_seconds": round(time.monotonic() - local_summ_t0, 2),
                            "dedup_merged_count": len(local_merge_targets),
                            "completed_response_file": "audit-main-raw.md",
                            "attempts": [{
                                "response_file": "audit-main-raw.md",
                                "status": local_status,
                                "mode": local_mode,
                                **({"provenance_errors": local_prov_errors} if local_prov_errors else {}),
                            }],
                        })
                        _save_json(manifest_path, manifest)
                    else:
                        manifest["summary"]["local_summary_fallback_reason"] = (
                            f"provenance_rejected: rules={len(local_prov_rules)} "
                            f"findings={len(local_prov_findings)} errors={len(local_prov_errors)}"
                        )
                        _save_json(manifest_path, manifest)
                except Exception as exc:
                    # Any unexpected validation edge case cleanly falls back to LLM summary,
                    # while recording the exact cause in workflow.json for diagnostics.
                    manifest["summary"]["local_summary_fallback_reason"] = f"{type(exc).__name__}: {exc}"
                    _save_json(manifest_path, manifest)
                    main_markdown = None

        summary_prompt = ""
        if main_markdown is None:
            summary_builder_kwargs: dict[str, Any] = {
                "ruleset": active_rules,
                "cross_review": cross_markdown,
                "coverage": _summary_coverage(coverage, records, manifest["cross_review"], cross_markdown),
                "material_catalog": evidence_catalog,
                "summary_provenance_catalog": prompt_catalog(inherited_summary_catalog),
                "summary_scope_catalog": summary_required_scopes,
                **({"rules_dir": rules_dir} if rules_dir is not None else {}),
            }
            if use_structured_summary:
                summary_builder_kwargs["compact_decision_mode"] = True
                summary_builder_kwargs["pre_resolved_rules"] = pre_resolved_rules
            summary_prompt = summary_builder(
                "", validation_materials, page_count, reviews,
                **summary_builder_kwargs,
            )
            if use_structured_summary:
                if precheck_prompt_block:
                    summary_prompt += precheck_prompt_block
                if post_project_cross_md:
                    summary_prompt += "\n\n---\n\n" + post_project_cross_md
                summary_prompt += "\n\n" + render_prompt_template("summary-decision-instruction.md")
            if not projects:
                summary_prompt += "\n\n" + render_prompt_template("no-projects.md", REASON=str(index["no_projects_reason"]))

        while not local_summary_completed:
            if summary_attempt_index == 0:
                name = "audit-main-raw.md"
            elif summary_attempt_index == 1:
                name = "audit-main-retry-raw.md"
            else:
                name = f"audit-main-retry-{summary_attempt_index:02d}-raw.md"
            entry = {"response_file": name, "status": "pending"}
            verified_merge_targets: dict[str, str] = {}
            manifest["summary"]["attempts"].append(entry)
            _save_json(manifest_path, manifest)
            provenance_only_retry = bool(
                summary_attempt_index > 0
                and validated_summary_fallback is not None
                and isinstance(summary_error, ValueError)
                and str(summary_error).startswith("Summary provenance validation failed:")
            )
            incremental_prov_prompt = (
                _build_incremental_json_repair_prompt(
                    "summary_provenance",
                    str(summary_error or "来源校验未通过"),
                    previous_summary_raw or "",
                    prompt_catalog(summary_catalog_state),
                )
                if (provenance_only_retry and getattr(summary_builder, "__module__", "") == "audit_project_prompts")
                else None
            )
            if incremental_prov_prompt is not None:
                prompt = incremental_prov_prompt
            else:
                prompt = summary_prompt if summary_attempt_index == 0 else _format_retry_prompt(
                    summary_prompt, summary_error or "格式不符合要求", previous_summary_raw or "", "summary"
                )
                if provenance_only_retry:
                    prompt += _PROVENANCE_ONLY_REPAIR_HINT
                if summary_evidence_history:
                    prompt = build_evidence_continuation_prompt(
                        prompt, _model_evidence(summary_evidence_history), summary_evidence_stage.catalog(),
                    )
                    prompt = append_prompt_catalog(prompt, summary_catalog_state)
            try:
                raw, summary_evidence = await run_evidence_stage(
                    "summary", prompt, name.removesuffix(".md"), output_dir / name,
                    [], [item["reference_id"] for item in validation_materials], evidence_store,
                    summary_evidence_stage,
                    summary_catalog_state,
                    stage_hint="summary:provenance-repair" if provenance_only_retry else None,
                )
                if provenance_only_retry and validated_summary_fallback is not None:
                    raw = _splice_only_fenced_block(
                        raw, validated_summary_fallback.get("markdown"), "summary_provenance",
                    )
                    raw = _merge_repaired_provenance_fence(
                        raw, previous_summary_raw, "summary_provenance",
                    )
                    (output_dir / name).write_bytes(raw.encode("utf-8"))
                raw = _normalize_contract_json_safe(raw, "summary_provenance", expected_rule_ids=rule_ids)
                summary_evidence_history.extend(summary_evidence)
                summary_catalog_state.update(extend_summary_catalog(
                    summary_catalog_state, "summary", summary_evidence,
                    evidence_store, rule_ids,
                ))
                if has_summary_decision_block(raw):
                    decision_obj = parse_summary_decision(raw)
                    _save_json(output_dir / "summary-decision.json", decision_obj)
                    upstream_candidate_ids = (
                        {match.group(1) for review in reviews for match in FINDING.finditer(review["markdown"])}
                        | set(cross_ids)
                    )
                    _upstream_pending_rules = {
                        rule_id for item in [*(record.get("provenance", {}) for record in records),
                                             manifest["cross_review"].get("provenance", {})]
                        for rule_id in item.get("affected_rule_ids", [])
                    } | {
                        rule_id for rule_id in rule_ids
                        if manifest["cross_review"].get("rule_responses", {}).get(rule_id, {}).get("status") != "responded"
                    }
                    _upstream_pending_findings = {
                        finding_id for item in [*(record.get("provenance", {}) for record in records),
                                                manifest["cross_review"].get("provenance", {})]
                        for finding_id in item.get("affected_finding_ids", [])
                    }
                    raw = render_summary_from_decision(
                        decision_obj,
                        active_rules=active_rules,
                        rule_severities=rule_severities,
                        reviews=reviews,
                        cross_review=cross_markdown,
                        evidence_catalog=summary_catalog_state,
                        expected_candidate_ids=upstream_candidate_ids,
                        upstream_pending_rules=_upstream_pending_rules,
                        upstream_pending_findings=_upstream_pending_findings,
                        required_scopes_by_rule=summary_required_scopes,
                        verified_merge_targets=verified_merge_targets,
                        pre_resolved_rules=pre_resolved_rules if use_structured_summary else None,
                        report_meta={"file_name": str(report_file_name or "report")}
                        if "report_file_name" in locals() else None,
                    )
                    (output_dir / name).write_bytes(raw.encode("utf-8"))
            except asyncio.CancelledError:
                entry["status"] = "cancelled"
                manifest["summary"]["status"] = "cancelled"
                _save_json(manifest_path, manifest)
                raise
            except Exception as exc:
                entry.update({"status": "failed", "error_type": type(exc).__name__, "error": str(exc)})
                error_code = getattr(exc, "code", None)
                if isinstance(error_code, str) and error_code:
                    entry["error_code"] = error_code
                if validated_summary_fallback is None:
                    manifest["summary"]["status"] = "failed"
                    _save_json(manifest_path, manifest)
                    raise
                fallback = validated_summary_fallback
                affected_rules = fallback["rules"] | fallback["unresolved_rules"]
                affected_findings = fallback["findings"] | fallback["unresolved_findings"]
                main_markdown = _preserve_upstream_pending(
                    fallback["markdown"], affected_rules, affected_findings,
                    fallback["errors"],
                )
                summary_provenance_pending = True
                entry.update(
                    status="failed_using_validated_candidate",
                    fallback_response_file=fallback["response_file"],
                    fallback_provenance_errors=fallback["errors"],
                    fallback_pending_rules=sorted(affected_rules),
                    fallback_pending_findings=sorted(affected_findings),
                )
                manifest["summary"].update(
                    status="needs_review", completed_response_file=fallback["response_file"],
                )
                _save_json(manifest_path, manifest)
                break
            entry["status"] = "received"
            try:
                main_markdown = _check_global(
                    _markdown(raw, "Global summary"), rule_ids, rule_severities,
                    project_finding_ids=(
                        {match.group(1) for review in reviews for match in FINDING.finditer(review["markdown"])}
                        | set(cross_ids)
                    ),
                    ruleset=active_rules,
                )
                missing_cross_rules = {
                    rule_id for rule_id in rule_ids
                    if manifest["cross_review"].get("rule_responses", {}).get(rule_id, {}).get("status") != "responded"
                }
                upstream_pending_rules = {
                    rule_id for item in [*(record.get("provenance", {}) for record in records),
                                         manifest["cross_review"].get("provenance", {})]
                    for rule_id in item.get("affected_rule_ids", [])
                }
                upstream_pending_findings = {
                    finding_id for item in [*(record.get("provenance", {}) for record in records),
                                            manifest["cross_review"].get("provenance", {})]
                    for finding_id in item.get("affected_finding_ids", [])
                }
                rule_responses = _extract_rule_responses(main_markdown, active_rules, full_report=True)
                finding_dispositions = extract_final_finding_dispositions(main_markdown)
                expected_summary_findings = (
                    {match.group(1) for review in reviews for match in FINDING.finditer(review["markdown"])}
                    | set(cross_ids)
                    | {match.group(1) for match in FINDING.finditer(main_markdown)}
                )
                clean_summary, provenance_rules, provenance_findings, provenance_errors = (
                    validate_summary_provenance(
                        main_markdown, rule_ids, expected_summary_findings,
                        rule_responses, finding_dispositions, summary_catalog_state,
                        summary_required_scopes,
                        upstream_pending_rules | missing_cross_rules,
                        upstream_pending_findings,
                        available_source_ids={
                            "REPORT", *(item["reference_id"] for item in validation_materials),
                        },
                    )
                )
                fresh_rules = summary_evidence_rules(raw, summary_catalog_state)
                fresh_findings = summary_evidence_findings(raw, summary_catalog_state)
                unresolved_upstream_rules = {
                    rule_id for rule_id in upstream_pending_rules | missing_cross_rules
                    if rule_responses.get(rule_id, {}).get("result") == "通过"
                    and rule_id not in fresh_rules
                }
                unresolved_upstream_findings = {
                    finding_id for finding_id in upstream_pending_findings
                    if finding_dispositions.get(finding_id) == "成立"
                    and finding_id not in fresh_findings
                }
                if provenance_errors:
                    current_candidate = {
                        "markdown": clean_summary,
                        "rules": set(provenance_rules),
                        "findings": set(provenance_findings),
                        "unresolved_rules": set(unresolved_upstream_rules),
                        "unresolved_findings": set(unresolved_upstream_findings),
                        "errors": list(provenance_errors),
                        "response_file": name,
                    }
                    curr_score = _summary_candidate_score(
                        current_candidate["rules"] | current_candidate["unresolved_rules"],
                        current_candidate["findings"] | current_candidate["unresolved_findings"],
                        current_candidate["errors"],
                    )
                    if validated_summary_fallback is None:
                        validated_summary_fallback = current_candidate
                    else:
                        prev_score = _summary_candidate_score(
                            validated_summary_fallback["rules"] | validated_summary_fallback["unresolved_rules"],
                            validated_summary_fallback["findings"] | validated_summary_fallback["unresolved_findings"],
                            validated_summary_fallback["errors"],
                        )
                        if curr_score < prev_score:
                            validated_summary_fallback = current_candidate
                if provenance_errors and provenance_corrections == 0:
                    entry.update(status="invalid_provenance", provenance_errors=provenance_errors)
                    summary_error = ValueError("Summary provenance validation failed: "
                                               + "; ".join(provenance_errors))
                    previous_summary_raw = raw
                    provenance_corrections += 1
                    summary_attempt_index += 1
                    _save_json(manifest_path, manifest)
                    continue
                if provenance_errors:
                    summary_provenance_pending = True
                    chosen = validated_summary_fallback or {
                        "markdown": clean_summary,
                        "rules": set(provenance_rules),
                        "findings": set(provenance_findings),
                        "unresolved_rules": set(unresolved_upstream_rules),
                        "unresolved_findings": set(unresolved_upstream_findings),
                        "errors": list(provenance_errors),
                        "response_file": name,
                    }
                    main_markdown = _preserve_upstream_pending(
                        chosen["markdown"],
                        chosen["rules"] | chosen["unresolved_rules"],
                        chosen["findings"] | chosen["unresolved_findings"],
                        chosen["errors"],
                    )
                    entry.update(
                        status="invalid_provenance_pending",
                        provenance_errors=chosen["errors"],
                        selected_response_file=chosen["response_file"],
                    )
                    completed_name = chosen["response_file"]
                else:
                    summary_provenance_pending = bool(unresolved_upstream_rules or unresolved_upstream_findings)
                    main_markdown = _preserve_upstream_pending(
                        clean_summary, unresolved_upstream_rules, unresolved_upstream_findings,
                    ) if summary_provenance_pending else clean_summary
                    if summary_provenance_pending:
                        entry.update(status="needs_review", unresolved_rules=sorted(unresolved_upstream_rules),
                                     unresolved_findings=sorted(unresolved_upstream_findings))
                    else:
                        entry["status"] = "complete"
                        if verified_merge_targets:
                            from finding_ids import published_merge_targets
                            manifest["summary"]["verified_merge_targets"] = published_merge_targets(
                                clean_summary, verified_merge_targets,
                            )
                    completed_name = name
                manifest["summary"]["status"] = "needs_review" if summary_provenance_pending else "complete"
                manifest["summary"]["completed_response_file"] = completed_name
                break
            except ValueError as exc:
                entry["status"] = "invalid_format"
                entry["error"] = str(exc)
                summary_error = exc
                previous_summary_raw = raw
                if format_corrections == 0:
                    format_corrections += 1
                    summary_attempt_index += 1
                    _save_json(manifest_path, manifest)
                    continue
                _save_json(manifest_path, manifest)
                if validated_summary_fallback is None:
                    manifest["summary"]["status"] = "failed"
                    raise
                fallback = validated_summary_fallback
                affected_rules = fallback["rules"] | fallback["unresolved_rules"]
                affected_findings = fallback["findings"] | fallback["unresolved_findings"]
                main_markdown = _preserve_upstream_pending(
                    fallback["markdown"], affected_rules, affected_findings,
                    fallback["errors"],
                )
                summary_provenance_pending = True
                entry.update(
                    status="failed_using_validated_candidate",
                    fallback_response_file=fallback["response_file"],
                    fallback_provenance_errors=fallback["errors"],
                    fallback_pending_rules=sorted(affected_rules),
                    fallback_pending_findings=sorted(affected_findings),
                )
                manifest["summary"].update(
                    status="needs_review", completed_response_file=fallback["response_file"],
                )
                _save_json(manifest_path, manifest)
                break
        if main_markdown is None:
            raise ValueError("Global summary could not be validated")
        await _emit(on_progress, "summary", 1, 1, "全局审核已校验")

        appendix = ["# 附录：分项目审核原文"]
        if project_rule_warnings:
            warning_lines = [render_report_template("project-rule-warnings-heading.md").strip()]
            for item in project_rule_warnings:
                identifiers = [match.group(1) for warning in item["warnings"]
                               if (match := re.search(
                                   r"(?:project_rule_(?:missing|malformed|input_missing)|cross_review_rule_missing):([A-Z]\d+)",
                                   warning,
                               ))]
                warning_lines.append(render_report_template(
                    "project-rule-warning-row.md", PROJECT_ID=str(item["project_id"]),
                    RULE_IDS=", ".join(dict.fromkeys(identifiers)),
                ).strip())
            main_markdown = main_markdown.rstrip() + "\n\n" + "\n".join(warning_lines)
        appendix.extend(_markdown(item["markdown"], "Project") for item in reviews)
        appendix.append("## 独立跨项目审核原文\n\n" + _markdown(cross_markdown, "Cross-review"))
        combined = main_markdown.rstrip() + "\n\n" + "\n\n---\n\n".join(appendix) + "\n"
        # Canonicalize after stable-ID normalization as well as before it.  A
        # global candidate may explicitly map a project candidate to the same
        # final FID; only then can the appendix copy be demoted safely.
        combined = canonicalize_combined_report_after_id_mapping(combined)
        issue_ids = [match.group(1) for match in FINDING.finditer(combined)]
        if len(issue_ids) != len(set(issue_ids)):
            raise ValueError("Combined report contains duplicate finding identifiers")
        target = output_dir / "audit.md"
        temp = output_dir / "audit.md.tmp"
        temp.write_text(combined, encoding="utf-8")
        temp.replace(target)
        provenance_warnings = [
            f"project_provenance_pending:{record['id']}"
            for record in records if record.get("provenance", {}).get("status") == "needs_review"
        ]
        provenance_warnings.extend(
            f"project_scope_unavailable:{scope['project_id']}"
            for scope in manifest.get("unavailable_project_scopes", [])
            if scope.get("status") == "failed"
        )
        if manifest["cross_review"].get("provenance", {}).get("status") == "needs_review":
            provenance_warnings.append("cross_review_provenance_pending")
        if summary_provenance_pending:
            provenance_warnings.append("summary_provenance_pending")
        manifest["warnings"] = provenance_warnings
        manifest["status"] = "needs_review" if provenance_warnings else "complete"
        manifest["summary"]["status"] = "needs_review" if summary_provenance_pending else "complete"
        manifest["report_file"] = "audit.md"
        coverage["summary_rules"] = _extract_rule_responses(
            main_markdown, active_rules, full_report=True,
        )
        coverage["evidence_retrieval"] = _compact_evidence_snapshot(evidence_store.snapshot())
        _save_stage_evidence(
            output_dir, summary_evidence_stage, manifest, summary_rule_definitions,
        )
        coverage["stage_provenance"] = manifest.get("stage_provenance", {})
        _save_json(coverage_path, coverage)
        _save_json(manifest_path, manifest)
        await _emit(on_progress, "complete", 1, 1, "分项目与全局审核完成")
        return combined
    except asyncio.CancelledError:
        manifest["status"] = "cancelled"
        _save_json(manifest_path, manifest)
        persist_coverage()
        raise
    except Exception:
        if manifest["status"] == "running":
            manifest["status"] = "failed"
        _save_json(manifest_path, manifest)
        persist_coverage()
        raise
