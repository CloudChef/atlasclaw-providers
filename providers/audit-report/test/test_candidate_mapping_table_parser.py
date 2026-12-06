# -*- coding: utf-8 -*-
"""Candidate ID mapping rows cannot substitute for final dispositions."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

import audit_service  # noqa: E402


def _report(mapping_table: str, final_table: str = "") -> str:
    return (
        "# 审核报告\n**总评：不通过**\n\n## 检查覆盖表\n"
        "| 规则号 | 项目 | 检查项 | 等级 | 结论 | 依据 |\n"
        "| R01 | 文件 | 编号 | B | 不通过 | 编号冲突 |\n\n"
        f"{mapping_table}\n\n{final_table}\n\n"
        "# 附录：分项目审核原文\n"
        "### F-001-001 [B] 编号冲突（R01）\n- **页码**：第 2 页\n"
    )


def test_candidate_mapping_table_does_not_override_authoritative_final_table() -> None:
    mapping = (
        "### 候选处置表\n"
        "| 原候选编号 | 最终问题编号 | 复核结果 | 最终等级 | 处置说明 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | F-001-001 | 待复核 | — | 映射历史记录 |"
    )
    final = (
        "## 问题总表\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | R01 | 成立 | B | 有原文支持 |"
    )

    verification, _summary = audit_service._llm_report_metadata(
        _report(mapping, final), ["R01"], allow_incomplete=True,
    )

    assert verification["findings"][0]["id"] == "F-001-001"
    assert verification["findings"][0]["severity"] == "B"
    assert verification.get("review_findings", []) == []
    assert "final_disposition_table_malformed" not in verification["warnings"]
    assert "final_disposition_table_missing" not in verification["warnings"]
    assert "missing_final_dispositions:F-001-001" not in verification["warnings"]


def test_mapping_table_without_authoritative_table_keeps_finding_pending() -> None:
    mapping = (
        "### 候选处置表\n"
        "| 原候选编号 | 最终问题编号 | 复核结果 | 最终等级 | 处置说明 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-001-001 | F-001-001 | 成立 | A | 候选行不能定论 |"
    )
    report = _report(mapping)

    with pytest.raises(RuntimeError, match="missing its authoritative final-disposition table"):
        audit_service._llm_report_metadata(report, ["R01"])

    verification, _summary = audit_service._llm_report_metadata(
        report, ["R01"], allow_incomplete=True,
    )

    assert verification["findings"] == []
    assert len(verification["review_findings"]) == 1
    finding = verification["review_findings"][0]
    assert finding["id"] == "F-001-001"
    assert finding["review_status"] == "待复核"
    assert finding["review_reason"] == "最终问题清单缺失，无法确认每个问题的最终结论。"
    assert finding["severity"] == ""
    assert "final_disposition_table_missing" in verification["warnings"]


def test_mapping_columns_do_not_hide_table_with_recognized_problem_id() -> None:
    table = (
        "## 问题总表\n"
        "| 问题编号 | 原候选编号 | 最终问题编号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-001-001 | F-001-001 | F-001-001 | 成立 | B | 权威行 |"
    )

    verification, _summary = audit_service._llm_report_metadata(
        _report("", table), ["R01"], allow_incomplete=True,
    )

    assert verification["findings"][0]["id"] == "F-001-001"
    assert "final_disposition_table_missing" not in verification["warnings"]


def test_duplicate_authoritative_dispositions_remain_rejected() -> None:
    table = (
        "## 问题总表\n"
        "| 问题编号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- |\n"
        "| F-001-001 | 成立 | B | 第一条 |\n"
        "| F-001-001 | 待复核 | — | 重复最终处置 |"
    )

    with pytest.raises(RuntimeError, match="contains duplicate final dispositions"):
        audit_service._llm_report_metadata(_report("", table), ["R01"])


def test_mapping_table_with_action_column_and_no_grade_is_not_a_final_table() -> None:
    mapping = (
        "### 候选编号映射\n"
        "| 原候选编号 | 最终问题编号 | 处置 |\n"
        "| --- | --- | --- |\n"
        "| F-001-001 | F-001-001 | 保留 |"
    )
    report = _report(mapping)

    with pytest.raises(RuntimeError, match="missing its authoritative final-disposition table"):
        audit_service._llm_report_metadata(report, ["R01"])

    verification, _summary = audit_service._llm_report_metadata(
        report, ["R01"], allow_incomplete=True,
    )

    assert verification["findings"] == []
    assert verification["review_findings"][0]["review_reason"] == "最终问题清单缺失，无法确认每个问题的最终结论。"
    assert "final_disposition_table_missing" in verification["warnings"]
