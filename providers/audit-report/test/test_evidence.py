# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Evidence screenshots: page rendering and embedding in the report Markdown."""

from __future__ import annotations

import sys
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "skills" / "audit-report" / "scripts"))

import batch_audit  # noqa: E402
import evidence  # noqa: E402
import capture_evidence  # noqa: E402


def _pdf(path: Path, text: str) -> Path:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 120), text, fontname="china-s", fontsize=14)
    document.save(str(path))
    document.close()
    return path


def _capture(monkeypatch, pdf: Path, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["capture_evidence.py", str(pdf), *args])
    capture_evidence.main()


def _finding(quote: str = "签发日期：", page: str = "1") -> batch_audit.RuleResult:
    rule = batch_audit.Rule("R02", "三方签章", "A", "", module_name="文件合规", pack="builtin")
    verdict = batch_audit.Verdict("R02", "FAIL", "A", page=page, quote=quote, problem="签署不齐全", suggestion="补齐签名")
    return batch_audit.RuleResult(rule, "FAIL", "A", [verdict])


def test_evidence_is_rendered_and_embedded(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "report.pdf", "签发日期：2026-11-24")

    images = evidence.render_evidence(
        {"extension": ".pdf", "file_path": str(pdf)}, tmp_path, [_finding()],
    )

    assert images == {"R02": "evidence/F-01_R02.png"}
    assert (tmp_path / "evidence" / "F-01_R02.png").stat().st_size > 0
    markdown = batch_audit.build_markdown(
        document={"file_name": "report.pdf", "extension": ".pdf", "size": 1024, "pages": 1},
        results=[_finding()],
        manifest={"page_count": 1, "has_text_layer": True, "pages": []},
        started_at=batch_audit.datetime.now().astimezone(),
        finished_at=batch_audit.datetime.now().astimezone(),
        evidence=images,
    )
    assert "![F-01 证据：第 1 页" in markdown
    assert "evidence/F-01_R02.png" in markdown
    assert "未提供可渲染的页面图片" not in markdown


def test_missing_quote_falls_back_to_full_page(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "report.pdf", "普通页面内容")

    images = evidence.render_evidence(
        {"extension": ".pdf", "file_path": str(pdf)}, tmp_path, [_finding(quote="不存在的文字")],
    )

    assert images == {"R02": "evidence/F-01_R02.png"}
    meta = (tmp_path / "evidence" / "F-01_R02.png.json").read_text(encoding="utf-8")
    assert '"search": ""' in meta


def test_evidence_renders_all_findings_beyond_old_cap(tmp_path: Path) -> None:
    source = pymupdf.open()
    findings = []
    for page_no in range(1, 31):
        page = source.new_page()
        page.insert_text((72, 120), f"Page {page_no}", fontname="helv")
        rule_id = f"X{page_no:02d}"
        rule = batch_audit.Rule(rule_id, f"Issue {page_no}", "B", "")
        verdict = batch_audit.Verdict(rule_id, "FAIL", "B", page=str(page_no), quote="missing quote")
        findings.append(batch_audit.RuleResult(rule, "FAIL", "B", [verdict]))
    pdf_path = tmp_path / "many-findings.pdf"
    source.save(pdf_path)
    source.close()

    images = evidence.render_evidence(
        {"extension": ".pdf", "file_path": str(pdf_path)}, tmp_path, findings,
    )

    assert len(images) == len(findings) == 30
    assert images["X30"] == "evidence/F-30_X30.png"
    assert (tmp_path / images["X30"]).stat().st_size > 0


def test_non_pdf_documents_skip_evidence(tmp_path: Path) -> None:
    assert evidence.render_evidence({"extension": ".docx", "file_path": "x.docx"}, tmp_path, [_finding()]) == {}


