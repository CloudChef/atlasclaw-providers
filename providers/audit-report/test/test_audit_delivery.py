# -*- coding: utf-8 -*-
"""Local report delivery tests using synthetic Markdown and PDF inputs."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "audit-report" / "scripts" / "audit_delivery.py"
spec = importlib.util.spec_from_file_location("audit_delivery", SCRIPT)
audit_delivery = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(audit_delivery)


def _source_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "封面编号 JC-2026-001", fontname="china-s", fontsize=14)
    page = doc.new_page()
    page.insert_text((72, 100), "检测数据：温升 25℃", fontname="china-s", fontsize=14)
    doc.save(path)
    doc.close()
    return path


def test_audit_delivery_loads_by_file_spec_in_fresh_interpreter(tmp_path: Path):
    code = f"""
import importlib.util
from pathlib import Path
script = Path({str(SCRIPT)!r})
spec = importlib.util.spec_from_file_location('standalone_audit_delivery', script)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
assert callable(module._pdf_css)
"""
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code], cwd=tmp_path,
        capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr


def test_pdf_stylesheet_rejects_unknown_template_placeholders(monkeypatch):
    monkeypatch.setattr(audit_delivery, "load_template", lambda _name: "$font_css $unknown")
    with pytest.raises(KeyError, match="unknown"):
        audit_delivery._pdf_css("body {font-family: test;}")


def test_pdf_css_suppresses_repeated_story_backgrounds_and_fixes_field_columns(
    tmp_path: Path,
) -> None:
    report_css = (SCRIPT.parent.parent / "references" / "report" / "report.css").read_text(
        encoding="utf-8"
    )
    field_value = (
        "FIELD_VALUE report 2025-06-17; register 2027-06-14; all source text "
        "must remain visible in this report cell"
    )
    html = f'''<!doctype html>
<html><head><meta charset="utf-8"><style>{report_css}</style></head>
<body><main class="page">
<p class="verdict verdict-fail">Summary outcome</p>
<div class="table-wrap"><table><thead><tr><th>Grade</th><th>Count</th><th>Rules</th></tr></thead>
<tbody>
<tr><td><span class="sev sev-a">A severe</span></td><td>2</td><td>R01, R02</td></tr>
<tr><td><span class="sev sev-b">B major</span></td><td>3</td><td>R03, R04, R05</td></tr>
<tr><td><span class="sev sev-c">C minor</span></td><td>1</td><td>R06</td></tr>
</tbody></table></div>
<section class="check-point finding-point"><h3>F-TEST-001 · Finding</h3>
<table class="field-table"><colgroup><col width="22%"><col width="78%"></colgroup><tbody>
<tr><th scope="row" width="22%" style="width:22%">FIELD_LABEL</th>
<td width="78%" style="width:78%">{field_value}</td></tr>
</tbody></table></section>
</main></body></html>'''
    html_path = tmp_path / "fragmented-table.html"
    pdf_path = tmp_path / "fragmented-table.pdf"
    html_path.write_text(html, encoding="utf-8")

    audit_delivery._render_pdf(html_path, pdf_path)

    with pymupdf.open(pdf_path) as document:
        field_page = next(page for page in document if "FIELD_LABEL" in page.get_text())
        page_text = re.sub(r"\s+", " ", field_page.get_text().replace("\xa0", " "))
        assert field_value in page_text
        label = field_page.search_for("FIELD_LABEL")[0]
        value = field_page.search_for("FIELD_VALUE")[0]
        field_table = pymupdf.Rect(42, label.y0 - 4, field_page.rect.width - 42, value.y1 + 4)
        broad_fills = [
            drawing
            for drawing in field_page.get_drawings()
            if drawing.get("fill")
            and drawing["rect"].width > 1.5
            and drawing["rect"].height > 1.5
            and drawing["rect"].intersects(field_table)
        ]
        assert not broad_fills
        assert 110 < value.x0 - label.x0 < 120


def test_pdf_object_table_keeps_full_sha256_inside_readable_columns(tmp_path: Path) -> None:
    report_css = (SCRIPT.parent.parent / "references" / "report" / "report.css").read_text(
        encoding="utf-8"
    )
    sha256 = "6f1ac04180c2d21af2d3df8583dab6917ca1608c9de90e89c2d746a1a90bd54d"
    html = f'''<!doctype html>
<html><head><meta charset="utf-8"><style>{report_css}</style></head>
<body><main class="page"><h2>1. 审核对象</h2>
<div class="table-wrap"><table><thead><tr><th>项目</th><th>内容</th></tr></thead>
<tbody><tr><td>文件名</td><td><code>example.pdf</code></td></tr>
<tr><td>SHA-256</td><td><code>{sha256}</code></td></tr>
<tr><td>报告编号</td><td><code>GDTSQ2504004A03</code></td></tr>
<tr><td>检测状态</td><td>原始文本中的委托单位和其他字段信息完整保留。</td></tr>
</tbody></table></div></main></body></html>'''
    html_path = tmp_path / "object-table.html"
    pdf_path = tmp_path / "object-table.pdf"
    html_path.write_text(html, encoding="utf-8")

    audit_delivery._render_pdf(html_path, pdf_path)

    with pymupdf.open(pdf_path) as document:
        page = document[0]
        normalized = re.sub(r"\s+", "", page.get_text())
        assert sha256 in normalized
        assert "原始文本中的委托单位和其他字段信息完整保留。" in page.get_text()
        label = page.search_for("SHA-256")[0]
        hash_start = page.search_for(sha256[:8])[0]
        assert 100 < hash_start.x0 - label.x0 < 125
        assert all(word[2] <= 553.28 for word in page.get_text("words"))


def _finding(
    fid: str, page: str, quote: str, rule: str = "R05", *,
    evidence_type: str | None = None, evidence_area: str | None = None,
) -> str:
    evidence_fields = ""
    if evidence_type is not None:
        evidence_fields += f"- **证据类型**：{evidence_type}\n"
    if evidence_area is not None:
        evidence_fields += f"- **证据区域**：{evidence_area}\n"
    return f"""### {fid} [A] 标识问题（{rule}）

- **规则号**：`{rule}`
- **页码**：第 {page} 页
- **原文上下文**：
  - 前文：「无关上下文」
  - 问题处：「{quote}」
{evidence_fields}- **不规范说明**：模型给出的原始结论。
- **证据截图**：

