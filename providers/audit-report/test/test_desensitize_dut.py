# -*- coding: utf-8 -*-
"""Regression tests for DUT label handling in sensitive-data redaction."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pymupdf
import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = ROOT / "skills" / "audit-report" / "scripts"


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPT_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


desensitize_report = _load_script("desensitize_report")
audit_preparation = _load_script("audit_preparation")


def test_dut_alias_requires_an_exact_or_explicit_label_match() -> None:
    assert desensitize_report.is_label("DUT")
    assert desensitize_report.is_label("DUT: sensitive value")
    assert not desensitize_report.is_label("DUT功能正常")
    assert not desensitize_report.is_label("DUT Operating Current")
    assert desensitize_report.is_label("零件名称DUT")
    assert desensitize_report.is_label("委托单位名称")
    assert not desensitize_report.is_label("Specification")
    assert not desensitize_report.is_label("Specification: GB-SECRET")
    assert not desensitize_report.is_label("meet the specifications.")


def test_specification_redaction_does_not_black_out_overlapping_technical_lines(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    output = tmp_path / "desensitized.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 101), "The DUT shall be fully functional before and after the test and all parameters shall", fontsize=11)
    page.insert_text((50, 112), "meet the specifications.", fontsize=11)
    page.insert_text((50, 123), "After the test, the DUT shall be evaluated visually with the naked eye,", fontsize=11)
    doc.save(source)
    doc.close()

    desensitize_report.desensitize_pdf(source, output)

    with pymupdf.open(output) as clean:
        text = clean[0].get_text()
    assert "The DUT shall be fully functional before and after the test and all parameters shall" in text
    assert "meet the specifications." in text
    assert "After the test, the DUT shall be evaluated visually with the naked eye," in text


def test_specification_label_preserves_colon_and_bare_field_values(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    output = tmp_path / "desensitized.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "Specification")
    page.insert_text((50, 120), "BARE_PRIVATE_SPEC_VALUE")
    page.insert_text((50, 180), "Specification: COLON_PRIVATE_SPEC_VALUE")
    doc.save(source)
    doc.close()

    desensitize_report.desensitize_pdf(source, output)

    with pymupdf.open(output) as clean:
        text = clean[0].get_text()
    assert "BARE_PRIVATE_SPEC_VALUE" in text
    assert "COLON_PRIVATE_SPEC_VALUE" in text


def test_rand_sensitive_token_does_not_redact_random_technical_terms(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    output = tmp_path / "desensitized.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "Broadband random vibration")
    page.insert_text((50, 130), "Rand")
    page.insert_text((50, 160), "冼洋 Rand")
    doc.save(source)
    doc.close()

    desensitize_report.desensitize_pdf(source, output)

    with pymupdf.open(output) as clean:
        text = clean[0].get_text()
    assert "Broadband random vibration" in text
    assert "Rand" in text
    assert "Rand" in text


def test_technical_header_dut_does_not_redact_measurement_values_but_explicit_labels_do(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.pdf"
    output = tmp_path / "desensitized.pdf"
    doc = pymupdf.open()

    technical_page = doc.new_page()
    technical_page.insert_textbox(
        pymupdf.Rect(50, 80, 540, 180),
        "产品端电压  产品工作电流  静态电流  MCU温度\nDUT\n12.5V  35mA  4.2mA  67℃",
        fontname="china-s", fontsize=11,
    )

    private_page = doc.new_page()
    private_page.insert_text((60, 100), "DUT: DUT_PRIVATE_VALUE", fontname="helv", fontsize=11)
    private_page.insert_text((60, 140), "Client Name: COMPANY_PRIVATE_VALUE", fontname="helv", fontsize=11)
    doc.save(source)
    doc.close()

    desensitize_report.desensitize_pdf(source, output)

    with pymupdf.open(output) as clean:
        technical_text = clean[0].get_text()
        private_text = clean[1].get_text()
    assert "12.5V" in technical_text
    assert "35mA" in technical_text
    assert "4.2mA" in technical_text
    assert "67℃" in technical_text
    assert "DUT_PRIVATE_VALUE" not in private_text
    assert "COMPANY_PRIVATE_VALUE" not in private_text


def test_preparation_version_invalidates_old_desensitization_cache() -> None:
    # Version 8 invalidated the old redaction cache; later provenance upgrades
    # must continue to reject versions 7 and earlier.
    assert audit_preparation.PREPARATION_VERSION >= 8


def test_only_confirmed_five_categories_are_sensitive() -> None:
    for label in (
        "委托单位", "生产单位名称", "Supplier", "联系人", "Applicant address",
        "OEM", "车型", "车型项目号", "Vehicle Project Number", "Project number of the vehicle model",
        "项目名称", "Sample Name", "DUT",
    ):
        assert desensitize_report.is_label(label), label
    for label in ("零件号", "样件件号", "批次号", "合同号", "测试计划编号", "Test Plan Approval Number", "软件版本", "硬件版本", "生产日期", "Test phase", "Qty", "材质信息", "Coating information", "Specification", "Test plan", "Supplier Number"):
        assert not desensitize_report.is_label(label), label


def test_pdf_preserves_adjacent_identifiers_and_same_value_elsewhere(tmp_path: Path) -> None:
    source, output = tmp_path / "adjacent.pdf", tmp_path / "clean.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 100), "Client Name")
        page.insert_text((170, 100), "PRIVATE_COMPANY")
        page.insert_text((320, 100), "Part No.")
        page.insert_text((420, 100), "KEEP-PART-001")
        page.insert_text((40, 140), "Project Name: SHARED_VALUE")
        page.insert_text((40, 180), "Report No: SHARED_VALUE")
        page.insert_text((40, 220), "OEM: PRIVATE_OEM   Contract No: KEEP-CONTRACT-001")
        page.insert_text((40, 260), "Material information: TPE LC65A Rand Primer")
        page.insert_text((40, 300), "Test Plan Approval Number: NIO-EE-2024-132")
        pdf.save(source)
    desensitize_report.desensitize_pdf(source, output, tables=True)
    with pymupdf.open(output) as pdf:
        text = pdf[0].get_text()
    for private in ("PRIVATE_COMPANY", "PRIVATE_OEM"):
        assert private not in text
    for retained in ("Part No.", "KEEP-PART-001", "SHARED_VALUE", "KEEP-CONTRACT-001", "TPE LC65A Rand Primer", "NIO-EE-2024-132"):
        assert retained in text, retained


def test_docx_masks_one_value_cell_without_clearing_material_table(tmp_path: Path) -> None:
    from docx import Document
    source, output = tmp_path / "source.docx", tmp_path / "clean.docx"
    document = Document()
    table = document.add_table(rows=3, cols=4)
    for row, values in zip(table.rows, [
        ["项目名称", "PRIVATE_PROJECT", "车型项目号", "PRIVATE_VEHICLE_PROJ_KO11"],
        ["表面处理信息", "Primer", "材质信息", "TPE LC65A Rand"],
        ["样品名称Sample Name", "PRIVATE_SAMPLE", "零件号Part No.", "KEEP-PART-001"],
    ]):
        for cell, value in zip(row.cells, values):
            cell.text = value
    document.add_paragraph("OEM: PRIVATE_OEM   Contract No: KEEP-CONTRACT-002")
    document.save(source)
    desensitize_report.desensitize_docx(source, output)
    clean = Document(output)
    text = "\n".join(cell.text for row in clean.tables[0].rows for cell in row.cells)
    assert "PRIVATE_PROJECT" not in text and "PRIVATE_SAMPLE" not in text and "PRIVATE_VEHICLE_PROJ_KO11" not in text
    for retained in ("Primer", "TPE LC65A Rand", "KEEP-PART-001"):
        assert retained in text, retained
    assert "PRIVATE_OEM" not in clean.paragraphs[0].text
    assert "KEEP-CONTRACT-002" in clean.paragraphs[0].text


def test_oem_word_inside_a_retained_number_is_preserved(tmp_path: Path) -> None:
    source, output = tmp_path / "numbers.pdf", tmp_path / "clean.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 100), "Specification: Xiaomi-STD-2026")
        page.insert_text((40, 140), "OEM: Xiaomi")
        pdf.save(source)
    desensitize_report.desensitize_pdf(source, output)
    with pymupdf.open(output) as pdf:
        text = pdf[0].get_text()
    assert "Xiaomi-STD-2026" in text
    assert text.count("Xiaomi") == 1

    from docx import Document
    source, output = tmp_path / "numbers.docx", tmp_path / "clean.docx"
    doc = Document()
    row = doc.add_table(rows=1, cols=4).rows[0]
    for cell, value in zip(row.cells, ["零件号", "Xiaomi-PART-001", "OEM", "Xiaomi"]):
        cell.text = value
    doc.add_paragraph("Specification: Xiaomi-STD-2026")
    doc.save(source)
    desensitize_report.desensitize_docx(source, output)
    clean = Document(output)
    assert clean.tables[0].cell(0, 1).text == "Xiaomi-PART-001"
    assert clean.tables[0].cell(0, 3).text == "N/A"
    assert "Xiaomi-STD-2026" in clean.paragraphs[0].text


def test_pdf_masks_multiline_value_inside_same_cell_and_keeps_next_cell(tmp_path: Path) -> None:
    source, output = tmp_path / "grid.pdf", tmp_path / "clean.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x in (40, 280, 540):
            page.draw_line((x, 60), (x, 220))
        for y in (60, 140, 220):
            page.draw_line((40, y), (540, y))
        page.insert_text((50, 82), "Client Name:")
        page.insert_text((50, 105), "PRIVATE_COMPANY")
        page.insert_text((290, 82), "Part No:")
        page.insert_text((290, 105), "KEEP-PART-001")
        page.insert_text((50, 162), "Material information:")
        page.insert_text((50, 185), "TPE LC65A")
        page.insert_text((290, 162), "Specification:")
        page.insert_text((290, 185), "KEEP-STD-001")
        assert len(page.find_tables().tables) == 1
        pdf.save(source)
    desensitize_report.desensitize_pdf(source, output, tables=True)
    with pymupdf.open(output) as pdf:
        text = pdf[0].get_text()
    assert "PRIVATE_COMPANY" not in text
    for retained in ("KEEP-PART-001", "TPE LC65A", "KEEP-STD-001"):
        assert retained in text


def test_pdf_masks_wrapped_value_lines_at_nearest_column(tmp_path: Path) -> None:
    source, output = tmp_path / "wrapped.pdf", tmp_path / "clean.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 100), "Applicant address:")
        page.insert_text((180, 98), "PRIVATE_ADDRESS_LINE_ONE")
        page.insert_text((180, 110), "PRIVATE_ADDRESS_LINE_TWO")
        page.insert_text((390, 100), "Part No: KEEP-001")
        pdf.save(source)
    desensitize_report.desensitize_pdf(source, output)
    with pymupdf.open(output) as pdf:
        text = pdf[0].get_text()
    assert "PRIVATE_ADDRESS" not in text
    assert "KEEP-001" in text


@pytest.mark.parametrize("headers,split,label,value,keep", [
    (("Client Name",), 110, "Test Date", "2026-11-17 14:50", True),
    (("Client Name",), 110, "Coating information", "Spray paint", True),
    (("Client Name", "Client Address"), 110, "Test Date", "2026-11-17~2026-12-11", True),
    (("Client Name", "Client Address"), 110, "Material information", "SU304", True),
    (("Client Name", "Client Address"), 110, "Material information", "Mock Vendor Ltd.", False),
    (("Sample No.", "Sample Name"), 160, "Test Date", "2026-11-17", True),
    (("Sample No.", "Sample Name"), 160, "Test Date", "2026-11-17 to 2026-12-11", True),
    (("Sample No.", "Supplier"), 160, "Test Date", "2026-11-17 Acme", False),
    (("Client Name", "Supplier"), 160, "Material information", "ExampleFab", False),
    (("Sample No.", "Supplier"), 150, "Material information", "ExampleFab", False),
    (("Sample No.", "Supplier"), 146, "Material information", "ExampleFab", False),
])
def test_cover_fields_under_sensitive_headers(tmp_path: Path, headers, split, label, value, keep) -> None:
    source, output = tmp_path / "cover.pdf", tmp_path / "redacted.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        # The first header can span the entire field or split at a different position.
        for y, divider, texts in [(80, 160, headers), (120, split, (label, value))]:
            page.draw_rect((30, y, 550, y + 40))
            page.draw_line((450, y), (450, y + 40))
            page.insert_text((455, y + 22), "Report No." if y == 80 else "R001", fontsize=10)
            if len(texts) > 1:
                page.draw_line((30 + divider, y), (30 + divider, y + 40))
            for x, text in zip((35, 35 + divider), texts):
                page.insert_text((x, y + 22), text, fontsize=10)
        doc.save(source)

    desensitize_report.desensitize_pdf(source, output, tables=True)
    with pymupdf.open(output) as doc:
        result = doc[0].get_text(clip=(30 + split, 120, 450, 160)).strip()
    assert result == (value if keep else "")


def test_column_header_redaction_preserves_part_numbers_in_pdf_and_word(tmp_path: Path) -> None:
    from docx import Document
    source, output = tmp_path / "columns.docx", tmp_path / "clean.docx"
    doc = Document()
    table = doc.add_table(rows=3, cols=2)
    values = [["样品名称Sample name", "零件号Part No."], ["PRIVATE_SAMPLE_ONE", "8893495915"], ["PRIVATE_SAMPLE_TWO", "8896072643"]]
    for row, fields in zip(table.rows, values):
        for cell, value in zip(row.cells, fields):
            cell.text = value
    doc.save(source)
    desensitize_report.desensitize_docx(source, output)
    clean = Document(output)
    assert clean.tables[0].cell(1, 0).text == "N/A"
    assert clean.tables[0].cell(2, 0).text == "N/A"
    assert clean.tables[0].cell(1, 1).text == "8893495915"
    assert clean.tables[0].cell(2, 1).text == "8896072643"

    source, output = tmp_path / "columns.pdf", tmp_path / "clean.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x in (40, 300, 550):page.draw_line((x, 60), (x, 240))
        for y in (60, 120, 180, 240):page.draw_line((40, y), (550, y))
        for y, fields in zip((90, 150, 210), [["Sample name", "Part No."], values[1], values[2]]):
            page.insert_text((50, y), fields[0]);page.insert_text((310, y), fields[1])
        pdf.save(source)
    desensitize_report.desensitize_pdf(source, output, tables=True)
    with pymupdf.open(output) as pdf:text = pdf[0].get_text()
    assert "PRIVATE_SAMPLE" not in text
    assert "8893495915" in text and "8896072643" in text


def test_signature_pictures_and_typed_names_removed_but_stamp_date_retained(tmp_path: Path) -> None:
    import io
    from PIL import Image
    from docx import Document
    def picture(color):
        buffer = io.BytesIO()
        Image.new("RGB", (20, 20), color).save(buffer, format="PNG")
        return buffer.getvalue()
    source, output = tmp_path / "signatures.pdf", tmp_path / "clean.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x in (40, 200, 360, 540):page.draw_line((x, 60), (x, 170))
        for y in (60, 100, 170):page.draw_line((40, y), (540, y))
        for x, label in [(50, "Prepare"), (210, "Audit"), (370, "Issue Date")]:
            page.insert_text((x, 85), label)
        page.insert_image(pymupdf.Rect(60, 112, 120, 155), stream=picture("red"))
        page.insert_image(pymupdf.Rect(220, 108, 310, 195), stream=picture("blue"))
        page.insert_text((220, 130), "PRIVATE_SIGNER")
        page.insert_text((380, 135), "2025-03-28")
        page.insert_image(pymupdf.Rect(225, 185, 320, 250), stream=picture("green"))
        page.insert_text((40, 290), "The report requires signatures and a seal.")
        pdf.save(source)
    desensitize_report.desensitize_pdf(source, output, tables=True)
    with pymupdf.open(output) as pdf:
        page = pdf[0]
        assert "PRIVATE_SIGNER" not in page.get_text()
        assert "2025-03-28" in page.get_text()
        assert "requires signatures and a seal" in page.get_text()
        boxes = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
        assert not any(box.contains(pymupdf.Point(80, 130)) or box.contains(pymupdf.Point(250, 130)) for box in boxes)
        assert any(box.contains(pymupdf.Point(250, 220)) for box in boxes)

    source, output = tmp_path / "signatures.docx", tmp_path / "clean.docx"
    doc = Document()
    table = doc.add_table(rows=2, cols=3)
    for cell, label in zip(table.rows[0].cells, ["编制/ Prepare", "审核/ Audit", "签发日期/ Issue Date"]):cell.text = label
    table.cell(1, 0).paragraphs[0].add_run().add_picture(io.BytesIO(picture("red")))
    table.cell(1, 1).text = "PRIVATE_SIGNER"
    table.cell(1, 2).text = "2025-03-28"
    doc.add_picture(io.BytesIO(picture("green")))
    doc.save(source)
    desensitize_report.desensitize_docx(source, output)
    clean = Document(output)
    assert not list(clean.tables[0].cell(1, 0)._tc.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}drawing"))
    assert "PRIVATE_SIGNER" not in clean.tables[0].cell(1, 1).text
    assert clean.tables[0].cell(1, 2).text == "2025-03-28"
    assert len(clean.inline_shapes) == 1


def test_signature_widgets_are_deleted_without_deleting_seal_widgets(tmp_path: Path) -> None:
    source, output = tmp_path / "widgets.pdf", tmp_path / "clean.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x in (40, 220, 440):page.draw_line((x, 60), (x, 180))
        for y in (60, 110, 180):page.draw_line((40, y), (440, y))
        page.insert_text((60, 90), "Prepare")
        page.insert_text((240, 90), "Issue Date")
        page.insert_text((240, 150), "2025-03-28")
        for name, rect in [("WRITE_SIGN-private", pymupdf.Rect(60, 120, 180, 170)), ("SEAL_SIGN-preserve", pymupdf.Rect(100, 230, 230, 320))]:
            widget = pymupdf.Widget()
            widget.field_name = name
            widget.field_type = pymupdf.PDF_WIDGET_TYPE_SIGNATURE
            widget.rect = rect
            page.add_widget(widget)
        pdf.save(source)
    desensitize_report.desensitize_pdf(source, output)
    with pymupdf.open(output) as pdf:
        names = [widget.field_name for widget in pdf[0].widgets() or []]
        assert "WRITE_SIGN-private" not in names
        assert names == ["SEAL_SIGN-preserve"]
        assert "2025-03-28" in pdf[0].get_text()


def test_pdf_redacts_vehicle_project_number_and_multiline_wrapped_addresses(tmp_path: Path) -> None:
    source, output = tmp_path / "cover.pdf", tmp_path / "clean_cover.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        # Borderless 2-column cover block with wrapped 2-line English address
        page.insert_text((48, 155), "委托单位名称：")
        page.insert_text((183, 155), "乔路铭科技股份有限公司")
        page.insert_text((48, 170), "Applicant name:")
        page.insert_text((183, 170), "Qiao Luming Technology Co., Ltd")
        page.insert_text((48, 186), "委托单位地址：")
        page.insert_text((183, 186), "浙江省温州市瑞安市国际汽摩配产业基地")
        page.insert_text((48, 200), "Applicant address:")
        page.insert_text((183, 200), "Wenzhou City, Zhejiang Province Ruian international automobile and")
        page.insert_text((183, 214), "motorcycle parts industrial base")
        # Bordered table row with 3-line stacked label "车型项目号 / Project number of / the vehicle model" -> "KO11"
        for x in (44, 180, 320, 424, 540):
            page.draw_line((x, 248), (x, 325))
        for y in (248, 292, 325):
            page.draw_line((44, y), (540, y))
        page.insert_text((48, 266), "车厂")
        page.insert_text((48, 278), "OEM")
        page.insert_text((184, 272), "GEELY")
        page.insert_text((325, 261), "车型项目号")
        page.insert_text((325, 272), "Project number of")
        page.insert_text((325, 284), "the vehicle model")
        page.insert_text((428, 272), "KO11")
        page.insert_text((48, 304), "试验阶段")
        page.insert_text((48, 315), "Test phase")
        page.insert_text((184, 310), "ECV")
        # Footer inline address wrapping onto centered continuation line
        page.insert_text((62, 754), "Location B: Building A2, No. 208 Haishang Road, China (Shanghai) Pilot Free")
        page.insert_text((228, 764), "Trade Zone, China / 201412")
        page.insert_text((92, 790), "Report No.: GDTSQ2603799A01")
        # Page 2: Sample list column-header table with "样品代码 / Sample code" + narrow wrapped supplier/address cell
        p2 = pdf.new_page()
        for x in (44, 140, 290, 410, 550):
            p2.draw_line((x, 100), (x, 220))
        for y in (100, 145, 220):
            p2.draw_line((44, y), (550, y))
        p2.insert_text((50, 118), "样品代码", fontname="china-s")
        p2.insert_text((50, 132), "Sample code")
        p2.insert_text((146, 118), "样品名称", fontname="china-s")
        p2.insert_text((146, 132), "Sample Name")
        p2.insert_text((296, 118), "零件号", fontname="china-s")
        p2.insert_text((296, 132), "Part No.")
        p2.insert_text((416, 118), "电镀线体地址", fontname="china-s")
        p2.insert_text((416, 132), "Plating line location")
        p2.insert_text((50, 175), "2#")
        p2.insert_text((146, 170), "左行李架总成", fontname="china-s")
        p2.insert_text((146, 185), "ROOF RACKS ASSY-LH")
        p2.insert_text((296, 175), "6608244672B03")
        p2.insert_text((416, 170), "湖州市长兴县开发区", fontname="china-s")
        p2.insert_text((416, 185), "金泉路351号", fontname="china-s")
        # Page 3: Continuation table without header row where company & address wrap across narrow lines
        p3 = pdf.new_page()
        for x in (44, 140, 340, 550):
            p3.draw_line((x, 100), (x, 230))
        for y in (100, 230):
            p3.draw_line((44, y), (550, y))
        p3.insert_text((50, 130), "2#,3#")
        p3.insert_text((146, 125), "乔路铭科技股份", fontname="china-s")
        p3.insert_text((146, 140), "有限公司", fontname="china-s")
        p3.insert_text((146, 155), "Qiao Luming ")
        p3.insert_text((146, 170), "Technol")
        p3.insert_text((146, 185), "ogy Co., LTD")
        p3.insert_text((346, 125), "No.351 ")
        p3.insert_text((346, 140), "Jinqian Road, ")
        p3.insert_text((346, 155), "Changxing County, ")
        p3.insert_text((346, 170), "Huzhou City")
        pdf.save(source)

    desensitize_report.desensitize_pdf(source, output, tables=True)
    with pymupdf.open(output) as pdf:
        text = "\n".join(pg.get_text() for pg in pdf)

    for secret in (
        "乔路铭",
        "Qiao Luming",
        "瑞安市国际汽摩配产业基地",
        "Wenzhou City",
        "motorcycle parts industrial base",
        "GEELY",
        "KO11",
        "Haishang Road",
        "Trade Zone, China",
        "左行李架总成",
        "ROOF RACKS",
    ):
        assert secret not in text, f"Expected {secret!r} to be redacted, got:\n{text}"
    assert "ECV" in text
    assert "GDTSQ2603799A01" in text
    assert "2#" in text
    assert "6608244672B03" in text


def test_windows_replace_retry_and_friendly_error_sanitization(tmp_path: Path, monkeypatch) -> None:
    import sys as _sys

    api_dir = Path(__file__).resolve().parents[1] / "api"
    if str(api_dir) not in _sys.path:
        _sys.path.insert(0, str(api_dir))
    import desensitization_service as ds

    target = tmp_path / "state.json"
    target.write_text('{"progress": 10}\n', encoding="utf-8")

    real_replace = ds.os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] < 3:
            err = PermissionError(5, "拒绝访问。", str(src))
            err.winerror = 5
            raise err
        return real_replace(src, dst)

    monkeypatch.setattr(ds.os, "replace", flaky_replace)
    ds._write_json(target, {"progress": 55, "status": "preparing"})
    assert calls["n"] == 3
    assert '"progress": 55' in target.read_text(encoding="utf-8")

    raw_err = r"[WinError 5] 拒绝访问。: 'C:\Users\Administrator\Desktop\atlasclaw\documents\state.json.tmp'"
    friendly = ds._friendly_desensitization_error(raw_err)
    assert "Administrator" not in friendly
    assert "WinError" not in friendly
    assert "重新执行文档脱敏" in friendly


def test_self_review_table_detection_fast_skip_and_overredaction_guards(tmp_path: Path) -> None:
    source = tmp_path / "guards.pdf"
    output = tmp_path / "guards-out.pdf"
    with pymupdf.open() as pdf:
        # Page 1: Short single-line inline company name stopping mid-page with subtitle directly below
        p1 = pdf.new_page()
        p1.insert_text((60, 100), "委托单位名称：上海星辰汽车部件有限公司", fontname="china-s")
        p1.insert_text((60, 114), "检测报告正文", fontname="china-s")
        p1.insert_text((60, 128), "第 1 页 共 14 页", fontname="china-s")

        # Page 2: Pure technical data page with "Report No." and "Page No." header/footer
        p2 = pdf.new_page()
        p2.insert_text((60, 40), "Report No.: GDTSQ2603799A01   Page No.: 2 / 14")
        p2.insert_text((60, 100), "Test Item: Low Temperature Storage (-40C, 48h)")
        p2.insert_text((60, 120), "Test Result: Appearance normal, ΔE = 0.42, Verdict: OK")

        # Page 3: Wrapped address page that SHOULD trigger table detection
        p3 = pdf.new_page()
        p3.insert_text((60, 40), "Report No.: GDTSQ2603799A01   Page No.: 3 / 14")
        p3.insert_text((60, 100), "No. 351 Jinqian Road, Changxing County, Huzhou City")
        pdf.save(source)

    def _parse_page_lines(page):
        flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
        parsed = []
        for block in page.get_text("rawdict", flags=flags).get("blocks", []):
            for ln in block.get("lines", []):
                spans = ln.get("spans", [])
                chars = [c for sp in spans for c in sp.get("chars", [])]
                txt = "".join(c["c"] for c in chars)
                if txt.strip():
                    parsed.append({
                        "text": txt,
                        "rect": pymupdf.Rect(ln["bbox"]),
                        "chars": chars,
                        "span_texts": ["".join(c["c"] for c in sp.get("chars", [])).strip() for sp in spans],
                        "span_items": [
                            ("".join(c["c"] for c in sp.get("chars", [])).strip(), pymupdf.Rect(sp["bbox"]))
                            for sp in spans
                            if "".join(c["c"] for c in sp.get("chars", [])).strip() and sp.get("bbox")
                        ],
                    })
        has_tech = desensitize_report._is_technical_header(" ".join(x["text"] for x in parsed))
        hints = [(x["text"], x["rect"]) for x in parsed]
        return parsed, has_tech, hints

    with pymupdf.open(source) as check_pdf:
        p2_lines, p2_tech, p2_hints = _parse_page_lines(check_pdf[1])
        p3_lines, p3_tech, p3_hints = _parse_page_lines(check_pdf[2])
        assert desensitize_report._page_needs_table_detection(p2_lines, p2_tech, p2_hints) is False
        assert desensitize_report._page_needs_table_detection(p3_lines, p3_tech, p3_hints) is True

    # 6-column horizontal key-value form row and data-value row must NOT be treated as vertical column headers
    assert desensitize_report._is_column_header_row(
        ["样品名称", "左饰板", "样品数量", "6", "检测日期", "2026-01-13"]
    ) is False
    assert desensitize_report._is_column_header_row(
        ["客户样品编号", "N/A", "样品状态", "OK"]
    ) is False

    # Numbered list lines after an address must not be swallowed by paragraph continuation
    para = "委托单位地址：浙江省温州市瑞安市国际汽摩配产业基地\n1. 试验前样品外观正常"
    spans = list(desensitize_report._sensitive_ranges(para))
    assert len(spans) == 1
    assert para[spans[0][0]:spans[0][1]] == "浙江省温州市瑞安市国际汽摩配产业基地"

    desensitize_report.desensitize_pdf(source, output, tables=True)
    with pymupdf.open(output) as out_pdf:
        p1_text = out_pdf[0].get_text()
        p2_text = out_pdf[1].get_text()

    assert "上海星辰汽车部件有限公司" not in p1_text
    assert "检测报告正文" in p1_text
    assert "第 1 页 共 14 页" in p1_text
    assert "GDTSQ2603799A01" in p2_text
    assert "Page No.: 2 / 14" in p2_text


def test_custom_terms_redact_inside_retained_fields_colons_kerning_wraps_and_fast_overlay(tmp_path: Path) -> None:
    from docx import Document

    source_pdf = tmp_path / "custom-src.pdf"
    base_pdf = tmp_path / "custom-base.pdf"
    full_pdf = tmp_path / "custom-full.pdf"
    overlaid_pdf = tmp_path / "custom-overlay.pdf"
    cleared_pdf = tmp_path / "custom-cleared.pdf"

    with pymupdf.open() as pdf:
        p1 = pdf.new_page()
        # Table with RETAINED_LABELS ("型号规格", "试验阶段") whose value cells contain user custom terms
        for x in (44, 150, 290, 410, 550):
            p1.draw_line((x, 80), (x, 150))
        for y in (80, 115, 150):
            p1.draw_line((44, y), (550, y))
        p1.insert_text((50, 102), "型号规格", fontname="china-s")
        p1.insert_text((156, 102), "MODEL-ZX99-A")
        p1.insert_text((296, 102), "试验阶段", fontname="china-s")
        p1.insert_text((416, 102), "ECV-ZX99")
        # Non-sensitive colon line + CJK kerning space ("小 米")
        p1.insert_text((50, 180), "测试项目 Test Item: 小 米 门板低温工作试验", fontname="china-s")
        # Multi-line wrapped custom term ("极密星舰") in same column
        p1.insert_text((50, 215), "极密", fontname="china-s")
        p1.insert_text((50, 230), "星舰", fontname="china-s")
        pdf.save(source_pdf)

    # 1. Full desensitize_pdf with custom_terms
    terms = ["ZX99", "小米", "极密星舰"]
    full_stats = desensitize_report.desensitize_pdf(source_pdf, full_pdf, tables=True, custom_terms=terms)
    assert full_stats["custom_term_hits"] >= 4
    with pymupdf.open(full_pdf) as fp:
        ft = fp[0].get_text()
    for secret in ("ZX99", "小 米", "极密", "星舰"):
        assert secret not in ft, f"Expected {secret!r} redacted in full_pdf, got:\n{ft}"
    assert "门板低温工作试验" in ft

    # 2. Fast overlay onto base desensitized PDF (reversibility + parity)
    base_stats = desensitize_report.desensitize_pdf(source_pdf, base_pdf, tables=True, custom_terms=None)
    ov_stats = desensitize_report.overlay_pdf_custom_redactions(
        base_pdf, overlaid_pdf, base_meta=base_stats, custom_terms=terms,
    )
    assert ov_stats["custom_term_hits"] >= 4
    with pymupdf.open(overlaid_pdf) as op:
        ot = op[0].get_text()
    for secret in ("ZX99", "小 米", "极密", "星舰"):
        assert secret not in ot, f"Expected {secret!r} redacted in overlaid_pdf, got:\n{ot}"
    assert "门板低温工作试验" in ot

    # Clearing custom_terms restores the base PDF cleanly
    clr_stats = desensitize_report.overlay_pdf_custom_redactions(
        base_pdf, cleared_pdf, base_meta=base_stats, custom_terms=[],
    )
    assert clr_stats["custom_term_hits"] == 0
    with pymupdf.open(cleared_pdf) as cp:
        ct = cp[0].get_text()
    assert "ZX99" in ct and "小 米" in ct

    # 3. DOCX custom_terms inside header table, RETAINED_LABELS adjacent cell, and non-sensitive colon paragraph
    src_docx = tmp_path / "custom.docx"
    out_docx = tmp_path / "custom-out.docx"
    word = Document()
    htbl = word.sections[0].header.add_table(rows=1, cols=2, width=word.sections[0].page_width)
    htbl.cell(0, 0).text = "报告标识"
    htbl.cell(0, 1).text = "内部项目：ZX99"
    word.add_paragraph("试验结论：符合小米企业标准要求")
    btbl = word.add_table(rows=1, cols=2)
    btbl.cell(0, 0).text = "型号规格\nModel type"
    btbl.cell(0, 1).text = "BENCH-ZX99"
    word.save(src_docx)

    d_stats = desensitize_report.desensitize_docx(src_docx, out_docx, custom_terms=["ZX99", "小米"])
    assert d_stats.get("custom_term_hits", 0) >= 3
    checked_doc = Document(str(out_docx))
    all_docx_txt = "\n".join(
        [p.text for p in checked_doc.paragraphs]
        + [c.text for tb in checked_doc.tables for r in tb.rows for c in r.cells]
        + [c.text for tb in checked_doc.sections[0].header.tables for r in tb.rows for c in r.cells]
    )
    assert "ZX99" not in all_docx_txt
    assert "小米" not in all_docx_txt



