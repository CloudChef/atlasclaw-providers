# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Integration tests for batch desensitization, pre-desensitized uploads, batch audit, and vision batching."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import sys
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

import audit_project_prompts  # noqa: E402
import audit_service  # noqa: E402
import audit_visual  # noqa: E402
import desensitization_service  # noqa: E402
import handlers  # noqa: E402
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
        user=SimpleNamespace(
            user_id=user_id,
            username=user_id,
            display_name=user_id,
            storage_user_id=user_id,
            tenant_id="tenant-a",
            is_admin=admin,
        ),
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


RULE_MD = """# 授权审核规则

| 规则ID | 模块 | 检查项 | 不通过条件 | 建议等级 | 取证位置 |
| --- | --- | --- | --- | --- | --- |
| R01 | 基本信息 | 报告编号 | 报告编号缺失或不一致 | A | 封面与页眉 |
"""


async def _setup_desensitized_rule_standard(ctx: SimpleNamespace, standard_id: str = "std-rules") -> dict:
    sdir = standards_service.standard_dir(ctx.host, standard_id)
    sdir.mkdir(parents=True, exist_ok=True)
    raw = RULE_MD.encode("utf-8")
    src = sdir / "original.md"
    src.write_bytes(raw)
    await standards_service.create_standard(
        ctx.host,
        standard_id=standard_id,
        file_name="审核规范.md",
        file_path=src,
        extension=".md",
        size=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
        pages=None,
        uploader=ctx.user_id,
        material_type="audit_rules",
    )
    prepared = await standards_service.prepare_standard(ctx.host, standard_id)
    assert prepared is not None
    assert prepared["desensitization_status"] in {"ready", "pending_review"}
    return prepared


async def _wait_until_not_preparing(ctx: SimpleNamespace, doc_id: str, timeout: float = 15.0) -> dict:
    store = HostDocumentRepository(ctx.host)
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        doc = await store.get(doc_id, ctx.user_id)
        if doc and doc.get("status") != "preparing" and not desensitization_service.is_document_preparing(store, doc_id):
            return doc
        await asyncio.sleep(0.05)
    raise AssertionError(f"Document {doc_id} stayed in preparing state")


