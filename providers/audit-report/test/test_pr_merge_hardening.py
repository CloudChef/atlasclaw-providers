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
    doc.update_object(
        xref_cn,
        f"<< /Type /StructElem /S /Figure /ID (fig-cn) "
        f"/Alt {_pdf_utf16be(r'C:\客户资料\样品图.png')} "
        f"/T {_pdf_utf16be(r'D:\委托单位\现场图.jpg')} >>",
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
    assert "app.js?v=36" in index_html
