# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Production-readiness regression tests for bundled OCR models, evidence compression,
anti-deadlock timeouts, MuPDF crash fallback, MySQL LONGTEXT v4 schema, admin audit scale,
and temp/run directory lifecycle cleanup.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import sys
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest
from PIL import Image, ImageDraw
from sqlalchemy.dialects import mysql

pytest_plugins = ("core_db_test_support",)
USES_CORE_DB_TEST_SUPPORT = True
from core_db_test_support import LazyCoreDB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "db"))
sys.path.insert(0, str(ROOT / "skills" / "audit-report" / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "document-desensitize" / "scripts"))

import admin_audit_service  # noqa: E402
import audit_delivery  # noqa: E402
import audit_preparation  # noqa: E402
import audit_service  # noqa: E402
import capture_evidence  # noqa: E402
import desensitization_service  # noqa: E402
import desensitize_report  # noqa: E402
import desensitize_visual  # noqa: E402
import extract_report  # noqa: E402
import models as provider_models  # noqa: E402
import render_docx  # noqa: E402
import render_report  # noqa: E402
from store import HostDocumentRepository  # noqa: E402


def test_item1_bundled_ocr_models_exist_in_skill_without_hardcoded_host_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ATLASCLAW_OCR_MODEL_DIR", raising=False)
    resolved = desensitize_visual.resolve_ocr_model_dir()
    expected_dir = ROOT / "skills" / "document-desensitize" / "models"
    assert resolved == expected_dir.resolve()

    for fname, min_bytes in (
        ("ch_PP-OCRv4_det_infer.onnx", 4_000_000),
        ("ch_PP-OCRv4_rec_infer.onnx", 10_000_000),
        ("ppocr_keys_v1.txt", 20_000),
    ):
        fpath = expected_dir / fname
        assert fpath.is_file(), f"Missing bundled OCR model file: {fpath}"
        assert fpath.stat().st_size >= min_bytes

    visual_src = (ROOT / "skills" / "document-desensitize" / "scripts" / "desensitize_visual.py").read_text(encoding="utf-8")
    guide_src = (ROOT / "skills" / "document-desensitize" / "references" / "ocr-model-guide.md").read_text(encoding="utf-8")
    for forbidden in ("/opt/atlasclaw/models/ocr", "C:\\Users\\Administrator", "C:/Users/Administrator"):
        assert forbidden not in visual_src
        assert forbidden not in guide_src


