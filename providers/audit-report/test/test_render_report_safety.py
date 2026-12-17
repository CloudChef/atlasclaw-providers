from __future__ import annotations

import sys
from html.parser import HTMLParser
from pathlib import Path
import re

import pytest

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import render_report  # noqa: E402
from render_report import inline, markdown_to_html  # noqa: E402
from report_presentation import prepare_publication_markdown, publication_footer  # noqa: E402


class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, dict[str, str | None]]] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


def test_inline_link_quotes_cannot_create_html_attributes_and_text_is_preserved():
    source = 'See [normal link](https://example.test/path) and [quoted](https://example.test/" autofocus onfocus="alert(1)) with "visible quotes".'

    parser = LinkParser()
    parser.feed(inline(source))

    assert len(parser.links) == 2
    assert parser.links[0][1] == {"href": "https://example.test/path"}
    assert parser.links[1][1] == {
        "href": 'https://example.test/" autofocus onfocus="alert(1',
    }
    visible_text = "".join(parser.text)
    assert "normal link" in visible_text
    assert "quoted" in visible_text
    assert 'with "visible quotes".' in visible_text


def test_main_findings_show_field_table_and_embedded_screenshot_before_appendix(tmp_path: Path):
    import pymupdf
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    pix.clear_with(255)
    pix.save(evidence / "F-001-001.png")
    source = (
        "# 审核报告\n## 问题清单\n"
        "| 序号/FID | 规则号 | 复核结果 | 最终等级 | 页码 | 位置 | 问题摘要 | 理由/依据 | 规则来源 |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        "| F-001-001 | R18 | 成立 | C | 第5页 | 备注 | 英文语法错误 | 模型的最终理由 | 内置 |\n"
        "# 附录：分项目审核原文\n历史审核正文。\n"
    )
    rendered = markdown_to_html(source, tmp_path)
    assert 'finding-point' in rendered
    assert 'class="finding-overview-table"' in rendered
    assert 'src="data:image/png;base64,' not in rendered.split("附录：分项目审核原文")[0]
    assert "模型的最终理由" not in rendered


def test_r32_appendix_images_are_not_repeated_in_customer_document(tmp_path: Path):
    from PIL import Image, ImageDraw

    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir()
    for name, color, label in (
        ("F-R32-0001-p53.png", "#d92d20", "ISSUE PHOTO"),
        ("F-R32-0001-compare1-p52.png", "#175cd3", "COMPARISON 1"),
        ("F-R32-0001-compare2-p51.png", "#067647", "COMPARISON 2"),
    ):
        image = Image.new("RGB", (655, 580), color)
        ImageDraw.Draw(image).text((24, 24), label, fill="white")
        image.save(evidence_dir / name)
    markdown = (
        "# Audit report\n## 1. Findings\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 位置 | 问题摘要 | 理由/依据 | 规则来源 |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        "| F-R32-0001 | R32 | 成立 | A | 第 53 页 | 冲击试验照片 | 照片重复使用 | 视觉比对确认 | 内置 |\n"
        "# 附录：分项目审核原文\n"
        "![issue](evidence/F-R32-0001-p53.png)\n"
        "![compare one](evidence/F-R32-0001-compare1-p52.png)\n"
        "![issue](evidence/F-R32-0001-p53.png)\n"
        "![compare two](evidence/F-R32-0001-compare2-p51.png)\n"
    )
    body = markdown_to_html(markdown, tmp_path)
    assert body.count('class="evidence-pair"') == 0
    (evidence_dir / "F-021001-p53.png").write_bytes((evidence_dir / "F-R32-0001-p53.png").read_bytes())
    (evidence_dir / "F-021001-compare1-p52.png").write_bytes(
        (evidence_dir / "F-R32-0001-compare1-p52.png").read_bytes()
    )
    legacy = markdown_to_html(
        "| 问题编号 | 最终规则号 | 复核结果 | 最终等级 | 页码 | 问题标题 | 理由/依据 |\n"
        "|---|---|---|---|---|---|---|\n"
        "| F-021001 | R32 | 成立 | A | 第 53 页 | 照片复用 | 视觉比对确认 |\n",
        tmp_path,
    )
    assert legacy.count('class="evidence-pair"') == 0
    assert "F-021001" in legacy



def test_each_rule_has_its_own_table_while_numeric_readings_stay_in_grid(tmp_path: Path):
    rendered = markdown_to_html(
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n|---|---|---|---|---|---|\n"
        "| R01 | 文件 | 页码 | B | 通过 | 共66页 |\n| R02 | 文件 | 签署 | A | 待复核 | 未提交图像 |\n\n"
        "| 页码 | 样品 | 读数 | 平均值 | 单位 | 结论 |\n|---|---|---|---|---|---|\n"
        "| 54 | 02001 | 42.9 | 53.75 | N/50mm | Pass |\n", tmp_path,
    )
    assert rendered.count('class="coverage-table"') == 1
    assert rendered.count('class="field-table"') == 0
    assert "42.9" in rendered and "53.75" in rendered


def test_delivery_strips_structural_rule_tables_without_dropping_neighboring_prose():
    source = (
        "# Report\n## Unusual chapter title\n"
        "Prose before the table must remain.\n\n"
        "| Reference | Rule ID | Severity | Result | Check item | Module | Basis |\n"
        "|---|---|---|---|---|---|---|\n"
        "| p. 4 | RULE-X9 | A | Pass | Page count | Document | p. 4 |\n\n"
        "Prose after the table must remain.\n"
        "## Supplementary observations\nObservation should be removed.\n"
    )

    result = render_report.strip_sections(
        source, ["Supplementary observations"], strip_rule_tables=True,
    )

    assert "Unusual chapter title" in result
    assert "Prose before the table must remain." in result
    assert "Prose after the table must remain." in result
    assert "RULE-X9" not in result
    assert "Observation should be removed." not in result


def test_external_document_template_escapes_title_and_footer():
    result = render_report.build_html('<title onload="x">', "<p>safe body</p>", "<footer onload=x>")
    assert "&lt;title onload=&quot;x&quot;&gt;" in result
    assert "&lt;footer onload=x&gt;" in result
    assert "<p>safe body</p>" in result


