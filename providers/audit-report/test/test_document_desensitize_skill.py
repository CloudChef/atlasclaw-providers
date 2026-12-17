# -*- coding: utf-8 -*-
"""Tests for the `document-desensitize` skill under providers/audit-report/skills and audit-report integration."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import openpyxl
import pymupdf
import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[3]
PROVIDER_ROOT = Path(__file__).resolve().parents[1]
AUDIT_SCRIPTS = PROVIDER_ROOT / "skills" / "audit-report" / "scripts"
TOP_LEVEL_DUPLICATE = REPO_ROOT / "skills" / "document-desensitize"
BUNDLED_SKILL = PROVIDER_ROOT / "skills" / "document-desensitize"

if str(AUDIT_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(AUDIT_SCRIPTS))


def test_desensitize_skill_lives_canonically_under_audit_report_provider() -> None:
    """Ensure document-desensitize is maintained in a single canonical copy under providers/audit-report/skills."""
    assert BUNDLED_SKILL.is_dir(), f"Missing skill directory: {BUNDLED_SKILL}"
    assert not TOP_LEVEL_DUPLICATE.exists(), f"Unexpected duplicate top-level skill directory: {TOP_LEVEL_DUPLICATE}"
    required_files = [
        "SKILL.md",
        "references/desensitization-policy.json",
        "references/ocr-model-guide.md",
        "scripts/desensitize_core.py",
        "scripts/desensitize_report.py",
        "scripts/desensitize_spreadsheet.py",
        "scripts/desensitize_text.py",
        "scripts/desensitize_visual.py",
        "scripts/desensitize_bundle.py",
    ]
    for rel in required_files:
        assert (BUNDLED_SKILL / rel).is_file(), f"Missing required skill file: {rel}"


def test_skill_loader_priority_and_backward_compatible_shim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import desensitize_skill_loader as loader
    import desensitize_report as shim

    # Default resolves to provider-bundled skill inside providers/audit-report/skills/document-desensitize
    monkeypatch.delenv("ATLASCLAW_DESENSITIZE_SKILL_DIR", raising=False)
    assert loader.resolve_desensitize_skill_dir().resolve() == BUNDLED_SKILL.resolve()

    # Env override takes highest priority
    custom_dir = tmp_path / "custom-desens"
    (custom_dir / "scripts").mkdir(parents=True)
    (custom_dir / "scripts" / "desensitize_bundle.py").write_text("# stub\n", encoding="utf-8")
    monkeypatch.setenv("ATLASCLAW_DESENSITIZE_SKILL_DIR", str(custom_dir))
    assert loader.resolve_desensitize_skill_dir().resolve() == custom_dir.resolve()

    # Legacy shim preserves all expected public & helper attributes
    for attr in ("desensitize_pdf", "desensitize_docx", "ALL_LABELS", "EXCLUDE_KEYWORDS", "_page_needs_table_detection", "_cell_text_from_lines"):
        assert hasattr(shim, attr), f"Missing re-exported symbol: {attr}"


def test_pdf_custom_terms_manual_boxes_pii_and_whitelist_preservation(tmp_path: Path) -> None:
    import desensitize_report as dr

    src_pdf = tmp_path / "raw_report.pdf"
    out_pdf = tmp_path / "desensitized.pdf"

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 100), "Report No: GDTSQ2504004A03", fontsize=11)
    page.insert_text((50, 130), "Client: SecretAutoCorp", fontsize=11)
    page.insert_text((50, 160), "Tel: 13812345678  Email: alice@secretauto.com", fontsize=11)
    page.insert_text((50, 190), "Project code: StarRiverX9  Sample No: 02007", fontsize=11)
    page.insert_text((50, 220), "LOGO_WATERMARK_TOP", fontsize=11)
    page.insert_text((50, 260), "Lab: TestingLabCo  DTS-SM-097  2026-12-31", fontsize=11)
    # Draw a signature label + bordered cell below with signer text
    page.draw_rect(pymupdf.Rect(50, 320, 180, 345))
    page.draw_rect(pymupdf.Rect(50, 345, 180, 385))
    page.insert_text((70, 336), "Prepared by", fontsize=10)
    page.insert_text((70, 368), "ZhangSan", fontsize=10)
    doc.set_metadata({"author": "SecretAuthor", "title": "Confidential"})
    doc.save(src_pdf)
    doc.close()

    # Manual box covering LOGO_WATERMARK_TOP around y=208..228 -> normalized ~[0.07, 0.245, 0.45, 0.275]
    stats = dr.desensitize_pdf(
        src_pdf,
        out_pdf,
        tables=True,
        clear_metadata=True,
        custom_terms=["StarRiverX9"],
        manual_boxes=[{"page": 1, "bbox": [0.07, 0.245, 0.45, 0.275]}],
        scan_residual=True,
    )
    assert out_pdf.is_file()
    assert stats["metadata_cleared"] is True
    assert stats["manual_redacted_boxes"] == 1
    assert any(s["field"].startswith("Prepared") and s["present"] is True for s in stats["signature_presence"])
    # Ensure zero signer PII in signature_presence metadata
    assert "ZhangSan" not in json.dumps(stats["signature_presence"], ensure_ascii=False)

    with pymupdf.open(out_pdf) as cleaned:
        txt = cleaned[0].get_text("text")
        assert "SecretAutoCorp" not in txt
        assert "13812345678" not in txt
        assert "alice@secretauto.com" not in txt
        assert "StarRiverX9" not in txt
        assert "LOGO_WATERMARK_TOP" not in txt
        assert "ZhangSan" not in txt
        # Whitelisted technical data must remain intact
        assert "GDTSQ2504004A03" in txt
        assert "02007" in txt
        assert "DTS-SM-097" in txt
        assert "2026-12-31" in txt
        assert cleaned.metadata.get("author") in ("", None)


def test_spreadsheet_desensitization_redacts_sensitive_cols_and_preserves_ledger_whitelist(tmp_path: Path) -> None:
    from desensitize_skill_loader import load_desensitize_module

    ds = load_desensitize_module("desensitize_spreadsheet")
    src_xlsx = tmp_path / "ledger.xlsx"
    out_xlsx = tmp_path / "ledger_desens.xlsx"

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "台账"
    ws.append(["设备编号", "设备名称", "校准有效期", "联系人", "手机号", "供应商"])
    ws.append(["DTS-SM-097", "恒温恒湿箱", "2027-01-26", "王小明", "13900001111", "某某秘密供应有限公司"])
    ws2 = wb.create_sheet("委托单")
    ws2.append(["委托单位", "星辰汽车有限公司"])
    ws2.append(["试验单位名称", "帅测（上海）检测技术有限公司"])
    ws2.append(["试验单位地址", "上海市奉贤区新四平公路 2779 号"])
    ws2.append(["报告编号", "GDTSQ2509522A01C"])
    ws2.append(["备注", "紧急联系 test@client.cn (+86)-21-57531080 项目Alpha"])
    wb.properties.creator = "PrivateEngineer"
    wb.save(src_xlsx)
    wb.close()

    stats = ds.desensitize_spreadsheet(src_xlsx, out_xlsx, custom_terms=["项目Alpha"], enable_ocr_images=False)
    assert out_xlsx.is_file()
    assert stats["metadata_cleared"] is True
    assert stats["redacted_columns"] >= 3
    assert stats["redacted_cells"] >= 6

    wb_out = openpyxl.load_workbook(out_xlsx)
    try:
        assert wb_out.properties.creator in ("", None)
        s1 = wb_out["台账"]
        # Whitelist preserved
        assert s1["A2"].value == "DTS-SM-097"
        assert s1["B2"].value == "恒温恒湿箱"
        assert s1["C2"].value == "2027-01-26"
        # Sensitive columns redacted
        assert s1["D2"].value == "[已脱敏]"
        assert s1["E2"].value == "[已脱敏]"
        assert s1["F2"].value == "[已脱敏]"

        s2 = wb_out["委托单"]
        assert s2["B1"].value == "[已脱敏]"
        assert s2["B2"].value == "[已脱敏]"
        assert s2["B3"].value == "[已脱敏]"
        assert s2["B4"].value == "GDTSQ2509522A01C"
        assert "test@client.cn" not in str(s2["B5"].value)
        assert "57531080" not in str(s2["B5"].value)
        assert "项目Alpha" not in str(s2["B5"].value)
    finally:
        wb_out.close()


def test_text_desensitization_and_residual_scanner(tmp_path: Path) -> None:
    from desensitize_skill_loader import load_desensitize_module

    dt = load_desensitize_module("desensitize_text")
    src = tmp_path / "notes.md"
    out = tmp_path / "notes_desens.md"
    src.write_text(
        "- **委托单位**：蓝鲸科技有限公司\n"
        "- **试验单位名称**：帅测（上海）检测技术有限公司\n"
        "- **试验单位地址**：上海市奉贤区新四平公路 2779 号\n"
        "- **联系人**：李雷 13788889999 (+86)-21-57531080 lilei@whale.com\n"
        "- **报告编号**：GDTSQ2509522A01C\n"
        '{"Client": "BlueWhale", "Report No": "GDTSQ2509522A01C"}\n'
        "正文提及大客户蓝鲸科技、帅测（上海）检测技术有限公司及中国上海市奉贤区新四平公路2779号。\n",
        encoding="utf-8",
    )
    stats = dt.desensitize_text_file(src, out, custom_terms=["蓝鲸科技"])
    txt = out.read_text(encoding="utf-8")
    assert "蓝鲸科技" not in txt
    assert "帅测" not in txt
    assert "新四平公路" not in txt
    assert "13788889999" not in txt
    assert "57531080" not in txt
    assert "lilei@whale.com" not in txt
    assert "BlueWhale" not in txt
    # Whitelisted items remain intact
    assert "GDTSQ2509522A01C" in txt
    assert stats["redacted_lines"] >= 5


def test_visual_image_desensitization_ocr_mask_undo_and_manual_box(tmp_path: Path) -> None:
    from desensitize_skill_loader import load_desensitize_module

    dv = load_desensitize_module("desensitize_visual")
    src_img = tmp_path / "photo.png"
    out_img = tmp_path / "photo_desens.png"

    # Bright white 200x200 image with PNG metadata chunk
    img = Image.new("RGB", (200, 200), (255, 255, 255))
    from PIL import PngImagePlugin
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Author", "SecretPhotographer")
    img.save(src_img, pnginfo=meta)

    def fake_ocr(_pil_img):
        return [
            {"text": "13800138000", "confidence": 0.96, "bbox": [0.1, 0.1, 0.4, 0.2]},     # Sensitive mobile -> MUST mask
            {"text": "02007", "confidence": 0.98, "bbox": [0.1, 0.4, 0.3, 0.5]},           # Whitelisted sample ID -> MUST NOT mask
            {"text": "75.0℃", "confidence": 0.95, "bbox": [0.5, 0.4, 0.7, 0.5]},           # Whitelisted temp -> MUST NOT mask
            {"text": "客户机密代号K9", "confidence": 0.92, "bbox": [0.1, 0.7, 0.5, 0.8]},  # Custom term -> MUST mask
        ]

    res1 = dv.desensitize_image(
        src_img,
        out_img,
        custom_terms=["客户机密代号K9"],
        enable_ocr=True,
        ocr_runner=fake_ocr,
        manual_boxes=[{"bbox": [0.6, 0.6, 0.9, 0.9], "reason": "手画涂黑车标"}],
    )
    assert res1["ocr_status"] == "ok"
    assert res1["ocr_masked_boxes"] == 2
    assert res1["manual_boxes"] == 1
    assert res1["metadata_cleared"] is True

    with Image.open(out_img) as check_img:
        assert "Author" not in check_img.info
        # Masked mobile area (50, 30) -> dark redaction pixel
        assert check_img.getpixel((50, 30)) == (15, 23, 42)
        # Whitelisted sample ID area (40, 90) -> preserved white
        assert check_img.getpixel((40, 90)) == (255, 255, 255)
        # Manual redaction area (150, 150) -> dark redaction pixel
        assert check_img.getpixel((150, 150)) == (15, 23, 42)

    # Undo one OCR box (simulating user disabling a false positive) -> pixels restored!
    ocr_box_id = next(b["box_id"] for b in res1["boxes"] if b["source"] == "ocr")
    out_img_undo = tmp_path / "photo_undo.png"
    res2 = dv.desensitize_image(
        src_img,
        out_img_undo,
        custom_terms=["客户机密代号K9"],
        enable_ocr=True,
        ocr_runner=fake_ocr,
        disabled_box_ids={ocr_box_id},
    )
    assert res2["ocr_masked_boxes"] == 1
    assert res2["ocr_disabled_boxes"] == 1
    assert res2["desensitized_sha256"] != res1["desensitized_sha256"]
    with Image.open(out_img_undo) as check_undo:
        assert check_undo.getpixel((50, 30)) == (255, 255, 255)

    # Without models and without runner -> explicit models_unavailable (never silent fake OK)
    res_no_model = dv.desensitize_image(
        src_img,
        tmp_path / "photo_nomodel.png",
        enable_ocr=True,
        ocr_model_dir=tmp_path / "nonexistent-models",
    )
    assert res_no_model["ocr_status"] == "models_unavailable"


def test_bundle_builder_and_visual_pdf_compliance(tmp_path: Path) -> None:
    import audit_preparation
    from desensitize_skill_loader import load_desensitize_module

    db = load_desensitize_module("desensitize_bundle")

    # 1. Create synthetic report PDF, pre-desensitized standard, and attachment
    rpt = tmp_path / "report.pdf"
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((50, 80), "Client: AcmeMotors  Report No: GDTSQ001")
    d.save(rpt)
    d.close()

    pre_std = tmp_path / "std_pre.txt"
    pre_std.write_text("GB/T 12345-2025 标准条款", encoding="utf-8")

    att = tmp_path / "order.txt"
    att.write_text("联系人：赵六 13611112222\n报告编号：GDTSQ001\n", encoding="utf-8")

    bundle = db.build_desensitization_bundle(
        [
            {"item_id": "report-main", "category": "report", "path": rpt, "file_name": "report.pdf"},
            {
                "item_id": "std-1",
                "category": "standard",
                "path": pre_std,
                "file_name": "GB12345.txt",
                "pre_desensitized": True,
                "pre_desensitized_meta": {"source_sha256": "abc", "stats": {"cached": True}},
            },
            {"item_id": "att-1", "category": "attachment", "path": att, "file_name": "order.txt"},
        ],
        tmp_path / "bundle",
        enable_ocr=False,
    )
    assert len(bundle["items"]) == 3
    assert len(bundle["bundle_sha256"]) == 64
    std_item = next(i for i in bundle["items"] if i["item_id"] == "std-1")
    assert std_item["reused_pre_desensitized"] is True
    att_item = next(i for i in bundle["items"] if i["item_id"] == "att-1")
    assert "13611112222" not in Path(att_item["desensitized_path"]).read_text(encoding="utf-8")

    # 2. Verify prepare_visual_pdf uses desensitized PDF when provided (closes raw visual PDF leak)
    rpt_item = next(i for i in bundle["items"] if i["item_id"] == "report-main")
    vis = audit_preparation.prepare_visual_pdf(
        rpt,
        tmp_path / "vis_cache",
        desensitized_pdf=rpt_item["desensitized_path"],
    )
    assert vis["desensitized"] is True
    assert Path(vis["pdf"]).resolve() == Path(rpt_item["desensitized_path"]).resolve()
    assert vis["source_sha256"] == rpt_item["desensitized_sha256"]


def test_skill_loader_works_in_fresh_python_process() -> None:
    import subprocess
    import sys

    script_dir = str(Path(__file__).resolve().parents[1] / "skills" / "audit-report" / "scripts")
    code = (
        f"import sys; sys.path.insert(0, {script_dir!r}); "
        "import desensitize_skill_loader as loader; "
        "m = loader.load_desensitize_module('desensitize_bundle'); "
        "assert hasattr(m, 'build_desensitization_bundle'); "
        "print(loader.resolve_desensitize_skill_dir())"
    )
    proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, f"Fresh python import failed: {proc.stderr}"
    assert "document-desensitize" in proc.stdout


def test_floating_table_docx_normalizes_body_and_nested_tblppr_for_libreoffice(tmp_path: Path) -> None:
    import json
    import zipfile
    import audit_preparation
    import audit_project_prompts
    import extract_report
    import run_document_audit

    # 1. Plain inline DOCX stays untouched
    inline_docx = tmp_path / "inline.docx"
    with zipfile.ZipFile(inline_docx, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:tbl><w:tblPr/><w:tr><w:tc><w:p/></w:tc></w:tr></w:tbl></w:body></w:document>",
        )
    stage_1 = tmp_path / "s1"
    stage_1.mkdir()
    assert extract_report._prepare_docx_for_libreoffice(inline_docx, stage_1) == inline_docx

    # 2. Top-level AND nested <w:tc>//<w:tbl> <w:tblpPr/> are stripped so LibreOffice splits multi-page
    #    tables before the page footer instead of overlapping footers or looping in SplitFly; any
    #    <w:doNotBreakWrappedTables/> in word/settings.xml is also removed, while textbox <w:txbxContent>
    #    tables and media binaries stay intact.
    floating_docx = tmp_path / "floating.docx"
    with zipfile.ZipFile(floating_docx, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>"
            '<w:tbl><w:tblPr><w:tblpPr w:tblpX="962" w:tblpY="100"/></w:tblPr>'
            "<w:tr><w:tc>"
            '<w:tbl><w:tblPr><w:tblpPr w:tblpX="1102" w:tblpY="225"/></w:tblPr>'
            "<w:tr><w:tc><w:p/></w:tc></w:tr></w:tbl>"
            "</w:tc></w:tr></w:tbl>"
            "<w:p><w:r><w:txbxContent>"
            '<w:tbl><w:tblPr><w:tblpPr w:tblpX="50" w:tblpY="50"/></w:tblPr>'
            "<w:tr><w:tc><w:p/></w:tc></w:tr></w:tbl>"
            "</w:txbxContent></w:r></w:p>"
            "</w:body></w:document>",
        )
        zf.writestr(
            "word/settings.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:zoom w:percent="100"/>'
            "<w:compat><w:doNotBreakWrappedTables/></w:compat>"
            "</w:settings>",
        )
        zf.writestr("word/media/img1.bin", b"0123456789" * 100)
    stage_2 = tmp_path / "s2"
    stage_2.mkdir()
    prepared = extract_report._prepare_docx_for_libreoffice(floating_docx, stage_2)
    assert prepared != floating_docx and prepared.name == "floating.docx"
    with zipfile.ZipFile(prepared) as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")
        settings_xml = zf.read("word/settings.xml").decode("utf-8")
        assert 'tblpX="962"' not in doc_xml
        assert 'tblpX="1102"' not in doc_xml
        assert 'tblpX="50"' in doc_xml
        assert "doNotBreakWrappedTables" not in settings_xml
        assert zf.read("word/media/img1.bin") == b"0123456789" * 100

    # 3. Stale v1 visual-source.meta.json (without visual_source_version == VISUAL_SOURCE_VERSION) regenerates
    vis_cache = tmp_path / "vis-cache-stale"
    vis_cache.mkdir()
    old_pdf = vis_cache / "visual-source.pdf"
    d_old = pymupdf.open()
    d_old.new_page()
    d_old.save(old_pdf)
    d_old.close()
    (vis_cache / "visual-source.meta.json").write_text(
        json.dumps({
            "source_sha256": audit_preparation.file_digest(floating_docx),
            "page_count": 1,
            "conversion_renderer": "LibreOffice",
        }),
        encoding="utf-8",
    )
    regen_calls = 0
    orig_convert = extract_report.convert_office

    def fake_convert(_src: Path, out_dir: Path, _target: str):
        nonlocal regen_calls
        regen_calls += 1
        out_p = out_dir / "regen.pdf"
        d_new = pymupdf.open()
        d_new.new_page()
        d_new.new_page()
        d_new.save(out_p)
        d_new.close()
        return out_p, ""

    extract_report.convert_office = fake_convert
    try:
        refreshed = audit_preparation.prepare_visual_pdf(floating_docx, vis_cache)
        assert regen_calls == 1 and refreshed["cached"] is False and refreshed["page_count"] == 2
        reused = audit_preparation.prepare_visual_pdf(floating_docx, vis_cache)
        assert regen_calls == 1 and reused["cached"] is True and reused["page_count"] == 2
    finally:
        extract_report.convert_office = orig_convert

    # 4. Source pagination context and review contracts guard against DOCX->PDF footer-overlap false positives
    ctx = run_document_audit._source_pagination_context({
        "source_format": "docx",
        "conversion_renderer": "LibreOffice",
        "pagination_matches_source": False,
        "pagination_basis": "converted_docx_pdf_physical_page_index",
        "prepared_page_count": 84,
    })
    assert "表格与页眉/页脚叠压" in ctx
    assert "DOCX 转 PDF 渲染器" in ctx
    vis_prompt = audit_project_prompts.build_visual_prompt("## Page 1\ntext", [1], [], page_count=1)
    proj_prompt = audit_project_prompts.build_project_prompt(
        {"id": "6.9", "title": "自由跌落", "page_start": 36, "page_end": 36},
        "## Page 36\ntext", "", [], 84,
    )
    assert "表格与页眉/页脚文字叠压" in vis_prompt
    assert "表格与页眉/页脚叠压" in proj_prompt


def test_enterprise_standard_cover_company_names_auto_redacted_and_residual_deduped(tmp_path: Path) -> None:
    import desensitize_report as dr
    from desensitize_skill_loader import load_desensitize_module

    dc = load_desensitize_module("desensitize_core")
    pol = dc.load_policy("lab-audit-report")

    # 1. Corporate standard PDF cover without explicit "委托单位:" labels (like Q-JLY J7111172B-2025)
    src_pdf = tmp_path / "enterprise_standard.pdf"
    out_pdf = tmp_path / "enterprise_standard_desens.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 80), "浙江吉利控股集团企业标准", fontname="china-s", fontsize=14)
    page.insert_text((50, 120), "Q/JLY J7111172B-2025 汽车内饰覆膜工艺产品技术要求", fontname="china-s", fontsize=12)
    page.insert_text((50, 160), "2025-10-30 发布    2026-01-30 实施", fontname="china-s", fontsize=11)
    page.insert_text((50, 220), "浙江吉利汽车研究院有限公司 发布", fontname="china-s", fontsize=16)
    page.insert_text((50, 260), "Issued by Zhejiang Geely Automobile Research Institute Co.，Ltd.", fontname="helv", fontsize=11)
    page.insert_text((50, 310), "本标准由浙江吉利汽车研究院有限公司提出并归口。", fontname="china-s", fontsize=11)
    page.insert_text((50, 350), "第三方比对机构：帅测（上海）检测技术有限公司 / SGS Testing Laboratory Co., Ltd.", fontname="china-s", fontsize=9)
    page.insert_text((50, 390), "试验单位地址：上海市奉贤区新四平公路 2779 号  No. 2779, Xinsiping Road, Fengxian District, Shanghai, China", fontname="china-s", fontsize=9)
    page.insert_text((50, 420), "电话：(+86)-21-57531080  整车项目：（Seres）V32", fontname="china-s", fontsize=9)
    doc.save(src_pdf)
    doc.close()

    stats = dr.desensitize_pdf(src_pdf, out_pdf, tables=True, scan_residual=True)
    assert stats["redacted_regions"] >= 7
    assert stats["residual_warnings"] == []

    with pymupdf.open(out_pdf) as cleaned:
        txt = cleaned[0].get_text("text")
        assert "浙江吉利" not in txt
        assert "研究院有限公司" not in txt
        assert "Zhejiang Geely" not in txt
        assert "Research Institute Co." not in txt
        assert "帅测" not in txt
        assert "SGS Testing Laboratory" not in txt
        assert "新四平公路" not in txt
        assert "Xinsiping Road" not in txt
        assert "57531080" not in txt
        assert "Seres" not in txt
        # Standard code, dates, and title technical terms remain intact
        assert "Q/JLY J7111172B-2025" in txt
        assert "汽车内饰覆膜工艺产品技术要求" in txt
        assert "2025-10-30" in txt and "2026-01-30" in txt

    # 2. Same-page residual warnings deduplicate identical matches on different lines of the same page
    dup_warns = dc.scan_residual_risks(
        "抬头：某某未脱敏汽车部件有限公司\n正文中间说明\n落款：某某未脱敏汽车部件有限公司 发布\n",
        pol,
        location="第 1 页",
    )
    assert len(dup_warns) == 1
    assert dup_warns[0]["location"] == "第 1 页"
    assert dup_warns[0]["occurrences"] == 2
    assert "共 2 处" in dup_warns[0]["reason"]


def test_dut_inline_prose_skips_expensive_table_detection_and_repeated_watermarks_ocr_once(tmp_path: Path) -> None:
    import io
    import desensitize_report as dr

    # 1. Technical 'DUT 操作模式' and mid-sentence '1）将DUT 固定在工装上' must NOT trigger find_tables(),
    #    while actual sensitive table cell labels ('零件名称', standalone 'DUT' column) MUST trigger find_tables().
    tech_lines = [
        {
            "text": "DUT 操作模式",
            "rect": pymupdf.Rect(60, 120, 160, 136),
            "span_texts": ["DUT", "操作模式"],
            "span_items": [("DUT", pymupdf.Rect(60, 120, 84, 136)), ("操作模式", pymupdf.Rect(86, 120, 160, 136))],
        },
        {
            "text": "1）将DUT 固定在工装（安装板）上再一起固定于试验台；",
            "rect": pymupdf.Rect(60, 160, 380, 176),
            "span_texts": ["1）将", "DUT", "固定在工装（安装板）上再一起固定于试验台；"],
            "span_items": [
                ("1）将", pymupdf.Rect(60, 160, 88, 176)),
                ("DUT", pymupdf.Rect(88, 160, 112, 176)),
                ("固定在工装（安装板）上再一起固定于试验台；", pymupdf.Rect(114, 160, 380, 176)),
            ],
        },
        {
            "text": "电话：(+86)-21-57531080，传真：(+86)-21-37520069",
            "rect": pymupdf.Rect(60, 780, 420, 795),
            "span_texts": ["电话：(+86)-21-57531080，传真：(+86)-21-37520069"],
            "span_items": [("电话：(+86)-21-57531080，传真：(+86)-21-37520069", pymupdf.Rect(60, 780, 420, 795))],
        },
    ]
    hints = [(l["text"], l["rect"]) for l in tech_lines]
    assert dr._page_needs_table_detection(tech_lines, True, hints) is False

    # Standalone merged two-column cell '[DUT]   [保密总成]' with >=6pt column gap MUST still trigger table detection
    real_dut_cell_lines = [
        {
            "text": "DUT 保密总成",
            "rect": pymupdf.Rect(60, 200, 240, 216),
            "span_texts": ["DUT", "保密总成"],
            "span_items": [("DUT", pymupdf.Rect(60, 200, 84, 216)), ("保密总成", pymupdf.Rect(140, 200, 240, 216))],
        }
    ]
    assert dr._page_needs_table_detection(real_dut_cell_lines, False, [(l["text"], l["rect"]) for l in real_dut_cell_lines]) is True

    # 2. Benign repeated body watermark image xref across 4 pages is OCR-scanned only ONCE (saving 3x rasterizations)
    wm_buf = io.BytesIO()
    Image.new("RGB", (120, 60), (245, 245, 245)).save(wm_buf, format="PNG")
    wm_bytes = wm_buf.getvalue()

    pdf_in = tmp_path / "watermarked.pdf"
    pdf_out = tmp_path / "watermarked_desens.pdf"
    doc = pymupdf.open()
    first_xref = None
    for idx in range(4):
        p = doc.new_page(width=595, height=842)
        p.insert_text((60, 140), f"Test Item {idx + 1}: 75.0C  OK", fontsize=11)
        if first_xref is None:
            first_xref = p.insert_image(pymupdf.Rect(180, 320, 410, 480), stream=wm_bytes)
        else:
            p.insert_image(pymupdf.Rect(180, 320, 410, 480), xref=first_xref)
    doc.save(pdf_in)
    doc.close()

    ocr_call_count = 0

    def counting_benign_ocr(_img):
        nonlocal ocr_call_count
        ocr_call_count += 1
        return [{"text": "GDTS", "confidence": 0.99, "bbox": [0.3, 0.4, 0.6, 0.5]}]

    stats = dr.desensitize_pdf(
        pdf_in,
        pdf_out,
        tables=True,
        enable_ocr=True,
        ocr_runner=counting_benign_ocr,
        scan_residual=True,
    )
    assert ocr_call_count == 1
    assert stats["residual_scanned"] is True