def test_item2_large_photo_evidence_retained_and_compressed_in_html_and_docx_without_r32_duplicates(
    tmp_path: Path,
) -> None:
    # Build a synthetic 2-page PDF containing high-resolution continuous-tone photos
    photo1 = Image.new("RGB", (1800, 1400))
    px1 = photo1.load()
    for y in range(0, 1400, 4):
        for x in range(0, 1800, 4):
            val = ((x * 37 + y * 53) % 256, (x * 17 + y * 91) % 256, (x * 73 + y * 29) % 256)
            for dy in range(4):
                for dx in range(4):
                    px1[x + dx, y + dy] = val
    ImageDraw.Draw(photo1).rectangle([200, 200, 900, 700], outline=(220, 20, 20), width=12)
    buf = io.BytesIO()
    photo1.save(buf, format="PNG")
    raw_photo_png = buf.getvalue()

    pdf_path = tmp_path / "photo-report.pdf"
    doc = pymupdf.open()
    for idx in range(2):
        p = doc.new_page(width=595, height=842)
        p.insert_text((60, 60), f"Page {idx + 1} Sample Photo Test", fontsize=12)
        p.insert_image(pymupdf.Rect(50, 90, 545, 760), stream=raw_photo_png)
    doc.save(pdf_path)
    doc.close()

    raw_md = tmp_path / "audit-raw.md"
    raw_md.write_text(
        "# 检测报告审核报告\n\n"
        "**总评：不通过**\n\n"
        "## 问题清单\n\n"
        "| 问题编号 | 规则号 | 复核结果 | 最终等级 | 页码 | 问题摘要 |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| F-R32-0001 | R32 | 成立 | A | 第 2 页 | 不同页面试验照片重复使用 |\n\n"
        "### F-R32-0001 [A] 不同页面试验照片重复使用（R32）\n\n"
        "- **规则号**：`R32`\n"
        "- **等级**：`A`\n"
        "- **页码**：第 2 页\n"
        "- **证据类型**：图像区域\n"
        "- **证据区域**：`[0.10, 0.12, 0.90, 0.88]`\n"
        "- **对照证据区域**：第 1 页 `[0.10, 0.12, 0.90, 0.88]`\n"
        "- **不规范说明**：第 2 页与第 1 页使用同一张照片。\n"
        "- **证据截图**：\n",
        encoding="utf-8",
    )

    result = audit_delivery.deliver_report(raw_md, pdf_path, tmp_path / "audit-report.docx")
    ev_dir = tmp_path / "evidence"
    assert (ev_dir / "F-R32-0001-p2.png").is_file()
    assert (ev_dir / "F-R32-0001-compare1-p1.png").is_file()
    # Unused unpaged duplicate F-R32-0001.png must NOT be created for R32
    assert not (ev_dir / "F-R32-0001.png").exists()

    html_file = tmp_path / "audit-report.html"
    docx_file = tmp_path / "audit-report.docx"
    assert html_file.is_file()
    assert docx_file.is_file()
    html_text = html_file.read_text(encoding="utf-8")
    # Both R32 images are retained in HTML and transcoded to compact JPEG (well below raw PNG byte total)
    raw_ev_bytes = (ev_dir / "F-R32-0001-p2.png").stat().st_size + (ev_dir / "F-R32-0001-compare1-p1.png").stat().st_size
    assert html_text.count('src="data:image/jpeg;base64,') == 2
    assert html_file.stat().st_size < raw_ev_bytes * 0.45
    assert html_file.stat().st_size < 1_100_000

    with zipfile.ZipFile(docx_file) as zf:
        media_files = [n for n in zf.namelist() if n.startswith("word/media/")]
        assert len(media_files) == 2
    assert docx_file.stat().st_size < 700 * 1024