def test_pending_publication_strips_internal_pipeline_commentary_and_renders_clean_verdict(tmp_path: Path):
    notice = render_report.load_template("incomplete-notice.md").strip()
    flow_block = "## 流程状态\n\n- 耐刮擦的规则 R42 核查未能确认完整回答。\n\n页码说明：本报告的页码是转换后审核 PDF 的物理页码。\n"
    pending_html = markdown_to_html(notice + "\n\n# 检测报告审核报告\n\n文件名：`GDTSQ2509522A01C-1#草稿报告.docx`　报告编号：`—`\n\n" + flow_block + "\n**总评：不通过**\n", tmp_path)
    complete_html = markdown_to_html("# 审核报告\n\n**总评：通过**\n", tmp_path)

    assert "<h1>GDTSQ2509522A01C审核报告</h1>" in pending_html
    assert "<strong>报告编号</strong>：GDTSQ2509522A01C" in pending_html
    assert 'class="verdict verdict-fail"' in pending_html
    assert "<strong>审核结论：不通过</strong>" in pending_html
    assert "流程状态" not in pending_html
    assert "报告已生成，部分结果待复核" not in pending_html
    assert "审核结论（待复核）" not in pending_html
    assert "报告仍有待复核项" not in pending_html
    assert 'class="verdict verdict-pass"' in complete_html
    assert "审核结论（待复核）" not in complete_html
    assert "不表示审核已完整确认" not in complete_html


