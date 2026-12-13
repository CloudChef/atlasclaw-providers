from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import run_document_audit  # noqa: E402


def _write_docx(path: Path, image: Path | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph("Audit report")
    if image is not None and image.is_file():
        document.add_picture(str(image))
    document.save(path)


def test_publishable_report_marks_missing_conclusions_without_inventing_passes() -> None:
    partial = (
        "# 审核报告\n\n## 2. 总评\n\n"
        "## 5. 检查覆盖表\n\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 页码 | 页码连续完整 | C | 通过 | 第 1 页 |\n"
    )

    normalized = run_document_audit.normalize_publishable_report(partial, ["R01", "R02"])

    assert "总评：待复核（模型未给出结论）" in normalized
    assert "| R01 | 页码 | 页码连续完整 | C | 通过 | 第 1 页 |" in normalized
    assert "| R02 |" in normalized
    assert "| 待复核 | 模型未提供此规则结论 |" in normalized
    assert "报告已生成，部分结果待复核" in normalized
    assert "通过 | 模型未提供" not in normalized
    assert run_document_audit.validate_markdown(normalized, ["R01", "R02"])
    from render_report import markdown_to_html
    rendered = markdown_to_html(normalized, str(Path.cwd()))
    assert "<table" in rendered
    assert 'class="result result-review">证据不足</span>' in rendered
    assert "模型未说明具体原因，尚不能确定缺少哪项证据。建议更新文档之后重新进行审核。" in rendered


def test_publishable_report_keeps_complete_legacy_conclusion_header_unchanged() -> None:
    report = (
        "# 审核报告\n**总评：需补充材料**\n\n## 检查覆盖表\n"
        "| 规则号 | 模块 | 检查项 | 等级 | 结论 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R07 | 标准 | 年代号 | B | 通过（仅年代号形式） | 第 2 页 |\n"
    )

    normalized = run_document_audit.normalize_publishable_report(report, ["R07"])

    assert "| 结论 |" in normalized
    assert "| R07 | 标准 | 年代号 | B | 通过（仅年代号形式） | 第 2 页 |" in normalized
    assert "报告未完成" not in normalized
    assert run_document_audit._report_completeness_warnings(normalized, ["R07"]) == []


def test_missing_candidate_disposition_is_a_completeness_warning() -> None:
    markdown = (
        "# 审核报告\n**总评：通过**\n\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 页码 | 页码连续完整 | C | 通过 | 第 1 页 |\n\n"
        "> 报告已生成，部分结果待复核：模型未提供部分候选处置结论；相关项已标为待复核。待复核不代表通过。\n"
    )

    warnings = run_document_audit._report_completeness_warnings(markdown, ["R01"])

    assert "candidate_disposition_missing" in warnings


def test_complete_candidate_disposition_table_clears_stale_notice() -> None:
    markdown = (
        "# 审核报告\n**总评：不通过**\n\n"
        "> 报告已生成，部分结果待复核：模型未提供部分候选处置结论；相关项已标为待复核。\n\n"
        "### 2.1 候选处置表\n\n"
        "| 原候选编号 | 规则号 | 原项目结论/等级 | 全局复核结果 | 最终问题编号 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        "| F-001-001 | R19 | 不通过 / B | 成立 | F-000-001 | B | 已确认 |\n"
        "| 新增 | R02 | — | 成立 | F-000-002 | C | 已确认 |\n\n"
        "## 检查覆盖表\n"
        "| 规则号 | 模块 | 检查项 | 等级 | 结论 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R19 | 设备 | 一致性 | B | 通过 | 第 6 页 |\n"
    )

    warnings = run_document_audit._report_completeness_warnings(markdown, ["R19"])

    assert "candidate_disposition_missing" not in warnings
    assert "coverage_row_missing:R19" not in warnings
    normalized = run_document_audit.normalize_publishable_report(markdown, ["R19"])
    assert "模型未提供部分候选处置结论" not in normalized


def test_unconfirmed_成立_coverage_status_is_pending_with_format_reason() -> None:
    report = (
        "# 审核报告\n**总评：不通过**\n\n## 检查覆盖表\n"
        "| 规则号 | 模块 | 检查项 | 等级 | 结论 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R17 | 目录 | 页码 | B | 成立（并入 R02） | 第 2 页 |\n"
    )

    with pytest.raises(ValueError, match="R17"):
        run_document_audit.validate_markdown(report, ["R17"])

    normalized = run_document_audit.normalize_publishable_report(report, ["R17"])

    assert "| R17 | 目录 | 页码 | B | 待复核 |" in normalized
    assert "格式无法识别" in normalized
    assert "成立（并入 R02）" in normalized
    assert "模型未提供此规则结论" not in normalized
    assert "coverage_row_missing:R17" in run_document_audit._report_completeness_warnings(
        report, ["R17"],
    )


def test_placeholder_overall_is_replaced_with_pending_status() -> None:
    report = "# 审核报告\n**总评：<通过 / 不通过>**\n\n## 检查覆盖表\n"

    normalized = run_document_audit.normalize_publishable_report(report, [])

    assert normalized.count("**总评：") == 1
    assert "**总评：待复核（模型未给出结论）**" in normalized
    assert "<通过 / 不通过>" not in normalized


def test_malformed_duplicate_rule_rows_keep_their_original_evidence() -> None:
    report = (
        "# 审核报告\n**总评：通过**\n\n## 检查覆盖表\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R20 | 设备信息 | 外来设备一致性 | B | 通过/待复核 | S41 是否外来无法确认 |\n"
        "| R20 | 设备信息 | 外来设备一致性 | B | 待复核 | 未提供外来属性 |\n"
    )

    normalized = run_document_audit.normalize_publishable_report(report, ["R20"])

    assert normalized.count("| R20 |") == 1
    assert "模型原始覆盖记录" in normalized
    assert "通过/待复核" in normalized
    assert "S41 是否外来无法确认" in normalized
    assert "未提供外来属性" in normalized


def test_verified_canonical_finding_is_not_overwritten_by_same_rule_self_alias_withdrawal() -> None:
    from evidence_publication import apply_evidence_publication_gate

    report = (
        "# 审核报告\n\n**总评：不通过**\n\n## 问题清单\n\n### 问题总表\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-R07-0001 | R07 | 成立 | B | 标准版本错误。 |\n"
        "| F-R07-0001 → F-R07-0001 | R07 | 撤回（重复合并） | — | 已并入同一标准版本事实。 |\n\n"
        "## 问题详情\n\n### F-R07-0001 [B] 标准版本错误（R07）\n\n"
        "- **规则号**：R07\n- **等级**：B\n- **页码**：第6页\n"
        "- **证据类型**：文字\n- **原文上下文**：Q/JLY J7110274D-2020\n\n"
        "## 检查覆盖表\n\n"
        "| 规则号 | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R07 | 标准 | 最新版本 | B | 不通过 | 第6页引用旧版。 |\n"
    )

    published = apply_evidence_publication_gate(
        report, [{"id": "F-R07-0001", "evidence_verified": True}],
    )

    assert "### F-R07-0001 [B] 标准版本错误（R07）" in published
    assert "**审核状态**：撤回" not in published
    assert "| R07 | 标准 | 最新版本 | B | 不通过 | 第6页引用旧版。 |" in published


@pytest.mark.parametrize(
    ("second_rule", "second_decision", "second_grade"),
    [("R08", "撤回", "B"), ("R07", "待复核", "B"), ("R07", "成立", "A")],
)
def test_conflicting_disposition_rows_make_canonical_finding_pending(
    second_rule: str, second_decision: str, second_grade: str,
) -> None:
    from evidence_publication import apply_evidence_publication_gate

    report = (
        "# 审核报告\n\n**总评：不通过**\n\n## 问题清单\n\n### 问题总表\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-R07-0001 | R07 | 成立 | B | 标准版本错误。 |\n"
        f"| F-R07-0001 | {second_rule} | {second_decision} | {second_grade} | 第二处记录不同。 |\n\n"
        "## 问题详情\n\n### F-R07-0001 [B] 标准版本错误（R07）\n\n"
        "- **规则号**：R07\n- **等级**：B\n- **页码**：第6页\n"
        "- **证据类型**：文字\n- **原文上下文**：Q/JLY J7110274D-2020\n\n"
        "## 检查覆盖表\n\n"
        "| 规则号 | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R07 | 标准 | 最新版本 | B | 不通过 | 第6页引用旧版。 |\n"
    )

    published = apply_evidence_publication_gate(
        report, [{"id": "F-R07-0001", "evidence_verified": True}],
    )

    assert "**审核状态**：待复核" in published
    assert "处置记录存在冲突" in published
    assert "| R07 | 标准 | 最新版本 | B | 待复核 |" in published


def test_canonical_disposition_after_alias_self_map_remains_confirmed() -> None:
    from evidence_publication import apply_evidence_publication_gate

    report = (
        "# 审核报告\n\n**总评：不通过**\n\n## 问题清单\n\n### 问题总表\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-R07-0001 → F-R07-0001 | R07 | 撤回（重复合并） | — | 同一事实重复合并。 |\n"
        "| F-R07-0001 | R07 | 成立 | B | 标准版本错误。 |\n\n"
        "## 问题详情\n\n### F-R07-0001 [B] 标准版本错误（R07）\n\n"
        "- **规则号**：R07\n- **等级**：B\n- **页码**：第6页\n"
        "- **证据类型**：文字\n- **原文上下文**：Q/JLY J7110274D-2020\n\n"
        "## 检查覆盖表\n\n"
        "| 规则号 | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R07 | 标准 | 最新版本 | B | 不通过 | 第6页引用旧版。 |\n"
    )

    published = apply_evidence_publication_gate(
        report, [{"id": "F-R07-0001", "evidence_verified": True}],
    )

    assert "**审核状态**：撤回" not in published
    assert "| R07 | 标准 | 最新版本 | B | 不通过 | 第6页引用旧版。 |" in published


@pytest.mark.parametrize(
    ("canonical_decision", "expected_status"),
    [("待复核", "待复核"), ("撤回", "撤回")],
)
def test_alias_self_map_does_not_promote_nonconfirmed_canonical_status(
    canonical_decision: str, expected_status: str,
) -> None:
    from evidence_publication import apply_evidence_publication_gate

    report = (
        "# 审核报告\n\n**总评：待复核**\n\n## 问题清单\n\n### 问题总表\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        f"| F-R07-0001 | R07 | {canonical_decision} | B | 原canonical处置。 |\n"
        "| F-R07-0001 → F-R07-0001 | R07 | 撤回（重复合并） | — | 同一事实重复合并。 |\n\n"
        "## 问题详情\n\n### F-R07-0001 [B] 标准版本错误（R07）\n\n"
        "- **规则号**：R07\n- **等级**：B\n- **页码**：第6页\n"
        "- **证据类型**：文字\n- **原文上下文**：Q/JLY J7110274D-2020\n"
    )

    published = apply_evidence_publication_gate(
        report, [{"id": "F-R07-0001", "evidence_verified": True}],
    )

    assert f"**审核状态**：{expected_status}" in published


def test_alias_self_map_without_canonical_disposition_stays_pending() -> None:
    from evidence_publication import apply_evidence_publication_gate

    report = (
        "# 审核报告\n\n**总评：不通过**\n\n## 问题清单\n\n### 问题总表\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-R07-0001 → F-R07-0001 | R07 | 撤回（重复合并） | — | 已并入F-R07-0001同一事实。 |\n\n"
        "## 问题详情\n\n### F-R07-0001 [B] 标准版本错误（R07）\n\n"
        "- **规则号**：R07\n- **等级**：B\n- **页码**：第6页\n"
        "- **证据类型**：文字\n- **原文上下文**：Q/JLY J7110274D-2020\n"
    )

    published = apply_evidence_publication_gate(
        report, [{"id": "F-R07-0001", "evidence_verified": True}],
    )

    assert "**审核状态**：待复核" in published
    assert "未找到对应的规范处置行" in published
    assert "撤回（重复合并）" not in published


def test_chained_finding_mapping_is_not_treated_as_self_alias() -> None:
    from evidence_publication import apply_evidence_publication_gate

    report = (
        "# 审核报告\n\n**总评：不通过**\n\n## 问题清单\n\n### 问题总表\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-R07-0001 → F-R07-0001 → F-R07-0001 | R07 | 撤回（重复合并） | — | 同一事实重复合并。 |\n\n"
        "## 问题详情\n\n### F-R07-0001 [B] 标准版本错误（R07）\n\n"
        "- **规则号**：R07\n- **等级**：B\n- **页码**：第6页\n"
        "- **证据类型**：文字\n- **原文上下文**：Q/JLY J7110274D-2020\n"
    )

    published = apply_evidence_publication_gate(
        report, [{"id": "F-R07-0001", "evidence_verified": True}],
    )

    assert "**审核状态**：待复核" in published
    assert "未给出该问题最终处置结论" in published


def test_source_identity_adds_a_well_formed_object_section_when_missing() -> None:
    report = "# Report title\n\nBody.\n"

    normalized = run_document_audit._apply_source_identity(report, {
        "file_name": "known.pdf", "size": 1024, "sha256": "abc123",
    })

    assert normalized.startswith("# Report title\n\n## 1. 审核对象")
    assert "| 文件名 | `known.pdf` |" in normalized
    assert "| 文件大小 | 1,024 bytes |" in normalized
    assert "| SHA-256 | `abc123` |" in normalized


@pytest.mark.asyncio
async def test_audit_prepared_publishes_partial_report_after_model_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import audit_delivery
    import audit_workflow

    pdf_path = tmp_path / "source.pdf"
    pdf_path.write_bytes(b"source")
    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("report text", 1))
    async def failed_after_partial(*_args, **kwargs) -> str:
        output_dir = kwargs["output_dir"] if "output_dir" in kwargs else _args[4]
        (output_dir / "project-raw.md").write_text("partial model evidence", encoding="utf-8")
        raise RuntimeError("private upstream detail")

    monkeypatch.setattr(audit_workflow, "execute_audit", failed_after_partial)
    monkeypatch.setitem(
        sys.modules, "_rules",
        SimpleNamespace(load_rules=lambda _root=None: SimpleNamespace(ids=["R01"], severity={"R01": "C"}, rules={})),
    )

    deliveries: list[str] = []

    def deliver(markdown_path: Path, _source_pdf: Path, output_docx: Path, **_kwargs) -> dict:
        markdown = markdown_path.read_text(encoding="utf-8")
        deliveries.append(markdown)
        _write_docx(output_docx)
        return {"report_file": str(output_docx), "report_docx": str(output_docx), "report_format": "docx",
                "report_generated_at": "2026-12-01T00:00:00+00:00",
                "errors": [], "evidence_errors": [], "findings": []}

    monkeypatch.setattr(audit_delivery, "deliver_report", deliver)

    result = await run_document_audit.audit_prepared(
        pdf_path, [], tmp_path / "out", lambda _prompt: asyncio.sleep(0, result="unused"),
        rules_dir=tmp_path / "rules",
    )

    assert Path(result["report_docx"]).is_file()
    assert (tmp_path / "out" / "project-raw.md").is_file()
    assert (tmp_path / "out" / "audit-incomplete.md").is_file()
    report = (tmp_path / "out" / "audit.md").read_text(encoding="utf-8")
    assert "待复核" in report
    assert "报告已生成，部分结果待复核" in report
    assert "RuntimeError" in report
    assert "private upstream detail" not in report
    assert "project-raw.md" in report
    assert "partial model evidence" in report
    assert "| R01 |" in report
    assert deliveries