@pytest.mark.asyncio
async def test_upload_already_desensitized_skips_prewarm_and_supports_direct_and_batch_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _context(tmp_path)
    await _setup_desensitized_rule_standard(ctx, "std-rules")

    prewarm_calls: list[str] = []
    monkeypatch.setattr(
        desensitization_service,
        "schedule_document_desensitization_prewarm",
        lambda _host, doc: prewarm_calls.append(str(doc["id"])) or True,
    )

    started_audits: list[dict] = []

    async def _fake_start_confirmed_audit(
        context, store, document, *, attempt_dir, attempt_id, standard_ids, attachment_ids, confirmation_receipt, allow_from_non_awaiting=False,
    ):
        # Verify the zero-bypass confirmation gate passes on the materialized attempt!
        verified = desensitization_service.verify_confirmation_id_for_audit(
            context.host,
            document,
            context.user_id,
            confirmation_receipt["confirmation_id"],
            retry_snapshot_id=attempt_id,
        )
        assert verified["confirmation_id"] == confirmation_receipt["confirmation_id"]
        started_audits.append({
            "doc_id": str(document["id"]),
            "attempt_id": attempt_id,
            "standard_ids": list(standard_ids),
            "confirmation_id": confirmation_receipt["confirmation_id"],
            "allow_from_non_awaiting": allow_from_non_awaiting,
        })
        await store.update(str(document["id"]), status="running", snapshot_attempt_id=attempt_id)

    monkeypatch.setattr(audit_service, "start_confirmed_document_audit", _fake_start_confirmed_audit)
    monkeypatch.setattr(audit_service, "_preflight_visual_model", lambda *a, **kw: asyncio.sleep(0))

    pdf_a = _make_pdf_bytes(["GDTSQ260001", "Temperature: 23.5 C", "Already Desensitized A"])
    pdf_b = _make_pdf_bytes(["GDTSQ260002", "Humidity: 50 %RH", "Already Desensitized B"])

    dto_a = await handlers.upload_document(
        _Request(form={"file": _Upload("clean-a.pdf", pdf_a), "already_desensitized": "true"}),
        ctx,
    )
    dto_b = await handlers.upload_document(
        _Request(form={"file": _Upload("clean-b.pdf", pdf_b), "already_desensitized": "1"}),
        ctx,
    )

    assert prewarm_calls == [], "already_desensitized uploads must not trigger background PII/OCR prewarm"
    assert dto_a["desensitization_status"] == "confirmed"
    assert dto_a["has_confirmation_receipt"] is True
    assert dto_a["confirmation_mode"] == "uploaded_desensitized"
    assert "上传已脱敏" in dto_a["confirmed_by"]
    assert dto_b["desensitization_status"] == "confirmed"

    # 1. Single-document setupView fast-path (`auto_start_if_confirmed=True`)
    ctx.path_params = {"document_id": dto_a["id"]}
    draft = await handlers.create_or_load_material_draft(_Request(), ctx)
    assert draft["can_reuse_desensitization"] is True
    prep_resp = await handlers.prepare_document_desensitization(
        _Request(payload={
            "draft_id": draft["draft_id"],
            "revision": draft["revision"],
            "attachment_ids": [],
            "auto_start_if_confirmed": True,
        }),
        ctx,
    )
    assert prep_resp["status"] == "running"
    assert prep_resp["reused_confirmation"] is True
    assert len(started_audits) == 1
    assert started_audits[0]["doc_id"] == dto_a["id"]

    # 2. Batch audit direct submission on `dto_b`
    ctx.path_params = {}
    batch_resp = await handlers.batch_audit_documents(
        _Request(payload={
            "ids": [dto_b["id"]],
            "standard_ids": ["std-rules"],
        }),
        ctx,
    )
    assert batch_resp["succeeded"] == 1
    assert batch_resp["failed"] == 0
    assert len(started_audits) == 2
    assert started_audits[1]["doc_id"] == dto_b["id"]


