# -*- coding: utf-8 -*-
"""Test-only helpers for producing internally consistent summary provenance blocks."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import audit_workflow  # noqa: E402
from audit_summary_provenance import extract_final_finding_dispositions  # noqa: E402


def add_summary_contract(raw: str, prompt: str, ruleset: Any,
                         upstream_findings: dict[str, str] | None = None) -> str:
    """Return a fixture response whose decisions and evidence IDs agree with its prompt."""
    if raw.lstrip().startswith("{"):
        try:
            if "evidence_requests" in json.loads(raw):
                return raw
        except json.JSONDecodeError:
            pass
    catalog = _catalog_from_prompt(prompt)
    markdown = raw.strip()
    finding_rules = _findings_from_prompt(prompt, ruleset)
    finding_rules.update(upstream_findings or {})
    dispositions = extract_final_finding_dispositions(markdown)
    responses = audit_workflow._extract_rule_responses(markdown, ruleset)
    rules = [{
        "rule_id": rule_id,
        "outcome": responses.get(rule_id, {}).get("result", "待复核"),
        "reason": "Fixture declaration matches the final report row.",
        "evidence_ids": _evidence_for_rule(catalog, rule_id),
    } for rule_id in ruleset.ids]
    findings = []
    rule_links = audit_workflow._finding_rule_ids(markdown)
    for finding_id in sorted(set(dispositions) | set(finding_rules)):
        disposition = dispositions.get(finding_id, "待复核")
        rule_id = finding_rules.get(finding_id) or next(iter(rule_links.get(finding_id, set())), ruleset.ids[0])
        if rule_id not in ruleset.ids:
            rule_id = ruleset.ids[0]
        findings.append({
            "finding_id": finding_id, "rule_id": rule_id, "disposition": disposition,
            "reason": "Fixture declaration matches the final report row.",
            "evidence_ids": _evidence_for_rule(catalog, rule_id),
        })
    block = {"schema_version": 1, "rules": rules, "findings": findings}
    return markdown + "\n\n```summary_provenance\n" + json.dumps(block, ensure_ascii=False) + "\n```\n"


def finding_rules_from_markdown(markdown: str) -> dict[str, str]:
    """Extract explicit fixture Finding-to-rule links from supplied upstream text."""
    return {finding_id: next(iter(rule_ids)) for finding_id, rule_ids in audit_workflow._finding_rule_ids(markdown).items()
            if rule_ids}


def _catalog_from_prompt(prompt: str) -> list[dict[str, Any]]:
    match = re.search(r"SUMMARY_CATALOG\s+(\[[\s\S]*?\])(?:\n|$)", prompt)
    if match:
        return json.loads(match.group(1))
    match = re.search(r"可用于结论声明的证据目录\s*\n```json\s*([\s\S]*?)\n```", prompt)
    return json.loads(match.group(1)) if match else []


def _findings_from_prompt(prompt: str, ruleset: Any) -> dict[str, str]:
    match = re.search(r"SUMMARY_FINDINGS\s+(\[[\s\S]*?\])(?:\n|$)", prompt)
    if match:
        rows = json.loads(match.group(1))
        return {row["finding_id"]: row["rule_id"] for row in rows
                if isinstance(row, dict) and isinstance(row.get("finding_id"), str)
                and isinstance(row.get("rule_id"), str)}
    match = re.search(r"<ACCEPTED_PROJECT_FINDING_INDEX>\s*([\s\S]*?)\s*</ACCEPTED_PROJECT_FINDING_INDEX>", prompt)
    if match:
        rows = json.loads(match.group(1))
        return {finding_id: ruleset.ids[0] for row in rows if isinstance(row, dict)
                for finding_id in row.get("finding_ids_from_headings", []) if isinstance(finding_id, str)}
    return {}


def _evidence_for_rule(catalog: list[dict[str, Any]], rule_id: str) -> list[str]:
    return [item["evidence_id"] for item in catalog
            if isinstance(item, dict) and rule_id in item.get("rule_ids", [])][:1]
