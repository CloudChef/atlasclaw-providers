# -*- coding: utf-8 -*-
"""Publication gating for findings without verified evidence annotations."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "audit-report" / "scripts" / "evidence_publication.py"
spec = importlib.util.spec_from_file_location("evidence_publication", SCRIPT)
evidence_publication = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(evidence_publication)
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "skills" / "audit-report" / "scripts"))
import audit_service  # noqa: E402


def _report(*, verdict="不通过", findings=("F-R01-0001",), coverage="不通过"):
    detail_sections = "\n\n".join(
        f"### {finding} [A] 发现标题\n\n- **审核状态**：成立\n- **等级**：`A · 严重`\n- **规则号**：`R01`\n- **问题说明**：原文事实保留。\n\n![问题证据](evidence/{finding}.png)"
        for finding in findings
    )
    disposition_rows = "\n".join(
        f"| {finding} | R01 | 成立 | A | 第 1 页 | 位置 | 问题 | 原因 | 内置 |"
        for finding in findings
    )
    return f"""# 检测报告

**总评：{verdict}**

| 等级 | 数量 | 说明 |
| --- | --- | --- |
| A · 严重 | {len(findings)} | R01 |
| B · 主要 | 0 | — |
| C · 次要 | 0 | — |

**一句话结论**：原结论含有 {len(findings)} 项成立问题。

## 3. 问题清单

| 序号/FID | 规则号 | 复核结果 | 最终等级 | 页码 | 位置 | 问题摘要 | 理由/依据 | 规则来源 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
{disposition_rows}

{detail_sections}

## 5. 检查覆盖表

| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |
| --- | --- | --- | --- | --- | --- |
| R01 | 内容 | 检查项 | A | {coverage} | 原始规则结论 |

