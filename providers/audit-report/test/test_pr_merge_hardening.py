# -*- coding: utf-8 -*-
"""Regression tests for post-merge hardening across audit-report PRs #68/#71/#74/#77."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "skills" / "audit-report" / "scripts"
API_DIR = ROOT / "api"
for _path in (str(SCRIPTS_DIR), str(API_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import audit_preparation  # noqa: E402
import desensitize_report  # noqa: E402
import evidence_publication  # noqa: E402
import handlers  # noqa: E402
from errors import ProviderError  # noqa: E402


def _pdf_utf16be(text: str) -> str:
    return "<FEFF" + text.encode("utf-16-be").hex().upper() + ">"


def test_desensitize_pdf_strips_figure_alt_and_t_paths_only(tmp_path: Path) -> None:
    src = tmp_path / "source.pdf"
    out = tmp_path / "out.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 200), "Sample test body")
    xref_ascii = doc.get_new_xref()
    doc.update_object(
        xref_ascii,
        "<< /Type /StructElem /S /Figure /ID (fig-ascii) "
        "/Alt (C:\\\\Users\\\\alice\\\\secret.png) "
        "/T (D:\\\\Clients\\\\acme\\\\photo.jpg) >>",
    )
    xref_cn = doc.get_new_xref()
    alt_hex = _pdf_utf16be(r"C:\客户资料\样品图.png")
    t_hex = _pdf_utf16be(r"D:\委托单位\现场图.jpg")
    doc.update_object(
        xref_cn,
        f"<< /Type /StructElem /S /Figure /ID (fig-cn) /Alt {alt_hex} /T {t_hex} >>",
    )
    xref_benign = doc.get_new_xref()
    doc.update_object(
        xref_benign,
        "<< /Type /StructElem /S /Figure /ID (fig-benign) /Alt (Sample photo 1) /T (Figure 1) >>",
    )
    # Anchor the structure elements from the catalog so garbage=4 retains them.
    doc.xref_set_key(
        doc.pdf_catalog(),
        "StructTreeRoot",
        f"<< /Type /StructTreeRoot /K [{xref_ascii} 0 R {xref_cn} 0 R {xref_benign} 0 R] >>",
    )
    doc.save(str(src))
    doc.close()

    desensitize_report.desensitize_pdf(src, out)

    with pymupdf.open(str(out)) as cleaned:
        figures = []
        for xref in range(1, cleaned.xref_length()):
            if cleaned.xref_get_key(xref, "S") == ("name", "/Figure"):
                figures.append((cleaned.xref_get_key(xref, "Alt"), cleaned.xref_get_key(xref, "T")))

    assert len(figures) == 3
    assert (("string", "Sample photo 1"), ("string", "Figure 1")) in figures
    assert figures.count((("null", "null"), ("null", "null"))) == 2


def test_prepare_report_reuses_deterministic_unavailable_supplement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "report.docx"
    source.write_bytes(b"fake-docx-content")
    out_dir = tmp_path / "prepared"
    out_dir.mkdir()
    prepared_pdf = out_dir / "desensitized.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(str(prepared_pdf))
    doc.close()

    base_record = {
        "preparation_version": audit_preparation.PREPARATION_VERSION,
        "pdf": str(prepared_pdf),
        "source_sha256": audit_preparation.file_digest(source),
        "pdf_sha256": audit_preparation.file_digest(prepared_pdf),
        "single_pass_pdf_redaction": True,
        "table_supplement": {"status": "unavailable", "reason": "TimeoutExpired"},
    }
    record_path = out_dir / "preparation.json"
    record_path.write_text(json.dumps(base_record), encoding="utf-8")

    called = {"count": 0}

    def _fail_if_called(*_args, **_kwargs):
        called["count"] += 1
        raise RuntimeError("recompute-triggered")

    monkeypatch.setattr(audit_preparation, "prepare_visual_pdf", _fail_if_called)

    reused = audit_preparation.prepare_report(source, out_dir)
    assert reused["table_supplement"] == {"status": "unavailable", "reason": "TimeoutExpired"}
    assert called["count"] == 0

    transient = dict(base_record, table_supplement={"status": "unavailable", "reason": "renderer_unavailable"})
    record_path.write_text(json.dumps(transient), encoding="utf-8")
    with pytest.raises(RuntimeError, match="recompute-triggered"):
        audit_preparation.prepare_report(source, out_dir)
    assert called["count"] == 1


def test_docx_table_supplement_uses_extended_timeout_and_stored_repack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import docx_table_supplement as dts

    assert dts.SUPPLEMENT_RENDER_TIMEOUT_SECONDS >= 300
    assert audit_preparation.PREPARATION_VERSION >= 14

    src_docx = tmp_path / "sanitized.docx"
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:tbl><w:tblPr><w:tblpPr/></w:tblPr>"
        "<w:tr><w:tc><w:p><w:r><w:t>MissingTokenAlpha</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>MissingTokenBeta</w:t></w:r></w:p></w:tc></w:tr>"
        "</w:tbl></w:body></w:document>"
    )
    import zipfile
    with zipfile.ZipFile(src_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml)
        zf.writestr("word/media/photo.bin", b"0" * 4096)

    audit_pdf = tmp_path / "audit.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Header only")
    doc.save(str(audit_pdf))
    doc.close()

    captured: dict[str, object] = {}

    def _fake_run(cmd, **kwargs):
        captured["timeout"] = kwargs.get("timeout")
        edited = Path(cmd[-1])
        with zipfile.ZipFile(edited) as zf:
            captured["compress_types"] = {info.filename: info.compress_type for info in zf.infolist()}
        raise dts.subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout", 0))

    monkeypatch.setattr("extract_report.find_soffice", lambda: "soffice")
    monkeypatch.setattr(dts.subprocess, "run", _fake_run)

    result = dts.write_table_supplement(src_docx, audit_pdf, tmp_path)
    assert result == {"status": "unavailable", "reason": "TimeoutExpired"}
    assert captured["timeout"] == dts.SUPPLEMENT_RENDER_TIMEOUT_SECONDS
    assert captured["compress_types"] == {
        "word/document.xml": zipfile.ZIP_STORED,
        "word/media/photo.bin": zipfile.ZIP_STORED,
    }


def test_attachment_finding_pages_timeout_kills_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    audit_md = run_dir / "audit.md"
    audit_md.write_text("# Audit\n", encoding="utf-8")
    pdf_path = tmp_path / "final.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n")

    class _HangingProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.killed = False

        async def communicate(self) -> tuple[bytes, bytes]:
            if not self.killed:
                await asyncio.sleep(5)
            return b"", b""

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9

    fake_proc = _HangingProc()

    async def _fake_owned_attachment(_document, _attachment_id, _context):
        return {"file_name": "final.pdf", "sha256": "abc123"}, pdf_path

    async def _fake_create_subprocess_exec(*_args, **_kwargs):
        return fake_proc

    monkeypatch.setattr(handlers, "_owned_attachment", _fake_owned_attachment)
    monkeypatch.setattr(handlers, "_owned_file_exists", lambda _ctx, _p: True)
    monkeypatch.setattr(handlers, "_safe_read_owned_json", lambda _ctx, _p: None)
    monkeypatch.setattr(handlers, "_LOCATE_PAGES_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(handlers.asyncio, "create_subprocess_exec", _fake_create_subprocess_exec)

    document = {"id": "doc-1", "report_path": str(run_dir / "report.docx")}
    with pytest.raises(ProviderError) as exc_info:
        asyncio.run(handlers._attachment_finding_pages(document, "att-1", SimpleNamespace()))

    assert fake_proc.killed is True
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "pdf_locate_timeout"


def test_add_retry_history_notes_skips_finding_missing_from_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    previous = tmp_path / "prev"
    current = tmp_path / "curr"
    for directory in (previous, current):
        (directory / "library").mkdir(parents=True)
        (directory / "library" / "audit-library-snapshot.json").write_text(
            json.dumps({"materials": [{"id": "m1", "sha256": "deadbeef"}]}),
            encoding="utf-8",
        )

    (previous / "audit.md").write_text(
        "### F-R01-0001 [A] 缺失解析详情\n\n"
        "- **规则号**：`R01`\n"
        "- **证据类型**：文字\n"
        "- **页码**：第 2 页\n"
        "- **原文上下文**：\n"
        "  - **问题处**：缺失标题示例\n\n"
        "### F-R02-0001 [B] 正常标题\n\n"
        "- **规则号**：`R02`\n"
        "- **证据类型**：文字\n"
        "- **页码**：第 5 页\n"
        "- **原文上下文**：\n"
        "  - **问题处**：温度记录异常\n",
        encoding="utf-8",
    )
    real_finding_details = evidence_publication._finding_details
    monkeypatch.setattr(
        evidence_publication,
        "_finding_details",
        lambda text: {k: v for k, v in real_finding_details(text).items() if k != "F-R01-0001"},
    )
    (previous / "verification.json").write_text(
        json.dumps({
            "findings": [
                {"id": "F-R01-0001", "rule": "R01", "severity": "A"},
                {"id": "F-R02-0001", "rule": "R02", "severity": "B"},
            ]
        }),
        encoding="utf-8",
    )
    current_md = (
        "| 规则号 | 模块 | 检查项 | 等级 | 结果 | 依据 | 关联问题 |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        "| R01 | 基础 | 规则一 | A | 通过 | 无异常。 | 无 |\n"
        "| R02 | 基础 | 规则二 | B | 通过 | 无异常。 | 无 |\n"
    )

    updated = evidence_publication.add_retry_history_notes(current_md, previous, current)
    assert "第 5 页" in updated
    assert "第 2 页" not in updated


def test_desensitize_pdf_skips_corrupt_or_missing_xref_without_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = tmp_path / "sparse-xref.pdf"
    out = tmp_path / "clean.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 100), "Client Name: SECRET_CO")
    xref_fig = doc.get_new_xref()
    doc.update_object(
        xref_fig,
        "<< /Type /StructElem /S /Figure /Alt (C:\\\\Users\\\\bob\\\\private.png) >>",
    )
    doc.xref_set_key(
        doc.pdf_catalog(),
        "StructTreeRoot",
        f"<< /Type /StructTreeRoot /K [{xref_fig} 0 R] >>",
    )
    doc.set_metadata({"author": "Secret Author", "title": "Private Report"})
    doc.save(str(src))
    doc.close()

    real_open = pymupdf.open
    broken_xref = 2

    def _patched_open(*args, **kwargs):
        opened = real_open(*args, **kwargs)
        orig_get_key = opened.xref_get_key

        def _flaky_get_key(xref, key):
            if xref == broken_xref and key == "S":
                raise RuntimeError(f"code=7: cannot find object in xref ({xref} 0 R)")
            return orig_get_key(xref, key)

        opened.xref_get_key = _flaky_get_key  # type: ignore[method-assign]
        return opened

    monkeypatch.setattr(pymupdf, "open", _patched_open)

    stats = desensitize_report.desensitize_pdf(src, out, tables=True, clear_metadata=True)

    assert stats["skipped_corrupt_xrefs"] >= 1
    assert stats["metadata_cleared"] is True
    assert out.is_file()
    with real_open(str(out)) as cleaned:
        assert "SECRET_CO" not in cleaned[0].get_text()
        assert not (cleaned.metadata or {}).get("author")
        assert not (cleaned.metadata or {}).get("title")
        for xref in range(1, cleaned.xref_length()):
            if cleaned.xref_get_key(xref, "S") == ("name", "/Figure"):
                assert cleaned.xref_get_key(xref, "Alt") == ("null", "null")


def test_desensitize_pdf_fast_tables_handles_wrapped_labels_and_skips_clean_pages(
    tmp_path: Path,
) -> None:
    # Verify wrapped multi-line sensitive label detection directly
    wrapped_lines = [
        {"text": "Vehicle", "rect": pymupdf.Rect(50, 75, 110, 88), "chars": [], "span_texts": ["Vehicle"]},
        {"text": "Model", "rect": pymupdf.Rect(50, 92, 100, 105), "chars": [], "span_texts": ["Model"]},
        {"text": "Part No.", "rect": pymupdf.Rect(290, 82, 350, 95), "chars": [], "span_texts": ["Part No."]},
    ]
    assert desensitize_report._page_needs_table_detection(wrapped_lines, False, []) is True

    src = tmp_path / "multi-page.pdf"
    out = tmp_path / "clean.pdf"
    with pymupdf.open() as pdf:
        # Page 1: sensitive column table (must trigger find_tables and redact via fast cell text)
        p1 = pdf.new_page()
        for x in (40, 280, 540):
            p1.draw_line((x, 60), (x, 240))
        for y in (60, 120, 180, 240):
            p1.draw_line((40, y), (540, y))
        p1.insert_text((55, 92), "Vehicle Model")
        p1.insert_text((295, 92), "Part No.")
        p1.insert_text((55, 155), "SECRET_MODEL_X9")
        p1.insert_text((295, 155), "KEEP-PART-777")
        p1.insert_text((55, 215), "SECRET_MODEL_Z1")
        p1.insert_text((295, 215), "KEEP-PART-888")

        # Page 2: pure data table with no sensitive labels (should skip find_tables cleanly)
        p2 = pdf.new_page()
        for x in (40, 280, 540):
            p2.draw_line((x, 60), (x, 240))
        for y in (60, 120, 180, 240):
            p2.draw_line((40, y), (540, y))
        p2.insert_text((55, 92), "Temp (C)")
        p2.insert_text((295, 92), "85.0")
        p2.insert_text((55, 155), "Humidity (%RH)")
        p2.insert_text((295, 155), "85.0")
        p2.insert_text((55, 215), "Duration (h)")
        p2.insert_text((295, 215), "500")

        # Page 3: technical DUT header table (should skip find_tables and keep measurements)
        p3 = pdf.new_page()
        for x in (40, 280, 540):
            p3.draw_line((x, 60), (x, 200))
        for y in (60, 130, 200):
            p3.draw_line((40, y), (540, y))
        p3.insert_textbox(
            pymupdf.Rect(50, 75, 520, 185),
            "产品端电压  产品工作电流  静态电流  MCU温度\nDUT\n12.5V  35mA  4.2mA  67℃",
            fontname="china-s",
            fontsize=11,
        )
        pdf.save(str(src))

    stats = desensitize_report.desensitize_pdf(src, out, tables=True)

    assert stats["table_pages"] == 1
    with pymupdf.open(str(out)) as cleaned:
        p1_text = cleaned[0].get_text()
        assert "SECRET_MODEL_X9" not in p1_text
        assert "SECRET_MODEL_Z1" not in p1_text
        assert "KEEP-PART-777" in p1_text
        assert "KEEP-PART-888" in p1_text
        assert "85.0" in cleaned[1].get_text()
        assert "500" in cleaned[1].get_text()
        assert "12.5V" in cleaned[2].get_text()
        assert "67℃" in cleaned[2].get_text()


def test_merge_repaired_provenance_fence_preserves_valid_findings_on_truncation() -> None:
    import audit_workflow

    prev_prov = {
        "schema_version": 1,
        "rules": [
            {"rule_id": "R01", "outcome": "通过", "reason": "ok", "evidence_ids": ["EV-1"]},
            {"rule_id": "R27", "outcome": "不通过", "reason": "bad", "evidence_ids": ["EV-2"]},
        ],
        "findings": [
            {"finding_id": "F-001-001", "rule_id": "R01", "disposition": "成立", "reason": "ok", "evidence_ids": ["EV-1"]},
            {"finding_id": "F-013-002", "rule_id": "R27", "disposition": "成立", "reason": "old", "evidence_ids": ["EV-2"]},
        ],
    }
    prev_raw = "# Report\n\n```summary_provenance\n" + json.dumps(prev_prov, ensure_ascii=False) + "\n```"

    # Case 1: retry truncated and omitted `findings` completely
    truncated_retry = (
        "# Report\n\n```summary_provenance\n"
        + json.dumps({"schema_version": 1, "rules": prev_prov["rules"]}, ensure_ascii=False)
        + "\n```"
    )
    merged = audit_workflow._merge_repaired_provenance_fence(truncated_retry, prev_raw, "summary_provenance")
    payload = json.loads(merged.split("```summary_provenance\n", 1)[1].rsplit("\n```", 1)[0])
    assert len(payload["findings"]) == 2
    assert {f["finding_id"] for f in payload["findings"]} == {"F-001-001", "F-013-002"}

    # Case 2: retry returned only the 1 repaired finding
    partial_retry = (
        "# Report\n\n```summary_provenance\n"
        + json.dumps({
            "schema_version": 1,
            "rules": prev_prov["rules"],
            "findings": [
                {"finding_id": "F-013-002", "rule_id": "R27", "disposition": "成立", "reason": "fixed", "evidence_ids": ["EV-2", "EV-9"]},
            ],
        }, ensure_ascii=False)
        + "\n```"
    )
    merged2 = audit_workflow._merge_repaired_provenance_fence(partial_retry, prev_raw, "summary_provenance")
    payload2 = json.loads(merged2.split("```summary_provenance\n", 1)[1].rsplit("\n```", 1)[0])
    by_id = {f["finding_id"]: f for f in payload2["findings"]}
    assert set(by_id) == {"F-001-001", "F-013-002"}
    assert by_id["F-013-002"]["reason"] == "fixed"
    assert audit_workflow._summary_candidate_score(set(), {"F-013-002"}, ["err1"]) < audit_workflow._summary_candidate_score(
        {"R01"}, {"F-001-001", "F-013-002"}, ["err1", "err2"],
    )


def test_validate_delivery_result_allows_zero_docx_images_when_published_md_has_no_images(
    tmp_path: Path,
) -> None:
    import render_docx
    import run_document_audit

    md_path = tmp_path / "audit-report.enriched.md"
    md_path.write_text(
        "# 检测报告审核报告\n\n## 1. 审核结论\n\n**总评：待复核**\n\n## 2. 已确认问题\n\n无已确认问题。\n",
        encoding="utf-8",
    )
    docx_path = tmp_path / "audit-report.docx"
    render_docx.render_docx(md_path, docx_path)
    img_path = tmp_path / "evidence" / "F-R01-0001.png"
    img_path.parent.mkdir(parents=True)
    img_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)

    delivery = {
        "report_format": "docx",
        "report_file": str(docx_path),
        "report_docx": str(docx_path),
        "report_generated_at": "2026-12-14T08:45:56+00:00",
        "published_markdown": str(md_path),
        "errors": [],
        "evidence_errors": [],
        "findings": [
            {
                "id": "F-R01-0001",
                "status": "captured",
                "image": str(img_path),
                "images": [{"image": str(img_path), "reference": "evidence/F-R01-0001.png"}],
            }
        ],
    }
    problems = run_document_audit._validate_delivery_result(delivery, tmp_path, allow_incomplete=True)
    assert "report DOCX structure is invalid" not in problems


def test_report_preview_title_and_ui_subtitle_copy(tmp_path: Path) -> None:
    report_file = tmp_path / "audit-report.docx"
    report_file.write_bytes(b"placeholder")
    document = {
        "file_name": "【20250328】GDTSQ2504004A03- 门板总成.pdf",
        "report_generated_at": "2026-12-14T04:19:21+00:00",
    }
    title = handlers._report_preview_title(document, report_file)
    assert title.startswith("文件审核_【20250328】GDTSQ2504004A03- 门板总成_")
    assert len(title.rsplit("_", 2)[-2]) == 8  # YYYYMMDD

    raw_html = b"<!DOCTYPE html><html><head><title>audit-report.enriched</title></head><body>ok</body></html>"
    updated_html = handlers._replace_html_title(raw_html, title).decode("utf-8")
    assert f"<title>{title}</title>" in updated_html
    assert "audit-report.enriched" not in updated_html

    expected_copy = (
        "您可以上传待检查的文档或报告，选择共享规范、标准、台账或其他参考资料进行核查，"
        "平台会生成包含结论、问题说明及依据的审核报告。"
    )
    app_js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    index_html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    assert expected_copy in app_js
    assert expected_copy in index_html
    import re
    ver_match = re.search(r"app\.js\?v=(\d+)", index_html)
    assert ver_match is not None and int(ver_match.group(1)) >= 36


def test_local_multi_project_dedup_never_merges_same_project_and_precisely_merges_cross() -> None:
    import audit_summary_render as asr

    reviews = [
        {
            "project_id": "2.2",
            "markdown": (
                "| 规则号 | 结果 | 说明 |\n| --- | --- | --- |\n"
                "| R19 | 不通过 | 第381页2台设备校准有效期不一致。 |\n"
                "| R45 | 不通过 | 第20页2个样品缺附着力结果。 |\n"
                "| R10 | 通过 | 日期逻辑正常。 |\n"
                "| R32 | 通过 | 照片正常。 |\n"
                "| R35 | 通过 | 一致性正常。 |\n\n"
                "### F-002-001 [B] 设备DTS-SM-260校准有效期与设备台账不一致\n"
                "- **规则号**：`R19`\n- **等级**：`B · 主要`\n- **页码**：第 381 页\n"
                "- **问题位置**：6.21.9 检测设备表第1行\n- **原文上下文**：DTS-SM-260 有效期 2025-05-01\n\n"
                "### F-002-002 [B] 设备DTS-SM-614校准有效期与设备台账不一致\n"
                "- **规则号**：`R19`\n- **等级**：`B · 主要`\n- **页码**：第 381 页\n"
                "- **问题位置**：6.21.9 检测设备表第2行\n- **原文上下文**：DTS-SM-614 有效期 2025-06-01\n\n"
                "### F-002-003 [A] 样品 2504004A-02007 检测结果缺少附着力项\n"
                "- **规则号**：`R45`\n- **等级**：`A · 严重`\n- **页码**：第 20 页\n"
                "- **问题位置**：第20页 2.2.7 检测结果表，样品 2504004A-02007\n- **原文上下文**：02007 结果4项\n\n"
                "### F-002-004 [A] 样品 2504004A-02008 检测结果缺少附着力项\n"
                "- **规则号**：`R45`\n- **等级**：`A · 严重`\n- **页码**：第 20 页\n"
                "- **问题位置**：第20页 2.2.7 检测结果表，样品 2504004A-02008\n- **原文上下文**：02008 结果4项\n"
            ),
        },
        {
            "project_id": "2.4",
            "markdown": (
                "| 规则号 | 结果 | 说明 |\n| --- | --- | --- |\n"
                "| R19 | 通过 | 设备台账一致。 |\n"
                "| R45 | 通过 | 结果完整。 |\n"
                "| R10 | 不通过 | 第41页2.4检测日期早于封面。 |\n"
                "| R32 | 不通过 | 第53页冲击照片复用。 |\n"
                "| R35 | 不通过 | 第4页2.5行与第62页2.7.2/2.7.6存在不一致。 |\n\n"
                "### F-004-001 [A] 分项检测日期起始早于封面总检测日期\n"
                "- **规则号**：`R10`\n- **等级**：`A · 严重`\n- **页码**：第 41 页\n"
                "- **问题位置**：2.4.5 检测日期 Test Date\n- **原文上下文**：2025-01-21\n\n"
                "### F-004-005 [A] 冲击试验照片跨页完全复用\n"
                "- **规则号**：`R32`\n- **等级**：`A · 严重`\n- **页码**：第 53 页\n"
                "- **问题位置**：第 53 页上方“冲击试验中 Impact testing”照片\n- **原文上下文**：图像哈希相同\n\n"
                "### F-005-001 [B] 2.5项目名称在结论汇总表与目录不一致\n"
                "- **规则号**：`R35`\n- **等级**：`B · 主要`\n- **页码**：第 4 页\n"
                "- **问题位置**：第4页“2. 结论汇总&试验项目信息”表序号2.5行\n- **原文上下文**：2.5 温度交变\n\n"
                "### F-007-002 [B] 方法第2条老化类型写为湿热老化\n"
                "- **规则号**：`R35`\n- **等级**：`B · 主要`\n- **页码**：第 62 页\n"
                "- **问题位置**：2.7.2 检测方法第2条\n- **原文上下文**：湿热老化\n\n"
                "### F-007-003 [B] 检测地点英文写法与封面地址不一致\n"
                "- **规则号**：`R35`\n- **等级**：`B · 主要`\n- **页码**：第 62 页\n"
                "- **问题位置**：2.7.6 检测地点栏英文地址\n- **原文上下文**：XinSiping Road\n"
            ),
        },
    ]
    cross_review = (
        "| 规则号 | 结果 | 说明 |\n| --- | --- | --- |\n"
        "| R10 | 不通过 | 第41页2.4检测日期起点早于封面。 |\n"
        "| R32 | 不通过 | 第53页冲击试验中照片跨页复用。 |\n"
        "| R35 | 不通过 | 第4页2.6/2.7/2.8行及第62页2.7.2不一致。 |\n\n"
        "### F-009-002 [A] 2.4检测日期起点早于封面总检测日期\n"
        "- **规则号**：`R10`\n- **等级**：`A · 严重`\n- **页码**：第 41 页\n"
        "- **问题位置**：第41页 2.4 检测日期行\n- **原文上下文**：2025-01-21\n\n"
        "### F-009-009 [A] 2.4项目内冲击试验中照片跨页完全复用\n"
        "- **规则号**：`R32`\n- **等级**：`A · 严重`\n- **页码**：第 53 页\n"
        "- **问题位置**：第53页上方“冲击试验中 Impact testing”照片\n- **原文上下文**：完全复用\n\n"
        "### F-009-010 [B] 结论汇总中剥离测试项目名称与编号不一致\n"
        "- **规则号**：`R35`\n- **等级**：`B · 主要`\n- **页码**：第 4 页\n"
        "- **问题位置**：第4页“结论汇总&试验项目信息”表 2.6、2.7、2.8 行\n- **原文上下文**：2.6 剥离\n\n"
        "### F-009-012 [B] 2.7长周期热老化项目方法第2条仍描述湿热老化\n"
        "- **规则号**：`R35`\n- **等级**：`B · 主要`\n- **页码**：第 62 页\n"
        "- **问题位置**：第62页 2.7.2 检测方法第2条\n- **原文上下文**：湿热老化\n"
    )

    merges = asr.deduplicate_cross_project_candidates(reviews, cross_review)
    # 1. Exact cross-vs-project duplicates are merged into their project findings
    assert merges == {
        "F-009-002": "F-004-001",
        "F-009-009": "F-004-005",
        "F-009-012": "F-007-002",
    }
    # 2. Same-project multi-findings (R19 p381 x2, R45 p20 x2) and distinct p4 rows (2.5 vs 2.6-2.8) & p62 2.7.6 are NEVER merged
    for kept in ("F-002-001", "F-002-002", "F-002-003", "F-002-004", "F-005-001", "F-007-003", "F-009-010"):
        assert kept not in merges

    # 3. Full local multi-project summary decision builds cleanly with 0 LLM calls
    ruleset = SimpleNamespace(
        ids=["R10", "R19", "R32", "R35", "R45"],
        rules={
            rid: {"id": rid, "module": "审核", "title": f"规则{rid}", "severity": "A" if rid in {"R10", "R32", "R45"} else "B"}
            for rid in ("R10", "R19", "R32", "R35", "R45")
        },
        selection_mode="authorized",
    )
    ev_catalog = {
        f"EV-{rid}": {"reference_id": "REPORT", "rule_ids": [rid], "scope": "project"}
        for rid in ("R10", "R19", "R32", "R35", "R45")
    }
    decision, dec_merges = asr.build_local_summary_decision(
        active_rules=ruleset,
        rule_severities={rid: ruleset.rules[rid]["severity"] for rid in ruleset.ids},
        reviews=reviews,
        cross_review=cross_review,
        evidence_catalog=ev_catalog,
        report_no="GDTSQ2504004A03",
    )
    assert decision is not None
    assert dec_merges == merges
    assert decision["overall_verdict"] == "不通过"
    by_cid = {c["candidate_id"]: c for c in decision["candidate_dispositions"]}
    assert by_cid["F-009-002"]["disposition"] == "withdrawn"
    assert by_cid["F-009-002"]["merged_into"] == "F-004-001"
    assert by_cid["F-009-010"]["disposition"] == "confirmed"
    assert sum(1 for c in decision["candidate_dispositions"] if c["disposition"] == "confirmed") == 10
    assert sum(1 for c in decision["candidate_dispositions"] if c["disposition"] == "withdrawn") == 3
    assert all(rv["outcome"] == "FAIL" for rv in decision["rule_verdicts"])


def test_extract_upstream_finding_cards_strips_trailing_audit_contract_json() -> None:
    """Last finding card in a project/cross review must never absorb trailing audit_contract JSON."""
    import audit_summary_render as asr

    cross_md = (
        "| 规则号 | 结果 | 说明 |\n| --- | --- | --- |\n"
        "| R27 | 不通过 | 页眉“编号编号：”重复。 |\n\n"
        "### F-017-003 [B] 页眉“编号编号：”重复\n"
        "- **规则号**：`R27`\n"
        "- **等级**：`B · 主要`\n"
        "- **页码**：第 5 页\n"
        "- **证据类型**：文字\n"
        "- **问题位置**：第5页页眉左侧报告编号标签\n"
        "- **原文上下文**：\n  - 问题处：「编号编号：」\n"
        "- **对照依据**：第4页同一模板页眉同样写为“编号编号：”。\n"
        "- **不规范说明**：R27禁止同一段落内容重复。结论：成立。\n\n"
        "```audit_contract\n"
        '{"schema_version":1,"rules":[{"rule_id":"R07","evidence":[{"reference_id":"M05","line_start":1,"line_end":2}]},'
        '{"rule_id":"R27","evidence":[{"reference_id":"REPORT","line_start":1,"line_end":5}]}],'
        '"materials":[{"reference_id":"M01","status":"not_used"},{"reference_id":"M07","status":"not_used"}]}\n'
        "```\n"
    )
    cards = asr.extract_upstream_finding_cards([], cross_md)
    assert "F-017-003" in cards
    desc = cards["F-017-003"]["description"]
    assert "R27禁止同一段落内容重复" in desc
    assert "audit_contract" not in desc
    assert "M05" not in desc
    assert "M07" not in desc
    assert "schema_version" not in desc


def test_execute_audit_multi_project_runs_local_deterministic_summary_without_llm(
    tmp_path: Path,
) -> None:
    """End-to-end execute_audit() must run multi-project local summary with 0 summary LLM calls."""
    import asyncio
    import audit_workflow
    from audit_workflow import CURRENT_AUDIT_STAGE

    report_text = (
        "## Page 1\n报告封面 编号编号：GDTSQ-TEST-001\n\n"
        "## Page 2\n2.1 湿热试验\n试验条件：75℃\n页眉 编号编号：GDTSQ-TEST-001\n\n"
        "## Page 3\n2.2 热老化试验\n试验条件：85℃\n结论：合格\n"
    )
    rules = {
        "R27": {
            "id": "R27", "title": "文字重复与错别字", "severity": "B", "module": "文字规范",
            "stage": "project", "scope": "single", "requires": ["text"],
            "check": {"type": "manual"}, "fail_when": "存在明显文字重复",
        },
        "R35": {
            "id": "R35", "title": "前后一致性", "severity": "B", "module": "一致性",
            "stage": "global", "scope": "single", "requires": ["text"],
            "check": {"type": "manual"}, "fail_when": "前后内容矛盾",
        },
    }
    ruleset = SimpleNamespace(
        selection_mode="authorized_documents",
        rules=rules,
        ids=["R27", "R35"],
        severity={"R27": "B", "R35": "B"},
        packs=[],
        skipped_drafts=[],
        builtin_ids=[],
    )

    stages_called: list[str] = []

    async def submit(prompt: str) -> str:
        stage = CURRENT_AUDIT_STAGE.get("")
        stages_called.append(stage)
        if stage.startswith("index"):
            return json.dumps({
                "projects": [
                    {"id": "2.1", "title": "湿热试验", "page_start": 2, "page_end": 2},
                    {"id": "2.2", "title": "热老化试验", "page_start": 3, "page_end": 3},
                ],
                "no_projects_reason": "",
            }, ensure_ascii=False)
        if stage.startswith("project-review:2.1"):
            return (
                "## 项目 2.1 湿热试验\n\n"
                "### 核查依据\n| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n"
                "| R27 | 不通过 | 第1页封面存在“编号编号：”重复。 |\n"
                "| R35 | 通过 | 项目内信息一致。 |\n\n"
                "### 规则核查\n已核对第2页。\n\n"
                "### 项目问题\n"
                "#### F-001-001 [B] 页眉“编号编号：”重复\n"
                "- **规则号**：`R27`\n- **等级**：`B · 主要`\n- **页码**：第 1 页\n"
                "- **证据类型**：文字\n- **问题位置**：第1页封面页眉\n"
                "- **原文上下文**：\n  - 问题处：「编号编号：」\n"
                "- **不规范说明**：字段名“编号”连续重复。\n\n"
                "### 跨项目核查事实索引\n无。\n\n"
                "```audit_contract\n"
                '{"schema_version":1,"rules":['
                '{"rule_id":"R27","reason":"第2页页眉存在编号编号重复","evidence":[{"reference_id":"REPORT","line_start":4,"line_end":6}]},'
                '{"rule_id":"R35","reason":"项目内信息一致","evidence":[{"reference_id":"REPORT","line_start":4,"line_end":6}]}'
                '],"materials":[],"facts":[],"facts_reason":"无需跨项目事实"}\n'
                "```\n"
            )
        if stage.startswith("project-review:2.2"):
            return (
                "## 项目 2.2 热老化试验\n\n"
                "### 核查依据\n| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n"
                "| R27 | 通过 | 未见文字重复。 |\n"
                "| R35 | 通过 | 项目内信息一致。 |\n\n"
                "### 规则核查\n已核对第3页。\n\n"
                "### 项目问题\n无成立问题。\n\n"
                "### 跨项目核查事实索引\n无。\n\n"
                "```audit_contract\n"
                '{"schema_version":1,"rules":['
                '{"rule_id":"R27","reason":"第3页未见文字重复","evidence":[{"reference_id":"REPORT","line_start":8,"line_end":9}]},'
                '{"rule_id":"R35","reason":"项目内信息一致","evidence":[{"reference_id":"REPORT","line_start":8,"line_end":9}]}'
                '],"materials":[],"facts":[],"facts_reason":"无需跨项目事实"}\n'
                "```\n"
            )
        if stage.startswith("cross"):
            return (
                "## 公共页与跨项目核查\n\n"
                "| 规则号 | 结果 | 依据/限制 |\n| --- | --- | --- |\n"
                "| R27 | 不通过 | 第1页封面存在“编号编号：”重复。 |\n"
                "| R35 | 通过 | 封面与正文一致。 |\n\n"
                "### F-003-001 [B] 页眉“编号编号：”重复\n"
                "- **规则号**：`R27`\n- **等级**：`B · 主要`\n- **页码**：第 1 页\n"
                "- **证据类型**：文字\n- **问题位置**：第1页封面页眉\n"
                "- **原文上下文**：\n  - 问题处：「编号编号：」\n"
                "- **不规范说明**：页眉字段名“编号”连续重复。\n\n"
                "```audit_contract\n"
                '{"schema_version":1,"rules":['
                '{"rule_id":"R27","reason":"第1页封面存在编号编号重复","evidence":[{"reference_id":"REPORT","line_start":1,"line_end":2}]},'
                '{"rule_id":"R35","reason":"封面与正文一致","evidence":[{"reference_id":"REPORT","line_start":1,"line_end":2}]}'
                '],"materials":[],"facts":[],"facts_reason":"公共页核查无需额外事实"}\n'
                "```\n"
            )
        raise AssertionError(f"Unexpected LLM stage called (summary must run locally!): {stage!r}")

    result = asyncio.run(
        audit_workflow.execute_audit(
            report_text, [], 3, submit, tmp_path, ruleset=ruleset,
        )
    )
    assert not any(s.startswith("summary") for s in stages_called), stages_called
    manifest = json.loads((tmp_path / "workflow.json").read_text(encoding="utf-8"))
    summ = manifest["summary"]
    assert summ["mode"] == "local_deterministic_summary"
    assert summ["status"] == "complete"
    assert "local_summary_fallback_reason" not in summ
    assert summ["dedup_merged_count"] == 1
    assert isinstance(summ.get("duration_seconds"), (int, float)) and summ["duration_seconds"] >= 0
    assert "audit_contract" not in result
    assert "编号编号" in result
