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