@pytest.mark.asyncio
async def test_batch_desensitize_confirm_only_and_batch_audit_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice = _context(tmp_path, user_id="alice", admin=True)
    bob = _context(tmp_path, user_id="bob", admin=False)
    await _setup_desensitized_rule_standard(alice, "std-rules")

    # Disable prewarm on upload so we test explicit batch-desensitize cleanly
    monkeypatch.setattr(
        desensitization_service,
        "schedule_document_desensitization_prewarm",
        lambda *_a, **_kw: False,
    )

    started_audits: list[str] = []

    async def _fake_start_confirmed_audit(
        context, store, document, *, attempt_dir, attempt_id, standard_ids, attachment_ids, confirmation_receipt, allow_from_non_awaiting=False,
    ):
        verified = desensitization_service.verify_confirmation_id_for_audit(
            context.host,
            document,
            context.user_id,
            confirmation_receipt["confirmation_id"],
            retry_snapshot_id=attempt_id,
        )
        assert verified["confirmation_id"] == confirmation_receipt["confirmation_id"]
        started_audits.append(str(document["id"]))
        await store.update(str(document["id"]), status="running", snapshot_attempt_id=attempt_id)

    monkeypatch.setattr(audit_service, "start_confirmed_document_audit", _fake_start_confirmed_audit)
    monkeypatch.setattr(audit_service, "_preflight_visual_model", lambda *a, **kw: asyncio.sleep(0))

    doc1 = await handlers.upload_document(
        _Request(form={"file": _Upload("raw-1.pdf", _make_pdf_bytes(["Report 1", "Phone: 13812345678"]))}),
        alice,
    )
    doc2 = await handlers.upload_document(
        _Request(form={"file": _Upload("raw-2.pdf", _make_pdf_bytes(["Report 2", "Supplier: 某某汽车零部件有限公司"]))}),
        alice,
    )
    doc_unprepared = await handlers.upload_document(
        _Request(form={"file": _Upload("raw-3.pdf", _make_pdf_bytes(["Report 3", "No desens yet"]))}),
        alice,
    )
    bob_doc = await handlers.upload_document(
        _Request(form={"file": _Upload("bob.pdf", _make_pdf_bytes(["Bob Private Report"]))}),
        bob,
    )

    # Batch audit MUST reject raw un-desensitized document
    reject_raw = await handlers.batch_audit_documents(
        _Request(payload={"ids": [doc_unprepared["id"]], "standard_ids": ["std-rules"]}),
        alice,
    )
    assert reject_raw["succeeded"] == 0
    assert reject_raw["failed"] == 1
    assert reject_raw["items"][0]["error_code"] == "desensitization_required"

    # Batch desensitize doc1 & doc2 (plus bob_doc which must be rejected as not_found for alice)
    b_des = await handlers.batch_desensitize_documents(
        _Request(payload={
            "ids": [doc1["id"], doc2["id"], bob_doc["id"]],
            "standard_ids": ["std-rules"],
            "custom_terms": ["内部代号X9"],
            "force": False,
        }),
        alice,
    )
    assert b_des["succeeded"] == 2
    assert b_des["failed"] == 1
    by_id = {it["id"]: it for it in b_des["items"]}
    assert by_id[bob_doc["id"]]["error_code"] == "not_found"

    d1_after = await _wait_until_not_preparing(alice, doc1["id"])
    d2_after = await _wait_until_not_preparing(alice, doc2["id"])
    assert d1_after["status"] == "awaiting_confirmation"
    assert d2_after["status"] == "awaiting_confirmation"

    # Re-running batch-desensitize with force=False skips awaiting_confirmation docs
    b_des_skip = await handlers.batch_desensitize_documents(
        _Request(payload={"ids": [doc1["id"]], "standard_ids": ["std-rules"], "force": False}),
        alice,
    )
    assert b_des_skip["skipped"] == 1
    assert b_des_skip["items"][0]["skipped"] is True

    # Confirm doc1 with start_audit=False (`确认脱敏（稍后批量审核）`)
    alice.path_params = {"document_id": doc1["id"]}
    m1 = await handlers.get_document_desensitization(_Request(), alice)
    c_only = await handlers.confirm_document_desensitization(
        _Request(payload={
            "attempt_id": m1["attempt_id"],
            "bundle_sha256": m1["bundle_sha256"],
            "confirmed_items": [
                {"item_id": i["item_id"], "desensitized_sha256": i["desensitized_sha256"]}
                for i in m1["items"]
            ],
            "acknowledged_declaration": True,
            "acknowledged_residual_risks": True,
            "start_audit": False,
        }),
        alice,
    )
    assert c_only["audit_started"] is False
    assert c_only["status"] == "pending"
    assert c_only["desensitization_status"] == "confirmed"
    assert started_audits == [], "start_audit=False must not trigger AI audit yet"

    # Batch audit including awaiting_confirmation doc2 WITHOUT declaration must fail for doc2 while starting confirmed doc1!
    alice.path_params = {}
    mixed_no_decl = await handlers.batch_audit_documents(
        _Request(payload={
            "ids": [doc1["id"], doc2["id"]],
            "standard_ids": ["std-rules"],
            "acknowledged_declaration": False,
        }),
        alice,
    )
    assert mixed_no_decl["succeeded"] == 1
    assert mixed_no_decl["failed"] == 1
    m_by_id = {it["id"]: it for it in mixed_no_decl["items"]}
    assert m_by_id[doc1["id"]]["success"] is True
    assert m_by_id[doc2["id"]]["error_code"] == "declaration_required"

    # Inject a synthetic residual warning into doc2's bundle-manifest to verify residual_risks_unacknowledged gate
    store = HostDocumentRepository(alice.host)
    doc2_rec = await store.get(doc2["id"], "alice")
    des_root_2, manifest_2 = desensitization_service._load_active_manifest(alice.host, doc2_rec)
    manifest_2["items"][0]["residual_warnings"] = [{"reason": "疑似项目号", "snippet": "PRJ-99"}]
    desensitization_service._write_json(des_root_2 / "bundle-manifest.json", manifest_2)

    no_res_ack = await handlers.batch_audit_documents(
        _Request(payload={
            "ids": [doc2["id"]],
            "standard_ids": ["std-rules"],
            "acknowledged_declaration": True,
            "acknowledged_residual_risks": False,
        }),
        alice,
    )
    assert no_res_ack["succeeded"] == 0
    assert no_res_ack["items"][0]["error_code"] == "residual_risks_unacknowledged"

    # With both declaration and residual-risks acknowledged, doc2 confirms and enters running audit
    ok_doc2 = await handlers.batch_audit_documents(
        _Request(payload={
            "ids": [doc2["id"]],
            "standard_ids": ["std-rules"],
            "acknowledged_declaration": True,
            "acknowledged_residual_risks": True,
        }),
        alice,
    )
    assert ok_doc2["succeeded"] == 1
    assert ok_doc2["failed"] == 0
    assert started_audits == [doc1["id"], doc2["id"]]