**最终处置**：有效问题共 {len(findings)} 项，均成立。总评“不通过”。
"""


def _evidence(finding_id, verified, reason="未能标注问题区域"):
    return {"id": finding_id, "evidence_verified": verified, "verification_reason": reason}


def test_unverified_established_finding_is_published_as_pending_without_changing_facts():
    raw = _report()
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", False, "未找到原文命中框")],
    )

    assert "**总评：需补充材料**" in published
    assert "| F-R01-0001 | R01 | 待复核 | — |" in published
    assert "### F-R01-0001 发现标题" in published
    assert "审核状态**：待复核" in published
    assert "原文事实保留。" in published
    assert "![问题证据](evidence/F-R01-0001.png)" in published
    assert "问题区域未能定位确认" in published
    assert "原始模型判断" not in published
    assert "audit-raw.md" not in published
    assert "- **等级**：`—`" in published
    assert "| R01 | 内容 | 检查项 | A | 待复核 |" in published
    assert "| A · 严重 | 0 |" in published
    assert raw != published
    assert "### F-R01-0001 [A]" in raw


def test_downgraded_reason_fields_no_longer_assert_failure_but_source_quote_is_preserved():
    raw = _report().replace(
        "| F-R01-0001 | R01 | 成立 | A | 第 1 页 | 位置 | 问题 | 原因 | 内置 |",
        "| F-R01-0001 | R01 | 成立 | A | 第 1 页 | 位置 | 问题 | 字段一致性不成立，R19成立 | 内置 |",
    ).replace(
        "- **问题说明**：原文事实保留。",
        "- **问题说明**：原文事实保留。\n"
        "- **判定依据**：R19不通过，字段一致性不成立。\n"
        "- **不规范说明**：R19成立。\n"
        "> 原文引文：‘R19不通过’。",
    )
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", False, "未能在第 5 页定位问题区域")],
    )

    row = next(line for line in published.splitlines() if line.startswith("| F-R01-0001 |"))
    assert "R19成立" not in row
    assert "证据定位不足，需复核后确认" in row
    assert "- **判定依据**：证据定位不足，需复核后确认。原因：未能在第 5 页定位问题区域" in published
    assert "- **不规范说明**：证据定位不足，需复核后确认。原因：未能在第 5 页定位问题区域" in published
    assert "> 原文引文：‘R19不通过’。" in published
    assert "原文事实保留。" in published


def test_original_pending_finding_keeps_its_model_reason():
    raw = _report().replace(
        "| F-R01-0001 | R01 | 成立 | A | 第 1 页 | 位置 | 问题 | 原因 | 内置 |",
        "| F-R01-0001 | R01 | 待复核 | — | 第 1 页 | 位置 | 问题 | 原模型判定理由：R19成立，需进一步核实。 | 内置 |",
    ).replace(
        "- **审核状态**：成立\n- **等级**：`A · 严重`",
        "- **审核状态**：待复核。原模型判定理由：R19成立，需进一步核实。\n- **等级**：`—`",
    ).replace(
        "- **问题说明**：原文事实保留。",
        "- **问题说明**：原文事实保留。\n- **判定依据**：R19成立，需进一步核实。",
    )
    published = evidence_publication.apply_evidence_publication_gate(raw, [])

    row = next(line for line in published.splitlines() if line.startswith("| F-R01-0001 |"))
    assert "原模型判定理由：R19成立，需进一步核实。" in row
    assert "- **判定依据**：R19成立，需进一步核实。" in published
    assert published.count("**审核状态**") == 1


def test_confirmed_finding_keeps_determinative_reason_and_source_quote():
    raw = _report().replace(
        "- **问题说明**：原文事实保留。",
        "- **问题说明**：原文事实保留。\n"
        "- **判定依据**：R19不通过，字段一致性不成立。\n"
        "> 原文引文：‘R19不通过’。",
    )
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", True)],
    )

    assert "- **判定依据**：R19不通过，字段一致性不成立。" in published
    assert "> 原文引文：‘R19不通过’。" in published


def test_one_verified_finding_keeps_same_rule_failed_when_another_is_unverified():
    raw = _report(findings=("F-R01-0001", "F-R01-0002"))
    published = evidence_publication.apply_evidence_publication_gate(raw, [
        _evidence("F-R01-0001", True),
        _evidence("F-R01-0002", False),
    ])

    assert "| F-R01-0001 | R01 | 成立 | A |" in published
    assert "| F-R01-0002 | R01 | 待复核 | — |" in published
    assert "| R01 | 内容 | 检查项 | A | 不通过 |" in published
    assert "| A · 严重 | 1 |" in published
    assert "**总评：不通过**" in published


def test_rule_fail_without_a_detailed_finding_becomes_review_not_pass():
    raw = _report(findings=(), coverage="不通过")
    published = evidence_publication.apply_evidence_publication_gate(raw, [])

    assert "| R01 | 内容 | 检查项 | A | 待复核 |" in published
    assert "**总评：需补充材料**" in published
    assert "| R01 | 内容 | 检查项 | A | 通过 |" not in published


def test_withdrawn_finding_is_not_upgraded_or_regraded():
    raw = _report().replace("| F-R01-0001 | R01 | 成立 | A |", "| F-R01-0001 | R01 | 撤回 | — |")
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", True)],
    )

    assert "| F-R01-0001 | R01 | 撤回 | — |" in published
    assert "### F-R01-0001 发现标题" in published
    assert "**审核状态**：撤回" in published
    assert "- **等级**：`—`" in published


def test_missing_detail_prevents_a_finding_from_counting_as_confirmed():
    raw = _report()
    start = raw.index("### F-R01-0001 [A]")
    end = raw.index("## 5. 检查覆盖表", start)
    raw = raw[:start] + raw[end:]
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", True)],
    )

    assert "| F-R01-0001 | R01 | 待复核 | — |" in published
    assert "| R01 | 内容 | 检查项 | A | 待复核 |" in published
    assert "| A · 严重 | 0 |" in published


def test_finding_detail_in_project_appendix_counts_as_detail():
    raw = _report().replace(
        "### F-R01-0001 [A] 发现标题\n\n- **规则号**：`R01`\n- **问题说明**：原文事实保留。", "",
    ) + "\n\n# 附录：分项目审核原文\n\n### F-R01-0001 [A] 附录详情\n\n原文事实保留。\n"
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", True)],
    )

    assert "| F-R01-0001 | R01 | 成立 | A |" in published
    assert "| R01 | 内容 | 检查项 | A | 不通过 |" in published
    assert "| A · 严重 | 1 |" in published
    verification, summary = audit_service._llm_report_metadata(published, ["R01"])
    assert verification["finding_ids"] == ["F-R01-0001"]
    assert summary == {"findings_total": 1, "findings_review": 0, "grade_summary": {"A": 1, "B": 0, "C": 0}}


def test_detail_without_main_disposition_is_pending_even_when_its_image_is_verified():
    raw = _report().replace(
        "| F-R01-0001 | R01 | 成立 | A | 第 1 页 | 位置 | 问题 | 原因 | 内置 |\n", "",
    )
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", True)],
    )

    assert "| F-R01-0001 | R01 | 待复核 | — |" in published
    verification, summary = audit_service._llm_report_metadata(published, ["R01"])
    assert verification["finding_ids"] == []
    assert [item["id"] for item in verification["review_findings"]] == ["F-R01-0001"]
    assert summary["findings_total"] == 0


def test_missing_disposition_table_is_created_for_detail_only_findings():
    raw = _report()
    start = raw.index("| 序号/FID | 规则号 | 复核结果 |")
    end = raw.index("### F-R01-0001 [A]", start)
    raw = raw[:start] + raw[end:]
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", True)],
    )

    assert "| 问题编号 | 最终规则号 | 复核结果 | 最终等级 | 页码 | 理由/依据 |" in published
    row = next(line for line in published.splitlines() if line.startswith("| F-R01-0001 |"))
    assert "| R01 | 待复核 | — | — |" in row
    assert "缺少主处置记录，暂列待复核。" in row
    verification, summary = audit_service._llm_report_metadata(published, ["R01"])
    assert verification["finding_ids"] == []
    assert [item["id"] for item in verification["review_findings"]] == ["F-R01-0001"]
    assert summary["findings_total"] == 0


def test_duplicate_disposition_is_preserved_but_does_not_hold_rule_failed():
    raw = _report().replace(
        "| F-R01-0001 | R01 | 成立 | A | 第 1 页 | 位置 | 问题 | 原因 | 内置 |",
        "| F-R01-0001 | R01 | 成立 | A | 第 1 页 | 位置 | 问题 | 本行不另计，重复候选 | 内置 |",
    )
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", True)],
    )

    assert "| F-R01-0001 | R01 | 成立 | A | 第 1 页 | 位置 | 问题 | 本行不另计，重复候选 | 内置 |" in published
    assert "| R01 | 内容 | 检查项 | A | 待复核 |" in published
    verification, summary = audit_service._llm_report_metadata(published, ["R01"])
    assert verification["findings"] == []
    assert [item["id"] for item in verification["duplicate_findings"]] == ["F-R01-0001"]
    assert summary["grade_summary"] == {"A": 0, "B": 0, "C": 0}


def test_project_rule_rows_use_same_project_findings_not_another_project_annotation():
    raw = """# 审核报告