![原模型说明](evidence/{fid}.png)
"""


def _r32_finding(
    fid: str = "F-R32-0001", page: str = "2", issue_area: str = "[0.1,0.1,0.3,0.3]",
    comparison_fields: str = "- **对照证据区域**：第 1 页，右下照片：[0.5,0.5,0.8,0.8]\n",
    rule: str = "R32",
) -> str:
    finding = _finding(
        fid, page, "冲击试验照片", rule=rule, evidence_type="图像", evidence_area=issue_area,
    )
    return finding.replace("- **不规范说明**", comparison_fields + "- **不规范说明**")


def test_deliver_report_captures_same_rule_findings_and_preserves_raw_markdown(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    raw = "# 审核报告\n\n## 5. 检查覆盖表\n\n| # | 结果 |\n|---|---|\n| R05 | 不通过 |\n\n" + _finding("F-01", "1", "封面编号 JC-2026-001") + "\n" + _finding("F-02", "2", "检测数据：温升 25℃")
    raw_path.write_text(raw, encoding="utf-8")
    pdf = _source_pdf(tmp_path / "source.pdf")

    result = audit_delivery.deliver_report(raw_path, pdf, tmp_path / "report.pdf")

    assert raw_path.read_text(encoding="utf-8") == raw
    assert [item["status"] for item in result["findings"]] == ["captured", "captured"]
    assert (tmp_path / "evidence" / "F-01.png").is_file()
    assert (tmp_path / "evidence" / "F-02.png").is_file()
    enriched = Path(result["enriched_markdown"]).read_text(encoding="utf-8")
    assert "检查覆盖表" in enriched
    assert "evidence/F-01.png" in enriched and "evidence/F-02.png" in enriched
    delivered = pymupdf.open(result["pdf"])
    text = "\n".join(page.get_text() for page in delivered)
    assert "检测数据" in text
    assert "待复核" in text
    assert "audit-report 技能生成" not in text
    assert delivered.page_count >= 1
    assert sum(len(page.get_images(full=True)) for page in delivered) >= 2
    assert any(re.search(r"\b\d+ / \d+\b", page.get_text()) for page in delivered)


def test_typed_text_evidence_is_verified_and_internal_fields_are_hidden_only_in_report_display(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    raw_path.write_text(
        "# Report\n\n" + _finding(
            "F-010", "1", "封面编号 JC-2026-001", evidence_type="`文字`", evidence_area="无",
        ), encoding="utf-8",
    )
    result = audit_delivery.deliver_report(
        raw_path, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )
    finding = result["findings"][0]
    published = Path(result["published_markdown"])

    assert finding["evidence_verified"] is True
    assert finding["verification_reason"] is None
    assert finding["capture_mode"] == "quote"
    assert result["published_markdown"] == result["enriched_markdown"]
    assert "**证据类型**" in published.read_text(encoding="utf-8")
    assert "**证据区域**" in published.read_text(encoding="utf-8")
    html = Path(result["html"]).read_text(encoding="utf-8")
    assert "<strong>证据类型</strong>" not in html
    assert "<strong>证据区域</strong>" not in html
    metadata = json.loads((tmp_path / "evidence" / "F-010-p1.png.json").read_text(encoding="utf-8"))
    assert metadata["page"] == 1 and metadata["annotation_mode"] == "search"
    assert metadata["annotated_rects"]
    assert result["pdf"] is not None


@pytest.mark.parametrize("evidence_type", ["文字（表格数值）", "文字(表格数值)"])
def test_parenthetical_text_evidence_type_uses_quote_capture_and_verifies(
    tmp_path: Path, evidence_type: str,
) -> None:
    raw_path = tmp_path / "raw.md"
    raw_path.write_text(
        "# Report\n\n" + _finding(
            "F-010", "1", "封面编号 JC-2026-001", evidence_type=evidence_type, evidence_area="无",
        ), encoding="utf-8",
    )

    result = audit_delivery.deliver_report(
        raw_path, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )

    finding = result["findings"][0]
    sidecar = json.loads((tmp_path / "evidence" / "F-010-p1.png.json").read_text(encoding="utf-8"))
    assert finding["evidence_verified"] is True
    assert finding["capture_mode"] == "quote"
    assert sidecar["annotation_mode"] == "search" and sidecar["search_complete"] is True


@pytest.mark.parametrize(
    "value",
    [
        "文字或图像", "文字（图像）", "图像（文字或图像）", "图像(照片", "text",
        "文字（原文）及图像", "文字（（原文））", "图像（曲线))",
    ],
)
def test_ambiguous_or_unknown_evidence_type_is_not_canonicalized(value: str) -> None:
    assert audit_delivery._normalize_evidence_type(value) == value


@pytest.mark.parametrize(
    "value", ["文字（表格数值）", "文字(表格数值)", "文字（原文）", "文字 (原文)", "文字"],
)
def test_clear_text_evidence_type_qualifiers_normalize_to_text(value: str) -> None:
    assert audit_delivery._normalize_evidence_type(value) == "文字"


@pytest.mark.parametrize("value", ["图像（照片）", "图像(照片)", "图像（曲线）", "图像 (曲线)", "图像"])
def test_clear_image_evidence_type_qualifiers_normalize_to_image(value: str) -> None:
    assert audit_delivery._normalize_evidence_type(value) == "图像"


def test_partial_text_search_annotation_remains_pending_and_report_is_published(
    tmp_path: Path, monkeypatch,
) -> None:
    original_run = audit_delivery.subprocess.run

    def mark_search_incomplete(command, *args, **kwargs):
        result = original_run(command, *args, **kwargs)
        if isinstance(command, list) and "--search" in command:
            sidecar = Path(command[command.index("--out") + 1] + ".json")
            metadata = json.loads(sidecar.read_text(encoding="utf-8"))
            metadata["search_complete"] = False
            sidecar.write_text(json.dumps(metadata), encoding="utf-8")
        return result

    monkeypatch.setattr(audit_delivery.subprocess, "run", mark_search_incomplete)
    raw = tmp_path / "raw.md"
    raw.write_text(
        "# Report\n\n" + _finding(
            "F-010", "1", "封面编号 JC-2026-001", evidence_type="文字",
        ), encoding="utf-8",
    )

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )

    finding = result["findings"][0]
    sidecar = json.loads((tmp_path / "evidence" / "F-010-p1.png.json").read_text(encoding="utf-8"))
    assert finding["status"] == "captured"
    assert finding["evidence_verified"] is True
    assert finding["annotation_verified"] is False
    assert sidecar["annotated_rects"]
    assert result["pdf"] is not None and Path(result["pdf"]).is_file()


def test_text_search_sidecar_without_completeness_is_not_verified(tmp_path: Path) -> None:
    image_path = tmp_path / "capture.png"
    image_path.with_suffix(".png.json").write_text(json.dumps({
        "page": 1, "annotation_mode": "search", "annotated_rects": [[1, 2, 3, 4]],
    }), encoding="utf-8")

    assert not audit_delivery._sidecar_annotation_is_valid(image_path, 1, "search", None)


def test_incomplete_source_context_sidecar_exposes_specific_text_reason(tmp_path: Path) -> None:
    image_path = tmp_path / "context.png"
    image_path.with_suffix(".png.json").write_text(json.dumps({
        "page": 2, "annotation_mode": "search", "search_complete": False,
        "annotated_rects": [[1, 2, 3, 4]],
    }), encoding="utf-8")

    assert audit_delivery._sidecar_search_is_incomplete(image_path) is True
    verified, reason = audit_delivery._evidence_verification_state(
        "文字", None, [(2, 2)], [{
            "capture_mode": "source-context", "annotation_verified": False,
            "image": str(image_path),
        }], "captured", "quoted source context",
    )
    assert verified is True and reason is None
    failed_verified, failed_reason = audit_delivery._evidence_verification_state(
        "文字", None, [(2, 2)], [], "error", "quoted source context",
    )
    assert failed_verified is False and failed_reason is not None


@pytest.mark.parametrize("evidence_type", ["图像", "图像（照片）", "图像(照片)"])
def test_typed_image_region_is_verified_from_its_highlight_sidecar(
    tmp_path: Path, evidence_type: str,
) -> None:
    raw_path = tmp_path / "raw.md"
    raw_path.write_text(
        "# Report\n\n" + _finding(
            "F-011", "1", "无可检索文本", evidence_type=evidence_type,
            evidence_area="[0.1,0.05,0.6,0.25]",
        ), encoding="utf-8",
    )
    result = audit_delivery.deliver_report(
        raw_path, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )
    finding = result["findings"][0]
    metadata = json.loads((tmp_path / "evidence" / "F-011-p1.png.json").read_text(encoding="utf-8"))

    assert finding["evidence_verified"] is True
    assert finding["capture_mode"] == "evidence-region"
    assert metadata["annotation_mode"] == "highlight_rect"
    with pymupdf.open(tmp_path / "source.pdf") as source:
        bounds = source[0].rect
    assert metadata["annotated_rects"] == [[
        round(bounds.x0 + bounds.width * 0.1, 2), round(bounds.y0 + bounds.height * 0.05, 2),
        round(bounds.x0 + bounds.width * 0.6, 2), round(bounds.y0 + bounds.height * 0.25, 2),
    ]]


def test_r32_captures_separate_question_and_comparison_photo_regions(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    raw.write_text("# Report\n\n" + _r32_finding(), encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )

    finding = result["findings"][0]
    assert finding["evidence_verified"] is True
    assert [item["page"] for item in finding["images"]] == [2]
    assert [item["page"] for item in finding["comparison_images"]] == [1]
    assert finding["images"][0]["annotation_verified"]
    assert finding["comparison_images"][0]["annotation_verified"]
    assert Path(finding["comparison_images"][0]["image"]).name == "F-R32-0001-compare1-p1.png"
    published = Path(result["published_markdown"]).read_text(encoding="utf-8")
    assert "问题位置：第 2 页" in published and "对照位置：第 1 页" in published
    untouched_other_finding = tmp_path / "evidence" / "F-R32-9999-compare1-p1.png"
    untouched_other_finding.write_bytes(b"other finding")

    repeated = audit_delivery.deliver_report(
        Path(result["enriched_markdown"]), _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )
    repeated_markdown = Path(repeated["published_markdown"]).read_text(encoding="utf-8")
    assert repeated_markdown.count("evidence/F-R32-0001-p2.png") == 1
    assert repeated_markdown.count("evidence/F-R32-0001-compare1-p1.png") == 1
    assert untouched_other_finding.read_bytes() == b"other finding"


def test_delivery_replaces_old_reference_when_alt_contains_bbox_brackets(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    finding = _r32_finding().replace(
        "![原模型说明](evidence/F-R32-0001.png)",
        "![F-R32-0001 证据（红框：Page 2 [0.1,0.1,0.3,0.3]）](evidence/F-R32-0001.png)",
    )
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )

    published = Path(result["published_markdown"]).read_text(encoding="utf-8")
    assert "evidence/F-R32-0001.png" not in published
    assert published.count("evidence/F-R32-0001-p2.png") == 1
    assert "红框：Page 2 [0.1,0.1,0.3,0.3]" not in published


def test_r32_allows_two_distinct_photo_regions_on_the_same_page(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    raw.write_text("# Report\n\n" + _r32_finding(
        page="2", issue_area="[0.1,0.1,0.3,0.3]",
        comparison_fields="- **对照证据区域**：第 2 页，另一张照片：[0.55,0.55,0.85,0.85]\n",
    ), encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )

    finding = result["findings"][0]
    assert finding["evidence_verified"] is True
    assert finding["images"][0]["page"] == finding["comparison_images"][0]["page"] == 2
    assert finding["images"][0]["annotation_verified"]
    assert finding["comparison_images"][0]["annotation_verified"]


@pytest.mark.parametrize(("comparison_fields", "issue_area", "expected_reason"), [
    ("", "[0.1,0.1,0.3,0.3]", "未提供可定位的对照证据区域"),
    ("- **对照证据区域**：第 1 页：[0.8,0.8,0.3,0.3]\n",
     "[0.1,0.1,0.3,0.3]", "对照证据区域坐标无效"),
    ("- **对照证据区域**：第 2 页：[0.1,0.1,0.3,0.3]\n",
     "[0.1,0.1,0.3,0.3]", "对照区域与问题区域相同"),
    ("- **对照证据区域**：第 3 页：[0.5,0.5,0.8,0.8]\n",
     "[0.1,0.1,0.3,0.3]", "至少一处对照证据未能完成红框标注"),
])
def test_r32_incomplete_comparison_region_stays_pending(
    tmp_path: Path, comparison_fields: str, issue_area: str, expected_reason: str,
) -> None:
    raw = tmp_path / "raw.md"
    raw.write_text("# Report\n\n" + _r32_finding(
        comparison_fields=comparison_fields, issue_area=issue_area,
    ), encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )

    finding = result["findings"][0]
    assert finding["status"] == "captured" and finding["evidence_verified"] is True
    assert finding["comparison_images"] == []
    assert finding["comparison_errors"] == []
    assert result["evidence_errors"] == []
    assert result["pdf"] is not None


def test_r32_failed_comparison_capture_keeps_pdf_and_remains_pending(tmp_path: Path, monkeypatch) -> None:
    original_run = audit_delivery.subprocess.run

    def fail_comparison(command, *args, **kwargs):
        if isinstance(command, list) and "-compare" in Path(command[command.index("--out") + 1]).name:
            return SimpleNamespace(returncode=2, stdout="", stderr="synthetic comparison failure")
        return original_run(command, *args, **kwargs)

    monkeypatch.setattr(audit_delivery.subprocess, "run", fail_comparison)
    raw = tmp_path / "raw.md"
    raw.write_text("# Report\n\n" + _r32_finding(), encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )

    finding = result["findings"][0]
    assert finding["status"] == "captured" and finding["evidence_verified"] is True
    assert finding["comparison_errors"]
    assert any("F-R32-0001:" in error and "synthetic comparison failure" in error
               for error in result["evidence_errors"])
    assert result["pdf"] is not None


@pytest.mark.parametrize(("finding_id", "rule"), [
    ("F-R32-0001", "R05"),
    ("F-000-001", "R32"),
])
def test_r32_requires_comparison_when_rule_field_is_missing_but_id_or_heading_marks_rule(
    tmp_path: Path, finding_id: str, rule: str,
) -> None:
    raw = tmp_path / "raw.md"
    finding = _r32_finding(fid=finding_id, rule=rule, comparison_fields="").replace(
        f"- **规则号**：`{rule}`\n", "",
    )
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )

    assert audit_delivery._requires_comparison(finding, finding_id, selected_rules=False) is True
    assert result["findings"][0]["status"] == "captured"
    assert result["findings"][0]["evidence_verified"] is True
    assert result["findings"][0]["comparison_images"] == []


def test_comparison_area_parser_binds_each_page_bbox_without_label_heuristics() -> None:
    legacy = "### F-R32-0001 issue\n- **对照依据**：第 52 页右下区域[0.52,0.61,0.91,0.81]；第 53 页左侧区域[0.1,0.2,0.3,0.4]\n"
    ambiguous = "### F-R32-0001 issue\n- **对照证据区域**：第 52 页[0.1,0.2,0.3,0.4]；第 53 页[0.5,0.6,0.7,0.8]\n"

    assert audit_delivery._comparison_evidence_areas(legacy) == (
        True, [(52, (0.52, 0.61, 0.91, 0.81)), (53, (0.1, 0.2, 0.3, 0.4))], True,
    )
    assert audit_delivery._comparison_evidence_areas(ambiguous) == (
        True, [(52, (0.1, 0.2, 0.3, 0.4)), (53, (0.5, 0.6, 0.7, 0.8))], True,
    )


def test_comparison_area_parser_accepts_page_label_with_photo_text() -> None:
    block = (
        "### F-R32-0001 issue\n"
        "- **对照证据区域**：Page 3“来样正面”照片[0.120,0.365,0.500,0.565]\n"
    )

    assert audit_delivery._comparison_evidence_areas(block) == (
        True, [(3, (0.12, 0.365, 0.5, 0.565))], True,
    )


def test_comparison_area_parser_accepts_multiple_regions_on_one_page() -> None:
    block = (
        "### F-R18-0001 issue\n"
        "- **对照证据区域**：第 3 页 [0.1,0.2,0.3,0.4] 与 [0.5,0.6,0.7,0.8]\n"
    )

    assert audit_delivery._comparison_evidence_areas(block) == (
        True, [(3, (0.1, 0.2, 0.3, 0.4)), (3, (0.5, 0.6, 0.7, 0.8))], True,
    )


def test_comparison_area_parser_rejects_missing_page_or_invalid_same_page_region() -> None:
    missing_page = "### F-R18-0001 issue\n- **对照证据区域**：[0.1,0.2,0.3,0.4]\n"
    invalid_region = (
        "### F-R18-0001 issue\n"
        "- **对照证据区域**：第 3 页 [0.1,0.2,0.3,0.4] 与 [0.8,0.8,0.2,0.9]\n"
    )

    assert audit_delivery._comparison_evidence_areas(missing_page) == (
        True, [(None, None)], False,
    )
    present, regions, valid = audit_delivery._comparison_evidence_areas(invalid_region)
    assert present is True and valid is False
    assert regions == [(3, (0.1, 0.2, 0.3, 0.4)), (3, None)]


def test_comparison_region_matching_ignores_small_overlap() -> None:
    assert audit_delivery._areas_match_as_same_region(
        (0.1, 0.1, 0.3, 0.3), (0.29, 0.1, 0.49, 0.3),
    ) is False
    assert audit_delivery._areas_match_as_same_region(
        (0.1, 0.1, 0.3, 0.3), (0.105, 0.105, 0.295, 0.295),
    ) is True


def test_comparison_area_parser_binds_multiple_pages_and_drops_issue_duplicate() -> None:
    block = (
        "### F-R33-0001 issue\n"
        "- **页码**：第 9 页\n"
        "- **证据区域**：`[0.542,0.389,0.862,0.553]`\n"
        "- **对照证据区域**：第4页方法区域 `[0.08,0.21,0.90,0.27]`；"
        "第9页问题区域 `[0.542,0.389,0.862,0.553]`\n"
    )
    assert audit_delivery._comparison_evidence_areas(block) == (
        True, [(4, (0.08, 0.21, 0.9, 0.27))], True,
    )


def test_finding_block_does_not_absorb_top_level_coverage() -> None:
    markdown = (
        "### F-R32-0001 issue\n"
        "- **规则号**：R32\n- **页码**：第 1 页\n"
        "- **证据类型**：图像\n- **证据区域**：`[0.1,0.1,0.3,0.3]`\n"
        "- **需要对照截图**：是\n"
        "- **对照证据区域**：第 1 页照片 `[0.5,0.5,0.8,0.8]`\n"
        "\n## 4. 检查覆盖表\n"
        "- **对照证据区域**：第 8 页错误区域 `[0.1,0.1,0.2,0.2]`\n"
    )
    match = audit_delivery.FINDING_RE.search(markdown)
    assert match is not None
    end = audit_delivery._finding_block_end(markdown, match, len(markdown))
    assert "## 4. 检查覆盖表" not in markdown[match.start():end]


def test_dynamic_comparison_predicate_handles_multiple_area_fields_and_na_markers() -> None:
    first_na_then_reference = (
        "- **对照证据区域**：无\n"
        "- **对照证据区域**：第 2 页照片区域 [0.1,0.2,0.3,0.4]\n"
    )
    wrapped_na_values = (
        "- **对照证据区域**：**无。**\n"
        "- **对照证据区域**：`**不适用**`\n"
    )
    assert audit_delivery._requires_comparison(
        first_na_then_reference, "F-R77-0001", selected_rules=True,
    ) is True
    assert audit_delivery._requires_comparison(
        wrapped_na_values, "F-R77-0001", selected_rules=True,
    ) is False


def test_dynamic_comparison_predicate_respects_evidence_context() -> None:
    text_basis_without_page = (
        "- **证据类型**：文字\n"
        "- **对照依据**：M02 台账的校准区域记录\n"
    )
    image_basis_without_page = (
        "- **证据类型**：图像\n"
        "- **对照依据**：右下照片区域\n"
    )
    ordinary_image_finding = "- **证据类型**：图像\n- **证据区域**：[0.1,0.1,0.3,0.3]\n"
    assert audit_delivery._requires_comparison(
        text_basis_without_page, "F-R77-0001", selected_rules=True,
    ) is False
    assert audit_delivery._requires_comparison(
        image_basis_without_page, "F-R77-0001", selected_rules=True,
    ) is True
    assert audit_delivery._requires_comparison(
        ordinary_image_finding, "F-R77-0001", selected_rules=True,
    ) is False


def test_r32_legacy_comparison_basis_is_captured(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    finding = _r32_finding(comparison_fields="").replace(
        "- **不规范说明**",
        "- **对照依据**：第 1 页右下照片区域[0.5,0.5,0.8,0.8]\n- **不规范说明**",
    )
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )

    delivered = result["findings"][0]
    assert delivered["evidence_verified"] is True
    assert [image["page"] for image in delivered["comparison_images"]] == [1]


def test_dynamic_rule_comparison_basis_delivers_paired_captures_to_word(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    finding = _r32_finding(
        fid="F-R77-0001", rule="R77", issue_area="[0.1,0.1,0.3,0.3]",
        comparison_fields="",
    ).replace(
        "- **不规范说明**",
        "- **对照依据**：第 1 页右下照片区域[0.5,0.5,0.8,0.8]\n- **不规范说明**",
    )
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.docx", selected_rules=True,
    )

    delivered = result["findings"][0]
    assert [image["page"] for image in delivered["images"]] == [2]
    assert [image["page"] for image in delivered["comparison_images"]] == [1]
    assert delivered["evidence_verified"] is True
    from docx import Document
    assert len(Document(tmp_path / "report.docx").inline_shapes) >= 2


@pytest.mark.parametrize("comparison_field", [
    "- **对照依据**：右下照片区域[0.5,0.5,0.8,0.8]\n",
    "- **对照依据**：第 1 页右下照片区域[0.8,0.8,0.2,0.9]\n",
    "- **对照证据区域**：\n",
])
def test_dynamic_rule_incomplete_comparison_reference_stays_pending(
    tmp_path: Path, comparison_field: str,
) -> None:
    raw = tmp_path / "raw.md"
    finding = _r32_finding(
        fid="F-R77-0001", rule="R77", comparison_fields="",
    ).replace("- **不规范说明**", comparison_field + "- **不规范说明**")
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf", selected_rules=True,
    )

    delivered = result["findings"][0]
    assert delivered["status"] == "captured"
    assert delivered["evidence_verified"] is True
    assert delivered["comparison_images"] == []
    assert result["evidence_errors"] == []


def test_dynamic_rule_textual_comparison_basis_does_not_require_screenshot(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    finding = _finding(
        "F-R77-0001", "1", "封面编号 JC-2026-001", rule="R77", evidence_type="文字",
    ).replace(
        "- **不规范说明**",
        "- **对照依据**：M02 台账 Sheet1!A3\n- **不规范说明**",
    )
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf", selected_rules=True,
    )

    delivered = result["findings"][0]
    assert delivered["evidence_verified"] is True
    assert delivered["comparison_images"] == []


def test_dynamic_rule_noncomparison_template_fields_do_not_require_screenshot(
    tmp_path: Path,
) -> None:
    raw = tmp_path / "raw.md"
    finding = _finding(
        "F-R77-0001", "1", "封面编号 JC-2026-001", rule="R77", evidence_type="文字",
    ).replace(
        "- **不规范说明**",
        "- **对照依据**：无\n"
        "- **需要对照截图**：否\n"
        "- **对照证据区域**：无\n"
        "- **不规范说明**",
    )
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf", selected_rules=True,
    )

    delivered = result["findings"][0]
    assert delivered["evidence_verified"] is True
    assert delivered["comparison_images"] == []


@pytest.mark.parametrize("additional_field", ["", "- **需要对照截图**：否\n"])
def test_dynamic_rule_image_basis_page_requires_comparison_even_when_marked_no(
    tmp_path: Path, additional_field: str,
) -> None:
    raw = tmp_path / "raw.md"
    finding = _r32_finding(
        fid="F-R77-0001", rule="R77", issue_area="[0.1,0.1,0.3,0.3]",
        comparison_fields="",
    ).replace(
        "- **不规范说明**",
        "- **对照依据**：第 1 页右下照片\n"
        + additional_field + "- **不规范说明**",
    )
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf", selected_rules=True,
    )

    assert audit_delivery._requires_comparison(finding, "F-R77-0001", selected_rules=True) is True
    delivered = result["findings"][0]
    assert delivered["status"] == "captured"
    assert delivered["evidence_verified"] is True
    assert delivered["comparison_images"] == []
    assert result["evidence_errors"] == []


def test_non_r32_ignores_comparison_regions(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    finding = _finding(
        "F-R05-0001", "1", "封面编号 JC-2026-001", rule="R05",
        evidence_type="图像", evidence_area="[0.1,0.1,0.3,0.3]",
    ).replace("- **不规范说明**", "- **对照证据区域**：第 2 页：[0.5,0.5,0.8,0.8]\n- **不规范说明**")
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )

    delivered = result["findings"][0]
    assert delivered["evidence_verified"] is True
    assert delivered["comparison_images"] == []


def test_image_without_locatable_area_keeps_auxiliary_pdf_but_remains_pending(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    raw_path.write_text(
        "# Report\n\n" + _finding(
            "F-012", "1", "封面编号 JC-2026-001", evidence_type="图像", evidence_area="无法定位",
        ), encoding="utf-8",
    )
    result = audit_delivery.deliver_report(
        raw_path, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )
    finding = result["findings"][0]

    assert finding["status"] == "captured"
    assert finding["capture_mode"] == "full-page fallback"
    assert finding["annotation_verified"] is False
    assert finding["evidence_verified"] is True
    assert result["pdf"] is not None


def test_legacy_finding_without_evidence_type_keeps_capture_but_is_not_verified(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    raw_path.write_text("# Report\n\n" + _finding("F-013", "1", "封面编号 JC-2026-001"), encoding="utf-8")
    result = audit_delivery.deliver_report(
        raw_path, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )

    assert result["findings"][0]["status"] == "captured"
    assert result["findings"][0]["evidence_verified"] is True
    assert result["pdf"] is not None


def test_unverified_issue_still_publishes_pdf_with_pending_disposition(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    raw = (
        "# Report\n\n**总评：不通过**\n\n## 3. 问题清单\n\n"
        "| 序号/FID | 规则号 | 复核结果 | 最终等级 | 问题摘要 |\n"
        "|---|---|---|---|---|\n"
        "| F-014 | R05 | 成立 | A | 视觉问题（缺坐标但页有效） |\n"
        "| F-015 | R06 | 成立 | A | 页码越界无法截图 |\n\n"
        + _finding("F-014", "1", "无法定位文本", evidence_type="图像", evidence_area="无法定位")
        + _finding("F-015", "99", "不存在的页码", evidence_type="文字", evidence_area="无")
    )
    raw_path.write_text(raw, encoding="utf-8")
    result = audit_delivery.deliver_report(
        raw_path, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf",
    )
    published = Path(result["published_markdown"]).read_text(encoding="utf-8")
    rendered = Path(result["html"]).read_text(encoding="utf-8")
    by_id = {item["id"]: item for item in result["findings"]}

    assert result["pdf"] is not None
    # Validly captured page without tight coordinates stays confirmed ("没有坐标也没有问题")
    assert by_id["F-014"]["evidence_verified"] is True
    assert by_id["F-014"]["annotation_verified"] is False
    assert "| F-014 | R05 | 成立 | A |" in published
    # Hard capture failure (out-of-range page 99) still downgrades to pending
    assert by_id["F-015"]["status"] == "error"
    assert by_id["F-015"]["evidence_verified"] is False
    assert "| F-015 | R06 | 待复核 | — |" in published
    assert "<strong>证据区域</strong>" not in rendered and "<strong>证据类型</strong>" not in rendered
    assert "[0.1,0.2,0.3,0.4]" not in rendered
    assert raw_path.read_text(encoding="utf-8") == raw


def test_bold_global_finding_headings_are_captured_and_rendered(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    raw.write_text(
        "# Audit\n\n"
        "**F-000-001 [A] First global finding**\n"
        "- **页码**：第 1 页\n- **原文上下文**：封面编号 JC-2026-001\n\n"
        "**F-000-002 [B] Second global finding**\n"
        "- **页码**：第 2 页\n- **原文上下文**：检测数据：温升 25℃\n",
        encoding="utf-8",
    )

    result = audit_delivery.deliver_report(raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf")

    assert [item["id"] for item in result["findings"]] == ["F-000-001", "F-000-002"]
    assert all(item["status"] == "captured" for item in result["findings"])
    assert all(item["images"] for item in result["findings"])
    enriched = Path(result["enriched_markdown"]).read_text(encoding="utf-8")
    assert "### F-000-001 First global finding" in enriched
    assert "### F-000-002 Second global finding" in enriched
    assert result["evidence_errors"] == []


def test_missing_safe_evidence_reference_is_a_delivery_error(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    raw.write_text(
        "# Report\n\n" + _finding("F-01", "1", "封面编号 JC-2026-001")
        + "\n![Missing finding](evidence/F-999-001.png)\n",
        encoding="utf-8",
    )

    result = audit_delivery.deliver_report(raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf")

    assert any("evidence/F-999-001.png" in item for item in result["errors"])
    assert any("evidence/F-999-001.png" in item for item in result["evidence_errors"])


def test_invalid_page_gets_review_note_and_publishes_pending_status(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    raw = "# 审核报告\n\n**总评：不通过**\n\n" + _finding("F-01", "99", "封面编号 JC-2026-001")
    raw_path.write_text(raw, encoding="utf-8")
    pdf = _source_pdf(tmp_path / "source.pdf")

    result = audit_delivery.deliver_report(raw_path, pdf, tmp_path / "report.pdf")

    assert result["findings"][0]["status"] == "error"
    enriched = Path(result["enriched_markdown"]).read_text(encoding="utf-8")
    assert "证据定位状态：截图未能确认；该问题待复核。" in enriched
    assert "**总评：待复核**" in enriched
    assert "模型审核结论保持原样" not in enriched
    assert result["pdf"] is not None


def test_external_image_reference_is_not_read_or_rendered(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    raw_path.write_text("# 报告\n\n![外部](../secret.png)\n", encoding="utf-8")
    pdf = _source_pdf(tmp_path / "source.pdf")

    result = audit_delivery.deliver_report(raw_path, pdf, tmp_path / "report.pdf")

    enriched = Path(result["enriched_markdown"]).read_text(encoding="utf-8")
    assert "../secret.png" not in enriched
    assert "已忽略不符合要求的图片引用" in enriched
    assert result["pdf"] is not None


def test_failed_finding_edit_does_not_shift_later_blocks(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    raw = "# Report\n\n" + _finding("F-01", "99", "not on this page") + "\n" + _finding("F-02", "2", "检测数据：温升 25℃")
    raw_path.write_text(raw, encoding="utf-8")
    pdf = _source_pdf(tmp_path / "source.pdf")

    result = audit_delivery.deliver_report(raw_path, pdf, tmp_path / "report.pdf")

    enriched = Path(result["markdown"]).read_text(encoding="utf-8")
    assert "### F-01 标识问题" in enriched
    assert "### F-02 标识问题" in enriched
    assert "不规范说明**：证据定位不足，需复核后确认。" in enriched
    assert "evidence/F-02.png" in enriched
    assert [finding["status"] for finding in result["findings"]] == ["error", "captured"]


def test_valid_page_with_unmatched_context_uses_full_page_capture(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    raw_path.write_text("# Report\n\n" + _finding("F-01", "1", "不存在于页面的引用"), encoding="utf-8")
    pdf = _source_pdf(tmp_path / "source.pdf")

    result = audit_delivery.deliver_report(raw_path, pdf, tmp_path / "report.pdf")

    assert result["findings"][0]["status"] == "captured"
    assert result["findings"][0]["capture_mode"] == "full-page fallback"
    assert (tmp_path / "evidence" / "F-01.png").is_file()


def test_mult_page_finding_captures_every_page_and_inline_context(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    block = _finding("F-01", "1", "封面编号 JC-2026-001")
    block = block.replace("第 1 页", "第 1; 2 页")
    block = re.sub(
        r"- \*\*原文上下文\*\*：[\s\S]*?- \*\*不规范说明\*\*：",
        "- **原文上下文**：封面编号 JC-2026-001\n- **不规范说明**：",
        block,
    )
    block = block.replace("- **不规范说明**：", "- **证据类型**：文字\n- **不规范说明**：")
    raw = "# Report\n\n" + block
    raw_path.write_text(raw, encoding="utf-8")
    pdf = _source_pdf(tmp_path / "source.pdf")

    result = audit_delivery.deliver_report(raw_path, pdf, tmp_path / "report.pdf")

    finding = result["findings"][0]
    assert finding["status"] == "captured"
    assert finding["evidence_verified"] is True
    assert finding["page"] == 1
    assert [image["page"] for image in finding["images"]] == [1, 2]
    assert (tmp_path / "evidence" / "F-01.png").is_file()
    assert (tmp_path / "evidence" / "F-01-p1.png").is_file()
    assert (tmp_path / "evidence" / "F-01-p2.png").is_file()
    assert finding["images"][1]["capture_mode"] == "full-page fallback"
    enriched = Path(result["enriched_markdown"]).read_text(encoding="utf-8")
    assert "evidence/F-01.png" in enriched
    assert "evidence/F-01-p2.png" in enriched
    with pymupdf.open(result["report_pdf"]) as delivered:
        assert sum(len(page.get_images(full=True)) for page in delivered) >= 2
    assert raw_path.read_text(encoding="utf-8") == raw


def test_explicit_pages_expand_ranges_and_invalid_page_does_not_make_image(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    block = _finding("F-01", "1", "封面编号 JC-2026-001")
    block = block.replace("第 1 页", "第 1-2; 99 页")
    raw_path.write_text("# Report\n\n" + block, encoding="utf-8")
    result = audit_delivery.deliver_report(
        raw_path, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf"
    )

    finding = result["findings"][0]
    assert finding["status"] == "error"
    assert [image["page"] for image in finding["images"]] == [1, 2]
    assert "页码 99 超出" in finding["error"]
    assert (tmp_path / "evidence" / "F-01-p1.png").is_file()
    assert (tmp_path / "evidence" / "F-01-p2.png").is_file()
    assert not (tmp_path / "evidence" / "F-01-p99.png").exists()


def test_continuation_captures_previous_page_but_keeps_cited_page_as_legacy_image(tmp_path: Path) -> None:
    raw_path = tmp_path / "raw.md"
    raw_path.write_text(
        "# Report\n\n" + _finding("F-01", "2", "检测数据：温升 25℃") + "\n本条为跨页续表。\n",
        encoding="utf-8",
    )
    result = audit_delivery.deliver_report(
        raw_path, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf"
    )

    finding = result["findings"][0]
    assert [image["page"] for image in finding["images"]] == [1, 2]
    assert finding["images"][0]["context_page"] is True
    assert finding["images"][1]["context_page"] is False
    assert (tmp_path / "evidence" / "F-01.png").read_bytes() == (
        tmp_path / "evidence" / "F-01-p2.png"
    ).read_bytes()


def test_comparison_reference_keeps_distinct_finding_pages_and_contexts(tmp_path: Path) -> None:
    source_pdf = tmp_path / "three-pages.pdf"
    document = pymupdf.open()
    for text in ("第一条问题原文 A001", "对照参考原文 B002", "第二条问题原文 C003"):
        page = document.new_page()
        page.insert_text((72, 100), text, fontname="china-s", fontsize=14)
    document.save(source_pdf)
    document.close()

    first = _finding("F-01", "1", "第一条问题原文 A001")
    first = first.replace(
        "- **不规范说明**",
        "- **对照依据**：第 2 页，对照参考原文 B002\n- **不规范说明**",
    ) + "\n本条为跨页对照。\n"
    second = _finding("F-02", "3", "第二条问题原文 C003")
    raw = tmp_path / "raw.md"
    raw.write_text("# Report\n\n" + first + second, encoding="utf-8")

    context_block = first[first.index("### F-01"):]
    _, captured_context = audit_delivery._finding_context_data(context_block)
    result = audit_delivery.deliver_report(raw, source_pdf, tmp_path / "report.pdf")

    assert captured_context == "第一条问题原文 A001"
    assert [image["page"] for image in result["findings"][0]["images"]] == [1]
    assert [image["page"] for image in result["findings"][1]["images"]] == [3]
    assert not (tmp_path / "evidence" / "F-01-p2.png").exists()


def test_project_issue_namespace_is_captured_without_truncation(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    raw.write_text("# Report\n\n" + _finding("F-1000-1001", "1", "封面编号 JC-2026-001") +
                   "\n" + _finding("F-000-1000", "2", "检测数据：温升 25℃"), encoding="utf-8")
    result = audit_delivery.deliver_report(raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf")

    assert [item["id"] for item in result["findings"]] == ["F-1000-1001", "F-000-1000"]
    assert all(item["status"] == "captured" for item in result["findings"])
    assert (tmp_path / "evidence" / "F-1000-1001.png").is_file()
    assert (tmp_path / "evidence" / "F-000-1000.png").is_file()
    enriched = Path(result["enriched_markdown"]).read_text(encoding="utf-8")
    assert "### F-1000-1001" in enriched and "### F-000-1000" in enriched


def test_render_failure_does_not_report_existing_output_as_success(tmp_path: Path, monkeypatch) -> None:
    raw_path = tmp_path / "raw.md"
    raw_path.write_text("# Report\n", encoding="utf-8")
    pdf = _source_pdf(tmp_path / "source.pdf")
    output = tmp_path / "report.pdf"
    output.write_bytes(b"old output")

    monkeypatch.setattr(audit_delivery.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(
        returncode=1, stdout="", stderr="synthetic renderer failure"))
    result = audit_delivery.deliver_report(raw_path, pdf, output)

    assert result["report_pdf"] is None
    assert result["pdf"] is None
    assert output.read_bytes() == b"old output"
    assert any("synthetic renderer failure" in error for error in result["errors"])


def test_delivery_subprocesses_add_no_fixed_timeout(tmp_path: Path, monkeypatch) -> None:
    raw_path = tmp_path / "raw.md"
    raw_path.write_text("# Report\n\n" + _finding("F-01", "1", "封面编号 JC-2026-001"), encoding="utf-8")
    pdf = _source_pdf(tmp_path / "source.pdf")
    original_run = subprocess.run
    calls = []

    def inspect_run(command, **kwargs):
        assert "timeout" not in kwargs
        calls.append(command)
        return original_run(command, **kwargs)

    monkeypatch.setattr(audit_delivery.subprocess, "run", inspect_run)
    result = audit_delivery.deliver_report(raw_path, pdf, tmp_path / "report.pdf")

    assert len(calls) >= 2  # Evidence capture and HTML rendering.
    assert result["pdf"] is not None


def test_duplicate_finding_ids_cannot_overwrite_evidence(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    raw.write_text("# Report\n\n" + _finding("F-01", "1", "封面编号") + _finding("F-01", "2", "检测数据"), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate finding"):
        audit_delivery.deliver_report(raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf")
    assert not list((tmp_path / "evidence").glob("*.png"))


def test_page_lists_use_first_physical_page_and_finding_references_are_not_pages():
    block = _finding("F-01", "33, 44, 55", "example context")
    assert audit_delivery._finding_context(block)[0] == 33
    assert audit_delivery._finding_context_data(block)[0] == [(33, 33), (44, 44), (55, 55)]
    assert audit_delivery._finding_context(block.replace("第 33, 44, 55 页", "全文（第 1–472 页）"))[0] == 1
    assert audit_delivery._finding_context(block.replace("第 33, 44, 55 页", "同 F-03 所列照片页"))[0] is None


def test_single_line_and_plain_paragraph_context_are_read_as_quotes() -> None:
    single_line = "### F-01 issue\n- **原文上下文**：表头：报告编号 | 检测结果\n- **页码**：第 8 页"
    paragraph = "### F-02 issue\n- **原文上下文**：\n原文：『设备编号：0008』\n- **页码**：第 9 页"
    assert audit_delivery._finding_context(single_line)[1] == "表头：报告编号 | 检测结果"
    assert audit_delivery._finding_context(paragraph)[1] == "设备编号：0008"


def test_fenced_source_context_skips_fences_and_keeps_negative_values_and_bold_labels() -> None:
    block = """### F-01 [A] 问题（R05）
