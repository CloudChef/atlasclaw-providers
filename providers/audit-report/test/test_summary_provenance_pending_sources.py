# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from audit_summary_provenance import validate_summary_provenance  # noqa: E402
from audit_summary_provenance import build_inherited_catalog  # noqa: E402


def test_inherited_catalog_includes_used_material_citations_only_for_unaffected_rules(
    tmp_path: Path,
):
    from audit_evidence import EvidenceStore
    from audit_provenance import StageEvidence

    store = EvidenceStore([{
        "reference_id": "M05", "kind": "ledger", "content": "line one\nline two\nline three",
    }], "", 0)
    stage_evidence = StageEvidence("project-review:P1", store)
    stage_evidence.expose("M05", 1, 2, "eager")
    good = store.validate_range("M05", 1, 2)
    unexposed = store.validate_range("M05", 3, 3)
    contract_path = tmp_path / "contracts" / "project.json"
    contract_path.parent.mkdir()
    contract_path.write_text(json.dumps({
        "schema_version": 1,
        "rules": [{"rule_id": "R01", "evidence": []},
                  {"rule_id": "R11", "evidence": []}],
        "materials": [{
            "reference_id": "M05", "status": "used", "rule_ids": ["R01", "R11"],
            "evidence": [
                {"reference_id": "M05", "line_start": 1, "line_end": 2,
                 "content_sha256": good["content_sha256"]},
                {"reference_id": "M05", "line_start": 3, "line_end": 3,
                 "content_sha256": unexposed["content_sha256"]},
            ],
        }],
        "facts": [],
    }), encoding="utf-8")

    catalog = build_inherited_catalog(tmp_path, [{
        "stage_id": "project-review:P1", "status": "complete",
        "contract_file": "contracts/project.json", "affected_rule_ids": ["R01"],
        "snapshot": stage_evidence.snapshot(),
    }], store)

    material_entries = [item for item in catalog.values() if item["scope"] == "material"]
    assert len(material_entries) == 1
    assert material_entries[0]["source_id"] == "M05"
    assert material_entries[0]["reference_id"] == "M05"
    assert material_entries[0]["line_start"] == 1
    assert material_entries[0]["line_end"] == 2
    assert material_entries[0]["rule_ids"] == ["R11"]


def _validate(
    *,
    outcome: str,
    evidence_text: str,
    disposition: str | None = None,
    finding_text: str = "",
    available_source_ids: set[str] | None = None,
    evidence_catalog: dict | None = None,
):
    finding_id = "F-000001" if disposition is not None else None
    report = (
        "# Summary\n\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        f"| R07 | 模块 | 条件 | B | {outcome} | {evidence_text} |\n"
    )
    finding_entries = []
    if finding_id:
        report += (
            "\n## 复核结果\n"
            "| FID | 复核结果 | 最终等级 | 理由/依据 |\n"
            "| --- | --- | --- | --- |\n"
            f"| {finding_id} | {disposition} | — | {finding_text} |\n"
            f"\n### {finding_id} [B] 项目问题（R07）\n- **判定依据**：{finding_text}\n"
        )
        finding_entries.append({
            "finding_id": finding_id,
            "rule_id": "R07",
            "disposition": disposition,
            "reason": "Fixture carries the stated disposition.",
            "evidence_ids": [],
        })
    block = {
        "schema_version": 1,
        "rules": [{
            "rule_id": "R07", "outcome": outcome,
            "reason": "Fixture states the source limitation.", "evidence_ids": [],
        }],
        "findings": finding_entries,
    }
    report += "\n```summary_provenance\n" + json.dumps(block) + "\n```\n"
    return validate_summary_provenance(
        report,
        ["R07"],
        {finding_id} if finding_id else set(),
        {"R07": {"result": outcome}},
        {finding_id: disposition} if finding_id and disposition else {},
        evidence_catalog or {},
        available_source_ids=available_source_ids,
    )


def test_pending_rule_can_explain_known_material_no_match_without_fabricated_evidence_id():
    _clean, affected_rules, _affected_findings, errors = _validate(
        outcome="待复核", evidence_text="M03 搜索无结果。",
        available_source_ids={"REPORT", "M03"},
    )

    assert errors == []
    assert affected_rules == set()


def test_na_rule_can_explain_known_material_reference_from_catalog():
    _clean, affected_rules, _affected_findings, errors = _validate(
        outcome="不适用", evidence_text="M03 未提供本项所需字段。",
        evidence_catalog={"CAT-M03": {"reference_id": "M03", "rule_ids": []}},
    )

    assert errors == []
    assert affected_rules == set()


def test_pending_finding_rejects_unknown_source_mention():
    _clean, _affected_rules, affected_findings, errors = _validate(
        outcome="待复核", evidence_text="尚不能确认。", disposition="待复核",
        finding_text="M999 记录未核实。", available_source_ids={"REPORT", "M03"},
    )

    assert any("finding:F-000001: Markdown source reference M999" in error for error in errors)
    assert affected_findings == {"F-000001"}


def test_known_but_unread_source_does_not_support_pass_or_confirmed_finding():
    _clean, affected_rules, affected_findings, errors = _validate(
        outcome="通过", evidence_text="M03 查询无结果。", disposition="成立",
        finding_text="M03 查询无结果。", available_source_ids={"REPORT", "M03"},
    )

    assert any("rule:R07: evidence_ids must be a list with at least one entry" in error
               for error in errors)
    assert any("finding:F-000001: evidence_ids must be a list with at least one entry" in error
               for error in errors)
    assert affected_rules == {"R07"}
    assert affected_findings == {"F-000001"}


def test_withdrawn_finding_keeps_strict_source_claim_check():
    _clean, _affected_rules, affected_findings, errors = _validate(
        outcome="待复核", evidence_text="尚不能确认。", disposition="撤回",
        finding_text="M03 查询无结果。", available_source_ids={"REPORT", "M03"},
    )

    assert any("finding:F-000001: Markdown source reference M03" in error for error in errors)
    assert affected_findings == {"F-000001"}
