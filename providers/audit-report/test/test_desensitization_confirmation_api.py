# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Integration tests for PR-2 (shared library pre-desensitization) & PR-3 (confirmation gate)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import sys
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest
from PIL import Image

pytest_plugins = ("core_db_test_support",)
USES_CORE_DB_TEST_SUPPORT = True
from core_db_test_support import LazyCoreDB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "skills" / "audit-report" / "scripts"))

import audit_service  # noqa: E402
import desensitization_service  # noqa: E402
import handlers  # noqa: E402
import run_document_audit  # noqa: E402
import standards_service  # noqa: E402
from errors import ProviderError  # noqa: E402
from store import HostDocumentRepository  # noqa: E402


class _Upload:
    def __init__(self, filename: str, data: bytes) -> None:
        self.filename = filename
        self._buf = io.BytesIO(data)

    async def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)


class _Request:
    def __init__(
        self,
        *,
        form: dict | None = None,
        payload: dict | None = None,
        query: dict | None = None,
    ) -> None:
        self._form = form or {}
        self._payload = payload
        self.query_params = query or {}
        self.client = SimpleNamespace(host="127.0.0.1")

    async def form(self) -> dict:
        return self._form

    async def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _context(tmp_path: Path, *, user_id: str = "alice", admin: bool = True) -> SimpleNamespace:
    reports = tmp_path / "reports" / "tenant-a" / user_id
    shared = tmp_path / "shared"
    reports.mkdir(parents=True, exist_ok=True)
    shared.mkdir(parents=True, exist_ok=True)
    ops = ("@provider_user", "library.manage", "library.tags.manage", "library.access.manage") if admin else ("@provider_user",)
    host = SimpleNamespace(
        data_dir=reports,
        shared_data_dir=shared,
        config={},
        user=SimpleNamespace(user_id=user_id, storage_user_id=user_id, tenant_id="tenant-a", is_admin=admin),
    )
    ctx = SimpleNamespace(
        host=host,
        user_id=user_id,
        provider_type="audit-report",
        provider_instance="default",
        path_params={},
        effective_role_ids=(),
        allowed_operations=ops,
        is_admin=admin,
    )
    host.db = LazyCoreDB(ctx)
    return ctx


def _make_pdf_bytes(lines: list[str]) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    y = 72
    for line in lines:
        page.insert_text((60, y), line, fontsize=11)
        y += 22
    raw = doc.tobytes()
    doc.close()
    return raw