def test_vision_batch_size_image_downscaling_watermark_filter_and_prompt_trimming(tmp_path: Path) -> None:
    # 1. Batch size raised to 8, selective render DPI lowered to 108 / max edge 1280
    assert audit_visual.SELECTIVE_GROUP_SIZE == 8
    assert audit_visual.MATERIAL_IMAGE_GROUP_SIZE == 8
    assert audit_visual.SELECTIVE_RENDER_DPI == 108
    assert audit_visual.MAX_SELECTIVE_LONG_EDGE == 1280

    # 2. Oversized embedded material PNG (>1280px) is downscaled & JPEG-compressed for vision transport
    img = Image.new("RGB", (2400, 1800), color=(210, 220, 230))
    for x in range(100, 600):
        img.putpixel((x, 300), (20, 40, 180))
    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG")
    raw_png = png_buf.getvalue()
    opt_bytes, opt_media_type = audit_visual._optimize_material_image_for_vision(raw_png, "image/png")
    assert opt_media_type == "image/jpeg"
    assert len(opt_bytes) < len(raw_png)
    with Image.open(io.BytesIO(opt_bytes)) as opt_im:
        assert max(opt_im.size) <= 1280

    # 3. Stationary recurring watermark (>=4 pages at identical coords) is ignored, real photo page is kept
    pdf_path = tmp_path / "watermark_report.pdf"
    wm_buf = io.BytesIO()
    wm_im = Image.new("RGB", (180, 90), color=(245, 245, 245))
    wm_im.putpixel((10, 10), (180, 180, 180))
    wm_im.save(wm_buf, format="PNG")
    wm_bytes = wm_buf.getvalue()

    photo_buf = io.BytesIO()
    ph_im = Image.new("RGB", (320, 240), color=(200, 210, 220))
    ph_im.putpixel((40, 40), (220, 30, 30))
    ph_im.save(photo_buf, format="PNG")
    photo_bytes = photo_buf.getvalue()

    doc = pymupdf.open()
    for idx in range(5):
        p = doc.new_page(width=595, height=842)
        p.insert_text((60, 60), f"Page {idx + 1}")
        p.insert_image(pymupdf.Rect(200, 350, 380, 440), stream=wm_bytes)
        if idx == 2:
            p.insert_image(pymupdf.Rect(80, 120, 400, 360), stream=photo_bytes)
    doc.save(str(pdf_path))
    doc.close()

    visual_pages = audit_visual.detect_visual_candidate_pages(pdf_path)
    assert visual_pages == [3], "Stationary 5-page template watermark must not trigger visual LLM calls on text pages"

    # 4. Dynamic visual prompt trims pure-text rules and strips bulky provenance fields
    rules = [
        {"id": "R01", "module": "基本信息", "title": "报告编号与目录页码一致性", "description": "页码不连续"},
        {
            "id": "R22",
            "module": "试验照片",
            "title": "样件照片标识与温湿度曲线图核对",
            "description": "照片编号或曲线异常",
            "source_document_id": "std-123",
            "source_position": "sheet1!A22",
            "source_fields": {"raw": "huge duplicate dict"},
        },
    ]
    selected = audit_project_prompts._select_dynamic_visual_rules(rules, None)
    assert [r["id"] for r in selected] == ["R22"]
    compacted = audit_project_prompts._compact_visual_rule_entry(selected[0])
    assert "source_document_id" not in compacted
    assert "source_fields" not in compacted
    assert compacted["id"] == "R22"