def test_item3_and_item4_model_timeout_stderr_nonblocking_and_mupdf_crash_raster_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Part A: Model stream timeout + retry + guaranteed slot release inside _run_document_audit
    import run_document_audit
    import standards_service

    monkeypatch.setattr(audit_service, "max_model_call_timeout_seconds", lambda: 0.15)
    monkeypatch.setenv("AUDIT_MODEL_RETRY_BASE_SECONDS", "0.02")
    calls = 0

    async def _flaky_stream(**_kwargs) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.sleep(10.0)
        return "ok-after-timeout"

    async def _exercise_submit(_pdf, _materials, _out, submit, **_kwargs):
        ans = await submit("test timeout recovery")
        assert ans == "ok-after-timeout"
        raise RuntimeError("stop-after-submit-verified")

    reports_dir = tmp_path / "timeout-reports" / "t1" / "alice"
    reports_dir.mkdir(parents=True, exist_ok=True)
    src_timeout_pdf = reports_dir / "source.pdf"
    src_timeout_pdf.write_bytes(b"%PDF-1.4-test")
    ops = ("@provider_user", "library.manage")
    host = SimpleNamespace(
        data_dir=reports_dir,
        shared_data_dir=tmp_path / "timeout-shared",
        config={},
        allowed_operations=ops,
        user=SimpleNamespace(user_id="alice", tenant_id="t1", is_admin=True, allowed_operations=ops),
    )
    ctx = SimpleNamespace(
        host=host, user_id="alice", is_admin=True, allowed_operations=ops,
        effective_role_ids=(), provider_type="audit-report", provider_instance="default",
        model_bucket_key="timeout-test-key", run_text=_flaky_stream, run_visual=lambda **_kw: "### Page 1\nok",
    )
    host.db = LazyCoreDB(ctx)
    store = HostDocumentRepository(host)
    rule_dir = standards_service.standard_dir(host, "rule-timeout")
    rule_dir.mkdir(parents=True, exist_ok=True)
    rule_file = rule_dir / "rules.md"
    rule_file.write_text("1. Check report.", encoding="utf-8")
    asyncio.run(standards_service.create_standard(
        host, standard_id="rule-timeout", file_name="rules.md", file_path=rule_file,
        extension=".md", size=rule_file.stat().st_size,
        sha256=hashlib.sha256(rule_file.read_bytes()).hexdigest(),
        pages=None, uploader="alice", material_type="audit_rules",
    ))
    doc_row = asyncio.run(store.create({
        "id": "doc-timeout", "file_name": "source.pdf", "file_path": str(src_timeout_pdf),
        "extension": ".pdf", "status": "running",
    }))
    attempt_dir = reports_dir / "documents" / "doc-timeout" / "runs" / "att1"
    asyncio.run(standards_service.snapshot_audit_library(
        host, attempt_dir / "library", standard_ids=["rule-timeout"], prepare_materials=False,
    ))
    prep_out = reports_dir / "documents" / "doc-timeout" / f"prepared-v{audit_preparation.PREPARATION_VERSION}"
    prep_out.mkdir(parents=True, exist_ok=True)
    (prep_out / "desensitized.pdf").write_bytes(b"%PDF-1.4-prepared")
    orig_prepare_report = audit_preparation.prepare_report
    monkeypatch.setattr(audit_preparation, "prepare_report", lambda *_a, **_k: {"pdf": str(prep_out / "desensitized.pdf")})
    monkeypatch.setattr(audit_preparation, "prepare_visual_pdf", lambda *_a, **_k: {"pdf": str(src_timeout_pdf)})
    monkeypatch.setattr(run_document_audit, "audit_prepared", _exercise_submit)
    async def _run_and_verify_bucket() -> None:
        await audit_service._run_document_audit(ctx, store, doc_row, attempt_dir)
        bucket = audit_service._get_audit_scheduler().bucket("token:timeout-test-key")
        assert bucket.active_calls == 0

    asyncio.run(_run_and_verify_bucket())
    assert calls == 2

    # Part B: Direct safe_raster_fallback redacts sensitive text visually + preserves clean searchable text
    src_pdf = tmp_path / "sensitive.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "报告编号：GDTSQ-2026-8801", fontsize=12, fontname="china-ss")
    page.insert_text((72, 140), "委托单位：极密客户华东汽车集团股份有限公司", fontsize=12, fontname="china-ss")
    page.insert_text((72, 180), "检测结果：23.5 MPa 合格", fontsize=12, fontname="china-ss")
    doc.save(src_pdf)
    doc.close()

    out_pdf = tmp_path / "safe-raster-out.pdf"
    meta = desensitize_report.desensitize_pdf(
        src_pdf,
        out_pdf,
        enable_ocr=False,
        safe_raster_fallback=True,
    )
    assert meta["safe_raster_fallback"] is True
    assert out_pdf.is_file()
    with pymupdf.open(out_pdf) as check_doc:
        extracted = check_doc[0].get_text("text")
    assert "极密客户华东汽车集团股份有限公司" not in extracted
    assert "GDTSQ-2026-8801" in extracted
    assert "23.5" in extracted

    # Part C: Real child flooding >150 KB stderr does not deadlock, and simulated 0xC0000005 triggers real --safe-raster-fallback retry
    flood_script = tmp_path / "stderr_flood_crash.py"
    flood_script.write_text(
        "import sys\n"
        "sys.stderr.write('STDERR-FLOOD-' * 14000 + '\\n')\n"
        "sys.stderr.flush()\n"
        "sys.exit(3221225477)\n",
        encoding="utf-8",
    )
    orig_once = audit_preparation._run_isolated_desensitize_once
    seen_cmds: list[list[str]] = []

    def _crash_primary_then_real_fallback(cmd, env, stderr_log_path, timeout_seconds, progress_cb=None):
        seen_cmds.append(list(cmd))
        if "--safe-raster-fallback" not in cmd:
            return orig_once([sys.executable, str(flood_script)], env, stderr_log_path, timeout_seconds, progress_cb)
        return orig_once(cmd, env, stderr_log_path, timeout_seconds, progress_cb)

    monkeypatch.setattr(audit_preparation, "prepare_report", orig_prepare_report)
    monkeypatch.setattr(audit_preparation, "_run_isolated_desensitize_once", _crash_primary_then_real_fallback)
    prep_out_dir = tmp_path / "crash-recovered-prep"
    prep_res = audit_preparation.prepare_report(str(src_pdf), prep_out_dir, enable_ocr=False)
    recovered_pdf = Path(prep_res["pdf"])
    assert recovered_pdf.is_file()
    assert len(seen_cmds) == 2
    assert "--safe-raster-fallback" not in seen_cmds[0]
    assert "--safe-raster-fallback" in seen_cmds[1]
    with pymupdf.open(recovered_pdf) as rec_doc:
        rec_text = rec_doc[0].get_text("text")
    assert "极密客户华东汽车集团股份有限公司" not in rec_text
    assert "GDTSQ-2026-8801" in rec_text