@pytest.mark.asyncio
async def test_delivery_evidence_errors_do_not_block_incomplete_docx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import audit_delivery
    import audit_workflow
    from PIL import Image

    pdf_path = tmp_path / "source.pdf"
    pdf_path.write_bytes(b"source")
    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("report text", 1))
    async def partial_report(*_args, **_kwargs) -> str:
        return "# 审核报告\n"

    monkeypatch.setattr(audit_workflow, "execute_audit", partial_report)
    monkeypatch.setitem(
        sys.modules, "_rules",
        SimpleNamespace(load_rules=lambda _root=None: SimpleNamespace(ids=["R01"], severity={"R01": "C"}, rules={})),
    )
    calls: list[str] = []
    evidence_dir = tmp_path / "out" / "evidence"
    evidence_dir.mkdir(parents=True)
    good_image = evidence_dir / "F-001-001.png"
    Image.new("RGB", (12, 12), (255, 0, 0)).save(good_image)
    good_reference = evidence_dir / "F-001-001-p1.png"
    Image.new("RGB", (12, 12), (0, 255, 0)).save(good_reference)
    enriched = tmp_path / "out" / "audit-report.enriched.md"
    enriched.write_text(
        "# 审核报告\n\n### F-001-001 [A] Captured finding\n\n"
        "![evidence](evidence/F-001-001.png)\n\n### F-001-002 [B] Missing capture\n",
        encoding="utf-8",
    )
    from evidence_publication import apply_evidence_publication_gate
    delivery_findings = [
        {"id": "F-001-001", "evidence_verified": True},
        {"id": "F-001-002", "evidence_verified": False,
         "verification_reason": "截图未能确认，待复核。"},
    ]
    enriched.write_text(
        apply_evidence_publication_gate(enriched.read_text(encoding="utf-8"), delivery_findings),
        encoding="utf-8",
    )

    def deliver(markdown_path: Path, _source_pdf: Path, output_docx: Path, **_kwargs) -> dict:
        calls.append(markdown_path.read_text(encoding="utf-8"))
        _write_docx(output_docx, good_image)
        return {
            "report_file": str(output_docx), "report_docx": str(output_docx), "report_format": "docx",
            "report_generated_at": "2026-12-01T00:00:00+00:00",
            "enriched_markdown": enriched.name,
            "published_markdown": enriched.name,
            "errors": ["F-001: raw screenshot error"],
            "evidence_errors": ["raw screenshot error"],
            "findings": [
                {"id": "F-001-001", "status": "captured", "image": str(good_image),
                 "images": [{"image": str(good_reference), "reference": str(good_reference)}]},
                {"id": "F-001-002", "status": "error", "error": "raw screenshot error"},
            ],
        }

    monkeypatch.setattr(audit_delivery, "deliver_report", deliver)

    result = await run_document_audit.audit_prepared(
        pdf_path, [], tmp_path / "out", lambda _prompt: asyncio.sleep(0, result="unused"),
        rules_dir=tmp_path / "rules",
    )

    assert Path(result["report_docx"]).is_file()
    assert len(calls) == 1
    assert "raw screenshot error" not in calls[-1]
    rendered = Document(result["report_docx"])
    assert "证据截图未完整生成" in "\n".join(paragraph.text for paragraph in rendered.paragraphs)
    assert len(rendered.inline_shapes) >= 1


