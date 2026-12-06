# -*- coding: utf-8 -*-
"""Summary provenance contract tests."""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from audit_summary_provenance import (
    build_inherited_catalog,
    evidence_id,
    extend_summary_catalog,
    extract_final_finding_dispositions,
    validate_summary_provenance,
)


def _report(block: dict) -> str:
    return (
        "## 检查覆盖表\n\n| 规则号 | 结果 | 证据/限制 |\n|---|---|---|\n"
        "| R01 | 不通过 | 报告第 2 页记录。 |\n\n"
        "## 复核结果\n\n| FID | 复核结果 | 理由/依据 |\n|---|---|---|\n"
        "| F-001-001 | 成立 | 报告第 2 页。 |\n\n"
        "```summary_provenance\n" + json.dumps(block, ensure_ascii=False) + "\n```\n"
    )


def _block(evidence: str) -> dict:
    return {
        "schema_version": 1,
        "rules": [{"rule_id": "R01", "outcome": "不通过", "reason": "来源记录确认。", "evidence_ids": [evidence]}],
        "findings": [{"finding_id": "F-001-001", "rule_id": "R01", "disposition": "成立",
                      "reason": "来源记录确认。", "evidence_ids": [evidence]}],
    }


def _validate(markdown: str, catalog: dict):
    return validate_summary_provenance(
        markdown, ["R01"], {"F-001-001"},
        {"R01": {"status": "responded", "result": "不通过"}},
        {"F-001-001": "成立"}, catalog,
    )


def test_valid_summary_contract_links_rule_and_finding_to_scoped_evidence():
    reference = evidence_id("project-review:P01", "fact", "X1", "REPORT", 5, 6, "a" * 64)
    catalog = {reference: {"rule_ids": ["R01"], "source_stage": "project-review:P01"}}

    clean, rules, findings, errors = _validate(_report(_block(reference)), catalog)

    assert "summary_provenance" not in clean
    assert (rules, findings, errors) == (set(), set(), [])


def test_unknown_m999_citation_invalidates_only_the_claimed_rule_and_finding():
    catalog = {"EV-valid": {"rule_ids": ["R01"], "source_stage": "project-review:P01"}}

    clean, rules, findings, errors = _validate(_report(_block("EV-M999")), catalog)

    assert "F-001-001" in findings
    assert "R01" in rules
    assert any("unknown evidence_id 'EV-M999'" in item for item in errors)
    assert "summary_provenance" not in clean


def test_same_rule_cannot_borrow_a_citation_from_another_rule_scope():
    catalog = {"EV-R02": {"rule_ids": ["R02"], "source_stage": "project-review:P02"}}

    _clean, rules, findings, errors = _validate(_report(_block("EV-R02")), catalog)

    assert rules == {"R01"}
    assert findings == {"F-001-001"}
    assert any("not validated for R01" in item for item in errors)


def test_missing_contract_marks_all_expected_decisions_affected():
    clean, rules, findings, errors = _validate("## Report\nNo machine block", {})

    assert clean == "## Report\nNo machine block"
    assert rules == {"R01"}
    assert findings == {"F-001-001"}
    assert errors


def test_final_finding_disposition_extractor_reads_authoritative_table():
    assert extract_final_finding_dispositions(_report(_block("EV-valid"))) == {"F-001-001": "成立"}


def test_markdown_cannot_claim_unknown_m999_while_contract_cites_other_valid_source():
    catalog = {"EV-valid": {"rule_ids": ["R01"], "reference_id": "REPORT"}}
    markdown = _report(_block("EV-valid")).replace("报告第 2 页记录", "M999 第 2 页记录")

    _clean, rules, findings, errors = _validate(markdown, catalog)

    assert rules == {"R01"}
    assert findings == set()
    assert any("Markdown source reference M999" in item for item in errors)


def test_inherited_catalog_skips_only_affected_rows_from_partial_stage(tmp_path):
    from audit_evidence import EvidenceStore

    store = EvidenceStore([], "## Page 1\nR01 evidence\nR02 evidence", 1)
    source = store.validate_range("REPORT", 1, 3)
    snapshot = {"exposed_ranges": [{**source, "mode": "eager"}]}
    citations = [{"reference_id": "REPORT", "line_start": 2, "line_end": 2}]
    (tmp_path / "accepted.json").write_text(json.dumps({
        "schema_version": 1,
        "rules": [
            {"rule_id": "R01", "evidence": citations},
            {"rule_id": "R02", "evidence": citations},
        ],
        "facts": [],
    }), encoding="utf-8")

    catalog = build_inherited_catalog(tmp_path, [{
        "stage_id": "project-review:P01", "status": "needs_review",
        "contract_file": "accepted.json", "contract_errors": ["rule:R02: invalid source"],
        "affected_rule_ids": ["R02"], "snapshot": snapshot,
    }], store)

    assert catalog
    assert {tuple(item["rule_ids"]) for item in catalog.values()} == {("R01",)}


def test_inherited_catalog_rejects_failed_contract_and_stale_source_hash(tmp_path):
    from audit_evidence import EvidenceStore

    store = EvidenceStore([], "## Page 1\noriginal evidence", 1)
    (tmp_path / "accepted.json").write_text(json.dumps({
        "schema_version": 1,
        "rules": [{"rule_id": "R01", "evidence": [
            {"reference_id": "REPORT", "line_start": 2, "line_end": 2},
        ]}],
        "facts": [],
    }), encoding="utf-8")
    stale = {"exposed_ranges": [{"reference_id": "REPORT", "line_start": 1, "line_end": 3,
                                  "content_sha256": "0" * 64}]}

    catalog = build_inherited_catalog(tmp_path, [
        {"stage_id": "project-review:P01", "status": "needs_review", "contract_file": "accepted.json",
         "contract_errors": ["rule:R01: invalid"], "affected_rule_ids": ["R01"], "snapshot": stale},
        {"stage_id": "project-review:P02", "status": "failed", "contract_file": "accepted.json",
         "snapshot": stale},
    ], store)

    assert catalog == {}


def test_summary_catalog_contains_only_successfully_returned_ranges():
    from audit_evidence import EvidenceStore

    store = EvidenceStore([], "## Page 1\nnewly read evidence", 1)
    start = store.source_ranges("REPORT", [1])[0]
    catalog = extend_summary_catalog({}, "summary", [{
        "status": "ok", "reference_id": "REPORT", "locations": [start],
    }, {"status": "error", "reference_id": "M999", "locations": []}], store, ["R01"])

    assert len(catalog) == 1
    item = next(iter(catalog.values()))
    assert item["scope"] == "summary"
    assert item["rule_ids"] == ["R01"]
