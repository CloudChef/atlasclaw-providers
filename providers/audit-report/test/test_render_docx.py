from __future__ import annotations

import importlib.util
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "audit-report" / "scripts" / "render_docx.py"
spec = importlib.util.spec_from_file_location("render_docx", SCRIPT)
render_docx = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(render_docx)
sys.path.insert(0, str(SCRIPT.parent))
import run_document_audit


def _png(path: Path, color: str) -> None:
    Image.new("RGB", (320, 180), color).save(path)


def test_field_table_keeps_only_short_metadata_group(tmp_path: Path):
    document = render_docx.Document()
    style = render_docx._style()
    render_docx._add_field_table(
        document,
        [("规则号", "R01"), ("等级", "高"), ("页码", "第1页"), ("审核状态", "待复核")],
        style,
        6.5,
    )
    render_docx._add_field_table(document, [("判定依据", "长依据\n" * 2), ("整改建议", "长建议")], style, 6.5)
    output = tmp_path / "fields.docx"
    document.save(output)
    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    root = ElementTree.fromstring(zipfile.ZipFile(output).read("word/document.xml"))
    rows = root.findall(".//w:tbl/w:tr", namespace)
    assert [row.find("w:trPr/w:cantSplit", namespace) is not None for row in rows[:4]] == [True] * 4
    first_group = rows[:4]
    assert [row.find("w:trPr/w:cantSplit", namespace) is not None for row in first_group] == [True] * 4
    # keep-with-next is stored on the row's cell paragraphs; only the first 3 rows chain.
    for row in first_group[:3]:
        assert all(p.find("w:pPr/w:keepNext", namespace) is not None for p in row.findall("w:tc/w:p", namespace))
    assert all(
        (node := p.find("w:pPr/w:keepNext", namespace)) is None
        or node.get("{%s}val" % namespace["w"]) in {"0", "false"}
        for p in first_group[3].findall("w:tc/w:p", namespace)
    )
    long_rows = rows[4:]
    assert all(
        (node := p.find("w:pPr/w:keepNext", namespace)) is None
        or node.get("{%s}val" % namespace["w"]) in {"0", "false"}
        for row in long_rows for p in row.findall("w:tc/w:p", namespace)
    )


def test_finding_overview_only_keeps_explicit_confirmed_statuses():
    document = render_docx.Document()
    render_docx._add_finding_summary(
        document,
        [
            "| 问题编号 | 问题摘要 | 复核结果 | 页码 |",
            "| --- | --- | --- | --- |",
            "| F-OK-0001 | confirmed | 成立 | 第1页 |",
            "| F-NOT-0001 | not confirmed | 不成立 | 第2页 |",
            "| F-REVIEW-0001 | review | 待复核 | 第3页 |",
            "| F-WITHDRAWN-0001 | withdrawn | 撤回 | 第4页 |",
            "| F-FAIL-0001 | failed | 不通过（明确） | 第5页 |",
        ],
        render_docx._style(),
        ".",
        6.5,
        8.0,
        False,
    )
    values = "\n".join(cell.text for table in document.tables for row in table.rows for cell in row.cells)
    assert "F-OK-0001" in values and "F-FAIL-0001" in values
    assert all(value not in values for value in ("F-NOT-0001", "F-REVIEW-0001", "F-WITHDRAWN-0001"))