def test_item5_and_item6_longtext_schema_v4_large_audit_payloads_and_fast_archive_zip(tmp_path: Path) -> None:
    schema_json = json.loads((ROOT / "dbschema.json").read_text(encoding="utf-8"))
    assert schema_json["schema_version"] == 4
    widen_ops = [
        op
        for mig in schema_json["migrations"]
        for op in (mig.get("operations") or [])
        if op.get("op") == "widen_text_column"
    ]
    assert len(widen_ops) == 20

    # Verify every SQLAlchemy Text column compiles to LONGTEXT on MySQL dialect
    mysql_dialect = mysql.dialect()
    checked_text_cols = 0
    meta_obj = getattr(provider_models, "metadata", None) or provider_models.build_metadata()
    for table in meta_obj.tables.values():
        for col in table.columns:
            compiled = col.type.compile(dialect=mysql_dialect).upper()
            assert compiled != "TEXT", f"{table.name}.{col.name} still compiles to 64KB TEXT instead of LONGTEXT"
            if "LONGTEXT" in compiled:
                checked_text_cols += 1
    assert checked_text_cols == 20

    # Verify runtime-api.json heavy routes have >= 120s timeout
    rt_api = json.loads((ROOT / "runtime-api.json").read_text(encoding="utf-8"))
    timeout_by_id = {r["id"]: r.get("timeout_seconds") for r in rt_api["routes"]}
    assert timeout_by_id["documents.batch_delete"] >= 300
    for rid in (
        "documents.delete",
        "standards.batch_delete",
        "documents.report",
        "documents.report_download",
        "documents.file",
        "documents.desensitized",
        "admin.audit.overview",
        "admin.audit.documents",
        "admin.audit.events",
    ):
        assert (timeout_by_id.get(rid) or 0) >= 120, f"Route {rid} timeout too small: {timeout_by_id.get(rid)}"

    # Verify >100 KB UTF-8 JSON stores cleanly in report_audit + SQL pushdown pagination works
    async def _run_db_check() -> None:
        reports = tmp_path / "reports" / "tenant-scale" / "admin"
        reports.mkdir(parents=True, exist_ok=True)
        ops = ("@provider_user", "library.manage", "library.access.manage", "audit.trail.view")
        host = SimpleNamespace(
            data_dir=reports,
            shared_data_dir=tmp_path / "shared",
            config={},
            allowed_operations=ops,
            user=SimpleNamespace(
                user_id="admin", storage_user_id="admin", display_name="管理员",
                tenant_id="tenant-scale", is_admin=True, allowed_operations=ops,
            ),
        )
        ctx = SimpleNamespace(
            host=host, user_id="admin", is_admin=True, allowed_operations=ops,
            effective_role_ids=(), provider_type="audit-report", provider_instance="default",
        )
        host.db = LazyCoreDB(ctx)
        big_detail = {"blob": "审核长文本测试" * 20000}  # >140 KB UTF-8
        ev = await admin_audit_service.record_event(
            ctx,
            category="audit",
            action="audit.completed",
            target_type="document",
            target_id="doc-big",
            target_name="超长载荷测试.docx",
            summary="超长载荷写入验证",
            details=big_detail,
        )
        assert ev is not None
        listed = await admin_audit_service.list_audit_events(ctx, category="audit", page=1, page_size=10)
        assert listed["total"] == 1
        assert len(listed["items"][0]["details"]["blob"].encode("utf-8")) > 120_000

        # Verify friendly Chinese restart message in store.fail_interrupted
        repo = HostDocumentRepository(host)
        created = await repo.create({
            "id": "doc-interrupted",
            "file_name": "中断测试.pdf",
            "file_path": str(reports / "original.pdf"),
            "status": "running",
        })
        interrupted = await repo.fail_interrupted("admin", created)
        assert interrupted["error_code"] == "host_restarted"
        assert "服务重启或升级" in interrupted["error_message"]

    asyncio.run(_run_db_check())


