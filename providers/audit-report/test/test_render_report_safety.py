from __future__ import annotations

import sys
from html.parser import HTMLParser
from pathlib import Path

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
    assert 'class="check-point finding-point"' in rendered
    assert 'class="field-table"' in rendered
    assert 'src="data:image/png;base64,' in rendered.split("附录：分项目审核原文")[0]
    assert "模型的最终理由" in rendered


def test_r32_issue_and_comparison_images_render_as_paired_columns_in_main_and_appendix(tmp_path: Path):
    import audit_delivery
    import pymupdf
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
    assert body.count('class="evidence-pair"') == 4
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
    assert legacy.count('class="evidence-pair"') == 1
    assert "F-021001 问题照片：第 53 页" in legacy

    html_path = tmp_path / "paired.html"
    pdf_path = tmp_path / "paired.pdf"
    html_path.write_text(render_report.build_html("Pair layout", body, ""), encoding="utf-8")
    audit_delivery._render_pdf(html_path, pdf_path)
    audit_delivery._subset_and_validate_pdf(pdf_path)

    with pymupdf.open(pdf_path) as document:
        page = next(
            page for page in document
            if "F-R32-0001 问题照片：第 53 页" in " ".join(page.get_text().split())
            and "F-R32-0001 对照照片：第 52 页" in " ".join(page.get_text().split())
        )
        issue_caption = page.search_for("F-R32-0001 问题照片：第 53 页")[0]
        comparison_caption = page.search_for("F-R32-0001 对照照片：第 52 页")[0]
        image_blocks = [block["bbox"] for block in page.get_text("dict")["blocks"] if block.get("type") == 1]
        assert abs(issue_caption.y0 - comparison_caption.y0) <= 3
        assert issue_caption.x0 < comparison_caption.x0
        assert any(left[0] < right[0] and abs(left[1] - right[1]) < 3
                   for left in image_blocks for right in image_blocks if left != right)
        assert max(block[2] for block in image_blocks) <= 553.28


def test_each_rule_has_its_own_table_while_numeric_readings_stay_in_grid(tmp_path: Path):
    rendered = markdown_to_html(
        "| # | 模块 | 检查项 | 等级 | 结果 | 证据位置/说明 |\n|---|---|---|---|---|---|\n"
        "| R01 | 文件 | 页码 | B | 通过 | 共66页 |\n| R02 | 文件 | 签署 | A | 待复核 | 未提交图像 |\n\n"
        "| 页码 | 样品 | 读数 | 平均值 | 单位 | 结论 |\n|---|---|---|---|---|---|\n"
        "| 54 | 02001 | 42.9 | 53.75 | N/50mm | Pass |\n", tmp_path,
    )
    assert rendered.count('class="check-point rule-point"') == 2
    assert rendered.count('class="field-table"') == 2
    assert "42.9" in rendered and "53.75" in rendered


def test_external_document_template_escapes_title_and_footer():
    result = render_report.build_html('<title onload="x">', "<p>safe body</p>", "<footer onload=x>")
    assert "&lt;title onload=&quot;x&quot;&gt;" in result
    assert "&lt;footer onload=x&gt;" in result
    assert "<p>safe body</p>" in result


def test_pending_publication_keeps_model_pass_verdict_neutral_but_complete_pass_stays_green(tmp_path: Path):
    notice = render_report.load_template("incomplete-notice.md").strip()
    pending_html = markdown_to_html(notice + "\n\n# 审核报告\n\n**总评：通过**\n", tmp_path)
    complete_html = markdown_to_html("# 审核报告\n\n**总评：通过**\n", tmp_path)

    assert 'class="verdict verdict-pending"' in pending_html
    assert "模型原始总评：通过" in pending_html
    assert "不表示审核已完整确认" in pending_html
    assert 'class="verdict verdict-pass"' not in pending_html
    assert 'class="verdict verdict-pass"' in complete_html
    assert "模型原始总评" not in complete_html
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


def test_appendix_removes_only_the_configured_metadata_note_prefix():
    result = prepare_publication_markdown(
        "# 报告\n# 附录：分项目审核原文\n"
        "元数据说明：M01–M05 的散列值在提交清单中给出。\n\n"
        "项目 2.1 的问题及证据内容保留。\n"
    )
    assert "元数据说明" not in result
    assert "项目 2.1 的问题及证据内容保留。" in result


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
    assert "设备读数不一致" in rendered
    assert "问题照片：第 51 页" in rendered and "对照照片：第 52 页" in rendered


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

    for text in ("report.pdf", "R-001", "1. 审核结论", "2. 问题清单", "2.1 问题总表", "66 页可读", "未核验签章"):
        assert text in rendered
    for text in ("审核对象", "SHA-256", "private", "提取工具", "图像提交/取证", "计算校验"):
        assert text not in rendered
    assert "问题编号" in rendered
    assert "报告综合核查问题" in rendered
    assert "项目 2.1" in rendered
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

    assert rendered_markdown.index("**文件名**：trusted.pdf") < rendered_markdown.index("**报告编号**：R-001")
    assert rendered_markdown.count("trusted.pdf") == 1
    assert rendered_markdown.count("R-001") == 1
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