def test_docx_keeps_editable_content_pairs_evidence_and_compact_findings(tmp_path: Path):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    _png(evidence / "F-R32-0001-p53.png", "red")
    _png(evidence / "F-R32-0001-compare1-p52.png", "blue")
    markdown = tmp_path / "published.md"
    markdown.write_text(
        """# Audit report

## 审核对象

| 项目 | 内容 |
| --- | --- |
| 文件名 | private-source.pdf |

## 问题清单

| 检查项 | 结果 |
| --- | --- |
| 示例检查 | 待复核 |

问题清单如下。

| 问题编号 | 规则号 | 复核结果 | 问题摘要 | 页码 |
| --- | --- | --- | --- | --- |
| F-R32-0001 | R32 | 成立 | 重复照片 | 第 53 页 |

### F-R32-0001 重复照片

- **规则号**：`R32`
- **页码**：第 53 页
- **不规范说明**：两页照片相同。
- **证据截图**：

![F-R32-0001 问题证据：第 53 页](evidence/F-R32-0001-p53.png)
![F-R32-0001 对照证据：第 52 页](evidence/F-R32-0001-compare1-p52.png)

### F-R29-0001 英文标题待复核

- **复核状态**：待复核
- **说明**：证据未能定位，需人工复核。
""",
        encoding="utf-8",
    )
    output = tmp_path / "report.docx"

    render_docx.render_docx(markdown, output)

    document = render_docx.Document(output)
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    text += "\n" + "\n".join(cell.text for table in document.tables for row in table.rows for cell in row.cells)
    assert "重复照片" in text and "待复核" in text
    assert "审核对象" not in text
    assert "F-R32-0001 问题证据：第 53 页" in text
    assert "F-R32-0001 对照证据：第 52 页" in text
    assert len(document.tables) >= 3
    assert any(row._tr.xpath("./w:trPr/w:tblHeader") for table in document.tables for row in table.rows)
    heading_sizes = [run.font.size.pt for paragraph in document.paragraphs
                     if paragraph.style.name == "Title" for run in paragraph.runs if run.text.strip()]
    assert heading_sizes and heading_sizes[0] == 20
    assert str(document.styles["Title"].font.color.rgb) == "000000"
    title_properties = document.styles["Title"]._element.pPr
    assert title_properties is None or title_properties.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pBdr") is None
    with zipfile.ZipFile(output) as package:
        assert len([name for name in package.namelist() if name.startswith("word/media/")]) == 2
        tree = ElementTree.fromstring(package.read("word/document.xml"))
        assert len(tree.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/main}blip")) == 2
        word_ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        assert not tree.findall(".//w:br[@w:type='page']", word_ns)


def test_docx_allows_stale_unreferenced_evidence_images(tmp_path: Path):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    _png(evidence / "F-R32-0001-p53.png", "red")
    markdown = tmp_path / "pending.md"
    markdown.write_text("# Result\n\n结论待复核。\n", encoding="utf-8")

    output = render_docx.render_docx(markdown, tmp_path / "report.docx")

    assert output.is_file()
    with zipfile.ZipFile(output) as package:
        assert not any(name.startswith("word/media/") for name in package.namelist())


def test_docx_finding_overview_is_compact_and_detail_is_authoritative(tmp_path: Path):
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    _png(evidence / "F-R01-0001.png", "red")
    markdown = tmp_path / "published.md"
    markdown.write_text(
        "# Report\n\n## Findings\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 问题摘要 | 规则来源 |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        "| F-R01-0001 | R01 | 成立 | A | 第 1 页 | Summary title | rules.xlsx / R01 |\n\n"
        "### F-R01-0001 [A] Canonical title\n"
        "- **规则来源**：rules.xlsx / R01\n"
        "- **问题说明**：Canonical detail\n"
        "![evidence](evidence/F-R01-0001.png)\n",
        encoding="utf-8",
    )

    output = render_docx.render_docx(markdown, tmp_path / "report.docx")
    document = render_docx.Document(output)
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    text += "\n" + "\n".join(cell.text for table in document.tables for row in table.rows for cell in row.cells)

    assert text.count("F-R01-0001") >= 2
    assert "Summary title" in text and "Canonical detail" in text
    with zipfile.ZipFile(output) as package:
        assert len([name for name in package.namelist() if name.startswith("word/media/")]) == 1


@pytest.mark.parametrize("reference", ["../secret.png", "https://example.invalid/secret.png",
                                       "evidence/missing.png"])
def test_docx_replaces_missing_or_unsafe_evidence_with_pending_notice(tmp_path: Path, reference: str):
    markdown = tmp_path / "unsafe.md"
    markdown.write_text(f"# Result\n\n![outside]({reference})\n", encoding="utf-8")

    output = render_docx.render_docx(markdown, tmp_path / "report.docx")

    document = render_docx.Document(output)
    assert any("未嵌入" in paragraph.text and "待复核" in paragraph.text
               for paragraph in document.paragraphs)
    with zipfile.ZipFile(output) as package:
        assert not any(name.startswith("word/media/") for name in package.namelist())


def test_delivery_validator_accepts_minimal_real_docx_contract(tmp_path: Path):
    real_docx = tmp_path / "report.docx"
    render_docx.Document().save(real_docx)
    document = render_docx.Document(real_docx)
    document.add_paragraph("Editable report")
    document.save(real_docx)
    result = {
        "report_file": str(real_docx), "report_docx": str(real_docx), "report_format": "docx",
        "report_generated_at": "2026-12-01T00:00:00+00:00",
        "errors": [], "evidence_errors": [], "findings": [],
    }

    assert run_document_audit._validate_delivery_result(result, tmp_path) == []