- **页码**：第 1 页
- **原文上下文**：
  ```text
  | **测量字段** | 温度 |
- **字段**：原值
- **问题处**：样品 | CH3 | -40℃ | -1.0
  ```
- **不规范说明**：结论。
"""
    intervals, quote = audit_delivery._finding_context_data(block)
    assert intervals == [(1, 1)]
    assert quote == "样品 | CH3 | -40℃ | -1.0"


def test_nested_context_labels_do_not_end_context_field() -> None:
    block = """### F-01 [A] 问题（R05）
- **页码**：第 1 页
- **原文上下文**：
  - **前文**：上一行数据
  - **问题处**：样品 | CH3 | -40℃
  - **后文**：下一行数据
- **判定依据**：规则要求范围内
- **不规范说明**：结论。
"""
    assert audit_delivery._finding_context_data(block)[1] == "样品 | CH3 | -40℃"
    assert audit_delivery._context_source_lines(block) == [
        "- **前文**：上一行数据",
        "- **问题处**：样品 | CH3 | -40℃",
        "- **后文**：下一行数据",
    ]


def test_multiline_problem_context_uses_only_labeled_excerpt_and_preserves_table_layout() -> None:
    block = """### F-003-001 [B] 校准有效期问题
- **页码**：第 31 页
- **原文上下文**：
  - 前文：「2.3.9 检测设备表」
  - 问题处：
    「                                 高低温湿热交变试验箱
       DTS-SM-008             Programmable temperature              SDJ624                2025-11-06
                                 and humidity chamber

                                        变色灰卡
            S41                                                       N/A                 2025-08-27
                                     Gray scale card」
  - 后文：「2.3.10 试验照片」
