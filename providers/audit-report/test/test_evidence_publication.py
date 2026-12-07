# -*- coding: utf-8 -*-
"""Publication gating for findings without verified evidence annotations."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "audit-report" / "scripts" / "evidence_publication.py"
sys.path.insert(0, str(ROOT / "skills" / "audit-report" / "scripts"))
spec = importlib.util.spec_from_file_location("evidence_publication", SCRIPT)
evidence_publication = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(evidence_publication)
sys.path.insert(0, str(ROOT / "api"))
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


def _captured_evidence(finding_id):
    return {
        "id": finding_id, "status": "captured", "evidence_verified": True,
        "images": [{"reference": f"evidence/{finding_id}-p1.png", "annotation_verified": True}],
    }


def test_verified_captures_remove_stale_screenshot_placeholders_and_internal_workflow_note():
    raw = _report().replace(
        "**一句话结论**：原结论含有 1 项成立问题。",
        "**一句话结论**：原结论含有 1 项成立问题。\n\n"
        "| 截图限制 | 本次汇总未随附可引用的截图文件，不能编造图片路径；"
        "F-R01-0001 建议调用方按上述位置补制红框截图。 |",
    ).replace(
        "## 3. 问题清单\n\n",
        "## 3. 问题清单\n\n### 候选处置\n"
        "未新增全局问题，未改号或合并候选。项目候选编号原样保留。\n\n",
    ).replace(
        "- **问题说明**：原文事实保留。",
        "- **问题说明**：原文事实保留。\n"
        "- **判定依据**：本次汇总未随附可引用的截图文件；该句属于待保留的业务依据。\n"
        "- **证据截图**：本次汇总未随附截图文件，不能编造图片路径；"
        "问题页为第 1 页，问题处为设备表首行，需按此位置补制红框截图。",
    )
    raw = raw.replace(
        "## 5. 检查覆盖表",
        "### 旁边章节\n\n本次汇总未随附截图文件；本节不属于问题的证据截图字段。\n\n"
        "## 5. 检查覆盖表",
    )

    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_captured_evidence("F-R01-0001")],
    )

    assert "不能编造图片路径" not in published
    assert "需按此位置补制红框截图" not in published
    assert "| 截图限制 |" not in published
    assert "未新增全局问题，未改号或合并候选" not in published
    assert "问题页为第 1 页，问题处为设备表首行" in published
    assert "- **证据截图**： 问题页为第 1 页" in published
    assert "**判定依据**：本次汇总未随附可引用的截图文件" in published
    assert "### 旁边章节\n\n本次汇总未随附截图文件" in published
    screenshot_line = next(line for line in published.splitlines() if "**证据截图**" in line)
    assert "本次汇总未随附截图文件" not in screenshot_line
    assert "原文事实保留。" in published
    assert "![问题证据](evidence/F-R01-0001.png)" in published


def test_structural_rule_tables_update_custom_ids_across_arbitrary_sections():
    raw = _report().replace("## 5. 检查覆盖表", "## 5. Evidence matrix")
    raw = raw.replace(
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |",
        "| Reference | Rule ID | Severity | Result | Check item | Module | Basis |",
    ).replace(
        "| --- | --- | --- | --- | --- | --- |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ).replace(
        "| R01 | 内容 | 检查项 | A | 不通过 | 原始规则结论 |",
        "| evidence note | DOC-AUD-731 | A | 不通过 | Checked item | Module X | initial basis |",
    )
    raw += (
        "\n## 6. Second matrix, no recognized title\n"
        "| Module | Check item | Severity | Rule ID | Result | Basis |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| Module Y | Another item | B | CUSTOM:9 | 不通过 | pending source |\n"
    )

    published = evidence_publication.apply_evidence_publication_gate(raw, [])

    assert "| evidence note | DOC-AUD-731 | A | 待复核 |" in published
    assert "| Module Y | Another item | B | CUSTOM:9 | 待复核 |" in published
    assert "待复核规则 2 条" in published


def test_verified_capture_removes_only_stale_limitation_not_real_resolution_limit():
    raw = _report().replace(
        "**一句话结论**：原结论含有 1 项成立问题。",
        "**一句话结论**：原结论含有 1 项成立问题。\n\n"
        "| 截图限制 | 本次汇总未随附可引用的截图文件；F-R01-0001 原始照片分辨率不足，"
        "需使用原图核实细节。 |",
    )

    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_captured_evidence("F-R01-0001")],
    )

    assert "| 截图限制 | F-R01-0001 原始照片分辨率不足，需使用原图核实细节。 |" in published
    assert "本次汇总未随附可引用的截图文件" not in published


def test_verified_capture_removes_stage_image_claim_but_unverified_keeps_it():
    raw = _report().replace(
        "- **问题说明**：原文事实保留。",
        "- **问题说明**：原文事实保留。\n"
        "- **证据截图**：未随本阶段提供图像截图；文字原文见上，问题页为第 7 页。",
    )

    captured = evidence_publication.apply_evidence_publication_gate(
        raw, [_captured_evidence("F-R01-0001")],
    )
    pending = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", False, "截图标注状态尚未核实")],
    )

    assert "未随本阶段提供图像截图" not in captured
    assert "文字原文见上，问题页为第 7 页" in captured
    assert "未随本阶段提供图像截图" in pending
    assert "文字原文见上，问题页为第 7 页" in pending


def test_failed_capture_keeps_genuine_screenshot_limitation_and_removes_workflow_note():
    raw = _report().replace(
        "**一句话结论**：原结论含有 1 项成立问题。",
        "**一句话结论**：原结论含有 1 项成立问题。\n\n"
        "| 截图限制 | 本次汇总未随附可引用的截图文件，需补制红框截图：F-R01-0001。 |",
    ).replace(
        "## 3. 问题清单\n\n",
        "## 3. 问题清单\n\n### 候选处置\n"
        "未新增全局问题，未改号或合并候选。项目候选编号原样保留。\n\n",
    ).replace(
        "- **问题说明**：原文事实保留。",
        "- **问题说明**：原文事实保留。\n"
        "- **证据截图**：本次汇总未随附截图文件，需按此位置补制红框截图。",
    )
    failed = {
        "id": "F-R01-0001", "status": "error", "evidence_verified": False,
        "images": [], "verification_reason": "第 1 页原文区域截图生成失败。",
    }

    published = evidence_publication.apply_evidence_publication_gate(raw, [failed])

    assert "本次汇总未随附截图文件" in published
    assert "需按此位置补制红框截图" in published
    assert "| 截图限制 |" in published
    assert "第 1 页原文区域截图生成失败" in published
    assert "未新增全局问题，未改号或合并候选" not in published


def test_unverified_established_finding_is_published_as_pending_without_changing_facts():
    raw = _report()
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", False, "未找到原文命中框")],
    )

    assert "**总评：待复核**" in published
    assert "| F-R01-0001 | R01 | 待复核 | — |" in published
    assert "### F-R01-0001 发现标题" in published
    assert "审核状态**：待复核" in published
    assert "原文事实保留。" in published
    assert "![问题证据](evidence/F-R01-0001.png)" in published
    assert "原因：" in published
    assert "原始模型判断" not in published
    assert "audit-raw.md" not in published
    assert "- **等级**：`—`" in published
    assert "| R01 | 内容 | 检查项 | A | 待复核 |" in published
    assert "| A · 严重 | 0 |" in published
    assert raw != published
    assert "### F-R01-0001 [A]" in raw


def test_downgraded_rule_preserves_model_basis_and_specific_capture_failure_reason():
    reason = "F-R01-0001 第1页原文引文未命中，未生成可核验红框"
    published = evidence_publication.apply_evidence_publication_gate(
        _report(), [_evidence("F-R01-0001", False, reason)],
    )

    row = next(line for line in published.splitlines() if line.startswith("| R01 |"))
    assert "原始规则结论" in row
    assert "系统取证未完成" in published
    assert reason in published


def test_downgraded_rule_detail_is_idempotent():
    reason = "F-R01-0001 第1页问题区域坐标无效，未完成红框核验"
    once = evidence_publication.apply_evidence_publication_gate(
        _report(), [_evidence("F-R01-0001", False, reason)],
    )
    twice = evidence_publication.apply_evidence_publication_gate(
        once, [_evidence("F-R01-0001", False, reason)],
    )

    assert twice.count(reason) == 3
    once_row = next(line for line in once.splitlines() if line.startswith("| R01 |"))
    twice_row = next(line for line in twice.splitlines() if line.startswith("| R01 |"))
    assert once_row == twice_row


def test_cross_rule_coverage_keeps_referenced_finding_capture_reason():
    raw = _report().replace(
        "| R01 | 内容 | 检查项 | A | 不通过 | 原始规则结论 |",
        "| R01 | 内容 | 检查项 | A | 不通过 | 原始规则结论 |\n"
        "| R02 | 内容 | 共享事实 | A | 不通过 | 详见 F-R01-0001 |",
    )
    reason = "F-R01-0001 第2页引文未命中，未完成文字证据核验"
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", False, reason)],
    )

    assert "规则 R02" not in published
    assert reason in published


def test_same_rule_multiple_findings_keep_each_capture_reason():
    raw = _report(findings=("F-R01-0001", "F-R01-0002"))
    first = "F-R01-0001 第1页坐标无效，未完成红框核验"
    second = "F-R01-0002 第3页截图生成失败，未完成图像核验"
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", False, first), _evidence("F-R01-0002", False, second)],
    )

    assert first in published
    assert second in published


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


def test_coverage_failure_referencing_verified_finding_in_another_rule_stays_failed():
    raw = _report().replace(
        "| R01 | 内容 | 检查项 | A | 不通过 | 原始规则结论 |",
        "| R01 | 内容 | 检查项 | A | 不通过 | 原始规则结论 |\n"
        "| R02 | 内容 | 共享事实 | A | 不通过 | 详见 F-R01-0001 |",
    )
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", True)],
    )

    assert "| R02 | 内容 | 共享事实 | A | 不通过 | 详见 F-R01-0001 |" in published


def test_coverage_reference_adjacent_to_chinese_text_is_recognized():
    raw = _report().replace(
        "| R01 | 内容 | 检查项 | A | 不通过 | 原始规则结论 |",
        "| R01 | 内容 | 检查项 | A | 不通过 | 原始规则结论 |\n"
        "| R02 | 内容 | 共享事实 | A | 不通过 | 同一事实已在F-R01-0001按R01列示 |",
    )
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", True)],
    )

    assert "| R02 | 内容 | 共享事实 | A | 不通过 | 同一事实已在F-R01-0001按R01列示 |" in published


def test_finding_id_boundary_rejects_hyphen_prefixed_identifier():
    assert evidence_publication.FINDING_ID_RE.findall("X-F-R01-0001") == []
    assert evidence_publication.FINDING_ID_RE.findall("同源F-R01-0001按R01") == ["F-R01-0001"]


def test_unknown_coverage_finding_reference_does_not_keep_failure():
    raw = _report().replace(
        "| R01 | 内容 | 检查项 | A | 不通过 | 原始规则结论 |",
        "| R01 | 内容 | 检查项 | A | 不通过 | 原始规则结论 |\n"
        "| R02 | 内容 | 共享事实 | A | 不通过 | 详见 F-R99-0001 |",
    )
    published = evidence_publication.apply_evidence_publication_gate(
        raw, [_evidence("F-R01-0001", True)],
    )

    assert "| R02 | 内容 | 共享事实 | A | 待复核 |" in published


def test_rule_fail_without_a_detailed_finding_becomes_review_not_pass():
    raw = _report(findings=(), coverage="不通过")
    published = evidence_publication.apply_evidence_publication_gate(raw, [])

    assert "| R01 | 内容 | 检查项 | A | 待复核 |" in published
    assert "**总评：待复核**" in published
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
    assert "模型未给出该问题最终处置结论，需重新处理审核结果。" in row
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


def test_reference_to_another_finding_not_duplicate_disposition():
    assert evidence_publication._is_duplicate_decision(
        "成立", "B", "章节号证据支持；页码差异已由F-R02-0001按R02计，不重复计数。"
    ) is False
    assert evidence_publication._is_duplicate_decision(
        "成立", "B", "同一事实，本行不另计；与F-R02-0001重复候选。"
    ) is True
    assert evidence_publication._is_duplicate_decision(
        "成立（与F-R02-0001重复，不另计）", "B", ""
    ) is True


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

    row = next(line for line in published.splitlines() if line.startswith("| R02 | 待复核 | 项目甲不通过"))
    assert "系统取证未完成" in row
    assert "F-R02-0001" in row
    assert "| R02 | 不通过 | 项目乙不通过 |" in published
    assert "| R02 | 不通过 | 总体不通过 |" in published