@pytest.mark.asyncio
async def test_unreadable_reference_keeps_model_verdict_but_marks_pdf_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import audit_delivery
    import audit_materials
    import audit_workflow

    pdf_path = tmp_path / "source.pdf"
    pdf_path.write_bytes(b"source")
    bad_material = tmp_path / "shared-ledger.xlsx"
    bad_material.write_bytes(b"unreadable")
    monkeypatch.setattr(run_document_audit, "report_text", lambda _path: ("report text", 1))

    async def completed_model_report(*_args, **_kwargs) -> str:
        return (
            "# 审核报告\n\n**总评：通过**\n\n## 检查覆盖表\n"
            "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| R01 | 页码 | 页码连续完整 | C | 通过 | 第 1 页 |\n"
        )

    monkeypatch.setattr(audit_workflow, "execute_audit", completed_model_report)
    monkeypatch.setattr(audit_materials, "read_material", lambda _path: (_ for _ in ()).throw(ValueError("private detail")))
    monkeypatch.setitem(sys.modules, "_rules", SimpleNamespace(load_rules=lambda _root=None: SimpleNamespace(
        ids=["R01"], severity={"R01": "C"}, rules={},
    )))

    def deliver(_markdown_path: Path, _source_pdf: Path, output_docx: Path) -> dict:
        _write_docx(output_docx)
        return {"report_file": str(output_docx), "report_docx": str(output_docx), "report_format": "docx",
                "report_generated_at": "2026-12-01T00:00:00+00:00",
                "errors": [], "evidence_errors": [], "findings": []}

    monkeypatch.setattr(audit_delivery, "deliver_report", deliver)

    result = await run_document_audit.audit_prepared(
        pdf_path, [bad_material], tmp_path / "out", lambda _prompt: asyncio.sleep(0, result="unused"),
        rules_dir=tmp_path / "rules",
    )

    report = (tmp_path / "out" / "audit.md").read_text(encoding="utf-8")
    assert result["completion_status"] == "needs_review"
    assert "**总评：通过**" in report
    assert "## 流程状态" in report
    assert "shared-ledger.xlsx 未能读取" in report