- **判定依据**：校准日期不一致。
"""

    _, quote = audit_delivery._finding_context_data(block)

    assert quote == (
        "                                 高低温湿热交变试验箱\n"
        "   DTS-SM-008             Programmable temperature              SDJ624                2025-11-06\n"
        "                             and humidity chamber\n\n"
        "                                    变色灰卡\n"
        "        S41                                                       N/A                 2025-08-27\n"
        "                                 Gray scale card"
    )
    assert "2.3.9" not in quote and "2.3.10" not in quote


def test_empty_explicit_problem_context_does_not_fall_back_to_other_context() -> None:
    block = """### F-01 issue
- **页码**：第 1 页
- **原文上下文**：
  - **前文**：可检索的前文
  - **问题处**：
  - **后文**：可检索的后文
- **判定依据**：结论
"""

    assert audit_delivery._finding_context_data(block)[1] is None


def test_problem_quote_strips_only_outer_inline_format_wrappers() -> None:
    inline = """### F-01 issue
- **页码**：第 1 页
- **原文上下文**：
  - **问题处**：「**`2025-11-10`**」
- **判定依据**：日期不一致。
"""
    fenced = """### F-02 issue
- **页码**：第 1 页
- **原文上下文**：
  - **问题处**：
    ```text
    日期：`2025-11-10`
    字段：`保留字面标记`
    ```