@pytest.mark.parametrize("quote", ["", "短"])
def test_unusable_quotes_do_not_crash(tmp_path: Path, quote: str) -> None:
    pdf = _pdf(tmp_path / "report.pdf", "任意内容")

    images = evidence.render_evidence(
        {"extension": ".pdf", "file_path": str(pdf)}, tmp_path, [_finding(quote=quote)],
    )

    assert images == {"R02": "evidence/F-01_R02.png"}


def test_highlight_rect_marks_the_requested_region_inside_a_context_crop(tmp_path: Path, monkeypatch) -> None:
    pdf = pymupdf.open()
    pdf.new_page(width=200, height=200)
    source = tmp_path / "highlight.pdf"
    pdf.save(source)
    pdf.close()
    output = tmp_path / "highlight.png"

    _capture(monkeypatch, source, "--page", "1", "--dpi", "72", "--highlight-rect",
             "60,70,100,110", "--out", str(output))

    from PIL import Image
    import json

    image = Image.open(output).convert("RGB")
    red_points = [(x, y) for y in range(image.height) for x in range(image.width)
                  if (lambda color: color[0] > 150 and color[1] < 80 and color[2] < 80)(image.getpixel((x, y)))]
    assert red_points
    assert min(x for x, _ in red_points) >= 26 and max(x for x, _ in red_points) <= 70
    assert min(y for _, y in red_points) >= 58 and max(y for _, y in red_points) <= 102
    metadata = json.loads(output.with_suffix(".png.json").read_text(encoding="utf-8"))
    assert metadata["page"] == 1
    assert metadata["annotation_mode"] == "highlight_rect"
    assert metadata["clip"] == [32.0, 10.0, 128.0, 142.0]
    assert metadata["annotated_rects"] == [[60.0, 70.0, 100.0, 110.0]]


@pytest.mark.parametrize("rect", ["60,70,60,110", "100,70,60,110", "NaN,70,100,110", "60,70,201,110", "-1,0,10,10", "0,0,200,200"])
def test_highlight_rect_rejects_empty_nonfinite_or_out_of_page_coordinates(tmp_path: Path, monkeypatch, rect: str) -> None:
    pdf = pymupdf.open()
    pdf.new_page(width=200, height=200)
    source = tmp_path / "invalid-highlight.pdf"
    pdf.save(source)
    pdf.close()

    with pytest.raises(SystemExit):
        _capture(monkeypatch, source, "--page", "1", "--full", "--highlight-rect", rect,
                 "--out", str(tmp_path / "invalid.png"))


def test_search_hit_is_marked_as_annotated_and_reported_in_sidecar(tmp_path: Path, monkeypatch) -> None:
    pdf = _pdf(tmp_path / "search.pdf", "Issue text: VALUE-123")
    output = tmp_path / "search.png"

    _capture(monkeypatch, pdf, "--page", "1", "--search", "VALUE-123", "--out", str(output))

    import json

    metadata = json.loads(output.with_suffix(".png.json").read_text(encoding="utf-8"))
    assert metadata["annotation_mode"] == "search"
    assert metadata["search_complete"] is True
    assert len(metadata["annotated_rects"]) == 1
    assert metadata["page"] == 1


def test_search_completeness_rejects_a_matching_sentence_from_a_narrative_quote(
    tmp_path: Path, monkeypatch,
) -> None:
    pdf = _pdf(tmp_path / "partial-narrative.pdf", "设备为 Straight steel ruler")
    output = tmp_path / "partial-narrative.png"

    _capture(monkeypatch, pdf, "--page", "1", "--search",
             "设备为 Straight steel ruler。证书日期应为 2025-01-01", "--out", str(output))

    import json

    metadata = json.loads(output.with_suffix(".png.json").read_text(encoding="utf-8"))
    assert metadata["annotated_rects"]
    assert metadata["search_complete"] is False