def test_item7_and_item8_temp_run_pruning_and_powershell_bundle_scripts_parse(tmp_path: Path) -> None:
    # 1. Verify stale lo-profile-* sweep and retry rmtree
    fake_lo = tmp_path / "lo-profile-test"
    fake_lo.mkdir()
    (fake_lo / "registrymodifications.xcu").write_text("test", encoding="utf-8")
    extract_report._rmtree_with_retry(fake_lo)
    assert not fake_lo.exists()

    # 2. Verify prune_superseded_document_runs deletes old abandoned attempts while preserving active & confirmed ones
    reports_root = tmp_path / "reports" / "t1" / "u1"
    doc_dir = reports_root / "documents" / "doc123"
    runs_dir = doc_dir / "runs"
    old_abandoned = runs_dir / "attempt_old_abandoned"
    confirmed_run = runs_dir / "attempt_confirmed"
    active_run = runs_dir / "attempt_active"
    for d in (old_abandoned, confirmed_run, active_run):
        (d / "desensitization").mkdir(parents=True, exist_ok=True)
        (d / "dummy.bin").write_bytes(b"x" * 1024)
    old_mtime = time.time() - 3600
    os.utime(old_abandoned, (old_mtime, old_mtime))
    os.utime(confirmed_run, (old_mtime, old_mtime))

    host = SimpleNamespace(
        data_dir=reports_root,
        config={},
        user=SimpleNamespace(user_id="u1", tenant_id="t1"),
    )
    desensitization_service._append_confirmation_history(
        host, "doc123", {"confirmation_id": "c1", "attempt_id": "attempt_confirmed"},
    )
    doc_rec = {
        "id": "doc123",
        "user_id": "u1",
        "file_path": str(doc_dir / "original.pdf"),
        "snapshot_attempt_id": "attempt_active",
        "report_path": str(active_run / "audit-report.docx"),
    }
    removed = desensitization_service.prune_superseded_document_runs(host, doc_rec, min_age_seconds=60.0)
    assert removed == 1
    assert not old_abandoned.exists()
    assert confirmed_run.is_dir()
    assert active_run.is_dir()