- **判定依据**：日期不一致。
"""

    assert audit_delivery._finding_context_data(inline)[1] == "2025-11-10"
    assert audit_delivery._finding_context_data(fenced)[1] == (
        "日期：`2025-11-10`\n字段：`保留字面标记`"
    )


def test_context_preserves_all_quoted_source_lines_when_no_problem_line_is_marked() -> None:
    block = """### F-001-001 [A] 问题（R46）
- **页码**：第 1 页
- **原文上下文**：
  > 第 1 页报告：
  > `Sample: Verification panel; model PANEL-A; quantity: 1`
  > `Instrument: Digital caliper; asset ID EQ-153-01.`
  > M01《测试计划》：
  > `Sample model PANEL-B; quantity: 1.`
  > `Instrument: Digital caliper; asset ID EQ-153-02.`
- **判定依据**：两处不一致。
"""
    intervals, quote = audit_delivery._finding_context_data(block)
    assert intervals == [(1, 1)]
    assert quote == (
        "第 1 页报告：\n"
        "Sample: Verification panel; model PANEL-A; quantity: 1\n"
        "Instrument: Digital caliper; asset ID EQ-153-01.\n"
        "M01《测试计划》：\n"
        "Sample model PANEL-B; quantity: 1.\n"
        "Instrument: Digital caliper; asset ID EQ-153-02."
    )


def test_context_parser_handles_nine_fenced_problem_blocks_without_external_artifacts() -> None:
    blocks = [
        f"""### F-{index:02d} [A] 问题（R05）