@pytest.mark.parametrize("query,complete", [
    ("校准日期：2025-01-01", True),
    ("设备名称：Straight steel ruler\n校准日期：2025-01-01", True),
    ("设备名称：Straight steel ruler\n校准日期：2025-01-01\n证书编号：MISSING", False),
])
def test_search_completeness_requires_all_nonempty_source_lines(
    tmp_path: Path, monkeypatch, query: str, complete: bool,
) -> None:
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 120), "设备名称：Straight steel ruler", fontname="china-s", fontsize=14)
    page.insert_text((72, 150), "校准日期：2025-01-01", fontname="china-s", fontsize=14)
    source = tmp_path / "multiline-quote.pdf"
    pdf.save(source)
    pdf.close()
    output = tmp_path / "multiline-quote.png"

    _capture(monkeypatch, source, "--page", "1", "--search", query, "--out", str(output))

    import json

    metadata = json.loads(output.with_suffix(".png.json").read_text(encoding="utf-8"))
    assert metadata["search_complete"] is complete


@pytest.mark.parametrize("missing_cell", [None, "2025-11-10", "DTS-SM-065"])
def test_layout_table_quote_searches_and_requires_every_exact_cell(
    tmp_path: Path, monkeypatch, missing_cell: str | None,
) -> None:
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 100), "钢直尺", fontname="china-s", fontsize=14)
    if missing_cell != "DTS-SM-065":
        page.insert_text((72, 130), "DTS-SM-065", fontname="helv", fontsize=12)
    page.insert_text((145, 130), "UNRELATED-CELL", fontname="helv", fontsize=10)
    page.insert_text((200, 130), "N/A", fontname="helv", fontsize=12)
    if missing_cell != "2025-11-10":
        page.insert_text((300, 130), "2025-11-10", fontname="helv", fontsize=12)
    page.insert_text((72, 160), "Straight steel ruler", fontname="helv", fontsize=12)
    source = tmp_path / "layout-table.pdf"
    pdf.save(source)
    pdf.close()
    output = tmp_path / "layout-table.png"
    query = "钢直尺\nDTS-SM-065          N/A          2025-11-10\nStraight steel ruler"
    with pymupdf.open(source) as document:
        page = document[0]
        assert not page.search_for(" ".join(query.split()))
        assert not page.search_for("DTS-SM-065 N/A 2025-11-10")

    _capture(monkeypatch, source, "--page", "1", "--search", query, "--out", str(output))

    import json
    from PIL import Image

    metadata = json.loads(output.with_suffix(".png.json").read_text(encoding="utf-8"))
    assert metadata["annotated_rects"]
    assert metadata["search_complete"] is (missing_cell is None)
    image = Image.open(output).convert("RGB")
    assert any(
        (lambda color: color[0] > 150 and color[1] < 80 and color[2] < 80)(
            image.getpixel((x, y))
        )
        for y in range(image.height)
        for x in range(image.width)
    )


def test_repeated_numeric_table_cells_are_bound_to_one_source_row(tmp_path: Path) -> None:
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 100), "2          6", fontname="helv", fontsize=12)
    page.insert_text((72, 130), "2          6", fontname="helv", fontsize=12)
    source = tmp_path / "repeated-numeric-table.pdf"
    pdf.save(source)
    pdf.close()

    with pymupdf.open(source) as document:
        hits = capture_evidence.find_quote(document[0], "2          6")
        assert hits == []
        assert capture_evidence.search_complete(document[0], "2          6") is False


def test_numeric_cells_do_not_match_substrings_inside_other_numbers(tmp_path: Path) -> None:
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 100), "23.89          24.00          -1.02", fontname="helv", fontsize=12)
    source = tmp_path / "numeric-substrings.pdf"
    pdf.save(source)
    pdf.close()

    with pymupdf.open(source) as document:
        assert capture_evidence.find_quote(document[0], "2          6") == []
        assert capture_evidence.search_complete(document[0], "2          6") is False


