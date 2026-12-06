# -*- coding: utf-8 -*-
"""Regression coverage for summary evidence provenance edge cases."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from audit_summary_provenance import validate_summary_provenance  # noqa: E402
from audit_workflow import _preserve_upstream_pending  # noqa: E402


RULE_REPORT = (
    "## 检查覆盖表\n\n"
    "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
    "| --- | --- | --- | --- | --- | --- |\n"
    "| R01 | 模块 | 条件核查 | B | 通过 | 已核对来源。 |\n"
)


def _report(findings: str = "") -> str:
    return RULE_REPORT + findings


def _contract(
    *,
    rule_refs: Any = None,
    finding_refs: Any = None,
    resolved_scopes: Any = None,
    findings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if rule_refs is None:
        rule_refs = ["EV-REPORT"]
    if finding_refs is None:
        finding_refs = ["EV-REPORT"]
    entries = findings or []
    return {
        "schema_version": 1,
        "rules": [{
            "rule_id": "R01", "outcome": "通过", "reason": "来源页核对完成。",
            "evidence_ids": rule_refs,
            **({"resolved_scopes": resolved_scopes} if resolved_scopes is not None else {}),
        }],
        "findings": entries,
    }


def _with_contract(markdown: str, contract: dict[str, Any]) -> str:
    return markdown.rstrip() + "\n\n```summary_provenance\n" + json.dumps(
        contract, ensure_ascii=False,
    ) + "\n```"


def _validate(
    markdown: str,
    contract: dict[str, Any],
    catalog: dict[str, dict[str, Any]],
    *,
    finding_ids: set[str] | None = None,
    finding_dispositions: dict[str, str] | None = None,
    scopes: dict[str, list[dict[str, Any]]] | None = None,
):
    return validate_summary_provenance(
        _with_contract(markdown, contract), ["R01"], finding_ids or set(),
        {"R01": {"status": "responded", "result": "通过"}},
        finding_dispositions or {}, catalog,
        required_scopes_by_rule=scopes or {},
    )


def _source(evidence_id: str, ref: str, start: int, end: int, *, scope: str = "summary"):
    return {
        "evidence_id": evidence_id, "source_stage": "summary", "scope": scope,
        "reference_id": ref, "line_start": start, "line_end": end, "rule_ids": ["R01"],
    }


def test_unread_m999_in_finding_details_cannot_be_borrowed_from_valid_report_citation():
    fid = "F-001-001"
    report = _report(
        "\n## 复核结果\n| FID | 复核结果 | 理由/依据 |\n|---|---|---|\n"
        f"| {fid} | 成立 | 已核对 REPORT 第2页。 |\n\n"
        f"### {fid} [B] 条件问题（R01）\n证据来源：M999未读取。\n"
    )
    contract = _contract(findings=[{
        "finding_id": fid, "rule_id": "R01", "disposition": "成立",
        "reason": "REPORT 第2页证明问题成立。", "evidence_ids": ["EV-REPORT"],
    }])

    _clean, rules, findings, errors = _validate(
        report, contract, {"EV-REPORT": _source("EV-REPORT", "REPORT", 2, 3)},
        finding_ids={fid}, finding_dispositions={fid: "成立"},
    )

    assert "R01" not in rules
    assert findings == {fid}
    assert any("M999" in error and fid in error for error in errors)


@pytest.mark.parametrize("bad_refs", [17, {"evidence_id": "EV-REPORT"}, ["EV-REPORT", {}]])
def test_malformed_nested_evidence_refs_are_rejected_without_raising(bad_refs: Any):
    report = _report()
    contract = _contract(rule_refs=bad_refs, findings=[])

    _clean, rules, _findings, errors = _validate(
        report, contract, {"EV-REPORT": _source("EV-REPORT", "REPORT", 2, 2)},
    )

    assert "R01" in rules
    assert errors


def test_adjacent_summary_report_ranges_can_jointly_cover_a_failed_scope():
    scope = {
        "scope_id": "project:P7", "project_id": "P7", "page_ranges": [[2, 2]],
        "report_line_ranges": [{"line_start": 10, "line_end": 12}], "rule_ids": ["R01"],
        "material_ids": [],
    }
    catalog = {
        "EV-LEFT": _source("EV-LEFT", "REPORT", 10, 11),
        "EV-RIGHT": _source("EV-RIGHT", "REPORT", 12, 12),
    }
    contract = _contract(
        rule_refs=["EV-LEFT", "EV-RIGHT"],
        resolved_scopes=[{"scope_id": "project:P7", "evidence_ids": ["EV-LEFT", "EV-RIGHT"],
                          "material_dispositions": []}],
        findings=[],
    )

    _clean, rules, _findings, errors = _validate(report := RULE_REPORT, contract, catalog,
                                                  scopes={"R01": [scope]})

    assert report.startswith("## 检查覆盖表")
    assert rules == set()
    assert errors == []


def test_unrelated_material_read_does_not_resolve_failed_project_scope():
    scope = {
        "scope_id": "project:P7", "project_id": "P7", "page_ranges": [[2, 2]],
        "report_line_ranges": [{"line_start": 10, "line_end": 12}], "rule_ids": ["R01"],
        "material_ids": ["M01"],
    }
    catalog = {
        "EV-PARTIAL": _source("EV-PARTIAL", "REPORT", 10, 11),
        "EV-OTHER-MATERIAL": _source("EV-OTHER-MATERIAL", "M02", 3, 4),
    }
    contract = _contract(
        rule_refs=["EV-PARTIAL", "EV-OTHER-MATERIAL"],
        resolved_scopes=[{"scope_id": "project:P7", "evidence_ids": ["EV-PARTIAL"],
                          "material_dispositions":[{"reference_id":"M01", "status":"read",
                                                    "evidence_ids":["EV-OTHER-MATERIAL"]}]}],
        findings=[],
    )

    _clean, rules, _findings, errors = _validate(
        RULE_REPORT, contract, catalog, scopes={"R01": [scope]},
    )

    assert "R01" in rules
    assert any("does not cover lines 10-12" in error for error in errors)
    assert any("material M01 cites an unreturned range" in error for error in errors)


def test_fresh_scope_and_material_retrieval_can_resolve_previous_pending_rule():
    scope = {
        "scope_id": "project:P7", "project_id": "P7", "page_ranges": [[2, 2]],
        "report_line_ranges": [{"line_start": 10, "line_end": 12}], "rule_ids": ["R01"],
        "material_ids": ["M01"],
    }
    catalog = {
        "EV-PAGE": _source("EV-PAGE", "REPORT", 10, 12),
        "EV-MATERIAL": _source("EV-MATERIAL", "M01", 5, 6),
    }
    contract = _contract(
        rule_refs=["EV-PAGE", "EV-MATERIAL"],
        resolved_scopes=[{"scope_id": "project:P7", "evidence_ids": ["EV-PAGE"],
                          "material_dispositions":[{"reference_id":"M01", "status":"read",
                                                    "evidence_ids":["EV-MATERIAL"]}]}],
        findings=[],
    )

    _clean, rules, _findings, errors = _validate(
        RULE_REPORT, contract, catalog, scopes={"R01": [scope]},
    )

    assert rules == set()
    assert errors == []


def test_pending_one_finding_does_not_downgrade_independent_confirmed_finding_under_same_rule():
    markdown = (
        "## 检查覆盖表\n| 规则号 | 结果 | 证据/限制 |\n|---|---|---|\n"
        "| R01 | 不通过 | F-001-001已成立。 |\n\n"
        "## 复核结果\n| FID | 复核结果 | 理由/依据 |\n|---|---|---|\n"
        "| F-001-001 | 成立 | 独立有效来源已确认。 |\n"
        "| F-001-002 | 成立 | 来源范围尚未核实。 |\n"
    )

    result = _preserve_upstream_pending(markdown, {"R01"}, {"F-001-002"})

    assert "| F-001-001 | 成立 | 独立有效来源已确认。 |" in result
    assert "| F-001-002 | 待复核 | 来源范围尚未核实。" in result