## 1. 审核结论

**总评：不通过**

## 2. 问题清单

| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 理由/依据 |
| --- | --- | --- | --- | --- | --- |
| F-R02-0001 | R02 | 成立 | B | 第 2 页 | 本项目问题 |
| F-R02-0002 | R02 | 成立 | B | 第 8 页 | 另一项目问题 |

| # | 结果 | 证据 |
| --- | --- | --- |
| R02 | 不通过 | 总体不通过 |

# 附录：分项目审核原文

## 项目 2.1 项目甲

| 规则号 | 结果 | 说明 |
| --- | --- | --- |
| R02 | 不通过 | 项目甲不通过 |

### F-R02-0001 [B] 项目甲问题（R02）
- **规则号**：`R02`

## 项目 2.2 项目乙

| 规则号 | 结果 | 说明 |
| --- | --- | --- |
| R02 | 不通过 | 项目乙不通过 |

### F-R02-0002 [B] 项目乙问题（R02）
- **规则号**：`R02`
"""
    published = evidence_publication.apply_evidence_publication_gate(raw, [
        _evidence("F-R02-0001", False), _evidence("F-R02-0002", True),
    ])

    assert "| R02 | 待复核 | 项目甲不通过；未能核实与该规则关联的问题详情，暂列待复核。 |" in published
    assert "| R02 | 不通过 | 项目乙不通过 |" in published
    assert "| R02 | 不通过 | 总体不通过 |" in published