def test_border_alone_is_not_an_issue_annotation(tmp_path: Path, monkeypatch) -> None:
    pdf = _pdf(tmp_path / "border.pdf", "Ordinary page")
    output = tmp_path / "border.png"

    _capture(monkeypatch, pdf, "--page", "1", "--full", "--border", "--out", str(output))

    import json

    metadata = json.loads(output.with_suffix(".png.json").read_text(encoding="utf-8"))
    assert metadata["annotation_mode"] == "none"
    assert metadata["annotated_rects"] == []


def test_existing_rect_option_keeps_its_crop_behavior_without_marking_an_issue(tmp_path: Path, monkeypatch) -> None:
    pdf = pymupdf.open()
    pdf.new_page(width=200, height=200)
    source = tmp_path / "clip.pdf"
    pdf.save(source)
    pdf.close()
    output = tmp_path / "clip.png"

    _capture(monkeypatch, source, "--page", "1", "--rect", "20,30,120,130", "--dpi", "72",
             "--out", str(output))

    from PIL import Image
    import json

    image = Image.open(output)
    assert image.size == (100, 100)
    metadata = json.loads(output.with_suffix(".png.json").read_text(encoding="utf-8"))
    assert metadata["annotation_mode"] == "none"
    assert metadata["annotated_rects"] == []


def test_highlight_rect_uses_rotated_page_rendering_coordinates(tmp_path: Path, monkeypatch) -> None:
    pdf = pymupdf.open()
    page = pdf.new_page(width=200, height=300)
    page.set_rotation(90)
    source = tmp_path / "rotated.pdf"
    pdf.save(source)
    pdf.close()
    output = tmp_path / "rotated.png"

    _capture(monkeypatch, source, "--page", "1", "--full", "--dpi", "72",
             "--highlight-rect", "60,50,100,90", "--out", str(output))

    from PIL import Image

    image = Image.open(output).convert("RGB")
    red_points = [(x, y) for y in range(image.height) for x in range(image.width)
                  if (lambda color: color[0] > 150 and color[1] < 80 and color[2] < 80)(image.getpixel((x, y)))]
    assert image.size == (300, 200)
    assert red_points
    assert min(x for x, _ in red_points) >= 58 and max(x for x, _ in red_points) <= 102
    assert min(y for _, y in red_points) >= 48 and max(y for _, y in red_points) <= 92


def test_search_annotation_tracks_text_on_a_rotated_page(tmp_path: Path, monkeypatch) -> None:
    pdf = pymupdf.open()
    page = pdf.new_page(width=200, height=300)
    page.insert_text((40, 100), "ROTATED-ISSUE", fontname="helv", fontsize=12)
    page.set_rotation(90)
    source = tmp_path / "rotated-search.pdf"
    pdf.save(source)
    pdf.close()
    output = tmp_path / "rotated-search.png"

    _capture(monkeypatch, source, "--page", "1", "--search", "ROTATED-ISSUE", "--dpi", "72",
             "--out", str(output))

    import json
    from PIL import Image

    with pymupdf.open(source) as document:
        page = document[0]
        expected = page.search_for("ROTATED-ISSUE")[0] * page.rotation_matrix
    metadata = json.loads(output.with_suffix(".png.json").read_text(encoding="utf-8"))
    assert metadata["annotated_rects"] == [[round(value, 2) for value in expected]]
    image = Image.open(output).convert("RGB")
    red_points = [(x, y) for y in range(image.height) for x in range(image.width)
                  if (lambda color: color[0] > 150 and color[1] < 80 and color[2] < 80)(image.getpixel((x, y)))]
    assert red_points
    clip = metadata["clip"]
    assert min(x for x, _ in red_points) >= round(expected.x0 - clip[0]) - 2
    assert max(x for x, _ in red_points) <= round(expected.x1 - clip[0]) + 2
    assert min(y for _, y in red_points) >= round(expected.y0 - clip[1]) - 2
    assert max(y for _, y in red_points) <= round(expected.y1 - clip[1]) + 2