def test_template_load_error_names_missing_asset(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(render_report, "TEMPLATE_DIR", tmp_path)
    try:
        render_report.load_template("missing.html")
    except RuntimeError as exc:
        assert "missing.html" in str(exc)
    else:
        raise AssertionError("missing report template should fail clearly")


def test_publication_cleanup_removes_orchestration_and_keeps_report_evidence(tmp_path: Path):
    source = (
        "# 审核报告\n\n## 审核范围\n这段范围说明应移除。\n\n## 审核方式\n说明方式。\n\n"
        "## 问题清单\n**一句话结论**：发现问题。\n\n"
        "本表含全部全局新增问题及7个项目全部候选FID，见Markdown附录F-000-xxx。\n\n"
        "**总评：**存在等严重缺陷，并存在须整改后重新审核\n\n"
        "**模型未明确回答**；模型原始回答、模型原始覆盖记录；视觉核查记录；"
        "本地图片候选事实；内置规则JSON；本项目请求中提交。\n\n"
        "> 关于项目附录的说明由调用方处理。\n\n"
        "> 原文引用：Markdown 中明确记载候选照片尚未核实，可能构成严重风险。\n\n"
        "| 序号/FID | 复核结果 | 问题摘要 |\n|---|---|---|\n"
        "| F-001-001 | 成立 | 真实问题 |\n\n"
        "`证据路径 evidence/F-001-001.png`\n\n"
        "### 保留编码\n```text\n模型原始回答：原文\n```\n\n"
        "## 附录：分项目审核原文\n项目业务审核明细。\n"
    )
    original = source
    rendered = markdown_to_html(source, tmp_path)

    assert source == original
    assert "审核范围" not in rendered and "审核方式" not in rendered
    assert "审核结论" in rendered and "一句话结论" not in rendered
    assert "检测项目审核明细" in rendered and "项目业务审核明细" in rendered
    assert "F-001-001" in rendered and "真实问题" in rendered
    assert "Markdown 中明确记载候选照片尚未核实，可能构成严重风险" in rendered
    assert "evidence/F-001-001.png" in rendered
    assert "模型原始回答：原文" in rendered
    assert "候选照片尚未核实" in rendered and "严重风险" in rendered
    assert "等不符合项；此外，还存在" in rendered
    assert "应完成整改并提交复核" in rendered
    assert "关于项目附录的说明" not in rendered
    assert "本表含全部全局新增问题" not in rendered


def test_prepare_publication_markdown_keeps_factual_markdown_reference_and_table_headers():
    source = (
        "> 手册 Markdown 中记载该照片为候选样本，尚未核实。\n\n"
        "| 序号/FID | 复核结果 | 说明 |\n|---|---|---|\n| F-003-004 | 成立 | 左侧\\|右侧  |\n"
    )
    result = prepare_publication_markdown(source)
    assert "手册 Markdown 中记载该照片为候选样本，尚未核实" in result
    assert "| 问题编号 | 复核结果 |" in result
    assert "| F-003-004 | 成立 | 左侧\\|右侧  |" in result
    assert not prepare_publication_markdown("本表含全部全局新增问题及项目候选 FID，详见原文附录。")


def test_publication_consolidates_missing_and_record_limits_into_rule_coverage():
    source = (
        "# 审核报告\n\n## 1. 审核结论\n**总评：需补充材料**\n\n"
        "## 2. 问题清单\n| 问题编号 | 规则号 | 复核结果 | 最终等级 | 理由/依据 |\n"
        "|---|---|---|---|---|\n| F-001-001 | R07 | 成立 | B | 标准版本不一致。 |\n\n"
        "### F-001-001 [B] 标准版本不一致（R07）\n- **审核状态**：成立\n"
        "- **规则号**：R07\n- **判定依据**：第4页版本与登记不一致，符合规则。\n\n"
        "## 4. 检查覆盖表（全部已启用规则）\n"
        "| # | 规则号 | 结果 | 证据位置/说明 |\n|---|---|---|---|\n"
        "| R05 | A | 待复核 | 第5页照片标识不可读。 |\n"
        "| R06 | B | 待复核 | — |\n"
        "| R07 | B | 不通过 | 第4页标准版本与登记不一致。 |\n\n"
        "## 5. 结构性缺失说明\n"
        "| 缺失内容 | 位置/表现 | 影响的规则 | 说明 |\n|---|---|---|---|\n"
        "| 无 | 全文未见整份章节缺失 | 无 | 不另计结构性缺失。 |\n"
        "| 样品数量登记字段 | 全文未见 | R06 | 无法核对样品个数，规则待复核。 |\n\n"
        "## 7. 审核记录\n| 项目 | 内容 |\n|---|---|\n"
        "| 文本证据 | 已读取报告10页和材料42行。 |\n"
        "| 图像证据 | 已提交第1—10页截图；限制：第5页照片内样品编号不可读，需清晰原图。 |\n"
        "| 未核实事项 | R05照片编号不可读；R06样品数量字段缺失。 |\n"
    )
    original = source
    prepared = prepare_publication_markdown(source)

    assert source == original
    assert "结构性缺失说明" not in prepared and "审核记录" not in prepared
    assert "全文未见整份章节缺失" not in prepared
    assert "样品数量登记字段" in prepared and "全文未见" in prepared
    assert "照片内样品编号不可读" not in prepared and "需清晰原图" not in prepared
    assert "已读取报告10页" not in prepared and "已提交第1—10页截图" not in prepared
    assert "R06" in prepared and "无法核对样品个数" in prepared
    assert "F-001-001" in prepared and "标准版本不一致" in prepared
    assert "| F-001-001 | R07 | 成立 | B | 标准版本不一致。 |" in prepared
    assert prepare_publication_markdown(prepared) == prepared


def test_consolidation_maps_custom_rule_ids_and_structural_prose_into_coverage():
    source = (
        "# 报告\n## 检查覆盖表\n| # | 结果 | 证据/限制 |\n|---|---|---|\n"
        "| X-7 | 待复核 | — |\n\n"
        "## 结构性缺失\n缺失材料说明：X-7 所需的配置附件未提供，无法完成该项核对。\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "## 结构性缺失" not in prepared
    assert "| X-7 | 待复核 | —；缺失材料说明：X-7 所需的配置附件未提供，无法完成该项核对。 |" in prepared


def test_complete_publication_has_exactly_four_canonical_sections_and_na_stays_in_coverage():
    source = (
        "# 报告\n## 1. 审核结论\n结论。\n"
        "## 2. 问题清单\n无已确认问题。\n"
        "## 3. 不适用项\n| # | 规则 | 检查项 | 不适用理由 |\n|---|---|---|---|\n"
        "| N-01 | R46 | 交叉核查 | 该理由不可覆盖规则原结论。 |\n"
        "## 4. 检查覆盖表（全部已启用规则）\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n|---|---|---|---|---|---|\n"
        "| R46 | 验证 | 交叉核查 | A | 不适用（NA） | 未提交专用附件；规则前提不成立。 |\n"
        "## 5. 补充观察（不构成判定）\n这些观察不应另行展示。\n"
        "## 6. 结构性缺失说明\n| 缺失内容 | 位置/表现 | 影响的规则 | 说明 |\n|---|---|---|---|\n"
        "| 无 | 全文 | 无 | 无。 |\n"
        "## 7. 审核记录\n| 项目 | 内容 |\n|---|---|\n| 未核实事项 | 无 |\n"
        "## 8. 批量审核汇总（同批多份时追加）\n批次数据。\n"
    )
    original = source
    prepared = prepare_publication_markdown(source)
    headings = re.findall(r"^##\s+\d+\.\s+(.+)$", prepared, re.MULTILINE)

    assert source == original
    assert headings == ["审核结论", "已确认问题", "检查详情"]
    assert "待复核检查" not in prepared
    assert "| 规则号 | 检查项 | 等级 | 检查结果 | 关联问题 | 检查说明 |" in prepared
    assert "| R46 | 交叉核查 | A | 未执行审核 | 无 | 未提交专用附件；规则前提不成立。 |" in prepared
    assert "该理由不可覆盖规则原结论" not in prepared
    assert "这些观察不应另行展示" not in prepared
    assert "结构性缺失说明" not in prepared and "审核记录" not in prepared
    assert "其他资料限制" not in prepared and "批次数据" not in prepared
    assert prepare_publication_markdown(prepared) == prepared


def test_empty_structural_section_is_removed_without_creating_coverage_content():
    source = (
        "# 报告\n## 检查覆盖表\n| 规则号 | 结果 | 证据/限制 |\n|---|---|---|\n"
        "| R01 | 通过 | 页码连续。 |\n\n## 结构性缺失说明\n"
        "| 缺失内容 | 位置/表现 | 影响的规则 | 说明 |\n|---|---|---|---|\n"
        "| 无 | 全文未见整份章节缺失 | 无 | 无。 |\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "结构性缺失说明" not in prepared
    assert "其他资料限制" not in prepared
    assert "R01 | 通过 | 页码连续。" in prepared


def test_appendix_removes_only_the_configured_metadata_note_prefix():
    result = prepare_publication_markdown(
        "# 报告\n# 附录：分项目审核原文\n"
        "元数据说明：M01–M05 的散列值在提交清单中给出。\n\n"
        "项目 2.1 的问题及证据内容保留。\n"
    )
    assert "元数据说明" not in result
    assert "项目 2.1 的问题及证据内容保留。" not in result


def test_evidence_type_and_area_are_hidden_from_display_but_remain_in_source(tmp_path: Path):
    from PIL import Image

    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir()
    Image.new("RGB", (2, 2), "white").save(evidence_dir / "problem.png")
    Image.new("RGB", (2, 2), "white").save(evidence_dir / "comparison.png")
    source = (
        "# 报告\n# 附录：分项目审核原文\n"
        "- **证据类型**：图像\n- **证据区域**：[0.1,0.2,0.3,0.4]\n"
        "- **对照证据区域**：第 52 页，照片：[0.2,0.3,0.4,0.5]\n"
        "- **问题说明**：设备读数不一致。\n"
        "![问题照片：第 51 页，设备照片](evidence/problem.png)\n"
        "![对照照片：第 52 页，设备照片](evidence/comparison.png)\n"
    )
    rendered = markdown_to_html(source, tmp_path)

    assert "**证据类型**" in source and "**证据区域**" in source
    assert "**对照证据区域**" in source
    assert "证据类型" not in rendered and "证据区域" not in rendered
    assert "对照证据区域" not in rendered and "[0.2,0.3,0.4,0.5]" not in rendered
    assert "设备读数不一致" not in rendered
    assert "问题照片：第 51 页" not in rendered and "对照照片：第 52 页" not in rendered


def test_publication_filters_audit_object_and_execution_rows_without_changing_other_blocks(tmp_path: Path):
    source = (
        "# 审核报告\n\n## 1. 审核对象\n"
        "| 项目 | 内容 |\n|---|---|\n| 文件名 | `report.pdf` |\n| 报告编号 | R-001 |\n"
        "| SHA-256 | secret |\n| 检测机构 | private |\n\n"
        "## 2. 总评\n**总评：不通过**\n\n## 3. 问题清单\n### 3.1 问题总表\n\n"
        "## 4. 审核记录\n| 项目 | 内容 |\n|---|---|\n| 提取工具 | local script |\n"
        "| 文本层 | 66 页可读 |\n| 图像提交/取证 | image pipeline |\n"
        "| 计算校验 | LLM note |\n| 未执行项 | 未核验签章 |\n\n"
        "**最终处置**：项目候选 F-001 共 1 项；全局新增 F-002 共 1 项。\n\n"
        "## 5. 项目候选复核索引\n| 项目 | 候选 FID |\n|---|---|\n| 2.1 | F-001 |\n\n"
        "- 保留列表行\n  - 保留缩进行\n~~~text\nMarkdown source\n~~~\n\n"
        "# 附录：分项目审核原文\n## 项目 2.1\n原始编号和原文。\n"
    )
    rendered = markdown_to_html(source, tmp_path)

    for text in ("report.pdf", "R-001", "1. 审核结论", "2. 问题清单", "66 页可读", "未核验签章"):
        assert text in rendered
    assert "2.1 问题总表" not in rendered
    for text in ("审核对象", "SHA-256", "private", "提取工具", "图像提交/取证", "计算校验"):
        assert text not in rendered
    assert "问题编号" in rendered
    assert "报告综合核查问题" in rendered
    assert "项目 2.1" not in rendered
    assert "Markdown source" in rendered


def test_publication_footer_uses_report_time_language():
    assert publication_footer("2026-11-30 15:13") == "报告生成时间：2026-11-30 15:13"


def test_source_identity_is_displayed_once_and_only_with_allowed_fields():
    from run_document_audit import _apply_source_identity

    source = (
        "# 检测报告审核报告\n\n文件名：`old.pdf`　报告编号：`R-001`\n\n"
        "## 1. 审核结论\n结论。\n\n# 附录：分项目审核原文\n\n附录内容。\n"
    )
    identified = _apply_source_identity(
        source, {"file_name": "trusted.pdf", "size": 1024, "sha256": "secret-hash"},
    )
    rendered_markdown = prepare_publication_markdown(identified)

    assert "# R-001审核报告" in rendered_markdown
    assert rendered_markdown.index("**文件名**：trusted.pdf") < rendered_markdown.index("**报告编号**：R-001")
    assert rendered_markdown.count("trusted.pdf") == 1
    assert rendered_markdown.count("**报告编号**：R-001") == 1
    assert rendered_markdown.count("**文件名**：trusted.pdf") == 1
    assert "old.pdf" not in rendered_markdown
    assert "secret-hash" not in rendered_markdown
    assert "1024 bytes" not in rendered_markdown
    source_note = (
        "# 报告\n## 1. 审核对象\n| 项目 | 内容 |\n|---|---|\n"
        "| 文件名 | 客户报告 (复测).pdf |\n| 报告编号 | R-002 |\n"
    )
    displayed_note = prepare_publication_markdown(source_note)
    assert "**文件名**：客户报告 (复测).pdf" in displayed_note


def test_source_identity_scan_skips_prefixed_flow_status_section():
    source = (
        "# 检测报告审核报告\n\n"
        "## 流程状态\n\n证据截图已重新生成。\n\n"
        "## 1. 审核对象\n\n| 项目 | 内容 |\n|---|---|\n"
        "| 文件名 | `trusted-original.docx` |\n| 报告编号 | R-003 |\n\n"
        "## 1. 审核结论\n\n**总评：通过**\n"
    )
    rendered = prepare_publication_markdown(source)
    assert "**文件名**：trusted-original.docx" in rendered
    assert "trusted-original.docx" in rendered


def test_source_identity_scan_does_not_read_appendix_when_main_has_no_identity():
    source = (
        "# 检测报告审核报告\n\n## 流程状态\n\n待复核。\n\n"
        "## 1. 审核结论\n\n**总评：待复核**\n\n"
        "# 附录：分项目审核原文\n\n文件名：`other-customer.docx`\n"
    )
    rendered = prepare_publication_markdown(source)
    assert "other-customer.docx" not in rendered


def test_filter_preserves_quote_layout_lists_and_long_backtick_or_tilde_fences(tmp_path: Path):
    source = (
        "## 项目 2.1 原始项目标题\n\n"
        "- 原始列表项\n  - 缩进子项\n  延续文本\n\n"
        "> 引文第一行\n> 引文续行包含 Markdown 和候选照片尚未核实。\n\n"
        "````text\n## code heading\n``` is content\n````\n\n"
        "~~~~json\n{\"state\": \"raw\"}\n~~~~\n"
    )
    prepared = prepare_publication_markdown(source)

    assert prepared == source.rstrip("\n")
    rendered = markdown_to_html(source, tmp_path)
    assert "<h2>项目 2.1 原始项目标题</h2>" in rendered
    assert "## code heading" in rendered and "``` is content" in rendered
    assert '{&quot;state&quot;: &quot;raw&quot;}' in rendered


def test_publication_has_one_authoritative_finding_detail_and_hides_raw_appendix(tmp_path: Path):
    source = (
        "# 报告\n\n## 问题清单\n\n"
        "**候选处置表**\n\n"
        "| 原候选编号 | 最终问题编号 | 处置 | 最终等级 | 理由 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-R01-0001 | F-R01-0001 | 成立 | A | 历史候选说明 |\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 问题摘要 | 规则来源 |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        "| F-R01-0001 | R01 | 成立 | A | 第 1 页 | 规范问题 | rules.xlsx / R01 |\n\n"
        "### F-R01-0001 [A] 规范问题（R01）\n"
        "- **规则来源**：rules.xlsx / R01\n"
        "- **问题说明**：canonical detail\n\n"
        "# 附录：分项目审核原文\n\n"
        "### F-R01-0001 [B] 过时项目结论（R01）\n"
        "- **问题说明**：stale project detail\n"
        "![stale](evidence/F-R01-0001.png)\n"
    )

    prepared = prepare_publication_markdown(source)
    rendered = markdown_to_html(source, tmp_path)

    assert "候选处置表" not in prepared
    assert "过时项目结论" not in prepared
    assert "stale project detail" not in prepared
    assert prepared.count("### F-R01-0001") == 1
    assert rendered.count("finding-point") == 1
    assert rendered.count("canonical detail") == 1


def test_pending_summary_names_traceable_reasons_and_removes_empty_overviews():
    source = (
        "# 报告\n\n**总评：待复核**\n\n"
        "经核实成立的问题 0 项；待复核问题 1 项。总评沿用原审核结论：待复核。\n\n"
        "## 2. 问题清单\n### 2.1 候选处置表\n\n"
        "| 原候选编号 | 最终问题编号 | 处置 |\n| --- | --- | --- |\n"
        "### 2.2 问题总表\n\n"
        "| 问题编号 | 规则号 | 复核结果 |\n| --- | --- | --- |\n"
        "| F-R10-0001 | R10 | 待复核 |\n\n"
        "### F-R10-0001 [A] 日期链待复核（R10）\n"
        "- **审核状态**：待复核\n- **规则号**：R10\n- **页码**：第 3 页\n"
        "- **对照依据**：第3页仅有生产、检测日期，未提供包装和分析日期，无法核对完整日期链。\n"
        "# 附录：分项目审核原文\n### F-R10-0001 旧副本\n"
    )
    prepared = prepare_publication_markdown(source)

    assert "## 3. 待复核检查" not in prepared
    assert re.search(r"## \d+\. 检查详情", prepared)
    assert "F-R10-0001（R10，第 3 页）：模型未说明具体原因，尚不能确定缺少哪项证据" in prepared
    assert "候选处置表" not in prepared
    assert "问题总表" not in prepared
    assert "| 问题编号 | 规则号 | 复核结果 |" in prepared
    assert prepared.count("### F-R10-0001") == 1


def test_coverage_display_removes_constant_module_and_repeated_source_suffix():
    source = (
        "# 报告\n\n## 检查覆盖表（全部已启用规则）\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 选中文档规则 | 页码连续完整（来源：rules.xlsx；工作表：Sheet1；原编号：1） | C | 通过 | 页脚 |\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "## 检查详情" in prepared
    assert "| 规则号 | 检查项 | 等级 | 检查结果 | 关联问题 | 检查说明 |" in prepared
    assert "| R01 | 页码连续完整 | C | 未发现问题 | 无 | 页脚 |" in prepared
    assert "规则来源" not in prepared
    assert "rules.xlsx" not in prepared


def test_coverage_projection_preserves_escaped_pipes_and_non_excel_sources():
    source = (
        "# 报告\n## 检查覆盖表（全部已启用规则）\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 选中文档规则 | 条件 A\\|B（来源：manual rules；原编号：M-1） | C | 通过 | 已核对 |\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "| --- | --- | --- | --- | --- | --- |" in prepared
    assert "条件 A\\|B" in prepared
    assert "规则来源" not in prepared
    assert "manual rules" not in prepared


def test_pending_summary_adds_coverage_reason_when_no_finding_exists():
    source = (
        "# 报告\n\n## 2. 总评\n**总评：待复核**\n\n"
        "经核实成立的问题 0 项；待复核问题 0 项、待复核规则 1 条。\n\n"
        "## 5. 检查覆盖表\n"
        "| 规则号 | 结果 | 依据/限制 |\n|---|---|---|\n"
        "| R43 | 待复核 | 模型未提供此规则结论 |\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "待复核检查" not in prepared
    assert re.search(r"## \d+\. 检查详情", prepared)
    assert "| R43 | 待复核 | 模型未说明具体原因，尚不能确定缺少哪项证据。 |" in prepared


def test_pending_summary_finds_rule_table_under_arbitrary_heading():
    source = (
        "# Report\n## Conclusion\n待复核。\n## Findings\n无。\n"
        "## Evidence matrix, revised\n"
        "| Module | Check item | Severity | Rule ID | Result | Basis |\n"
        "|---|---|---|---|---|---|\n"
        "| Document | Signature | B | CUSTOM-A | 待复核 | Missing signed original |\n"
    )

    prepared = prepare_publication_markdown(source)

    assert "| CUSTOM-A | Signature | B | 证据不足 | 无 | Missing signed original。建议更新文档之后重新进行审核。 |" in prepared
    assert "Evidence matrix, revised" in prepared


def test_pending_rule_reason_survives_finding_reference_in_basis():
    source = (
        "# Report\n## Conclusion\n待复核。\n## Findings\n无。\n"
        "## Arbitrary results\n"
        "| Module | Check item | Severity | Rule ID | Result | Basis |\n"
        "|---|---|---|---|---|---|\n"
        "| Document | Signature | B | CUSTOM-B | 待复核 | F-123-456 has no supporting page evidence |\n"
    )

    prepared = prepare_publication_markdown(source)

    assert "| CUSTOM-B | Signature | B | 证据不足 | 无 | F-123-456 has no supporting page evidence。建议更新文档之后重新进行审核。 |" in prepared


def test_pending_reason_does_not_use_business_comparison_as_missing_cause():
    source = (
        "# 报告\n\n**审核结论：待复核**\n\n"
        "经核实成立的问题 0 项；待复核问题 1 项。\n\n"
        "### F-R05-0001 样品照片待复核（R05）\n"
        "- **审核状态**：待复核\n- **规则号**：R05\n- **页码**：第 8 页\n"
        "- **对照依据**：第 7 页样品编号与第 8 页照片下标一致。\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "模型未说明具体原因，尚不能确定缺少哪项证据" in prepared
    basis = re.split(r"## 检查详情", prepared, maxsplit=1)[1]
    assert "第 7 页样品编号与第 8 页照片下标一致" not in basis


def test_confirmed_overview_precedes_separate_pending_checks():
    source = (
        "# 报告\n## 问题清单\n"
        "| 问题编号 | 问题摘要 | 复核结果 | 页码 |\n|---|---|---|---|\n"
        "| F-R01-0001 | 已确认问题 | 成立 | 第1页 |\n"
        "| F-R02-0001 | 待复核问题 | 待复核 | 第2页 |\n\n"
        "### F-R01-0001 已确认问题（R01）\n- **审核状态**：成立\n"
        "## 检查覆盖表\n| 规则号 | 结果 | 证据位置/说明 |\n|---|---|---|\n"
        "| R02 | 待复核 | 缺少具体页码证据 |\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "| F-R02-0001 |" not in prepared
    assert "待复核检查" not in prepared
    details_match = re.search(r"## (?:\d+\. )?检查详情", prepared)
    assert details_match is not None
    assert prepared.index("F-R01-0001") < details_match.start()
    assert "缺少具体页码证据" in prepared[details_match.end():]


def test_rule_name_source_suffix_is_hidden_in_customer_tables():
    source = "| # | 规则号 | 规则名称 | 不适用理由 |\n|---|---|---|---|\n| 1 | R01 | 外观检查（来源：rules.xlsx；工作表：Sheet1；原编号：1） | 不适用 |"
    prepared = prepare_publication_markdown(source)
    assert "外观检查（来源：" not in prepared
    assert "| 外观检查 |" in prepared


def test_project_history_blocks_are_hidden_when_finding_is_already_in_main_report():
    source = (
        "# 报告\n## 问题清单\n### F-R01-0001 [B] 主问题（R01）\n"
        "- **规则号**：R01\n- **判定依据**：主报告依据。\n"
        "**分项问题复核：F-R01-0001 [B] 旧项目结论**\n"
        "旧项目结论、旧覆盖表和旧截图不应发布。\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "旧项目结论" not in prepared
    assert "分项问题复核" not in prepared


def test_publication_presentation_is_idempotent_for_source_identity():
    source = "# 报告\n\n**文件名**：report.docx\n\n**报告编号**：R-001\n\n## 审核结论\n结论。\n"
    once = prepare_publication_markdown(source)
    twice = prepare_publication_markdown(once)
    assert twice.count("**文件名**") == 1
    assert twice.count("**报告编号**") == 1


def test_customer_presentation_uses_plain_language_for_rule_condition():
    prepared = prepare_publication_markdown(
        "# 报告\n## 审核结论\n判定依据：R17 的 fail_when 为页码不一致。\n"
    )
    assert "判定条件" in prepared
    assert "fail_when" not in prepared


def test_generated_conclusion_basis_applies_customer_language_replacements():
    source = (
        "# 报告\n## 审核结论\n**总评：不通过**\n\n"
        "经核实成立的问题 1 项；待复核问题 0 项。总评沿用原审核结论：不通过。\n\n"
        "### F-R01-0001 [B] 问题（R01）\n"
        "- **审核状态**：成立\n- **规则号**：R01\n- **页码**：第 1 页\n"
        "- **判定依据**：R01 的 fail_when 为数值超限。\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "判定条件" in prepared
    assert "**已确认问题依据**" not in prepared
    assert "判定条件" in prepared


def test_table_values_apply_customer_language_replacements_end_to_end():
    source = (
        "# 报告\n## 审核结论\n"
        "| 规则号 | 判定依据 |\n|---|---|\n"
        "| R17 | fail_when 为页码不一致 |\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "判定条件" in prepared
    assert "fail_when" not in prepared


def test_withdrawn_appendix_finding_is_not_published_but_pending_fallback_remains():
    source = (
        "# 报告\n## 问题清单\n"
        "**候选处置表**\n"
        "| 原候选编号 | 最终问题编号 | 处置 | 最终等级 | 理由 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| F-R37-0001 | F-R37-0001 | 成立 | A | F-R38-0001 已撤回 |\n"
        "| F-R38-0001 | F-R38-0001 | 撤回 | — | 重复候选 |\n"
        "| F-R40-0001 | F-R40-0001 | 不撤回 | B | 保留问题 |\n\n"
        "# 附录：分项目审核原文\n"
        "### F-R38-0001 [B] 已撤回详情（R38）\n"
        "- **判定依据**：旧依据\n"
        "- **整改建议**：旧建议\n\n"
        "### F-R39-0001 [B] 项目专属待复核详情（R39）\n"
        "- **复核状态**：待复核\n"
        "- **说明**：保留待复核事实\n"
        "\n### F-R37-0001 [A] 已确认详情（R37）\n"
        "- **问题说明**：confirmed A\n"
        "\n### F-R40-0001 [B] 保留详情（R40）\n"
        "- **问题说明**：not withdrawn\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "### F-R38-0001" not in prepared
    assert "旧依据" not in prepared and "旧建议" not in prepared
    assert "F-R39-0001" in prepared
    assert "F-R37-0001" in prepared and "confirmed A" in prepared
    assert "F-R40-0001" in prepared


def test_final_problem_table_withdrawal_hides_appendix_detail_but_keeps_coverage():
    source = (
        "# 报告\n## 问题清单\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 问题摘要 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-R38-0001 | R38 | 撤回 | — | 第 2 页 | 重复问题 |\n\n"
        "## 检查覆盖表（全部已启用规则）\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R38 | 选中文档规则 | 检查项 | A | 撤回 | 最终处置 |\n\n"
        "# 附录：分项目审核原文\n"
        "### F-R38-0001 [B] 历史详情（R38）\n"
        "- **审核状态**：撤回。R38 指定问题已撤回\n"
        "- **判定依据**：旧依据\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "### F-R38-0001" not in prepared
    assert "旧依据" not in prepared
    assert "| R38 | 检查项 | A | 撤回 | 无 | 最终处置 |" in prepared


def test_conflicting_withdrawal_and_confirmed_dispositions_keep_detail_visible():
    source = (
        "# 报告\n## 问题清单\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 问题摘要 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-R38-0001 | R38 | 撤回 | — | 第 2 页 | 历史候选 |\n"
        "| F-R38-0001 | R38 | 成立 | B | 第 2 页 | 最终问题 |\n\n"
        "# 附录：分项目审核原文\n"
        "### F-R38-0001 [B] 详情（R38）\n"
        "- **问题说明**：保留的最终事实\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "### F-R38-0001" in prepared
    assert "保留的最终事实" in prepared


def test_confirmed_first_presentation_preserves_table_details_and_is_idempotent():
    source = (
        "# 报告\n## 1. 审核结论\n**总评：不通过**\n"
        "## 2. 问题清单\n### 问题总表\n"
        "| 问题编号 | 问题摘要 | 复核结果 | 页码 |\n|---|---|---|---|\n"
        "| F-R01-0001 | 已确认问题 | 成立 | 第1页 |\n"
        "| F-R02-0001 | 待复核问题 | 待复核 | 第2页 |\n"
        "| F-R03-0001 | 已排除问题 | 不成立 | 第3页 |\n\n"
        "### F-R02-0001 待复核问题\n- **审核状态**：待复核\n"
        "- **规则号**：R02\n- **判定依据**：照片数值无法辨认\n"
        "![保留截图](evidence/F-R02-0001.png)\n"
        "### F-R01-0001 已确认问题\n- **审核状态**：成立\n"
        "- **规则号**：R01\n- **判定依据**：页码与正文不一致\n"
        "## 3. 检查覆盖表\n"
        "| 规则号 | 结果 | 证据位置/说明 |\n|---|---|---|\n"
        "| R04 | 待复核 | 未提供原始记录 |\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "| F-R01-0001 | 已确认问题 | 成立 | 第1页 |" in prepared
    assert "| F-R02-0001 |" not in prepared and "| F-R03-0001 |" not in prepared
    assert "### 问题总表" not in prepared
    assert "## 3. 待复核检查" not in prepared
    assert "### F-R02-0001" not in prepared
    assert prepared.index("### F-R01-0001") < prepared.index("## 3. 检查详情")
    assert "照片数值无法辨认" in prepared and "未提供原始记录" in prepared
    assert "页码与正文不一致" in prepared
    assert "## 3. 检查详情" in prepared
    assert prepare_publication_markdown(prepared) == prepared


def test_finding_overview_does_not_silently_drop_malformed_rows():
    source = (
        "# 报告\n| 问题编号 | 问题摘要 | 复核结果 |\n|---|---|---|\n"
        "| F-R01-0001 | 缺少结论 |\n"
    )
    with pytest.raises(ValueError, match="mismatched"):
        prepare_publication_markdown(source)


def test_pending_prose_and_wrapped_bullets_survive_republication():
    source = (
        "# 报告\n## 1. 审核结论\n需补充材料。\n## 2. 已确认问题\n无。\n"
        "## 3. 待复核检查\n"
        "原始记录第 3 页的签署日期无法辨认，需要提供清晰扫描件。\n\n"
        "- **设备证书缺失**：报告第 6 页使用的设备需要补充证书，\n"
        "  以确认其校准范围。\n"
        "## 4. 审核规则检查结果\n"
        "| 规则号 | 结果 | 证据位置/说明 |\n|---|---|---|\n"
        "| R01 | 通过 | 已确认页码连续。 |\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "原始记录第 3 页的签署日期无法辨认，需要提供清晰扫描件。" in prepared
    assert "**设备证书缺失**：报告第 6 页使用的设备需要补充证书， 以确认其校准范围。" in prepared
    assert "无待复核项" not in prepared
    assert prepare_publication_markdown(prepared) == prepared


def test_empty_pending_section_is_rebuilt_from_actual_rule_causes():
    source = (
        "# 报告\n## 1. 审核结论\n需补充材料。\n## 2. 已确认问题\n无。\n"
        "## 3. 待复核检查\n无待复核项。\n"
        "## 4. 审核规则检查结果\n"
        "| 规则号 | 结果 | 证据位置/说明 |\n|---|---|---|\n"
        "| CUSTOM-7 | 待复核 | 未提供引用标准的限值条款。 |\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "## 3. 待复核检查" not in prepared
    assert "## 3. 检查详情" in prepared
    assert "| CUSTOM-7 | 待复核 | 未提供引用标准的限值条款。 |" in prepared
    assert "无待复核项" not in prepared
    assert prepare_publication_markdown(prepared) == prepared


def test_three_section_publication_links_finding_ids_folds_pending_and_renders_html_and_docx(tmp_path: Path):
    from docx import Document
    from PIL import Image
    from evidence_publication import apply_evidence_publication_gate
    from render_docx import render_docx

    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir()
    Image.new("RGB", (60, 40), (240, 240, 240)).save(evidence_dir / "F-R03-0001.png")

    raw = (
        "# 检测报告审核报告\n\n"
        "文件名：`demo.pdf`　报告编号：`JC-2026-001`\n\n"
        "## 1. 审核结论\n\n"
        "**总评：不通过**\n\n"
        "| 等级 | 数量 | 问题编号 |\n| --- | --- | --- |\n"
        "| A · 严重 | 1 | F-R03-0001 |\n"
        "| B · 主要 | 1 | F-R19-0001 |\n"
        "| C · 次要 | 0 | — |\n\n"
        "摘要说明。\n\n"
        "## 2. 已确认问题\n\n"
        "**问题总表**\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 位置 | 问题摘要 | 对照依据 | 理由/依据 | 规则来源 |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
        "| F-R03-0001 | R03 | 成立 | A | 第 2 页 | 页眉 | 报告编号不一致 | 封面 JC-2026-001 | 与封面编号不同 | 内置 |\n"
        "| F-R19-0001 | R19 | 成立 | B | 第 5 页 | 设备表 | 设备型号待确认 | 台账无匹配 | 未完成取证 | 内置 |\n"
        "| F-R21-0001 | R21 | 待复核 | — | 第 6 页 | 设备表 | 校准日期缺失 | 无 | 未提供设备校准证书导致无法核验有效期 | 内置 |\n\n"
        "**问题详情**\n\n"
        "### F-R03-0001 [A] 报告编号不一致（R03）\n\n"
        "- **规则号**：`R03`\n"
        "- **等级**：`A`\n"
        "- **页码**：第 2 页\n"
        "- **证据类型**：`文字`\n"
        "- **位置**：页眉\n"
        "- **原文上下文**：\n  - 问题处：「JC-2026-002」\n"
        "- **判定依据**：与封面编号不一致。\n"
        "- **证据截图**：\n\n"
        "![F-R03-0001 证据](evidence/F-R03-0001.png)\n\n"
        "### F-R19-0001 [B] 设备型号待确认（R19）\n\n"
        "- **规则号**：`R19`\n"
        "- **等级**：`B`\n"
        "- **页码**：第 5 页\n"
        "- **证据类型**：`文字`\n"
        "- **判定依据**：设备型号与台账存在差异。\n\n"
        "### F-R21-0001 校准日期缺失（R21）\n\n"
        "- **审核状态**：待复核\n"
        "- **规则号**：`R21`\n"
        "- **页码**：第 6 页\n"
        "- **判定依据**：未提供设备校准证书导致无法核验有效期。\n\n"
        "## 3. 检查详情\n\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 关联问题 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 页码 | 页码连续完整（来源：rules.xlsx；工作表：Sheet1；原编号：1） | C | 通过 | 无 | 第 1—6 页连续。 |\n"
        "| R03 | 报告编号 | 报告编号唯一性 | A | 不通过 | F-R03-0001 | 第 2 页页眉编号与封面不一致。 |\n"
        "| R19 | 设备信息 | 设备信息一致性 | B | 不通过 | F-R19-0001 | 第 5 页设备表与台账存在差异。 |\n"
        "| R21 | 设备信息 | 设备校准有效期 | A | 待复核 | 无 | 第 6 页缺校准有效期。 |\n"
        "| R46 | 交叉验证 | 多份文档交叉验证 | A | 不适用 | 无 | 未提交报告专用附件。 |\n"
    )
    gated = apply_evidence_publication_gate(
        raw,
        [
            {"id": "F-R03-0001", "status": "captured", "evidence_verified": True,
             "images": [{"reference": "evidence/F-R03-0001.png"}]},
            {"id": "F-R19-0001", "status": "error", "evidence_verified": False,
             "verification_reason": "原文未在第 5 页精确定位，待复核。"},
        ],
    )
    # R19 was downgraded from 不通过 -> 待复核 and its 关联问题 cleared to 无
    assert "| R19 | 设备信息 | 设备信息一致性 | B | 待复核 | 无 |" in gated
    assert "| R03 | 报告编号 | 报告编号唯一性 | A | 不通过 | F-R03-0001 |" in gated

    prepared = prepare_publication_markdown(gated)
    headings = re.findall(r"^##\s+\d+\.\s+(.+)$", prepared, re.MULTILINE)
    assert headings == ["审核结论", "已确认问题", "检查详情"]
    assert "待复核检查" not in prepared
    # Section 2 keeps only confirmed F-R03-0001; pending F-R19-0001 & F-R21-0001 are absent from Section 2
    sec2 = prepared.split("## 2. 已确认问题", 1)[1].split("## 3. 检查详情", 1)[0]
    assert "### F-R03-0001" in sec2
    assert "### F-R19-0001" not in sec2
    assert "### F-R21-0001" not in sec2
    # Section 3 shows all 5 rules with 6 customer columns, confirmed finding IDs, and detailed pending reasons
    sec3 = prepared.split("## 3. 检查详情", 1)[1]
    assert "| 规则号 | 检查项 | 等级 | 检查结果 | 关联问题 | 检查说明 |" in sec3
    assert "| R01 | 页码连续完整 | C | 未发现问题 | 无 | 第 1—6 页连续。 |" in sec3
    assert "| R03 | 报告编号唯一性 | A | 发现问题 | F-R03-0001 | 第 2 页页眉编号与封面不一致。 |" in sec3
    assert "| R19 | 设备信息一致性 | B | 证据不足 | 无 |" in sec3
    assert "原文未在第 5 页精确定位" in sec3
    assert "| R21 | 设备校准有效期 | A | 证据不足 | 无 |" in sec3
    assert "未提供设备校准证书导致无法核验有效期" in sec3
    assert sec3.count("建议更新文档之后重新进行审核。") == 2
    assert "| R46 | 多份文档交叉验证 | A | 未执行审核 | 无 | 未提交报告专用附件。 |" in sec3
    assert prepare_publication_markdown(prepared) == prepared

    # Verify HTML rendering
    html_body = markdown_to_html(gated, tmp_path)
    assert "<h2>1. 审核结论</h2>" in html_body
    assert "<h2>2. 已确认问题</h2>" in html_body
    assert "<h2>3. 检查详情</h2>" in html_body
    assert 'class="result result-fail">发现问题</span>' in html_body
    assert 'class="result result-pass">未发现问题</span>' in html_body
    assert 'class="result result-review">证据不足</span>' in html_body
    assert 'class="result result-na">未执行审核</span>' in html_body

    # Verify Word DOCX rendering
    md_path = tmp_path / "audit-report.enriched.md"
    md_path.write_text(gated, encoding="utf-8")
    docx_path = render_docx(md_path, tmp_path / "audit-report.docx")
    doc = Document(docx_path)
    h2_texts = [p.text for p in doc.paragraphs if p.style and p.style.name == "Heading 2"]
    assert h2_texts == ["1. 审核结论", "2. 已确认问题", "3. 检查详情"]
    coverage_tables = [
        t for t in doc.tables
        if t.rows and [c.text.strip() for c in t.rows[0].cells]
        == ["规则号", "检查项", "等级", "检查结果", "关联问题", "检查说明"]
    ]
    assert len(coverage_tables) == 1
    assert len(coverage_tables[0].rows) == 6
    assert len(doc.inline_shapes) == 1


def test_numbered_legacy_pending_section_splits_per_rule_without_bleeding_across_rules():
    source = (
        "# 检测报告审核报告\n\n"
        "## 1. 审核结论\n**总评：待复核**\n\n"
        "## 2. 已确认问题\n无已确认问题。\n\n"
        "## 3. 待复核检查\n\n"
        "以下规则因证据不足或存在待确认事项需进一步核实：\n\n"
        "1. **R01 页码连续完整（来源：rules.xlsx；原编号：1）**：第17–25页页脚未完整提交。\n"
        "2. **R02 目录页码一致（来源：rules.xlsx；原编号：2）**：目录第3页页码与正文存在重排差异。\n\n"
        "## 4. 检查覆盖表（全部已启用规则）\n\n"
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 页码 | 页码连续完整（来源：rules.xlsx；原编号：1） | C | 待复核 | 第17–25页页脚未完整提交。 |\n"
        "| R02 | 页码 | 目录页码一致（来源：rules.xlsx；原编号：2） | C | 待复核 | 待人工复核 |\n"
    )
    prepared = prepare_publication_markdown(source)
    assert "rules.xlsx" not in prepared
    assert "## 3. 待复核检查" not in prepared
    assert "| R01 | 页码连续完整 | C | 证据不足 | 无 | 第17–25页页脚未完整提交。建议更新文档之后重新进行审核。 |" in prepared
    assert "| R02 | 目录页码一致 | C | 证据不足 | 无 | 目录第3页页码与正文存在重排差异。建议更新文档之后重新进行审核。 |" in prepared
    assert prepare_publication_markdown(prepared) == prepared
