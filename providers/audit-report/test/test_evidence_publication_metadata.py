# -*- coding: utf-8 -*-
"""Evidence publication gating stays consistent with API report metadata."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "audit-report" / "scripts" / "evidence_publication.py"
spec = importlib.util.spec_from_file_location("evidence_publication_metadata", SCRIPT)
evidence_publication = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(evidence_publication)
sys.path.insert(0, str(ROOT / "api"))
import audit_service  # noqa: E402


def _report() -> str:
    return """# 审核报告

**总评：不通过**

**一句话结论**：三项问题成立。

## 2. 问题清单

| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 问题摘要 | 理由/依据 |
| --- | --- | --- | --- | --- | --- | --- |
| F-R01-0001 | R01 | 成立 | A | 第 2 页 | 第一项问题 | 该页存在对应违规 |
| F-R01-0002 | R01 | 成立 | A | 第 8 页 | 第二项问题 | 该页存在对应违规 |
| F-R02-0001 | R02 | 成立 | B | 第 9 页 | 第三项问题 | 该页存在对应违规 |

## 4. 检查覆盖表

| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |
| --- | --- | --- | --- | --- | --- |
| R01 | 文件 | 第一规则 | A | 不通过 | 第 2 页和第 8 页 |
| R02 | 内容 | 第二规则 | B | 不通过 | 第 9 页 |

**最终处置**：有效问题共 3 项，均成立。总评“不通过”。

# 附录：分项目审核原文

### F-R01-0001 [A] 第一项问题（R01）
- **规则号**：`R01`
- **页码**：第 2 页
- **问题摘要**：第一项问题

### F-R01-0002 [A] 第二项问题（R01）
- **规则号**：`R01`
- **页码**：第 8 页
- **问题摘要**：第二项问题

### F-R02-0001 [B] 第三项问题（R02）
- **规则号**：`R02`
- **页码**：第 9 页
- **问题摘要**：第三项问题
"""


def _delivery_finding(finding_id: str, verified: bool) -> dict[str, object]:
    return {
        "id": finding_id,
        "evidence_verified": verified,
        "verification_reason": "未能标注问题区域",
    }


def _coverage(verification: dict[str, object], rule_id: str) -> str:
    results = verification["results"]
    assert isinstance(results, list)
    return next(row["verdict"] for row in results if row["rule"] == rule_id)


def test_mixed_annotation_results_flow_into_real_api_metadata_without_changing_raw_report():
    raw = _report()
    original_raw = raw
    published = evidence_publication.apply_evidence_publication_gate(raw, [
        _delivery_finding("F-R01-0001", True),
        _delivery_finding("F-R01-0002", False),
        _delivery_finding("F-R02-0001", False),
    ])

    assert raw == original_raw
    assert "| F-R01-0002 | R01 | 成立 | A |" in raw
    assert "| R01 | 文件 | 第一规则 | A | 不通过 |" in raw
    verification, summary = audit_service._llm_report_metadata(published, ["R01", "R02"])

    assert _coverage(verification, "R01") == "FAIL"
    assert _coverage(verification, "R02") == "REVIEW"
    assert verification["finding_ids"] == ["F-R01-0001"]
    assert [item["id"] for item in verification["findings"]] == ["F-R01-0001"]
    assert [item["id"] for item in verification["review_findings"]] == ["F-R01-0002", "F-R02-0001"]
    assert summary == {
        "findings_total": 1,
        "findings_review": 1,
        "grade_summary": {"A": 1, "B": 0, "C": 0},
    }
    assert "**总评：不通过**" in published


def test_no_verified_red_annotations_changes_all_failures_to_review_not_failure():
    raw = _report()
    original_raw = raw
    published = evidence_publication.apply_evidence_publication_gate(raw, [
        _delivery_finding("F-R01-0001", False),
        _delivery_finding("F-R01-0002", False),
        _delivery_finding("F-R02-0001", False),
    ])

    assert raw == original_raw
    assert "**总评：需补充材料**" in published
    assert "| R01 | 文件 | 第一规则 | A | 待复核 |" in published
    assert "| R02 | 内容 | 第二规则 | B | 待复核 |" in published
    verification, summary = audit_service._llm_report_metadata(published, ["R01", "R02"])

    assert verification["verdict"] == "需补充材料"
    assert verification["counts"]["FAIL"] == 0
    assert verification["counts"]["REVIEW"] == 2
    assert verification["finding_ids"] == []
    assert verification["findings"] == []
    assert [item["id"] for item in verification["review_findings"]] == [
        "F-R01-0001", "F-R01-0002", "F-R02-0001",
    ]
    assert summary == {
        "findings_total": 0,
        "findings_review": 2,
        "grade_summary": {"A": 0, "B": 0, "C": 0},
    }


def test_overall_failure_without_findings_or_coverage_becomes_review_in_incomplete_api_metadata():
    raw = "# 审核报告\n\n**总评：不通过**\n"
    published = evidence_publication.apply_evidence_publication_gate(raw, [])

    assert "**总评：需补充材料**" in published
    verification, summary = audit_service._llm_report_metadata(
        published, ["R01"], allow_incomplete=True,
    )
    assert verification["verdict"] == "需补充材料"
    assert verification["counts"] == {"PASS": 0, "FAIL": 0, "NA": 0, "REVIEW": 1}
    assert verification["results"][0]["verdict"] == "REVIEW"
    assert summary == {"findings_total": 0, "findings_review": 1,
                       "grade_summary": {"A": 0, "B": 0, "C": 0}}


def test_markdown_decorated_disposition_grade_and_coverage_are_recognized():
    raw = _report().replace("| F-R01-0001 | R01 | 成立 | A |", "| F-R01-0001 | R01 | **成立** | **A** |", 1)
    raw = raw.replace("| R01 | 文件 | 第一规则 | A | 不通过 |", "| R01 | 文件 | 第一规则 | A | **不通过** |", 1)
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_delivery_finding("F-R01-0001", True)],
    )

    assert "| F-R01-0001 | R01 | **成立** | **A** |" in published
    assert "| R01 | 文件 | 第一规则 | A | **不通过** |" in published
    verification, summary = audit_service._llm_report_metadata(published, ["R01", "R02"])
    assert verification["finding_ids"] == ["F-R01-0001"]
    assert _coverage(verification, "R01") == "FAIL"
    assert summary["grade_summary"] == {"A": 1, "B": 0, "C": 0}
