from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from audit_project_prompts import render_report_template  # noqa: E402
from saved_project_rules import refresh_saved_project_rule_answers  # noqa: E402


@pytest.mark.asyncio
async def test_report_regeneration_rechecks_saved_project_warnings(tmp_path: Path, monkeypatch):
    import audit_delivery
    import run_document_audit
    from _rules import load_rules

    ruleset = load_rules()
    raw = "## 项目 2.4\n### 核查依据\n" + "\n".join(
        f"| {rule_id} 原规则标题 | 不适用 | 原始依据 |" for rule_id in ruleset.ids
    ) + "\n### 数值核查\n数据\n"
    stale = "## 项目 2.4\n### 核查依据\n| R01 | 待复核 | 旧解析缺失 |\n"
    old = [f"project_rule_missing:{rule_id}" for rule_id in ruleset.ids]
    workflow = {"projects": [_record(raw, stale, tmp_path, old)],
                "project_rule_warnings": [{"project_id": "2.4", "warnings": old}]}
    (tmp_path / "workflow.json").write_text(json.dumps(workflow), encoding="utf-8")
    (tmp_path / "completion.json").write_text(json.dumps({
        "warnings": [f"{warning}:2.4" for warning in old] + ["required_visual_stage_failed"],
    }), encoding="utf-8")
    report = "# 审核报告\n\n**总评：暂缓判定**\n\n## 5. 检查覆盖表\n" + (
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n| --- | --- | --- | --- | --- | --- |\n"
    ) + "\n".join(f"| {rule_id} | 模块 | 检查项 | B | 不适用 | 模型依据 |" for rule_id in ruleset.ids)
    report += "\n\n" + _report(stale, ", ".join(ruleset.ids))

    def deliver(markdown_path, source_pdf, output_pdf):
        output_pdf.write_bytes(b"%PDF-test")
        return {"report_pdf": str(output_pdf), "findings": [], "errors": [], "evidence_errors": []}

    monkeypatch.setattr(audit_delivery, "deliver_report", deliver)
    result = await run_document_audit.render_saved_report(
        report, tmp_path, tmp_path / "source.pdf", ruleset.ids, ruleset=ruleset,
    )
    rendered = (tmp_path / "audit.md").read_text(encoding="utf-8")
    assert not any(warning.startswith("project_rule_") for warning in result["warnings"])
    assert "required_visual_stage_failed" in result["warnings"]
    assert "旧解析缺失" not in rendered and "R01 原规则标题" in rendered
    assert "**总评：暂缓判定**" in rendered
    assert json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8")) == workflow


def _record(raw: str, old_markdown: str, output_dir: Path, warnings: list[str], *, write=True):
    path = output_dir / "projects" / "004-raw.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if write:
        path.write_text(raw, encoding="utf-8")
    return {
        "id": "2.4", "status": "complete", "completed_response_file": "projects/004-raw.md",
        "final_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "markdown": old_markdown, "rule_warnings": warnings,
    }


def _report(old_markdown: str, warning_ids: str) -> str:
    heading = render_report_template("project-rule-warnings-heading.md").strip()
    row = render_report_template(
        "project-rule-warning-row.md", PROJECT_ID="2.4", RULE_IDS=warning_ids,
    ).strip()
    return f"# Summary\nKeep this LLM paragraph.\n\n{heading}\n{row}\n\n# 附录：分项目审核原文\n\n{old_markdown}\n"


def test_refreshes_46_title_rows_and_removes_old_project_warning_section(tmp_path: Path):
    rules = {f"R{i:02d}": {"requires": []} for i in range(1, 47)}
    ruleset = SimpleNamespace(rules=rules, ids=list(rules))
    rows = [f"| {rule_id} 原规则标题 {rule_id} | 不适用 | 原始限定依据 {rule_id} |" for rule_id in rules]
    raw = "## 项目 2.4\n### 核查依据\n| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n" + "\n".join(rows) + "\n\n### 数值核查\n数据\n"
    stale_rows = "\n".join(f"| {rule_id} | 待复核 | 旧解析缺失 |" for rule_id in rules)
    stale_project = f"## 项目 2.4\n### 核查依据\n{stale_rows}\n### 数值核查\n数据"
    old_warnings = [f"project_rule_missing:{rule_id}" for rule_id in rules]
    record = _record(raw, stale_project, tmp_path, old_warnings)
    workflow = {"projects": [record], "project_rule_warnings": [{"project_id": "2.4", "warnings": old_warnings}]}

    refreshed, old_encoded, new_encoded = refresh_saved_project_rule_answers(
        _report(stale_project, ", ".join(rules)), workflow, tmp_path, ruleset, materials=None,
    )

    assert len(old_encoded) == 46
    assert new_encoded == []
    assert "Keep this LLM paragraph." in refreshed
    assert all(row in refreshed for row in rows)
    assert "旧解析缺失" not in refreshed
    assert "## 项目规则回答待复核" not in refreshed


def test_refresh_preserves_qualified_result_title_and_basis_when_material_guard_applies(tmp_path: Path):
    ruleset = SimpleNamespace(rules={"R19": {"requires": ["ledger"]}}, ids=["R19"])
    raw = "## 项目 2.4\n### 核查依据\n| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n| **R19 设备台账一致性** | 通过（限定） | 说明原有限定与依据 |\n\n### 数值核查\n数据\n"
    stale = "## 项目 2.4\n### 核查依据\n| R19 | 待复核 | 旧解析缺失 |\n### 数值核查\n数据"
    old_warnings = ["project_rule_missing:R19"]
    workflow = {
        "projects": [_record(raw, stale, tmp_path, old_warnings)],
        "project_rule_warnings": [{"project_id": "2.4", "warnings": old_warnings}],
    }

    refreshed, old_encoded, new_encoded = refresh_saved_project_rule_answers(
        _report(stale, "R19"), workflow, tmp_path, ruleset, materials=[],
    )

    assert old_encoded == ["project_rule_missing:R19:2.4"]
    assert new_encoded == ["project_rule_input_missing:R19:2.4:ledger"]
    assert "模型结论：通过（限定）" in refreshed
    assert "模型原规则号/标题：**R19 设备台账一致性**" in refreshed
    assert "说明原有限定与依据" in refreshed
    assert "待复核" in refreshed


@pytest.mark.parametrize("failure", ["missing", "hash_mismatch", "non_unique_markdown"])
def test_unverifiable_saved_project_is_left_unchanged(tmp_path: Path, failure: str):
    ruleset = SimpleNamespace(rules={"R01": {"requires": []}}, ids=["R01"])
    raw = "## 项目 P\n### 核查依据\n| R01 title | 通过 | source basis |\n"
    stale = "## 项目 P\n### 核查依据\n| R01 | 待复核 | old parser |"
    warnings = ["project_rule_missing:R01"]
    record = _record(raw, stale, tmp_path, warnings, write=failure != "missing")
    if failure == "hash_mismatch":
        record["final_sha256"] = "0" * 64
    workflow = {"projects": [record], "project_rule_warnings": [{"project_id": "P", "warnings": warnings}]}
    combined = _report(stale, "R01")
    if failure == "non_unique_markdown":
        combined += "\n" + stale

    refreshed, old_encoded, new_encoded = refresh_saved_project_rule_answers(
        combined, workflow, tmp_path, ruleset, materials=None,
    )

    assert refreshed == combined
    assert old_encoded == []
    assert new_encoded == []