def test_llm_call_and_token_optimizations() -> None:
    import json
    from audit_evidence import EvidenceStore
    import audit_workflow

    # 1. Prompt rule JSON strips duplicate provenance fields while keeping full rule_definition_manifest hash intact
    bloated_rule = {
        "id": "R01",
        "module": "选中文档规则",
        "title": "页码连续完整（来源：AI报告审核规则_final.xlsx；原编号：1）",
        "severity": "C",
        "fail_when": "页码不连续或与总页码不一致",
        "stage": "project",
        "scope": "single",
        "requires": ["text"],
        "check": {"type": "manual", "params": {}},
        "source_document_id": "00000000-0000-0000-0000-000000000001",
        "source_document_name": "AI报告审核规则_final.xlsx",
        "source_rule_id": "1",
        "source_rule_identity": "Sheet1:1",
        "source_position": "Sheet1:3",
        "source_title": "页码连续完整",
        "source_requirement": "",
        "severity_defaulted": False,
        "severity_source": "低",
        "source_sheet_name": "Sheet1",
        "source_original_rule_id": "1",
        "source_sheet_drawing_fingerprint": "f" * 64,
        "source_aliases": [
            {
                "source_document_id": "00000000-0000-0000-0000-000000000001",
                "source_document_name": "AI报告审核规则_final.xlsx",
                "source_sheet_name": "Sheet1",
                "source_rule_id": "1",
                "source_position": "Sheet1:3",
            }
        ],
    }
    rs = SimpleNamespace(
        packs=[{"pack": "selected", "version": "1.0.0", "status": "active"}],
        rules={"R01": bloated_rule},
        ids=["R01"],
        selection_mode="authorized_documents",
    )
    prompt_json = audit_project_prompts._prompt_rule_json(rs)
    full_json = audit_project_prompts._resolved_rule_json(rs)
    assert len(prompt_json) < len(full_json) * 0.45
    assert '"id": "R01"' in prompt_json
    assert "source_aliases" not in prompt_json
    assert "source_sheet_drawing_fingerprint" not in prompt_json
    manifest = audit_project_prompts.rule_definition_manifest(rs, ["R01"])
    assert manifest["source_refs"][0]["source_document_id"] == "00000000-0000-0000-0000-000000000001"

    # 2. 5-column Markdown table with "本项目结果" header parses cleanly without false malformed warnings
    md_5col = (
        "## 项目 3.1 耐热老化\n\n"
        "### 核查依据\n"
        "| 规则号 | 检查项 | 阶段 | 本项目结果 | 依据/限制 |\n"
        "|---|---|---|---|---|\n"
        "| R01 | 页码连续完整 | 项目 | 待复核 | 第3页扫描模糊，需核对页脚原件 |\n"
    )
    norm_md, warns = audit_workflow.normalize_project_rule_table(md_5col, rs, [])
    assert warns == [], f"Unexpected warnings on valid 5-col table: {warns}"
    resps = audit_workflow._extract_rule_responses(norm_md, rs, warns)
    assert resps["R01"]["status"] == "responded"
    assert resps["R01"]["result"] == "待复核"

    # 3. _autofill_pass_rule_report_evidence backfills REVIEW rows and normalizes unreferenced `used` materials
    fake_stage = SimpleNamespace(
        catalog=lambda: {
            "stage_id": "project-review:3.1",
            "exposed_ranges": [
                {
                    "reference_id": "REPORT",
                    "line_start": 1,
                    "line_end": 40,
                    "content_sha256": "a" * 64,
                    "range_sha256": "b" * 64,
                    "source_position": [{"page": 1} for _ in range(40)],
                    "mode": "eager",
                }
            ],
        }
    )
    raw_contract_md = (
        norm_md
        + "\n```audit_contract\n"
        + json.dumps({
            "schema_version": 1,
            "rules": [],
            "materials": [{"reference_id": "M05", "status": "used", "rule_ids": [], "reason": "未实际引用", "evidence": []}],
            "facts": [],
            "facts_reason": "无跨项目事实",
        }, ensure_ascii=False)
        + "\n```"
    )
    repaired_md = audit_workflow._autofill_pass_rule_report_evidence(
        raw_contract_md,
        {"R01": "待复核"},
        fake_stage,
        rule_responses=resps,
        ruleset=rs,
        expected_rule_ids=["R01"],
    )
    repaired_json = json.loads(repaired_md.split("```audit_contract\n", 1)[1].split("\n```", 1)[0])
    assert [r["rule_id"] for r in repaired_json["rules"]] == ["R01"]
    assert repaired_json["rules"][0]["evidence"] == []
    assert repaired_json["materials"][0]["status"] == "not_applicable"

    # 4. Incremental JSON repair prompt uses compact exposure map (strips content_sha256 / duplicate page entries)
    inc_prompt = audit_workflow._build_incremental_json_repair_prompt(
        "audit_contract", ["rule:R01: missing"], repaired_md, fake_stage.catalog(),
    )
    assert inc_prompt is not None
    assert "content_sha256" not in inc_prompt
    assert "range_sha256" not in inc_prompt
    assert inc_prompt.count('{"page":1}') == 1

    # 5. Ledger prefetch skips generic model prefixes shared across >5 rows while matching specific asset IDs
    ledger_lines = [f"[计量设备!A{i}:C{i}] A{i}=DTS-SM-{100 + i} | B{i}=温湿度箱 | C{i}=RTH-10m3" for i in range(1, 10)]
    ledger_pos = [{"line_start": i, "line_end": i, "sheet": "计量设备", "row": i, "cell_range": f"A{i}:C{i}"} for i in range(1, 10)]
    store = EvidenceStore(
        [{"reference_id": "M02", "filename": "ledger.xlsx", "kind": "ledger", "content": "\n".join(ledger_lines), "source_position": ledger_pos}],
        "## Page 1\n使用设备 DTS-SM-102 型号 RTH-10m3",
        1,
    )
    pref = store.prefetch_excel_matches("使用设备 DTS-SM-102 型号 RTH-10m3", ["M02"])
    assert len(pref) == 1
    assert pref[0]["request"]["terms"] == ["DTS-SM-102"]
    slim_ev = audit_workflow._model_evidence(pref)
    assert "DTS-SM-102" in slim_ev[0]["content"]
    assert all("columns" not in loc for loc in slim_ev[0]["locations"])