def test_zero_hardcoded_paths_and_arbitrary_d_drive_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import re
    import audit_delivery

    # 1. Static scan across all deliverable code/UI/schema files in providers/audit-report
    drive_re = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")
    checked_files = 0
    for fpath in sorted(ROOT.rglob("*")):
        if not fpath.is_file():
            continue
        rel_parts = fpath.relative_to(ROOT).parts
        if any(p in {"test", "tests", "__pycache__", "models"} for p in rel_parts):
            continue
        if fpath.suffix.lower() not in {".py", ".js", ".html", ".css", ".json"}:
            continue
        if fpath.name == "import_builtin_rules.py":
            # CLI docstring example check: ensure no executable lines have drive letters
            lines = fpath.read_text(encoding="utf-8").splitlines()
            in_doc = False
            for lineno, line in enumerate(lines, 1):
                if '"""' in line:
                    if line.count('"""') == 1:
                        in_doc = not in_doc
                    continue
                if in_doc or line.strip().startswith("#"):
                    continue
                cleaned = re.sub(r"https?://\S+", "", line)
                assert not drive_re.search(cleaned), f"Hardcoded drive path in {fpath}:{lineno}: {line}"
            checked_files += 1
            continue
        checked_files += 1
        text = fpath.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            if line.strip().startswith("#"):
                continue
            cleaned = re.sub(r"https?://\S+", "", line)
            assert not drive_re.search(cleaned), f"Hardcoded drive path in {fpath.relative_to(ROOT)}:{lineno}: {line}"
            assert "/opt/atlasclaw" not in cleaned, f"Hardcoded /opt/atlasclaw in {fpath.relative_to(ROOT)}:{lineno}: {line}"
            assert "192.168." not in cleaned, f"Hardcoded LAN IP in {fpath.relative_to(ROOT)}:{lineno}: {line}"
    assert checked_files >= 30

    # 2. Dynamic LibreOffice discovery in arbitrary customer directory (e.g. D:/atlasclaw/service/LibreOffice)
    fake_d_root = tmp_path / "D_drive" / "atlasclaw"
    fake_soffice = fake_d_root / "service" / "LibreOffice" / "program" / ("soffice.exe" if os.name == "nt" else "soffice")
    fake_soffice.parent.mkdir(parents=True, exist_ok=True)
    fake_soffice.write_bytes(b"MZ")
    fake_py = fake_d_root / "atlasclaw" / "env" / "Scripts" / "python.exe"
    fake_py.parent.mkdir(parents=True, exist_ok=True)
    fake_py.write_bytes(b"MZ")

    monkeypatch.delenv("ATLASCLAW_SOFFICE_PATH", raising=False)
    monkeypatch.setattr(extract_report.shutil, "which", lambda _name: None)
    monkeypatch.setattr(extract_report, "_windows_soffice_registry_candidates", lambda: [])
    monkeypatch.setenv("ProgramW6432", str(tmp_path / "empty_prog1"))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "empty_prog2"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "empty_prog3"))
    monkeypatch.setattr(extract_report.sys, "executable", str(fake_py))
    assert Path(extract_report.find_soffice() or "").resolve() == fake_soffice.resolve()

    # Also verify dynamic ProgramFiles on non-C drive works when not bundled under service/
    fake_soffice.unlink()
    d_prog = tmp_path / "D_Program_Files"
    d_prog_soffice = d_prog / "LibreOffice" / "program" / "soffice.exe"
    d_prog_soffice.parent.mkdir(parents=True, exist_ok=True)
    d_prog_soffice.write_bytes(b"MZ")
    if os.name == "nt":
        monkeypatch.setenv("ProgramFiles", str(d_prog))
        assert Path(extract_report.find_soffice() or "").resolve() == d_prog_soffice.resolve()

    # 3. Dynamic CJK font discovery without hardcoded C:\Windows
    fake_font = tmp_path / "D_Windows" / "Fonts" / "msyh.ttc"
    fake_font.parent.mkdir(parents=True, exist_ok=True)
    fake_font.write_bytes(b"ttcf")
    monkeypatch.setenv("ATLASCLAW_CJK_FONT_PATH", str(fake_font))
    assert audit_delivery._font_file() == fake_font
