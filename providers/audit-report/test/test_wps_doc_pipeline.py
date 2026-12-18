# -*- coding: utf-8 -*-
"""End-to-end unit and integration tests for .doc, .wps, .xls, and .et support."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import docx
import openpyxl
import pymupdf
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "skills" / "audit-report" / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "document-desensitize" / "scripts"))

import audit_materials  # noqa: E402
import audit_preparation  # noqa: E402
import desensitization_service  # noqa: E402
import desensitize_bundle  # noqa: E402
import extract_report  # noqa: E402
import rules_compile  # noqa: E402
import selected_rules  # noqa: E402


def _make_sample_docx(path: Path, client_name: str = "吉利汽车研究院（宁波）有限公司") -> Path:
    doc = docx.Document()
    doc.add_paragraph(f"委托单位名称：{client_name}")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "委托单位"
    tbl.cell(0, 1).text = client_name
    tbl.cell(1, 0).text = "样品名称"
    tbl.cell(1, 1).text = "仪表板总成"
    doc.save(str(path))
    return path


def _make_sample_rule_xlsx(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "审核规则"
    ws.append(["规则编号", "检查项", "判定条件", "建议等级"])
    ws.append(["R01", "样品名称一致性", "委托单位吉利汽车提供的样品名称与报告不一致", "A"])
    ws.append(["R02", "设备校准有效期", "试验日期超出校准有效期", "B"])
    wb.save(str(path))
    wb.close()
    return path


def _make_pdf_bytes(text: str) -> bytes:
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 80), text, fontname="china-ss", fontsize=12)
        return pdf.tobytes()


@pytest.mark.parametrize("ext", [".doc", ".wps"])
def test_prepare_report_supports_doc_and_wps_main_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ext: str,
) -> None:
    """Main report pipeline converts .doc / .wps -> PDF once and applies single-pass PDF redaction."""
    src_docx = _make_sample_docx(tmp_path / "base.docx")
    report_src = tmp_path / f"test_report{ext}"
    shutil.copy2(src_docx, report_src)

    def _fake_convert_office(path: Path, outdir: Path, target: str):
        outdir.mkdir(parents=True, exist_ok=True)
        assert target == "pdf"
        out_pdf = outdir / f"{path.stem}.pdf"
        out_pdf.write_bytes(
            _make_pdf_bytes("委托单位名称：吉利汽车研究院（宁波）有限公司\n测试项目：低温工作试验")
        )
        return out_pdf, ""

    monkeypatch.setattr(extract_report, "convert_office", _fake_convert_office)
    monkeypatch.setenv("ATLASCLAW_INPROCESS_DESENSITIZE", "1")

    out_dir = tmp_path / f"prepared_{ext.lstrip('.')}"
    visual_cache = tmp_path / f"vcache_{ext.lstrip('.')}"
    record = audit_preparation.prepare_report(
        report_src,
        out_dir,
        visual_cache_dir=visual_cache,
    )
    assert record["single_pass_pdf_redaction"] is True
    assert record["source_format"] == ext.lstrip(".")
    out_pdf = Path(record["pdf"])
    assert out_pdf.is_file()
    with pymupdf.open(out_pdf) as pdf:
        extracted_txt = "\n".join(pg.get_text() for pg in pdf)
    assert "吉利" not in extracted_txt
    assert "低温工作试验" in extracted_txt


@pytest.mark.parametrize("ext", [".doc", ".wps"])
def test_encrypted_ole2_doc_and_wps_raise_friendly_chinese_error(tmp_path: Path, ext: str) -> None:
    encrypted = tmp_path / f"secret{ext}"
    encrypted.write_bytes(
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(64) + b"Kingsoft_DRM" + bytes(128)
    )
    with pytest.raises(ValueError) as exc_info:
        extract_report.ensure_docx_file(encrypted, tmp_path / "out")
    assert "加密保护" in str(exc_info.value)

    with pytest.raises(ValueError) as prep_exc:
        audit_preparation.prepare_visual_pdf(encrypted, tmp_path / "vis")
    assert "加密保护" in str(prep_exc.value)


@pytest.mark.parametrize("ext", [".doc", ".wps"])
def test_desensitize_bundle_and_preview_for_doc_and_wps_attachments(tmp_path: Path, ext: str) -> None:
    """Attachments and standards with .doc/.wps suffix convert to .docx, redact PII, and render original/diff previews."""
    src_docx = _make_sample_docx(tmp_path / "orig_base.docx")
    legacy_word = tmp_path / f"2.低温工作试验{ext}"
    shutil.copy2(src_docx, legacy_word)

    out_dir = tmp_path / f"bundle_{ext.lstrip('.')}"
    res = desensitize_bundle.desensitize_file(legacy_word, out_dir, enable_ocr=False)
    out_path = Path(res["output"])
    assert out_path.suffix == ".docx"
    assert out_path.is_file()
    assert (out_dir / "converted_source.docx").is_file()
    assert not any(w.get("category") == "unsupported_format" for w in (res.get("residual_warnings") or []))

    # Desensitized preview highlights masked cells against converted_source.docx without failing on legacy suffix
    des_preview = desensitization_service._build_docx_preview(out_path, legacy_word, mode="desensitized")
    assert des_preview["preview_type"] == "docx"
    assert des_preview["exact_cell_mask"] is True
    assert "吉利" not in des_preview["content"]

    orig_preview = desensitization_service._build_docx_preview(out_path, legacy_word, mode="original")
    assert "吉利" in orig_preview["content"]

    # Material extraction reads both converted and legacy .doc/.wps files
    mat = audit_materials.read_material(legacy_word, tmp_path / f"mat_{ext.lstrip('.')}")
    assert "仪表板总成" in mat["content"]


@pytest.mark.parametrize("ext", [".xls", ".et"])
def test_desensitize_bundle_preview_and_rules_for_xls_and_et(tmp_path: Path, ext: str) -> None:
    """Attachments and standards with .xls/.et suffix convert to .xlsx, redact PII, list sheets, and parse rules."""
    base_xlsx = _make_sample_rule_xlsx(tmp_path / "rules_base.xlsx")
    legacy_sheet = tmp_path / f"AI报告审核规则{ext}"
    shutil.copy2(base_xlsx, legacy_sheet)

    out_dir = tmp_path / f"sheet_{ext.lstrip('.')}"
    res = desensitize_bundle.desensitize_file(legacy_sheet, out_dir, enable_ocr=False)
    out_path = Path(res["output"])
    assert out_path.suffix == ".xlsx"
    assert out_path.is_file()
    assert (out_dir / "converted_source.xlsx").is_file()
    assert not any(w.get("category") == "unsupported_format" for w in (res.get("residual_warnings") or []))

    des_preview = desensitization_service._build_spreadsheet_preview(out_path, legacy_sheet, mode="desensitized")
    assert des_preview["preview_type"] == "spreadsheet"
    flat_des = "\n".join(" ".join(r) for s in des_preview["sheets"] for r in s["rows"])
    assert "吉利" not in flat_des

    orig_preview = desensitization_service._build_spreadsheet_preview(out_path, legacy_sheet, mode="original")
    flat_orig = "\n".join(" ".join(r) for s in orig_preview["sheets"] for r in s["rows"])
    assert "吉利" in flat_orig

    # Rule worksheets & rule extraction work directly on .xls / .et
    sheets = selected_rules.list_rule_sheets(legacy_sheet)
    assert len(sheets) == 1
    assert sheets[0]["name"] == "审核规则"
    assert sheets[0]["recognizable"] is True
    assert sheets[0]["rule_count"] == 2

    rules = selected_rules.read_rule_document(
        out_path, document_id="std-1", file_name=legacy_sheet.name, rule_sheets=["审核规则"],
    )
    assert [r["source_rule_id"] for r in rules] == ["R01", "R02"]

    compiled_txt = rules_compile.read_source_text(legacy_sheet, tmp_path / f"comp_{ext.lstrip('.')}")
    assert "R01" in compiled_txt and "R02" in compiled_txt


def test_desensitize_pdf_coalesces_interleaved_cjk_font_fallback_runs(tmp_path: Path) -> None:
    """PDFs where Windows font fallback split Simplified/Common Han glyphs into interleaved runs still redact cleanly."""
    import desensitize_report as dr

    split_pdf = tmp_path / "split_cjk.pdf"
    with pymupdf.open() as pdf:
        pg = pdf.new_page()
        # Simulate exact Windows LibreOffice mixed-font emission order:
        # Run 1 (Common Han): '委托' [90..112], '位名' [123..145], '：吉利汽' [156..200], '究院有限公司' [222..288]
        pg.insert_text((90, 85), "委托", fontname="china-ss", fontsize=11)
        pg.insert_text((123, 85), "位名", fontname="china-ss", fontsize=11)
        pg.insert_text((156, 85), "：吉利汽", fontname="china-ss", fontsize=11)
        pg.insert_text((222, 85), "究院有限公司", fontname="china-ss", fontsize=11)
        # Run 2 (Simplified-only Han emitted later at slightly shifted y): '单' [112], '称' [145], '车研' [200]
        pg.insert_text((112, 85.4), "单", fontname="china-s", fontsize=11)
        pg.insert_text((145, 85.4), "称", fontname="china-s", fontsize=11)
        pg.insert_text((200, 85.4), "车研", fontname="china-s", fontsize=11)
        # Second line with custom keyword '星宇车灯' also split across two runs (6 chars=66pt -> x=156; 2 chars=22pt -> x=178)
        pg.insert_text((90, 115), "备注：常州星", fontname="china-ss", fontsize=11)
        pg.insert_text((178, 115), "灯项目", fontname="china-ss", fontsize=11)
        pg.insert_text((156, 115.3), "宇车", fontname="china-s", fontsize=11)
        pdf.save(str(split_pdf))

    out_pdf = tmp_path / "redacted_split.pdf"
    dr.desensitize_pdf(split_pdf, out_pdf, tables=True, clear_metadata=True)
    with pymupdf.open(out_pdf) as res_doc:
        txt = res_doc[0].get_text("text", sort=True)
    assert "吉利" not in txt
    assert "星" in txt  # not yet custom-redacted

    # Now test overlay_pdf_custom_redactions (+ 追加敏感词) on the interleaved custom term '星宇车灯'
    overlaid_pdf = tmp_path / "overlaid_split.pdf"
    ov_stats = dr.overlay_pdf_custom_redactions(out_pdf, overlaid_pdf, custom_terms=["星宇车灯"])
    assert ov_stats["custom_term_hits"] >= 1
    with pymupdf.open(overlaid_pdf) as ov_doc:
        ov_txt = ov_doc[0].get_text("text", sort=True)
    assert "星" not in ov_txt and "宇" not in ov_txt