def _make_png_bytes(color=(240, 240, 240)) -> bytes:
    img = Image.new("RGB", (240, 120), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_ledger_xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "台账"
    ws.append(["设备编号", "设备名称", "校准有效期", "保管人", "联系电话", "供应商"])
    ws.append(["DTS-SM-001", "恒温恒湿箱", "2027-06-30", "张三", "13812345678", "某某测试设备有限公司"])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


RULE_MD = """# 授权审核规则

| 规则ID | 模块 | 检查项 | 不通过条件 | 建议等级 | 取证位置 |
| --- | --- | --- | --- | --- | --- |
| R01 | 基本信息 | 报告编号 | 报告编号缺失或不一致 | A | 封面与页眉 |
"""


async def _create_standard_record(
    ctx: SimpleNamespace,
    standard_id: str,
    file_name: str,
    raw_bytes: bytes,
    *,
    material_type: str = "reference",
) -> dict:
    sdir = standards_service.standard_dir(ctx.host, standard_id)
    sdir.mkdir(parents=True, exist_ok=True)
    ext = Path(file_name).suffix.lower()
    src = sdir / f"original{ext}"
    src.write_bytes(raw_bytes)
    rec = await standards_service.create_standard(
        ctx.host,
        standard_id=standard_id,
        file_name=file_name,
        file_path=src,
        extension=ext,
        size=len(raw_bytes),
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
        pages=None,
        uploader=ctx.user_id,
        material_type=material_type,
    )
    return rec


async def _create_document_record(ctx: SimpleNamespace, file_name: str, raw_bytes: bytes) -> dict:
    store = HostDocumentRepository(ctx.host)
    doc_id = f"doc-{hashlib.sha256(raw_bytes).hexdigest()[:8]}"
    ddir = ctx.host.data_dir / "documents" / doc_id
    ddir.mkdir(parents=True, exist_ok=True)
    ext = Path(file_name).suffix.lower()
    src = ddir / f"original{ext}"
    src.write_bytes(raw_bytes)
    return await store.create({
        "id": doc_id,
        "user_id": ctx.user_id,
        "file_name": file_name,
        "file_path": str(src),
        "extension": ext,
        "size": len(raw_bytes),
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "pages": 1,
        "status": "pending",
    })


# ---------------------------------------------------------------------------
# PR-2 Tests: Shared Standards Library Upload-Time Pre-Desensitization
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_standard_prepare_pre_desensitizes_and_reuses_under_50ms(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    ledger_bytes = _make_ledger_xlsx_bytes()
    await _create_standard_record(ctx, "std-ledger", "2026仪器设备台账.xlsx", ledger_bytes, material_type="equipment_ledger")

    updated = await standards_service.prepare_standard(ctx.host, "std-ledger")
    assert updated is not None
    assert updated["read_status"] == standards_service.READ_READY
    assert updated["desensitization_status"] in {"ready", "pending_review"}
    assert updated["desensitized_sha256"]

    # Verify desensitized spreadsheet redacts sensitive columns while preserving equipment ID & calibration date
    rec_dir = standards_service.standard_dir(ctx.host, "std-ledger")
    des_file = rec_dir / "preprocessed" / "desensitized" / "desensitized.xlsx"
    assert des_file.is_file()
    import openpyxl
    wb = openpyxl.load_workbook(str(des_file), data_only=True)
    rows = list(wb.active.iter_rows(values_only=True))
    wb.close()
    assert rows[1][0] == "DTS-SM-001"
    assert rows[1][2] == "2027-06-30"
    assert rows[1][3] == "[已脱敏]"
    assert rows[1][4] == "[已脱敏]"
    assert rows[1][5] == "[已脱敏]"

    # Verify derived extracted_material.json ALSO contains zero PII!
    extracted = json.loads((rec_dir / "preprocessed" / "extracted_material.json").read_text(encoding="utf-8"))
    assert "13812345678" not in extracted["content"]
    assert "张三" not in extracted["content"]
    assert "DTS-SM-001" in extracted["content"]

    # Verify zero-wait reuse (< 50ms) on repeated lookup
    t0 = time.perf_counter()
    cached = desensitization_service.pre_desensitize_standard_sync(
        rec_dir, rec_dir / "original.xlsx", "2026仪器设备台账.xlsx",
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert cached["reused"] is True
    assert elapsed_ms < 50.0, f"Expected < 50ms reuse, got {elapsed_ms:.1f}ms"


@pytest.mark.asyncio
async def test_standard_desensitization_api_preview_redactions_replace_confirm_and_backfill(tmp_path: Path) -> None:
    ctx = _context(tmp_path, admin=True)
    pdf_bytes = _make_pdf_bytes([
        "Test Standard Q/JLY-2026",
        "Client Name: SecretAuto Corp",
        "Contact: 13900001111",
        "CustomCode: PROJ-ALPHA-99",
    ])
    await _create_standard_record(ctx, "std-pdf", "tech-standard.pdf", pdf_bytes, material_type="test_standard")

    # Backfill pre-desensitizes standards that haven't been prepared yet
    bf = await handlers.backfill_standards_desensitization(_Request(payload={"sync": True}), ctx)
    assert bf["queued"] == 1 and bf["succeeded"] == 1

    ctx.path_params = {"standard_id": "std-pdf"}
    info = await handlers.get_standard_desensitization(_Request(), ctx)
    assert info["prepared"] is True
    assert info["desensitized_sha256"]
    assert info["library_confirmed"] is False

    # Preview returns PNG image with X-Page-Count header
    preview_resp = await handlers.preview_standard_desensitization(_Request(query={"mode": "desensitized", "page": "1"}), ctx)
    assert preview_resp.media_type == "image/png"
    assert preview_resp.headers["X-Page-Count"] == "1"
    assert preview_resp.body.startswith(b"\x89PNG")

    # Add custom term -> SHA changes & custom term physically removed
    old_sha = info["desensitized_sha256"]
    redacted = await handlers.apply_standard_redactions(
        _Request(payload={"custom_terms": ["PROJ-ALPHA-99"]}), ctx,
    )
    assert redacted["desensitized_sha256"] != old_sha
    assert redacted["custom_terms"] == ["PROJ-ALPHA-99"]

    # Confirm at library level
    confirmed = await handlers.confirm_standard_desensitization(
        _Request(payload={
            "desensitized_sha256": redacted["desensitized_sha256"],
            "acknowledged_residual_risks": True,
        }),
        ctx,
    )
    assert confirmed["library_confirmed"] is True
    assert confirmed["confirmed_by"] == "alice"
    assert confirmed["desensitization_status"] == "ready"

    # Manual replacement invalidates library_confirmed until re-confirmed
    clean_pdf = _make_pdf_bytes(["Test Standard Q/JLY-2026", "Clean Technical Clauses Only"])
    replaced = await handlers.replace_standard_desensitized(
        _Request(form={"file": _Upload("clean.pdf", clean_pdf)}), ctx,
    )
    assert replaced["replaced_by_user"] is True
    assert replaced["library_confirmed"] is False

    # Non-admin without library.manage cannot confirm
    viewer = _context(tmp_path, user_id="bob", admin=False)
    viewer.host.db = ctx.host.db
    viewer.path_params = {"standard_id": "std-pdf"}
    with pytest.raises(ProviderError) as err:
        await handlers.confirm_standard_desensitization(_Request(payload={}), viewer)
    assert err.value.status_code == 403


# ---------------------------------------------------------------------------
# PR-3 Tests: Full Document Confirmation Gate, Tamper Detection & Zero Bypass
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_document_confirmation_full_lifecycle_and_zero_bypass(tmp_path: Path, monkeypatch) -> None:
    ctx = _context(tmp_path)
    await _create_standard_record(ctx, "std-rules", "rules.md", RULE_MD.encode("utf-8"), material_type="audit_rules")
    await standards_service.prepare_standard(ctx.host, "std-rules")
    await _create_standard_record(ctx, "std-ledger", "设备台账.xlsx", _make_ledger_xlsx_bytes(), material_type="equipment_ledger")
    await standards_service.prepare_standard(ctx.host, "std-ledger")
    # Library-confirm both standards so they are zero-wait reusable
    for sid in ("std-rules", "std-ledger"):
        ctx.path_params = {"standard_id": sid}
        await handlers.confirm_standard_desensitization(_Request(payload={"acknowledged_residual_risks": True}), ctx)

    report_pdf = _make_pdf_bytes([
        "Report No.: RPT-2026-0001",
        "Client Name: Acme Motors Co., Ltd.",
        "Tel.: 13800138000",
        "SecretProject: CODENAME-PHOENIX",
    ])
    doc = await _create_document_record(ctx, "RPT-2026-0001.pdf", report_pdf)
    ctx.path_params = {"document_id": doc["id"]}

    # Upload a TXT attachment and a PNG image attachment
    att_txt = await handlers.upload_attachment(
        _Request(form={"file": _Upload("委托单.txt", "委托单位：保密客户公司\n联系人：李四 13911112222\n样品编号：S-001\n".encode("utf-8"))}),
        ctx,
    )
    att_img = await handlers.upload_attachment(
        _Request(form={"file": _Upload("样品铭牌.png", _make_png_bytes())}),
        ctx,
    )

    # 1. Zero-bypass gate: calling POST /audit directly without confirmation_id MUST fail 409!
    with pytest.raises(ProviderError) as blocked:
        await handlers.start_audit(
            _Request(payload={"standard_ids": ["std-rules", "std-ledger"], "attachment_ids": [att_txt["id"], att_img["id"]]}),
            ctx,
        )
    assert blocked.value.status_code == 409
    assert blocked.value.code == "desensitization_confirmation_required"

    # 2. Prepare full local desensitization bundle (0 LLM calls!)
    prep_resp = await handlers.prepare_document_desensitization(
        _Request(payload={
            "standard_ids": ["std-rules", "std-ledger"],
            "attachment_ids": [att_txt["id"], att_img["id"]],
            "sync": True,
        }),
        ctx,
    )
    assert prep_resp["status"] == "awaiting_confirmation"
    assert prep_resp["bundle_sha256"]

    bundle = await handlers.get_document_desensitization(_Request(), ctx)
    assert bundle["status"] == "awaiting_confirmation"
    items_by_id = {i["item_id"]: i for i in bundle["items"]}
    assert "report_main" in items_by_id
    assert f"att_{att_txt['id']}" in items_by_id
    assert f"att_{att_img['id']}" in items_by_id and items_by_id[f"att_{att_img['id']}"]["category"] == "attachment"
    assert "std_std-rules" in items_by_id and items_by_id["std_std-rules"]["reused_pre_desensitized"] is True
    assert "std_std-ledger" in items_by_id and items_by_id["std_std-ledger"]["reused_pre_desensitized"] is True
    # Ensure ZERO host paths are leaked in API response
    assert str(tmp_path) not in json.dumps(bundle, ensure_ascii=False)

    # 3. Preview endpoints & ZIP download work
    ctx.path_params = {"document_id": doc["id"], "item_id": "report_main"}
    p_pdf = await handlers.preview_document_desensitization_item(_Request(query={"mode": "desensitized", "page": "1"}), ctx)
    assert p_pdf.media_type == "image/png"
    assert p_pdf.headers["X-Page-Count"] == "1"

    ctx.path_params = {"document_id": doc["id"], "item_id": f"att_{att_txt['id']}"}
    p_txt = await handlers.preview_document_desensitization_item(_Request(query={"mode": "desensitized"}), ctx)
    txt_json = json.loads(p_txt.body.decode("utf-8"))
    assert txt_json["preview_type"] == "text"
    assert "13911112222" not in txt_json["content"]
    assert "S-001" in txt_json["content"]

    ctx.path_params = {"document_id": doc["id"]}
    zip_resp = await handlers.download_document_desensitization_zip(_Request(), ctx)
    with zipfile.ZipFile(io.BytesIO(zip_resp.body)) as zf:
        names = zf.namelist()
        assert "bundle-manifest.json" in names
        assert any(n.startswith("01_主报告/") for n in names)

    # 4. Refinement: add custom term & manual box -> bundle_sha256 updates
    sha_before = bundle["bundle_sha256"]
    refined = await handlers.apply_document_redactions(
        _Request(payload={
            "add_terms": ["CODENAME-PHOENIX"],
            "item_id": "report_main",
            "add_manual_box": {"page": 1, "bbox": [0.1, 0.1, 0.4, 0.2], "reason": "涂黑车标"},
        }),
        ctx,
    )
    assert refined["bundle_sha256"] != sha_before

    # 5. Excludability rules: report_main and audit_rules CANNOT be excluded; image attachment CAN be excluded
    ctx.path_params = {"document_id": doc["id"], "item_id": "report_main"}
    with pytest.raises(ProviderError) as no_exc:
        await handlers.patch_document_desensitization_item(_Request(payload={"excluded": True}), ctx)
    assert no_exc.value.code == "item_not_excludable"

    ctx.path_params = {"document_id": doc["id"], "item_id": "std_std-rules"}
    with pytest.raises(ProviderError) as no_exc_rule:
        await handlers.patch_document_desensitization_item(_Request(payload={"excluded": True}), ctx)
    assert no_exc_rule.value.code == "item_not_excludable"

    ctx.path_params = {"document_id": doc["id"], "item_id": f"att_{att_img['id']}"}
    after_exc = await handlers.patch_document_desensitization_item(_Request(payload={"excluded": True}), ctx)
    sha_after_exc = after_exc["bundle_sha256"]
    assert sha_after_exc != refined["bundle_sha256"]

    # 6. Confirm guardrails: declaration missing -> 422, unreviewed -> 422
    ctx.path_params = {"document_id": doc["id"]}
    with pytest.raises(ProviderError) as no_decl:
        await handlers.confirm_document_desensitization(
            _Request(payload={"bundle_sha256": sha_after_exc, "acknowledged_declaration": False}), ctx,
        )
    assert no_decl.value.code == "declaration_required"

    with pytest.raises(ProviderError) as unrev:
        await handlers.confirm_document_desensitization(
            _Request(payload={"bundle_sha256": sha_after_exc, "acknowledged_declaration": True}), ctx,
        )
    assert unrev.value.code == "items_unreviewed"

    # Mark all active items reviewed
    for it in after_exc["items"]:
        if not it["excluded"]:
            ctx.path_params = {"document_id": doc["id"], "item_id": it["item_id"]}
            await handlers.patch_document_desensitization_item(_Request(payload={"reviewed": True}), ctx)

    # 7. Tamper test: modify desensitized text attachment on disk -> confirm MUST fail 409 bundle_hash_mismatch!
    ctx.path_params = {"document_id": doc["id"]}
    store = HostDocumentRepository(ctx.host)
    doc_now = await store.get(doc["id"], "alice")
    des_root, raw_manifest = desensitization_service._load_active_manifest(ctx.host, doc_now)
    txt_item = next(i for i in raw_manifest["items"] if i["item_id"] == f"att_{att_txt['id']}")
    txt_path = Path(txt_item["desensitized_path"])
    original_des_bytes = txt_path.read_bytes()
    txt_path.write_bytes(original_des_bytes + b"\nTAMPERED")
    with pytest.raises(ProviderError) as tampered:
        await handlers.confirm_document_desensitization(
            _Request(payload={
                "attempt_id": raw_manifest["attempt_id"],
                "bundle_sha256": sha_after_exc,
                "acknowledged_declaration": True,
                "acknowledged_residual_risks": True,
            }),
            ctx,
        )
    assert tampered.value.status_code == 409
    assert tampered.value.code == "bundle_hash_mismatch"
    # Restore bytes so valid confirm succeeds
    txt_path.write_bytes(original_des_bytes)

    # 8. Valid confirmation writes immutable receipt, materializes ONLY confirmed non-excluded files, and runs audit!
    captured: dict = {}
    done_ev = asyncio.Event()

    async def fake_run_audit(_context, _store, _doc, attempt_dir, *, confirmation_receipt=None, **_kwargs):
        captured["attempt_dir"] = Path(attempt_dir)
        captured["receipt"] = confirmation_receipt
        await _store.update(_doc["id"], status="completed", progress=100)
        done_ev.set()

    monkeypatch.setattr(audit_service, "_run_document_audit", fake_run_audit)
    confirm_resp = await handlers.confirm_document_desensitization(
        _Request(payload={
            "attempt_id": raw_manifest["attempt_id"],
            "bundle_sha256": sha_after_exc,
            "acknowledged_declaration": True,
            "acknowledged_residual_risks": True,
        }),
        ctx,
    )
    await asyncio.wait_for(done_ev.wait(), 3)
    assert confirm_resp["confirmation"]["bundle_sha256"] == sha_after_exc
    assert captured["receipt"]["confirmation_id"] == confirm_resp["confirmation"]["confirmation_id"]
    # Verify excluded PNG attachment was NOT materialized into library/
    snap = json.loads((captured["attempt_dir"] / "library" / "audit-library-snapshot.json").read_text(encoding="utf-8"))
    mat_names = [m["filename"] for m in snap["materials"]]
    assert "样品铭牌.png" not in mat_names
    assert "委托单.txt" in mat_names
    assert snap["desensitized"] is True

    # Receipt endpoint & progress modal stage reflect the human confirmation
    receipt_api = await handlers.get_document_desensitization_receipt(_Request(), ctx)
    assert receipt_api["receipt"]["confirmed_by"] == "alice"
    assert receipt_api["receipt"]["excluded_count"] == 1

    prog = await handlers.document_progress(_Request(), ctx)
    assert all(s["key"] != "desensitization_confirm" for s in prog["stages"])
    prep_stage = next((s for s in prog["stages"] if s["key"] == "prepare"), None)
    assert prep_stage is not None
    assert prep_stage["label"] == "脱敏文档内容解析"
    basis = prog.get("desensitization_basis")
    assert basis is not None
    assert basis["confirmed_by"] == "alice"
    assert basis["bundle_sha256"] == sha_after_exc
    assert basis["excluded_count"] == 1
    assert len(basis["items"]) >= 2

    doc_detail = await handlers.get_document(_Request(), ctx)
    assert doc_detail["desensitization_status"] == "confirmed"
    assert doc_detail["confirmed_by"] == "alice"
    assert doc_detail["confirmed_included_count"] == basis["included_count"]


@pytest.mark.asyncio
async def test_mutation_invalidates_awaiting_confirmation_and_cancel_works(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    await _create_standard_record(ctx, "std-r", "rules.md", RULE_MD.encode("utf-8"), material_type="audit_rules")
    await standards_service.prepare_standard(ctx.host, "std-r")
    doc = await _create_document_record(ctx, "sample.pdf", _make_pdf_bytes(["Report No.: R-1"]))
    ctx.path_params = {"document_id": doc["id"]}

    await handlers.prepare_document_desensitization(
        _Request(payload={"standard_ids": ["std-r"], "attachment_ids": [], "sync": True}), ctx,
    )
    store = HostDocumentRepository(ctx.host)
    assert (await store.get(doc["id"], "alice"))["status"] == "awaiting_confirmation"

    # Uploading a new attachment invalidates awaiting_confirmation -> pending
    await handlers.upload_attachment(_Request(form={"file": _Upload("extra.txt", b"extra note")}), ctx)
    assert (await store.get(doc["id"], "alice"))["status"] == "pending"

    # Prepare again and cancel -> returns to pending
    await handlers.prepare_document_desensitization(
        _Request(payload={"standard_ids": ["std-r"], "attachment_ids": [], "sync": True}), ctx,
    )
    assert (await store.get(doc["id"], "alice"))["status"] == "awaiting_confirmation"
    cancel_resp = await handlers.cancel_document_desensitization(_Request(), ctx)
    assert cancel_resp["cancelled"] is True
    assert (await store.get(doc["id"], "alice"))["status"] == "pending"


@pytest.mark.asyncio
async def test_strict_pre_audit_blocks_undesensitized_standards_and_backfill_targets_only_undesensitized(
    tmp_path: Path,
) -> None:
    ctx = _context(tmp_path)
    await _create_standard_record(ctx, "std-clean", "clean-rules.md", RULE_MD.encode("utf-8"), material_type="audit_rules")
    await standards_service.prepare_standard(ctx.host, "std-clean")
    # Legacy standard without desensitization yet
    await _create_standard_record(ctx, "std-raw", "raw-rules.md", RULE_MD.encode("utf-8"), material_type="audit_rules")
    doc = await _create_document_record(ctx, "sample.pdf", _make_pdf_bytes(["Report No.: R-9"]))
    ctx.path_params = {"document_id": doc["id"]}

    # 1. Attempting prepare with un-desensitized shared standard MUST immediately error listing filename
    with pytest.raises(ProviderError) as prep_err:
        await handlers.prepare_document_desensitization(
            _Request(payload={"standard_ids": ["std-raw"], "attachment_ids": [], "sync": True}), ctx,
        )
    assert prep_err.value.status_code == 409
    assert prep_err.value.code == "undesensitized_documents"
    assert "raw-rules.md" in prep_err.value.detail

    # 2. Attempting direct start_audit with un-desensitized shared standard MUST also error immediately
    with pytest.raises(ProviderError) as start_err:
        await handlers.start_audit(
            _Request(payload={"standard_ids": ["std-raw"], "attachment_ids": [], "confirmation_id": "any"}), ctx,
        )
    assert start_err.value.status_code == 409
    assert start_err.value.code == "undesensitized_documents"
    assert "raw-rules.md" in start_err.value.detail

    # 3. Clicking 脱敏 on already-desensitized doc only -> skips it (0 queued)
    skip_res = await handlers.backfill_standards_desensitization(
        _Request(payload={"standard_ids": ["std-clean"], "sync": True}), ctx,
    )
    assert skip_res["queued"] == 0
    assert skip_res["skipped_already_desensitized"] == 1

    # 4. Clicking 脱敏 on mixed selection -> ONLY processes std-raw (desensitizes first, then compiles/reads)
    mixed_res = await handlers.backfill_standards_desensitization(
        _Request(payload={"standard_ids": ["std-clean", "std-raw"], "sync": True}), ctx,
    )
    assert mixed_res["queued"] == 1
    assert mixed_res["skipped_already_desensitized"] == 1
    assert mixed_res["succeeded"] == 1
    raw_after = await standards_service.get_standard(ctx.host, "std-raw")
    assert raw_after["desensitization_status"] == "ready"
    assert raw_after["read_status"] == standards_service.READ_READY

    # 5. Once desensitized, prepare succeeds cleanly
    ok_prep = await handlers.prepare_document_desensitization(
        _Request(payload={"standard_ids": ["std-raw"], "attachment_ids": [], "sync": True}), ctx,
    )
    assert ok_prep["status"] == "awaiting_confirmation"


@pytest.mark.asyncio
async def test_desensitize_failure_blocks_standard_compilation(tmp_path: Path, monkeypatch) -> None:
    ctx = _context(tmp_path)
    await _create_standard_record(ctx, "std-fail", "broken-rules.md", RULE_MD.encode("utf-8"), material_type="audit_rules")

    def boom(*_args, **_kwargs):
        raise RuntimeError("simulated desensitize crash")

    monkeypatch.setattr(desensitization_service, "pre_desensitize_standard_sync", boom)
    res = await standards_service.prepare_standard(ctx.host, "std-fail")
    assert res is not None
    assert res["desensitization_status"] == "failed"
    assert res["read_status"] == standards_service.READ_FAILED
    assert "脱敏失败" in str(res.get("read_error") or "")


@pytest.mark.asyncio
async def test_shared_standard_embedded_images_excluded_from_bundle_and_zip(tmp_path: Path) -> None:
    import io
    import zipfile
    import openpyxl
    from openpyxl.drawing.image import Image as XLImage
    from PIL import Image

    ctx = _context(tmp_path)
    # Build an Excel audit-rules standard with a real embedded PNG image
    img_buf = io.BytesIO()
    Image.new("RGB", (80, 40), color=(220, 230, 240)).save(img_buf, format="PNG")
    img_buf.seek(0)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["规则ID", "模块", "检查项", "不通过条件", "建议等级", "取证位置"])
    ws.append(["R01", "基本信息", "报告编号一致性", "封面与正文报告编号不一致", "A", "封面与页眉"])
    ws.add_image(XLImage(img_buf), "E2")
    xlsx_buf = io.BytesIO()
    wb.save(xlsx_buf)

    await _create_standard_record(
        ctx, "std-emb", "rules-with-img.xlsx", xlsx_buf.getvalue(), material_type="audit_rules",
    )
    prepared_std = await standards_service.prepare_standard(ctx.host, "std-emb")
    assert prepared_std is not None
    assert prepared_std["desensitization_status"] in {"ready", "pending_review"}

    doc = await _create_document_record(ctx, "report.pdf", _make_pdf_bytes(["Report No.: R-100"]))
    ctx.path_params = {"document_id": doc["id"]}

    prep = await handlers.prepare_document_desensitization(
        _Request(payload={"standard_ids": ["std-emb"], "attachment_ids": [], "sync": True}), ctx,
    )
    assert prep["status"] == "awaiting_confirmation"
    manifest = await handlers.get_document_desensitization(_Request(), ctx)
    std_items = [it for it in manifest["items"] if it["category"] == "standard"]
    img_items = [it for it in manifest["items"] if it["category"] == "image"]
    rpt_items = [it for it in manifest["items"] if it["category"] == "report"]
    # Shared-standard embedded images are excluded from the user confirmation bundle
    assert img_items == []
    assert all(it["reviewed"] is True for it in std_items)
    assert all(it["reviewed"] is False for it in rpt_items)

    # Download ZIP must succeed and contain report PDF + standard XLSX, without standard embedded PNGs
    zip_resp = await handlers.download_document_desensitization_zip(_Request(), ctx)
    assert zip_resp.media_type == "application/zip"
    with zipfile.ZipFile(io.BytesIO(zip_resp.body), "r") as zf:
        names = zf.namelist()
    assert any(n.endswith(".pdf") for n in names)
    assert any(n.endswith(".xlsx") for n in names)
    assert not any(n.endswith(".png") for n in names)

    ctx.path_params = {"document_id": doc["id"], "item_id": "_bulk_group"}
    m_all = await handlers.patch_document_desensitization_item(
        _Request(payload={"category": "all", "reviewed": True}), ctx,
    )
    assert all(i["reviewed"] for i in m_all["items"] if not i.get("excluded"))


@pytest.mark.asyncio
async def test_docx_supplementary_attachment_bilingual_redaction_diff_and_structured_table_preview(tmp_path: Path) -> None:
    import io
    import json
    from docx import Document

    ctx = _context(tmp_path)
    await _create_standard_record(ctx, "std-r", "rules.md", RULE_MD.encode("utf-8"), material_type="audit_rules")
    await standards_service.prepare_standard(ctx.host, "std-r")
    doc = await _create_document_record(ctx, "report.pdf", _make_pdf_bytes(["Report No.: GDTSQ2611290R01"]))
    doc_id = doc["id"]

    # Build a realistic bilingual test-record DOCX attachment with header, merged gridSpan cells,
    # bilingual labels ("样品名称\nSamples’ name", "检测地点 Test place: GDTS"), and a nested equipment sub-table.
    word = Document()
    hdr_p = word.sections[0].header.paragraphs[0]
    hdr_p.text = "试验原始记录 Test Record"
    word.add_paragraph("报告编号 Report number: GDTSQ2611290R01    测试项目 Test Item: 低温工作试验")
    tbl = word.add_table(rows=4, cols=4)
    tbl.cell(0, 0).text = "样品名称\nSamples’ name"
    tbl.cell(0, 1).text = "舱驾融合计算平台模块总成"
    tbl.cell(0, 2).text = "试验前样品外观\nAppearance pre-test"
    tbl.cell(0, 3).text = "OK"
    tbl.cell(1, 0).text = "样品编号\nSamples’ numbers"
    tbl.cell(1, 1).text = "2611290R-01001~01006"
    tbl.cell(1, 2).text = "客户样品编号\nClient’s Sample No."
    tbl.cell(1, 3).text = "N/A"
    # Merged 3-column span (colspan=3)
    merged_std = tbl.cell(2, 1).merge(tbl.cell(2, 3))
    tbl.cell(2, 0).text = "偏离说明\nDeviations mark"
    merged_std.text = "检测地点 Test place: GDTS"
    # Nested equipment sub-table inside row 3 merged cell
    tbl.cell(3, 0).text = "检测设备\nTest equipment"
    equip_holder = tbl.cell(3, 1).merge(tbl.cell(3, 3))
    sub = equip_holder.add_table(rows=2, cols=3)
    sub.cell(0, 0).text = "设备编号"
    sub.cell(0, 1).text = "设备名称"
    sub.cell(0, 2).text = "校准有效期"
    sub.cell(1, 0).text = "DTS-SM-1557"
    sub.cell(1, 1).text = "高低温交变湿热试验箱"
    sub.cell(1, 2).text = "2027/8/19"
    sub2 = equip_holder.add_table(rows=2, cols=4)
    sub2.cell(0, 0).text = "编号\nNumber"
    sub2.cell(0, 1).text = "外来设备/测试系统/工装名称\nName of client’s device / system / assemble"
    sub2.cell(0, 2).text = "型号规格\nModel type"
    sub2.cell(0, 3).text = "状态确认\nStatus check"
    sub2.cell(1, 0).text = "/"
    sub2.cell(1, 1).text = "保密客户测试台架"
    sub2.cell(1, 2).text = "BENCH-X1"
    sub2.cell(1, 3).text = "正常"

    buf = io.BytesIO()
    word.save(buf)
    ctx.path_params = {"document_id": doc_id}
    att = await handlers.upload_attachment(
        _Request(form={"file": _Upload("2.低温工作试验.docx", buf.getvalue())}), ctx,
    )

    prep = await handlers.prepare_document_desensitization(
        _Request(payload={"standard_ids": ["std-r"], "attachment_ids": [att["id"]], "sync": True}), ctx,
    )
    assert prep["status"] == "awaiting_confirmation"
    manifest = await handlers.get_document_desensitization(_Request(), ctx)
    att_items = [it for it in manifest["items"] if it["category"] == "attachment"]
    assert len(att_items) == 1
    att_item = att_items[0]
    assert att_item["reviewed"] is False
    assert att_item["extension"] == ".docx"

    ctx.path_params = {"document_id": doc_id, "item_id": att_item["item_id"]}
    des_resp = await handlers.preview_document_desensitization_item(
        _Request(query={"mode": "desensitized"}), ctx,
    )
    des_payload = json.loads(des_resp.body.decode("utf-8"))
    assert des_payload["preview_type"] == "docx"
    assert any(
        "试验原始记录 Test Record" in str(h.get("text") if isinstance(h, dict) else h)
        for h in des_payload["headers"]
    )
    # Verify before/after diff table entries captured both bilingual redactions
    diffs = des_payload["diff_preview"]
    assert any("舱驾融合计算平台模块总成" in str(d.get("before") or "") for d in diffs)
    assert any("GDTS" in str(d.get("before") or "") for d in diffs)
    # Verify sensitive values are masked in desensitized preview while retained sample IDs and nested equipment table remain intact
    serialized_blocks = json.dumps(des_payload["blocks"], ensure_ascii=False)
    assert "舱驾融合计算平台模块总成" not in serialized_blocks
    assert "Test place: GDTS" not in serialized_blocks
    assert "2611290R-01001~01006" in serialized_blocks
    assert "DTS-SM-1557" in serialized_blocks
    assert "高低温交变湿热试验箱" in serialized_blocks
    assert "型号规格" in serialized_blocks and "Model type" in serialized_blocks
    assert "保密客户测试台架" not in serialized_blocks
    # Verify gridSpan merged cells have colspan=3 instead of repeating 3 duplicate cells
    assert des_payload["exact_cell_mask"] is True
    table_blocks = [b for b in des_payload["blocks"] if b["type"] == "table"]
    assert len(table_blocks) == 1
    assert table_blocks[0]["rows"][0][1].get("masked") is True
    assert not table_blocks[0]["rows"][1][3].get("masked")
    row2_cells = table_blocks[0]["rows"][2]
    assert len(row2_cells) == 2
    assert row2_cells[1]["colspan"] == 3
    assert row2_cells[1].get("masked") is True
    row3_cells = table_blocks[0]["rows"][3]
    assert len(row3_cells) == 2
    assert len(row3_cells[1]["subtables"]) == 2


# ---------------------------------------------------------------------------
# Engine-Layer Hard Gate Tests (`run_document_audit.audit_prepared`)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_engine_confirmation_gate_blocks_missing_or_tampered_files_before_llm(tmp_path: Path) -> None:
    pdf_path = tmp_path / "desensitized.pdf"
    pdf_path.write_bytes(_make_pdf_bytes(["Report No.: RPT-001"]))
    raw_pdf = tmp_path / "raw-original.pdf"
    raw_pdf.write_bytes(_make_pdf_bytes(["Report No.: RPT-001", "Client: Secret Corp"]))
    mat_path = tmp_path / "mat.txt"
    mat_path.write_text("clean material", encoding="utf-8")

    llm_called = False

    async def fail_if_called(*_args, **_kwargs) -> str:
        nonlocal llm_called
        llm_called = True
        return ""

    # 1. Missing receipt when require_confirmation=True
    with pytest.raises(RuntimeError, match="confirmation receipt is required"):
        await run_document_audit.audit_prepared(
            pdf_path, [mat_path], tmp_path / "run1", fail_if_called,
            visual_pdf=pdf_path, submit_visual=fail_if_called,
            require_confirmation=True, confirmation_receipt=None,
        )
    assert llm_called is False

    valid_receipt = {
        "confirmation_id": "cid-1",
        "bundle_sha256": "bsha-1",
        "confirmed_file_hashes": {
            str(pdf_path.resolve()): hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
            str(mat_path.resolve()): hashlib.sha256(mat_path.read_bytes()).hexdigest(),
        },
    }

    # 2. Raw un-desensitized visual_pdf passed -> rejected BEFORE any LLM call
    with pytest.raises(RuntimeError, match="rejected unconfirmed visual PDF"):
        await run_document_audit.audit_prepared(
            pdf_path, [mat_path], tmp_path / "run2", fail_if_called,
            visual_pdf=raw_pdf, submit_visual=fail_if_called,
            require_confirmation=True, confirmation_receipt=valid_receipt,
        )
    assert llm_called is False

    # 3. Tampered material file -> rejected BEFORE any LLM call
    mat_path.write_text("TAMPERED SECRET", encoding="utf-8")
    with pytest.raises(RuntimeError, match="rejected modified material"):
        await run_document_audit.audit_prepared(
            pdf_path, [mat_path], tmp_path / "run3", fail_if_called,
            visual_pdf=pdf_path, submit_visual=fail_if_called,
            require_confirmation=True, confirmation_receipt=valid_receipt,
        )
    assert llm_called is False


@pytest.mark.asyncio
async def test_material_draft_defaults_to_desensitized_standards_and_surfaces_cross_page_undesensitized(
    tmp_path: Path,
) -> None:
    ctx = _context(tmp_path)
    await _create_standard_record(ctx, "std-rules", "AI报告审核规则_final.md", RULE_MD.encode("utf-8"), material_type="audit_rules")
    await standards_service.prepare_standard(ctx.host, "std-rules")
    await _create_standard_record(ctx, "std-ledger", "2026年度仪器设备台账.xlsx", _make_ledger_xlsx_bytes(), material_type="equipment_ledger")
    await standards_service.prepare_standard(ctx.host, "std-ledger")
    # Two legacy un-desensitized standards sitting in the library
    await _create_standard_record(ctx, "std-raw-1", "未脱敏历史标准1.md", b"# Raw 1\n", material_type="test_standard")
    await _create_standard_record(ctx, "std-raw-2", "未脱敏历史标准2.xlsx", _make_ledger_xlsx_bytes(), material_type="reference")

    report_pdf = _make_pdf_bytes(["Report No.: GDTSQ2502519C01C", "Client Name: Demo Client"])
    doc = await _create_document_record(ctx, "GDTSQ2502519C01C 正式报告.pdf", report_pdf)
    ctx.path_params = {"document_id": doc["id"]}

    # 1. Default material draft auto-selects ONLY the 2 desensitized standards (skipping un-desensitized ones)
    draft = await handlers.create_or_load_material_draft(_Request(), ctx)
    assert draft["selected_count"] == 2
    assert draft["undesensitized_selected_count"] == 0
    assert draft["undesensitized_selected_ids"] == []

    page1 = await handlers.list_draft_standards(
        _Request(query={"draft_id": draft["draft_id"], "page": "1", "page_size": "1"}), ctx,
    )
    assert page1["total"] == 4
    assert page1["filtered_selectable_count"] == 2
    assert page1["filtered_selectable_selected_count"] == 2
    assert page1["undesensitized_selected_count"] == 0

    # 2. Proceeding directly with default draft succeeds without 409 undesensitized_documents
    prep = await handlers.prepare_document_desensitization(
        _Request(payload={
            "draft_id": draft["draft_id"],
            "revision": draft["revision"],
            "attachment_ids": [],
            "sync": True,
        }),
        ctx,
    )
    assert prep["status"] == "awaiting_confirmation"
    await handlers.cancel_document_desensitization(_Request(), ctx)

    # 3. Explicitly selecting an un-desensitized standard surfaces cross-page summary even on page 1 (page_size=1)
    updated = await handlers.update_material_draft(
        _Request(payload={
            "draft_id": draft["draft_id"],
            "revision": draft["revision"],
            "add_ids": ["std-raw-2"],
        }),
        ctx,
    )
    assert updated["selected_count"] == 3
    assert updated["undesensitized_selected_count"] == 1
    assert updated["undesensitized_selected_ids"] == ["std-raw-2"]
    assert updated["undesensitized_selected_names"] == ["未脱敏历史标准2.xlsx"]

    page1_after = await handlers.list_draft_standards(
        _Request(query={"draft_id": draft["draft_id"], "page": "1", "page_size": "1"}), ctx,
    )
    assert page1_after["undesensitized_selected_count"] == 1
    assert page1_after["undesensitized_selected_ids"] == ["std-raw-2"]

    # 4. In-place 1-click backfill from Setup view clears the un-desensitized blocker
    await handlers.backfill_standards_desensitization(
        _Request(payload={"standard_ids": ["std-raw-2"], "sync": True}), ctx,
    )
    page1_fixed = await handlers.list_draft_standards(
        _Request(query={"draft_id": draft["draft_id"], "page": "1", "page_size": "1"}), ctx,
    )
    assert page1_fixed["undesensitized_selected_count"] == 0
    assert page1_fixed["filtered_selectable_count"] == 3

    # 5. Select-all filter actions (replace_with_filter / add_with_filter) skip remaining un-desensitized std-raw-1
    replaced = await handlers.update_material_draft(
        _Request(payload={
            "draft_id": draft["draft_id"],
            "revision": updated["revision"],
            "replace_with_filter": {},
        }),
        ctx,
    )
    assert replaced["selected_count"] == 3
    assert replaced["undesensitized_selected_count"] == 0

    # 6. Deleting a selected standard auto-prunes its ghost ID for library.manage callers so Next Step works
    await standards_service.delete_standard(ctx.host, "std-raw-2")
    reloaded = await handlers.create_or_load_material_draft(_Request(), ctx)
    assert reloaded["selected_count"] == 2
    assert reloaded["invalid_selection_count"] == 0
    assert reloaded["invalid_selection_ids"] == []
    prep_after_del = await handlers.prepare_document_desensitization(
        _Request(payload={
            "draft_id": reloaded["draft_id"],
            "revision": reloaded["revision"],
            "attachment_ids": [],
            "sync": True,
        }),
        ctx,
    )
    assert prep_after_del["status"] == "awaiting_confirmation"


def test_resolve_owned_document_dir_supports_same_tenant_uuid_vs_username(tmp_path: Path) -> None:
    from storage import resolve_owned_document_dir

    local_doc_dir = tmp_path / "reports" / "default" / "admin" / "documents" / "doc-123"
    local_doc_dir.mkdir(parents=True)
    doc_file = local_doc_dir / "original.docx"
    doc_file.write_bytes(b"PK")

    class _FakeHost:
        data_dir = tmp_path / "reports" / "default" / "8bc8ccdb-uuid"
        config = {}

    resolved = resolve_owned_document_dir(_FakeHost(), {"id": "doc-123", "file_path": str(doc_file)})
    assert resolved == local_doc_dir.resolve()

    # Cross-tenant path MUST be rejected back to default_dir
    other_tenant_file = tmp_path / "reports" / "other-tenant" / "admin" / "documents" / "doc-123" / "original.docx"
    other_tenant_file.parent.mkdir(parents=True)
    other_tenant_file.write_bytes(b"PK")
    rejected = resolve_owned_document_dir(_FakeHost(), {"id": "doc-123", "file_path": str(other_tenant_file)})
    assert rejected == (_FakeHost.data_dir / "documents" / "doc-123")


@pytest.mark.asyncio
async def test_policy_endpoint_and_redaction_counter_accuracy(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    pol = await handlers.get_desensitization_policy(_Request(), ctx)
    assert pol["policy_version"]
    assert len(pol["forced_categories"]) == 8
    assert len(pol["retained_whitelist"]) >= 5

    # PDF stats use redacted_regions + removed_signature_widgets without dropping to 0
    assert desensitization_service._count_redactions({
        "type": "pdf",
        "redacted_regions": 4,
        "redacted_signatures": 1,
        "removed_header_images": 1,
        "removed_signature_widgets": 2,
    }) == 6
    # DOCX stats include redacted_partial_words and removed_images
    assert desensitization_service._count_redactions({
        "type": "docx",
        "redacted_paragraphs": 2,
        "redacted_cells": 3,
        "redacted_partial_words": 1,
        "removed_images": 2,
    }) == 8
    # Image stats do not double-count applied_boxes + ocr_masked_boxes + manual_boxes
    assert desensitization_service._count_redactions({
        "type": "image",
        "ocr_masked_boxes": 1,
        "manual_boxes": 1,
        "applied_boxes": 2,
    }) == 2


@pytest.mark.asyncio
async def test_embedded_image_redaction_preserves_shared_standard_inode_and_confirms_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import openpyxl
    from openpyxl.drawing.image import Image as XLImage
    from PIL import Image

    launched: list[str] = []

    async def fake_start_audit(_ctx, _store, document, **_kwargs):
        launched.append(str(document["id"]))

    monkeypatch.setattr(audit_service, "start_confirmed_document_audit", fake_start_audit)
    monkeypatch.setattr(audit_service, "_preflight_visual_model", lambda *_a, **_kw: asyncio.sleep(0))

    ctx = _context(tmp_path)
    img_buf = io.BytesIO()
    Image.new("RGB", (90, 50), color=(240, 240, 240)).save(img_buf, format="PNG")
    img_buf.seek(0)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["规则ID", "模块", "检查项", "不通过条件", "建议等级", "取证位置"])
    ws.append(["R01", "基本信息", "报告编号一致性", "封面与正文报告编号不一致", "A", "封面与页眉"])
    ws.add_image(XLImage(img_buf), "E2")
    xlsx_buf = io.BytesIO()
    wb.save(xlsx_buf)

    await _create_standard_record(
        ctx, "std-hardlink", "rules-hardlink.xlsx", xlsx_buf.getvalue(), material_type="audit_rules",
    )
    await standards_service.prepare_standard(ctx.host, "std-hardlink")

    std_rec_dir = standards_service.standard_dir(ctx.host, "std-hardlink")
    std_des_dir = desensitization_service.standard_desensitized_dir(std_rec_dir)
    std_manifest_path = std_des_dir / "manifest.json"
    std_manifest_before = json.loads(std_manifest_path.read_text(encoding="utf-8"))
    shared_img_path = Path(std_manifest_before["extracted_images"][0]["desensitized_path"])
    shared_img_sha_before = desensitization_service._sha256_file(shared_img_path)

    # Doc 1 uploads an image supplementary attachment while using std-hardlink;
    # standard-embedded images are excluded from the confirmation bundle while user image attachments remain redactable
    doc1 = await _create_document_record(
        ctx, "report1.pdf", _make_pdf_bytes(["Report No.: R-1", "Contact: Li Si  Tel: 13812345678"]),
    )
    ctx.path_params = {"document_id": doc1["id"]}
    user_img = await handlers.upload_attachment(
        _Request(form={"file": _Upload("user-photo.png", _make_png_bytes())}), ctx,
    )
    await handlers.prepare_document_desensitization(
        _Request(payload={"standard_ids": ["std-hardlink"], "attachment_ids": [user_img["id"]], "sync": True}), ctx,
    )
    m1 = await handlers.get_document_desensitization(_Request(), ctx)
    report1 = next(i for i in m1["items"] if i["category"] == "report")
    assert report1["redaction_count"] >= 1
    assert [i for i in m1["items"] if i["category"] == "image"] == []
    img1 = next(i for i in m1["items"] if i["item_id"] == f"att_{user_img['id']}")
    await handlers.apply_document_redactions(
        _Request(payload={
            "item_id": img1["item_id"],
            "add_manual_box": {"page": 1, "bbox": [0.1, 0.1, 0.6, 0.6], "reason": "涂黑测试"},
        }),
        ctx,
    )

    # Shared library's pre-desensitized image file MUST remain completely untouched!
    assert desensitization_service._sha256_file(shared_img_path) == shared_img_sha_before

    # Even if an old manifest on disk had a stale metadata sha, Doc 2 computes live staged sha and confirms 200!
    tampered = json.loads(std_manifest_path.read_text(encoding="utf-8"))
    tampered["extracted_images"][0]["desensitized_sha256"] = "0" * 64
    std_manifest_path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")

    doc2 = await _create_document_record(ctx, "report2.pdf", _make_pdf_bytes(["Report No.: R-2"]))
    ctx.path_params = {"document_id": doc2["id"]}
    await handlers.prepare_document_desensitization(
        _Request(payload={"standard_ids": ["std-hardlink"], "attachment_ids": [], "sync": True}), ctx,
    )
    ctx.path_params = {"document_id": doc2["id"], "item_id": "_bulk_group"}
    m2_reviewed = await handlers.patch_document_desensitization_item(
        _Request(payload={"category": "all", "reviewed": True}), ctx,
    )
    ctx.path_params = {"document_id": doc2["id"]}
    confirmed = await handlers.confirm_document_desensitization(
        _Request(payload={
            "attempt_id": m2_reviewed["attempt_id"],
            "bundle_sha256": m2_reviewed["bundle_sha256"],
            "acknowledged_declaration": True,
            "acknowledged_residual_risks": True,
        }),
        ctx,
    )
    assert confirmed["confirmation"]["bundle_sha256"] == m2_reviewed["bundle_sha256"]
    assert doc2["id"] in launched


@pytest.mark.asyncio
@pytest.mark.parametrize("case,status", [
    ("valid", "complete"), ("missing", "unavailable"), ("corrupt", "unavailable"),
    ("replaced", "none"), ("tampered", None),
])
async def test_reaudit_reuses_only_confirmed_pdf_and_verified_supplement(tmp_path: Path, monkeypatch, case, status) -> None:
    from unittest.mock import AsyncMock
    from docx_table_supplement import SUPPLEMENT_FILENAME

    ctx = _context(tmp_path)
    await _create_standard_record(ctx, "rules", "rules.md", RULE_MD.encode(), material_type="audit_rules")
    await standards_service.prepare_standard(ctx.host, "rules")
    doc = await _create_document_record(ctx, "report.docx", b"unused Word source")
    store = HostDocumentRepository(ctx.host)
    await store.update(doc["id"], status="completed")
    doc["status"] = "completed"
    prior = Path(doc["file_path"]).parent
    pdf = prior / "confirmed.pdf"
    pdf.write_bytes(_make_pdf_bytes(["Approved copy"]))
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    data = "表 T1 | 行 1 | SU304".encode()
    if case != "missing":
        (prior / SUPPLEMENT_FILENAME).write_bytes(b"changed" if case == "corrupt" else data)
    prep = {
        "preparation_version": 22, "source_format": "docx", "source_sha256": doc["sha256"],
        "pdf_sha256": "stale" if case == "replaced" else digest,
        "table_supplement": {"status": "complete", "file": SUPPLEMENT_FILENAME,
                             "row_count": 1, "sha256": hashlib.sha256(data).hexdigest()},
    }
    (prior / "preparation.json").write_text(json.dumps(prep), encoding="utf-8")
    receipt = {"confirmation_id": "prior", "preparation_dir": str(prior), "report_desensitized_path": str(pdf),
               "confirmed_file_hashes": {str(pdf): digest}}
    if case == "tampered":
        pdf.write_bytes(b"changed")
    service = desensitization_service
    monkeypatch.setattr(service, "_find_confirmed_receipt_and_manifest", lambda *_: (receipt, {}))
    monkeypatch.setattr(service, "_prepare_main_report_item_sync", lambda *a, **kw: pytest.fail("regenerated PDF"))
    monkeypatch.setattr(audit_service, "_preflight_visual_model", AsyncMock())
    start = AsyncMock()
    monkeypatch.setattr(audit_service, "start_confirmed_document_audit", start)

    result = await service.try_reuse_confirmed_desensitization_and_start_audit(
        ctx, store, doc, standard_ids=["rules"], attachment_ids=[])
    if case == "tampered":
        assert result is None
        start.assert_not_awaited()
        assert not list(prior.rglob("report_main/desensitized.pdf"))
        return
    copied = Path(start.await_args.kwargs["confirmation_receipt"]["report_desensitized_path"])
    assert copied != pdf and copied.read_bytes() == pdf.read_bytes()
    meta = service._read_json(copied.parent / "preparation.json")
    assert meta.get("table_supplement", {}).get("status", "none") == status
    manifest = service._read_json(copied.parents[2] / "bundle-manifest.json")
    report = next(item for item in manifest["items"] if item["category"] == "report")
    assert report["table_supplement_status"] == status
    assert service._public_item("", report)["has_table_supplement"] == (case == "valid")
    assert (copied.parent / SUPPLEMENT_FILENAME).exists() == (case == "valid")
    if case == "valid":
        material = run_document_audit._prepared_table_material(meta, copied, tmp_path, doc["sha256"])
        assert material["content"] == data.decode()


@pytest.mark.asyncio
async def test_reaudit_skips_desensitization_step_when_already_confirmed_and_requires_step2_on_new_attachment(
    tmp_path: Path, monkeypatch,
) -> None:
    import audit_service

    ctx = _context(tmp_path)
    await _create_standard_record(ctx, "std-r1", "rules-v1.md", RULE_MD.encode("utf-8"), material_type="audit_rules")
    await _create_standard_record(ctx, "std-r2", "rules-v2.md", RULE_MD.encode("utf-8"), material_type="audit_rules")
    await standards_service.prepare_standard(ctx.host, "std-r1")
    await standards_service.prepare_standard(ctx.host, "std-r2")

    doc = await _create_document_record(
        ctx, "speaker.pdf", _make_pdf_bytes(["Report No.: GDTSQ2619345", "Client: SecretOEM"]),
    )
    doc_id = doc["id"]
    ctx.path_params = {"document_id": doc_id}

    launched_runs: list[dict] = []

    async def fake_start_confirmed(
        context, store, document, *, attempt_dir, attempt_id, standard_ids, attachment_ids, confirmation_receipt,
        allow_from_non_awaiting=False,
    ):
        await store.update(
            str(document["id"]),
            status="running",
            snapshot_attempt_id=attempt_id,
            desensitized_path=confirmation_receipt["report_desensitized_path"],
        )
        launched_runs.append({
            "attempt_id": attempt_id,
            "attempt_dir": attempt_dir,
            "standard_ids": list(standard_ids),
            "attachment_ids": list(attachment_ids),
            "receipt": confirmation_receipt,
            "allow_from_non_awaiting": allow_from_non_awaiting,
        })

    monkeypatch.setattr(audit_service, "start_confirmed_document_audit", fake_start_confirmed)
    monkeypatch.setattr(audit_service, "_preflight_visual_model", lambda *_a, **_kw: asyncio.sleep(0))

    # 1. Before initial confirmation, material draft reports can_reuse_desensitization == False
    draft0 = await handlers.create_or_load_material_draft(_Request(), ctx)
    assert draft0["can_reuse_desensitization"] is False

    # 2. Complete first-time desensitization & human confirmation
    await handlers.prepare_document_desensitization(
        _Request(payload={"standard_ids": ["std-r1"], "attachment_ids": [], "sync": True}), ctx,
    )
    ctx.path_params = {"document_id": doc_id, "item_id": "_bulk_group"}
    m_rev = await handlers.patch_document_desensitization_item(
        _Request(payload={"category": "all", "reviewed": True}), ctx,
    )
    ctx.path_params = {"document_id": doc_id}
    first_confirm = await handlers.confirm_document_desensitization(
        _Request(payload={
            "attempt_id": m_rev["attempt_id"],
            "bundle_sha256": m_rev["bundle_sha256"],
            "acknowledged_declaration": True,
            "acknowledged_residual_risks": True,
        }),
        ctx,
    )
    assert len(launched_runs) == 1
    store = HostDocumentRepository(ctx.host)
    await store.update(doc_id, status="completed", progress=100, progress_text="审核完成")

    # 3. Re-audit material setup now reports can_reuse_desensitization == True!
    draft1 = await handlers.create_or_load_material_draft(_Request(), ctx)
    assert draft1["can_reuse_desensitization"] is True

    # Switch shared standard selection to std-r2 and click 执行文档审核 (auto_start_if_confirmed=True)
    patched_draft = await handlers.update_material_draft(
        _Request(payload={
            "draft_id": draft1["draft_id"],
            "revision": draft1["revision"],
            "remove_ids": ["std-r1"],
            "add_ids": ["std-r2"],
        }),
        ctx,
    )
    direct_resp = await handlers.prepare_document_desensitization(
        _Request(payload={
            "draft_id": draft1["draft_id"],
            "revision": patched_draft["revision"],
            "attachment_ids": [],
            "auto_start_if_confirmed": True,
        }),
        ctx,
    )
    assert direct_resp["reused_confirmation"] is True
    assert direct_resp["status"] == "running"
    assert len(launched_runs) == 2
    assert launched_runs[1]["allow_from_non_awaiting"] is True
    assert launched_runs[1]["standard_ids"] == ["std-r2"]
    assert launched_runs[1]["receipt"]["reused_from_confirmation_id"] == first_confirm["confirmation"]["confirmation_id"]
    # Confirm desensitized report in new run still has Client redacted!
    import pymupdf
    with pymupdf.open(launched_runs[1]["receipt"]["report_desensitized_path"]) as rpt_doc:
        assert "SecretOEM" not in rpt_doc[0].get_text("text")

    # 4. If user uploads a brand-new unconfirmed attachment on re-audit, auto_start_if_confirmed MUST NOT bypass Step 2!
    await store.update(doc_id, status="completed", progress=100, progress_text="审核完成")
    new_att = await handlers.upload_attachment(
        _Request(form={"file": _Upload("new-order.txt", b"Client: NewSecretCorp\nReport No.: GDTSQ2619345\n")}),
        ctx,
    )
    draft2 = await handlers.create_or_load_material_draft(_Request(), ctx)
    step2_resp = await handlers.prepare_document_desensitization(
        _Request(payload={
            "draft_id": draft2["draft_id"],
            "revision": draft2["revision"],
            "attachment_ids": [new_att["id"]],
            "auto_start_if_confirmed": True,
            "sync": True,
        }),
        ctx,
    )
    assert step2_resp.get("reused_confirmation") is not True
    assert step2_resp["status"] == "awaiting_confirmation"
    assert len(launched_runs) == 2


@pytest.mark.asyncio
async def test_hot_sync_sibling_reload_preserves_tasks_and_upload_never_fails_on_prewarm(
    tmp_path: Path, monkeypatch,
) -> None:
    ctx = _context(tmp_path)

    # 1. Simulate stale pre-hot-sync desensitization_service in sys.modules missing new helper
    sentinel_key = ("scope-1", "doc-active")
    dummy_task = asyncio.create_task(asyncio.sleep(0))
    await dummy_task
    desensitization_service._PREPARE_TASKS[sentinel_key] = ("doc-active", dummy_task)
    try:
        saved_attr = getattr(desensitization_service, "schedule_document_desensitization_prewarm", None)
        if hasattr(desensitization_service, "schedule_document_desensitization_prewarm"):
            delattr(desensitization_service, "schedule_document_desensitization_prewarm")
        desensitization_service._LOADED_MTIME_NS = 0

        reloaded = handlers._hot_reload_sibling_if_stale(
            desensitization_service,
            preserve_dicts=("_PREPARE_TASKS",),
            preserve_sets=("_BACKFILL_TASKS", "_PREWARM_TASKS"),
        )
        assert hasattr(reloaded, "schedule_document_desensitization_prewarm")
        assert reloaded._PREPARE_TASKS.get(sentinel_key) == ("doc-active", dummy_task)
    finally:
        desensitization_service._PREPARE_TASKS.pop(sentinel_key, None)
        if saved_attr is not None and not hasattr(desensitization_service, "schedule_document_desensitization_prewarm"):
            setattr(desensitization_service, "schedule_document_desensitization_prewarm", saved_attr)

    # 2. Even if prewarm throws, upload_document succeeds cleanly without raising Provider HTTP 500
    def broken_prewarm(*_a, **_kw):
        raise RuntimeError("simulated prewarm glitch")

    monkeypatch.setattr(handlers.desensitization_service, "schedule_document_desensitization_prewarm", broken_prewarm)
    uploaded = await handlers.upload_document(
        _Request(form={"file": _Upload("draft-report.pdf", _make_pdf_bytes(["Report No.: GDTSQ2509522"]))}),
        ctx,
    )
    assert uploaded["file_name"] == "draft-report.pdf"
    assert uploaded["status"] == "pending"


@pytest.mark.asyncio
async def test_apply_document_redactions_fast_overlay_preserves_reused_standards_and_redacts_retained_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from docx import Document
    import openpyxl

    ctx = _context(tmp_path, admin=True)

    # 1. Pre-desensitize a shared Excel standard
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "规则表"
    ws.append(["规则编号", "核查要求"])
    ws.append(["R01", "核对报告编号与样品编号一致性"])
    xbuf = io.BytesIO()
    wb.save(xbuf)
    await _create_standard_record(ctx, "std-xlsx", "AI审核规则.xlsx", xbuf.getvalue(), material_type="audit_rules")
    await standards_service.prepare_standard(ctx.host, "std-xlsx")

    # 2. Upload report PDF where target term "K99" sits in a RETAINED field & "NEBULA" follows a non-sensitive colon
    rep_bytes = _make_pdf_bytes([
        "Report No.: GDTSQ260999",
        "Part No.: PART-K99-01",
        "Test Remark: NEBULA-CUSTOM-VALIDATION",
    ])
    doc_dto = await handlers.upload_document(
        _Request(form={"file": _Upload("report-k99.pdf", rep_bytes)}), ctx,
    )
    doc_id = doc_dto["id"]

    # Upload a DOCX attachment with "K99" next to RETAINED_LABELS ("型号规格")
    word = Document()
    tbl = word.add_table(rows=1, cols=2)
    tbl.cell(0, 0).text = "型号规格\nModel type"
    tbl.cell(0, 1).text = "JIG-K99"
    dbuf = io.BytesIO()
    word.save(dbuf)
    ctx.path_params = {"document_id": doc_id}
    att = await handlers.upload_attachment(
        _Request(form={"file": _Upload("试验记录.docx", dbuf.getvalue())}), ctx,
    )

    await handlers.prepare_document_desensitization(
        _Request(payload={"standard_ids": ["std-xlsx"], "attachment_ids": [att["id"]], "sync": True}), ctx,
    )

    # Spy on spreadsheet desensitization: adding unrelated report custom_terms MUST NOT re-desensitize the shared Excel standard!
    skill = desensitization_service._load_desensitize_skill()
    orig_des_file = skill["bundle"].desensitize_file
    xlsx_calls = {"n": 0}

    def tracked_des_file(src_p, *a, **kw):
        if str(src_p).lower().endswith(".xlsx"):
            xlsx_calls["n"] += 1
        return orig_des_file(src_p, *a, **kw)

    monkeypatch.setattr(skill["bundle"], "desensitize_file", tracked_des_file)

    ctx.path_params = {"document_id": doc_id}
    res = await handlers.apply_document_redactions(
        _Request(payload={"custom_terms": ["K99", "NEBULA"], "force_reapply": True}),
        ctx,
    )
    assert xlsx_calls["n"] == 0, "Shared standard without matching custom terms must not be re-desensitized"
    std_item = next(i for i in res["items"] if i["category"] == "standard")
    assert std_item["reused_pre_desensitized"] is True
    assert std_item["reviewed"] is True
    assert res["redaction_feedback"]["custom_terms"] == ["K99", "NEBULA"]
    assert res["redaction_feedback"]["custom_term_hits"] >= 3

    # Verify both PDF report and DOCX attachment physically removed "K99" and "NEBULA"
    ctx.path_params = {"document_id": doc_id, "item_id": "report_main"}
    dl_pdf = await handlers.download_document_desensitization_item(_Request(), ctx)
    with pymupdf.open(stream=dl_pdf.body, filetype="pdf") as pdoc:
        pdf_txt = "\n".join(pg.get_text() for pg in pdoc)
    assert "K99" not in pdf_txt
    assert "NEBULA" not in pdf_txt
    assert "GDTSQ260999" in pdf_txt

    att_item = next(i for i in res["items"] if i["category"] == "attachment")
    ctx.path_params = {"document_id": doc_id, "item_id": att_item["item_id"]}
    att_prev = await handlers.preview_document_desensitization_item(_Request(query={"mode": "desensitized"}), ctx)
    att_prev_json = json.loads(att_prev.body.decode("utf-8"))
    assert "K99" not in json.dumps(att_prev_json["blocks"], ensure_ascii=False)
    assert any(d.get("before") == "K99" and "自定义敏感词" in str(d.get("reason")) for d in att_prev_json["diff_preview"])