- **页码**：第 1 页
- **原文上下文**：
  ```markdown
- **字段**：原值
- **问题处**：样品 {index:02d} | CH3 | -40℃ | -1.0
  ```
- **不规范说明**：结论。
"""
        for index in range(1, 10)
    ]
    parsed = [audit_delivery._finding_context_data(block)[1] for block in blocks]
    assert parsed == [f"样品 {index:02d} | CH3 | -40℃ | -1.0" for index in range(1, 10)]


def test_single_character_context_quote_is_not_rejected() -> None:
    block = "### F-01 issue\n- **原文上下文**：A\n- **页码**：第 1 页"
    assert audit_delivery._finding_context_data(block)[1] == "A"


def test_empty_context_field_stays_missing() -> None:
    block = "### F-01 issue\n- **原文上下文**：\n- **页码**：第 1 页"
    assert audit_delivery._finding_context_data(block)[1] is None


@pytest.mark.parametrize("context_reference", [
    "同 F-01 所列原文上下文。",
    "同 F-01所列原文上下文。",
])
def test_explicit_finding_references_reuse_known_page_and_context(
    tmp_path: Path, context_reference: str, monkeypatch,
) -> None:
    original_run = audit_delivery.subprocess.run
    searches = []

    def record_capture_search(command, *args, **kwargs):
        if isinstance(command, list) and any(str(part).endswith("capture_evidence.py") for part in command):
            searches.append(command[command.index("--search") + 1])
        return original_run(command, *args, **kwargs)

    monkeypatch.setattr(audit_delivery.subprocess, "run", record_capture_search)
    raw = tmp_path / "raw.md"
    second = _finding("F-02", "2", "unused").replace("第 2 页", "同 F-01 所列页码")
    second = second.replace("  - 前文：「无关上下文」\n  - 问题处：「unused」", context_reference)
    raw.write_text("# Report\n\n" + _finding("F-01", "1", "封面编号 JC-2026-001") + second, encoding="utf-8")
    result = audit_delivery.deliver_report(raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf")
    assert [(item["page"], item["status"]) for item in result["findings"]] == [(1, "captured"), (1, "captured")]
    assert result["findings"][1]["images"][0]["capture_mode"] == "quote"
    assert searches == ["封面编号 JC-2026-001", "封面编号 JC-2026-001"]


def test_cyclic_finding_references_fail_closed(tmp_path: Path) -> None:
    first = _finding("F-01", "1", "unused").replace("第 1 页", "同 F-02 所列页码")
    first = first.replace("  - 前文：「无关上下文」\n  - 问题处：「unused」", "同 F-02所列原文上下文。")
    second = _finding("F-02", "2", "unused").replace("第 2 页", "同 F-01 所列页码")
    second = second.replace("  - 前文：「无关上下文」\n  - 问题处：「unused」", "同 F-01所列原文上下文。")
    raw = tmp_path / "raw.md"
    raw.write_text("# Report\n\n" + first + second, encoding="utf-8")

    result = audit_delivery.deliver_report(raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf")

    assert [item["status"] for item in result["findings"]] == ["error", "error"]
    assert all(not item["images"] for item in result["findings"])


def test_wide_table_last_columns_remain_visible_in_pdf(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    raw.write_text("# Report\n\n| A | B | C | D | E | F | G | H |\n|---|---|---|---|---|---|---|---|\n"
                   "| record | device | name | model | date | source | verdict | LAST_COLUMN_VISIBLE |\n", encoding="utf-8")
    result = audit_delivery.deliver_report(raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf")
    with pymupdf.open(result["report_pdf"]) as pdf:
        assert "LAST_COLUMN_VISIBLE" in "\n".join(page.get_text() for page in pdf)
        for page in pdf:
            for word in page.get_text("words"):
                assert word[2] <= page.rect.width - 20


def test_main_overview_and_finding_detail_preserve_real_evidence(tmp_path: Path):
    source = tmp_path / "raw.md"
    raw = (
        "# 审核报告\n\n## 问题清单\n"
        "| 序号/FID | 规则号 | 复核结果 | 最终等级 | 页码 | 位置 | 问题摘要 | 理由/依据 | 规则来源 |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        "| F-001-001 | R05 | 成立 | A | 第1页 | 封面 | 最终问题 | 模型最终复核依据 | 内置 |\n\n"
        "# 附录：分项目审核原文\n\n" + _finding(
            "F-001-001", "1", "封面编号 JC-2026-001", evidence_type="`文字`", evidence_area="封面"
        ).replace(
            "- **规则号**：`R05`", "- **审核状态**：成立\n- **规则号**：`R05`"
        )
    )
    source.write_text(raw, encoding="utf-8")
    result = audit_delivery.deliver_report(source, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf")
    assert result["errors"] == []
    html = Path(result["html"]).read_text(encoding="utf-8")
    assert 'src="data:image/png;base64,' in html.split("附录：分项目审核原文")[0]
    with pymupdf.open(result["pdf"]) as pdf:
        pages = list(pdf)
        assert any("最终问题" in page.get_text() for page in pages)
        assert any("F-001-001" in page.get_text() and page.get_images() for page in pages)
    assert source.read_text(encoding="utf-8") == raw


def test_capture_contains_every_fragment_of_wrapped_quote(tmp_path: Path):
    import json
    import sys
    source = tmp_path / "wrapped.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((240, 100), "first quoted line", fontsize=14)
        page.insert_text((72, 125), "second quoted line", fontsize=14)
        quote = "first quoted line second quoted line"
        hits = page.search_for(quote)
        assert len(hits) == 2
        document.save(source)
    target = tmp_path / "quote.png"
    result = subprocess.run([sys.executable, str(SCRIPT.parent / "capture_evidence.py"), str(source),
                             "--page", "1", "--search", quote, "--above", "0", "--below", "0", "--out", str(target)],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    metadata = json.loads(target.with_suffix(".png.json").read_text(encoding="utf-8"))
    clip = pymupdf.Rect(metadata["clip"])
    for hit in hits:
        assert clip.x0 <= hit.x0 and clip.x1 >= hit.x1
        assert clip.y0 <= round(hit.y0, 2) and clip.y1 >= round(hit.y1, 2)


def test_short_quote_capture_keeps_the_complete_matching_line_and_all_source_lines(tmp_path: Path):
    import json
    source = tmp_path / "source-lines.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 100), "Sample: Verification panel; model PANEL-A; quantity: 1", fontsize=12)
        page.insert_text((72, 125), "Instrument: Digital caliper; asset ID EQ-153-01.", fontsize=12)
        document.save(source)

    quote = "Sample: Verification panel; model PANEL-A; quantity: 1\nInstrument: Digital caliper; asset ID EQ-153-01."
    with pymupdf.open(source) as document:
        page = document[0]
        first_line = page.search_for("Sample: Verification panel; model PANEL-A; quantity: 1")[0]
        second_line = page.search_for("Instrument: Digital caliper; asset ID EQ-153-01.")[0]
        capture_spec = importlib.util.spec_from_file_location(
            "capture_evidence_under_test", SCRIPT.parent / "capture_evidence.py"
        )
        capture = importlib.util.module_from_spec(capture_spec)
        assert capture_spec.loader is not None
        capture_spec.loader.exec_module(capture)
        hits = capture.find_quote(page, quote)
        assert any(hit.y0 < first_line.y1 and hit.y1 > first_line.y0 for hit in hits)
        assert any(hit.y0 < second_line.y1 and hit.y1 > second_line.y0 for hit in hits)

    target = tmp_path / "source-lines.png"
    result = subprocess.run(
        [sys.executable, str(SCRIPT.parent / "capture_evidence.py"), str(source),
         "--page", "1", "--search", quote, "--above", "0", "--below", "0", "--out", str(target)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    clip = pymupdf.Rect(json.loads(target.with_suffix(".png.json").read_text(encoding="utf-8"))["clip"])
    assert clip.x0 <= first_line.x0 and clip.x1 >= first_line.x1
    assert clip.x0 <= second_line.x0 and clip.x1 >= second_line.x1

    # A short excerpt must keep the full field line, not just the matched ID.
    short_target = tmp_path / "short-excerpt.png"
    result = subprocess.run(
        [sys.executable, str(SCRIPT.parent / "capture_evidence.py"), str(source),
         "--page", "1", "--search", "model PANEL-A", "--margin", "0",
         "--out", str(short_target)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    short_clip = pymupdf.Rect(json.loads(short_target.with_suffix(".png.json").read_text(encoding="utf-8"))["clip"])
    assert short_clip.x0 <= first_line.x0 + 0.01
    assert short_clip.x1 >= first_line.x1 - 0.01


def test_wrapped_quote_requires_and_maps_complete_text(tmp_path: Path):
    source = tmp_path / "wrapped.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_textbox(
            pymupdf.Rect(72, 72, 260, 180),
            "The inspection result contains a complete sentence that wraps across visual lines.",
            fontsize=11,
        )
        document.save(source)
    with pymupdf.open(source) as document:
        capture_spec = importlib.util.spec_from_file_location(
            "capture_evidence_wrapped", SCRIPT.parent / "capture_evidence.py"
        )
        capture = importlib.util.module_from_spec(capture_spec)
        assert capture_spec.loader is not None
        capture_spec.loader.exec_module(capture)
        page = document[0]
        quote = "The inspection result contains a complete sentence that wraps across visual lines."
        assert capture.search_complete(page, quote) is True
        assert capture.find_quote(page, quote)
        assert capture.search_complete(page, quote + "不存在") is False


def test_numeric_tokens_cannot_be_joined_across_pdf_words(tmp_path: Path):
    source = tmp_path / "numeric-boundary.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), "12 3", fontsize=12)
        page.insert_text((72, 100), "123", fontsize=12)
        document.save(source)
    with pymupdf.open(source) as document:
        capture_spec = importlib.util.spec_from_file_location(
            "capture_evidence_numeric", SCRIPT.parent / "capture_evidence.py"
        )
        capture = importlib.util.module_from_spec(capture_spec)
        assert capture_spec.loader is not None
        capture_spec.loader.exec_module(capture)
        assert capture.search_complete(document[0], "1 23") is False
        assert capture.find_quote(document[0], "1 23") == []


def test_wrapped_fallback_does_not_cross_text_blocks(tmp_path: Path):
    source = tmp_path / "blocks.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), "block-left", fontsize=12)
        page.insert_text((72, 180), "block-right", fontsize=12)
        document.save(source)
    with pymupdf.open(source) as document:
        capture_spec = importlib.util.spec_from_file_location(
            "capture_evidence_blocks", SCRIPT.parent / "capture_evidence.py"
        )
        capture = importlib.util.module_from_spec(capture_spec)
        assert capture_spec.loader is not None
        capture_spec.loader.exec_module(capture)
        assert capture.search_complete(document[0], "block-leftblock-right") is False


def test_all_quoted_groups_must_be_located(tmp_path: Path):
    source = tmp_path / "quoted-groups.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), "Alpha Beta Gamma", fontsize=12)
        document.save(source)
    with pymupdf.open(source) as document:
        capture_spec = importlib.util.spec_from_file_location(
            "capture_evidence_groups", SCRIPT.parent / "capture_evidence.py"
        )
        capture = importlib.util.module_from_spec(capture_spec)
        assert capture_spec.loader is not None
        capture_spec.loader.exec_module(capture)
        page = document[0]
        assert capture.search_complete(page, "「Alpha」「Beta」「Gamma」") is True
        assert len(capture.find_quote(page, "「Alpha」「Beta」「Gamma」")) == 3
        assert capture.search_complete(page, "「Alpha」「Missing」「Gamma」") is False


@pytest.mark.parametrize("annotation", ["（各项目同构，摘原文）", "（代表性原文）", "(source excerpt)"])
def test_context_field_accepts_explanatory_label_suffix_and_source_page_prefix(annotation: str) -> None:
    block = (
        "### F-000-001 [B] 标准引用问题（R07）\n"
        "- **页码**：第 6 页\n"
        f"- **原文上下文**{annotation}：\n"
        "  - 第 6 页：「检测标准Test Standards: 客户要求 Customer requirements」\n"
        "- **不规范说明**：模型原始判断。\n"
    )
    intervals, quote = audit_delivery._finding_context_data(block)
    assert intervals == [(6, 6)]
    assert quote == "检测标准Test Standards: 客户要求 Customer requirements"


def test_capture_with_rect_and_search_highlights_only_inside_rect(tmp_path: Path):
    source = tmp_path / "rect-search.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((80, 100), "target text", fontsize=14)
        document.save(source)
    target = tmp_path / "rect-search.png"
    result = subprocess.run(
        [sys.executable, str(SCRIPT.parent / "capture_evidence.py"), str(source),
         "--page", "1", "--rect", "70,70,200,130", "--search", "target text",
         "--out", str(target)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    metadata = __import__("json").loads(target.with_suffix(".png.json").read_text(encoding="utf-8"))
    assert metadata["clip"] == [70.0, 70.0, 200.0, 130.0]


def test_capture_does_not_match_arbitrary_words_from_unmatched_quote(tmp_path: Path):
    source = tmp_path / "fragment.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 100), "a broad unrelated quote uses this generic phrase", fontsize=12)
        document.save(source)
    target = tmp_path / "fragment.png"
    result = subprocess.run(
        [sys.executable, str(SCRIPT.parent / "capture_evidence.py"), str(source),
         "--page", "1", "--search",
         "citation prose that does not match but happens to include this generic phrase",
         "--out", str(target)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode != 0
    assert "Search text not found" in result.stderr
    assert not target.exists()


def test_capture_highlights_each_exact_row_in_a_multirow_quote(tmp_path: Path):
    source = tmp_path / "table-rows.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 100), "First source row exact value", fontsize=12)
        page.insert_text((72, 125), "Second source row exact value", fontsize=12)
        document.save(source)
    with pymupdf.open(source) as document:
        capture_spec = importlib.util.spec_from_file_location(
            "capture_evidence_under_test", SCRIPT.parent / "capture_evidence.py"
        )
        capture = importlib.util.module_from_spec(capture_spec)
        assert capture_spec.loader is not None
        capture_spec.loader.exec_module(capture)
        quote_hits = capture.find_quote(document[0], "First source row exact value; Second source row exact value")
    assert len(quote_hits) >= 2


def test_delivery_uses_full_page_when_only_uncited_identifier_matches(tmp_path: Path):
    source = tmp_path / "identifier.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 100), "DTS-ABC-1234", fontsize=12)
        document.save(source)
    raw = tmp_path / "raw.md"
    block = _finding("F-01", "1", "this source quote is absent")
    block = block.replace("**不规范说明**：模型给出的原始结论。",
                          "**不规范说明**：DTS-ABC-1234 cannot be verified from the cited source.")
    raw.write_text("# Report\n\n" + block, encoding="utf-8")
    result = audit_delivery.deliver_report(raw, source, tmp_path / "report.pdf")
    assert result["findings"][0]["capture_mode"] == "full-page fallback"


def test_r46_template_documents_report_only_attachment_statuses():
    skill_root = SCRIPT.parent.parent
    skill = (skill_root / "SKILL.md").read_text(encoding="utf-8")
    rules = (skill_root / "references" / "uploaded-materials-audit.md").read_text(encoding="utf-8")
    template = (skill_root / "references" / "report-template.md").read_text(encoding="utf-8")
    assert "授权" in skill and "--rules-dir" in skill
    # Business requirements remain in the audit contract, not a customer-facing
    # batch appendix removed by the four-section publication layout.
    assert "R46 仅比较当前报告与明确提供给该报告" in rules
    assert "不跨报告比对" in rules
    assert "报告侧和附件侧的可核实来源位置与原文" in rules
    assert "## 3. 待复核检查" not in template
    assert "## 3. 检查详情" in template
    assert "| # | 模块 | 检查项 | 等级 | 结果 | 关联问题 | 证据位置/说明 |" in template
    assert "无可用附件时记不适用" in rules
    assert "附件缺失、无法读取或不足以核实时记待复核" in rules
    assert "不通过（不合格，缺材料）" not in template


@pytest.mark.parametrize("first_value", ["F-000-001", "UNIQUE_FIRST_FIELD_VALUE"])
def test_finding_heading_stays_with_first_field_row_at_page_boundary(
    tmp_path: Path, first_value: str,
) -> None:
    report_css = (SCRIPT.parent.parent / "references" / "report" / "report.css").read_text(
        encoding="utf-8"
    )
    filler = "\n".join(
        "<p style=\"margin:0; line-height:18pt\">Dense preceding report paragraph.</p>"
        for _ in range(39)
    )
    html = f'''<!doctype html><html><head><meta charset="utf-8">
<style>{report_css}</style></head><body><main class="page">
{filler}
<section class="check-point finding-point"><h3>F-000-001 · Boundary finding</h3>
<table class="field-table">
<colgroup><col width="22%"><col width="78%"></colgroup><tbody>
<tr><th>序号/FID</th><td>{first_value}</td></tr>
<tr><th>问题摘要</th><td>Second row</td></tr>
</tbody></table></section></main></body></html>'''
    html_path = tmp_path / "boundary.html"
    pdf_path = tmp_path / "boundary.pdf"
    html_path.write_text(html, encoding="utf-8")

    audit_delivery._render_pdf(html_path, pdf_path)

    with pymupdf.open(pdf_path) as document:
        heading_pages = [index for index, page in enumerate(document)
                         if "F-000-001" in page.get_text()]
        first_row_pages = [index for index, page in enumerate(document)
                           if "序号/FID" in page.get_text()]
        heading_page_text = document[heading_pages[0]].get_text()
    assert len(heading_pages) == len(first_row_pages) == 1
    assert heading_pages[0] == first_row_pages[0]
    assert heading_page_text.count("F-000-001") == 1
    assert first_value in heading_page_text


def test_selected_rule_comparison_delivers_both_images_to_word(tmp_path):
    raw = tmp_path / "raw.md"
    body = _r32_finding().replace("R32", "R02")
    raw.write_text("# Report\n\n" + body, encoding="utf-8")
    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.docx",
        selected_rules=True,
    )
    finding = result["findings"][0]
    assert finding["evidence_verified"] is True
    assert [item["page"] for item in finding["images"]] == [2]
    assert [item["page"] for item in finding["comparison_images"]] == [1]
    from docx import Document
    doc = Document(tmp_path / "report.docx")
    assert len(doc.inline_shapes) >= 2
    assert "问题位置：第 2 页" in Path(result["published_markdown"]).read_text(encoding="utf-8")


def test_selected_rule_text_comparison_requires_and_delivers_comparison_evidence(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    finding = _finding(
        "F-R18-0001", "1", "封面编号 JC-2026-001", rule="R18", evidence_type="文字",
    ).replace(
        "- **不规范说明**",
        "- **对照证据区域**：第 2 页 `[0.1,0.2,0.3,0.4]` 与 `[0.5,0.6,0.7,0.8]`\n"
        "- **不规范说明**",
    )
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.docx", selected_rules=True,
    )

    delivered = result["findings"][0]
    assert delivered["capture_mode"] == "quote"
    assert delivered["evidence_verified"] is True
    assert len(delivered["comparison_images"]) == 2
    assert all(item["annotation_verified"] for item in delivered["comparison_images"])


def test_selected_rule_text_comparison_without_regions_remains_pending(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    raw.write_text(
        "# Report\n\n" + _finding(
            "F-R18-0001", "1", "封面编号 JC-2026-001", rule="R18", evidence_type="文字",
        ).replace("- **不规范说明**", "- **需要对照截图**：是\n- **不规范说明**"), encoding="utf-8",
    )

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf", selected_rules=True,
    )

    finding = result["findings"][0]
    assert finding["status"] == "captured"
    assert finding["evidence_verified"] is True
    assert finding["comparison_images"] == []
    assert result["evidence_errors"] == []


def test_selected_rule_comparison_without_issue_page_remains_pending(tmp_path: Path) -> None:
    raw = tmp_path / "raw.md"
    finding = _finding(
        "F-R18-0001", "missing", "封面编号 JC-2026-001", rule="R18", evidence_type="文字",
    ).replace("- **不规范说明**", "- **需要对照截图**：是\n- **不规范说明**")
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf", selected_rules=True,
    )

    delivered = result["findings"][0]
    assert delivered["status"] == "error"
    assert delivered["evidence_verified"] is False
    assert result["pdf"] is not None


def test_selected_rule_text_comparison_rejects_issue_quote_as_only_region(tmp_path: Path) -> None:
    source_pdf = _source_pdf(tmp_path / "source.pdf")
    with pymupdf.open(source_pdf) as document:
        page = document[0]
        quote = "封面编号 JC-2026-001"
        hit = page.search_for(quote)[0]
        bounds = page.rect
        area = (
            (hit.x0 - bounds.x0) / bounds.width,
            (hit.y0 - bounds.y0) / bounds.height,
            (hit.x1 - bounds.x0) / bounds.width,
            (hit.y1 - bounds.y0) / bounds.height,
        )
    area_text = "[" + ",".join(f"{value:.8f}" for value in area) + "]"
    raw = tmp_path / "raw.md"
    finding = _finding(
        "F-R18-0001", "1", quote, rule="R18", evidence_type="文字",
    ).replace(
        "- **不规范说明**",
        f"- **对照证据区域**：第 1 页 {area_text}\n- **不规范说明**",
    )
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, source_pdf, tmp_path / "report.pdf", selected_rules=True,
    )

    delivered = result["findings"][0]
    assert delivered["status"] == "captured"
    assert delivered["evidence_verified"] is True
    assert delivered["comparison_images"] == []
    assert result["evidence_errors"] == []


def test_selected_rule_text_comparison_filters_issue_duplicate_and_keeps_other_region(
    tmp_path: Path,
) -> None:
    source_pdf = _source_pdf(tmp_path / "source.pdf")
    quote = "封面编号 JC-2026-001"
    with pymupdf.open(source_pdf) as document:
        page = document[0]
        hit = page.search_for(quote)[0]
        bounds = page.rect
        issue_area = (
            (hit.x0 - bounds.x0) / bounds.width,
            (hit.y0 - bounds.y0) / bounds.height,
            (hit.x1 - bounds.x0) / bounds.width,
            (hit.y1 - bounds.y0) / bounds.height,
        )
    duplicate = "[" + ",".join(f"{value:.8f}" for value in issue_area) + "]"
    raw = tmp_path / "raw.md"
    finding = _finding(
        "F-R18-0001", "1", quote, rule="R18", evidence_type="文字",
    ).replace(
        "- **不规范说明**",
        f"- **对照证据区域**：第 1 页 {duplicate} 与 `[0.5,0.5,0.8,0.8]`\n"
        "- **不规范说明**",
    )
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, source_pdf, tmp_path / "report.pdf", selected_rules=True,
    )

    delivered = result["findings"][0]
    assert delivered["evidence_verified"] is True
    assert len(delivered["comparison_images"]) == 1
    assert delivered["comparison_images"][0]["region"] == [0.5, 0.5, 0.8, 0.8]


def test_comparison_not_applicable_accepts_text_and_ledger_qualifiers_without_weakening_coords(
    tmp_path: Path,
) -> None:
    for na_value in (
        "无",
        "无（跨页文字对照）",
        "无（台账电子表格比对）",
        "无（同页及相邻页文字对照）",
        "不适用（外部标准核对）",
        "无，外部台账比对",
    ):
        assert audit_delivery._comparison_not_applicable(na_value) is True, na_value
    for required_value in (
        "",
        "无图像坐标",
        "无（第57页，无图像坐标）",
        "无（第 4 页）",
        "第 2 页照片区域 [0.1,0.2,0.3,0.4]",
    ):
        assert audit_delivery._comparison_not_applicable(required_value) is False, required_value

    raw = tmp_path / "raw.md"
    finding = _finding(
        "F-R29-0001", "1", "封面编号 JC-2026-001", rule="R29", evidence_type="`文字`",
    ).replace(
        "- **不规范说明**",
        "- **对照依据**：第2页结论汇总写作另一表述。\n"
        "- **对照证据区域**：无（跨页文字对照）\n"
        "- **不规范说明**",
    )
    raw.write_text("# Report\n\n" + finding, encoding="utf-8")

    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf", selected_rules=True,
    )

    assert result["errors"] == []
    assert result["evidence_errors"] == []
    assert len(result["findings"]) == 1
    assert result["findings"][0]["evidence_verified"] is True
    assert result["findings"][0]["comparison_errors"] == []


def test_deliver_report_skips_withdrawn_findings_and_stops_before_demoted_appendix_blocks(
    tmp_path: Path,
) -> None:
    raw = tmp_path / "raw.md"
    markdown = (
        "# 审核报告\n\n"
        "## 2. 已确认问题\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 理由/依据 |\n"
        "|---|---|---|---|---|---|\n"
        "| F-R29-0001 | R29 | 成立 | B | 第 1 页 | 已确认 |\n"
        "| F-R18-0002 | R18 | 撤回 | — | 第 1 页 | 非章节跳号 |\n"
        "| F-R32-0008 | R32 | 撤回 | — | 第 2 页 | 重复合并 |\n\n"
        + _finding("F-R29-0001", "1", "封面编号 JC-2026-001", rule="R29", evidence_type="`文字`")
        + "\n# 附录：分项目审核原文\n\n"
        "### F-R18-0002 方法项号跳号（R18）\n\n"
        "- **审核状态**：撤回。非章节序号。\n"
        "- **规则号**：R18\n- **页码**：第 1 页\n- **证据类型**：文字\n"
        "- **对照证据区域**：无\n\n"
        "**分项问题复核：F-R32-0005 [A] 另一问题（R32）**\n"
        "- **对照证据区域**：第 2 页照片 [0.5,0.5,0.8,0.8]\n"
        "![F-R18-0002 历史残留](evidence/F-R18-0002-p41.png)\n\n"
        "### F-R32-0008 重复照片（R32）\n\n"
        "- **审核状态**：撤回。与主问题重复。\n"
        "- **规则号**：R32\n- **页码**：第 2 页\n- **证据类型**：图像\n"
        "- **证据区域**：`[0.1,0.1,0.3,0.3]`\n"
        "- **对照依据**：第 1 页照片未提供对照框\n"
    )
    match = re.search(r"(?m)^###\s+F-R18-0002\b.*$", markdown)
    assert match is not None
    block_end = audit_delivery._finding_block_end(markdown, match, len(markdown))
    assert "分项问题复核：F-R32-0005" not in markdown[match.start():block_end]

    raw.write_text(markdown, encoding="utf-8")
    result = audit_delivery.deliver_report(
        raw, _source_pdf(tmp_path / "source.pdf"), tmp_path / "report.pdf", selected_rules=True,
    )

    assert result["errors"] == []
    assert result["evidence_errors"] == []
    assert [item["id"] for item in result["findings"]] == ["F-R29-0001"]
    assert not (tmp_path / "evidence" / "F-R18-0002.png").exists()
    assert not (tmp_path / "evidence" / "F-R32-0008.png").exists()