@pytest.mark.asyncio
async def test_batch_confirm_desensitization_transitions_awaiting_to_confirmed_without_starting_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice = _context(tmp_path, user_id="alice", admin=True)
    await _setup_desensitized_rule_standard(alice, "std-rules")
    monkeypatch.setattr(
        desensitization_service,
        "schedule_document_desensitization_prewarm",
        lambda *_a, **_kw: False,
    )

    started_audits: list[str] = []

    async def _fake_start_confirmed_audit(
        context, store, document, *, attempt_dir, attempt_id, standard_ids, attachment_ids, confirmation_receipt, allow_from_non_awaiting=False,
    ):
        started_audits.append(str(document["id"]))
        await store.update(str(document["id"]), status="running", snapshot_attempt_id=attempt_id)

    monkeypatch.setattr(audit_service, "start_confirmed_document_audit", _fake_start_confirmed_audit)
    monkeypatch.setattr(audit_service, "_preflight_visual_model", lambda *a, **kw: asyncio.sleep(0))

    doc_a = await handlers.upload_document(
        _Request(form={"file": _Upload("a.pdf", _make_pdf_bytes(["报告编号：GDTSQ2602143A01C", "联系电话：13800138000"]))}),
        alice,
    )
    doc_b = await handlers.upload_document(
        _Request(form={"file": _Upload("b.pdf", _make_pdf_bytes(["报告编号：GDTSQ2602143A02C", "联系电话：13900139000"]))}),
        alice,
    )

    # Batch-desensitize both -> awaiting_confirmation
    await handlers.batch_desensitize_documents(
        _Request(payload={"ids": [doc_a["id"], doc_b["id"]], "standard_ids": ["std-rules"]}),
        alice,
    )
    for _ in range(100):
        listed = await handlers.list_documents(_Request(), alice)
        by_id = {d["id"]: d for d in listed["items"]}
        if by_id[doc_a["id"]]["status"] == "awaiting_confirmation" and by_id[doc_b["id"]]["status"] == "awaiting_confirmation":
            break
        await asyncio.sleep(0.25)

    # Without declaration -> fails with declaration_required
    fail_resp = await handlers.batch_confirm_desensitization_documents(
        _Request(payload={"ids": [doc_a["id"], doc_b["id"]], "acknowledged_declaration": False}),
        alice,
    )
    assert fail_resp["confirmed"] == 0
    assert fail_resp["failed"] == 2
    assert all(it["error_code"] == "declaration_required" for it in fail_resp["items"])

    # With declaration -> confirms both to `confirmed` + `pending` WITHOUT starting audit!
    ok_resp = await handlers.batch_confirm_desensitization_documents(
        _Request(payload={"ids": [doc_a["id"], doc_b["id"]], "acknowledged_declaration": True, "acknowledged_residual_risks": True}),
        alice,
    )
    assert ok_resp["confirmed"] == 2
    assert ok_resp["failed"] == 0
    assert started_audits == [], "batch_confirm_desensitization_documents must NEVER start AI audit"

    listed_after = await handlers.list_documents(_Request(), alice)
    after_by_id = {d["id"]: d for d in listed_after["items"]}
    for did in (doc_a["id"], doc_b["id"]):
        assert after_by_id[did]["status"] == "pending"
        assert after_by_id[did]["desensitization_status"] == "confirmed"
        assert after_by_id[did]["has_confirmation_receipt"] is True

    # Calling batch_confirm_desensitization_documents again skips already-confirmed docs idempotently
    skip_resp = await handlers.batch_confirm_desensitization_documents(
        _Request(payload={"ids": [doc_a["id"]], "acknowledged_declaration": True}),
        alice,
    )
    assert skip_resp["skipped"] == 1
    assert skip_resp["failed"] == 0

    # Now batch_audit_documents starts both confirmed docs with 0 extra declaration needed!
    aud_resp = await handlers.batch_audit_documents(
        _Request(payload={"ids": [doc_a["id"], doc_b["id"]], "standard_ids": ["std-rules"]}),
        alice,
    )
    assert aud_resp["succeeded"] == 2
    assert started_audits == [doc_a["id"], doc_b["id"]]


