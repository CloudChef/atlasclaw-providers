# -*- coding: utf-8 -*-
# Copyright 2026 Qianyun, Inc., www.cloudchef.io, All rights reserved.
"""Comprehensive backend integration tests for the Admin Compliance & Operation Audit Center."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pymupdf
import pytest

pytest_plugins = ("core_db_test_support",)
USES_CORE_DB_TEST_SUPPORT = True
from core_db_test_support import LazyCoreDB  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "skills" / "audit-report" / "scripts"))

import admin_audit_service  # noqa: E402
import audit_service  # noqa: E402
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
        ip: str = "192.168.12.88",
    ) -> None:
        self._form = form or {}
        self._payload = payload
        self.query_params = query or {}
        self.headers = {}
        self.client = SimpleNamespace(host=ip)

    async def form(self) -> dict:
        return self._form

    async def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _make_context(
    tmp_path: Path,
    *,
    user_id: str = "alice",
    display_name: str = "",
    admin: bool = False,
    extra_ops: tuple[str, ...] = (),
) -> SimpleNamespace:
    reports = tmp_path / "reports" / "tenant-a" / user_id
    shared = tmp_path / "shared"
    reports.mkdir(parents=True, exist_ok=True)
    shared.mkdir(parents=True, exist_ok=True)
    base_ops = (
        ("@provider_user", "library.manage", "library.tags.manage", "library.access.manage", "audit.trail.view")
        if admin else ("@provider_user",)
    )
    ops = tuple(dict.fromkeys([*base_ops, *extra_ops]))

    async def _list_roles() -> list[dict[str, str]]:
        return [
            {"id": "role-qa", "name": "质量审核员", "scope": "tenant"},
            {"id": "role-lab", "name": "实验室主管", "scope": "tenant"},
        ]

    host = SimpleNamespace(
        data_dir=reports,
        shared_data_dir=shared,
        config={},
        allowed_operations=ops,
        list_roles=_list_roles,
        user=SimpleNamespace(
            user_id=user_id,
            storage_user_id=user_id,
            display_name=display_name or user_id,
            tenant_id="tenant-a",
            is_admin=admin,
            roles=("role-qa",),
            effective_role_ids=("role-qa",),
            allowed_operations=ops,
        ),
    )
    ctx = SimpleNamespace(
        host=host,
        user_id=user_id,
        provider_type="audit-report",
        provider_instance="default",
        path_params={},
        effective_role_ids=("role-qa",),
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
        page.insert_text((60, y), line, fontsize=11, fontname="china-ss")
        y += 24
    raw = doc.tobytes()
    doc.close()
    return raw


RULE_MD = """# 授权审核规则

| 规则ID | 模块 | 检查项 | 不通过条件 | 建议等级 | 取证位置 |
| --- | --- | --- | --- | --- | --- |
| R01 | 基本信息 | 报告编号 | 报告编号缺失或不一致 | A | 封面与页眉 |
"""


async def _is_std_not_compiling(ctx: SimpleNamespace, sid: str) -> bool:
    listing = await handlers.list_standards(_Request(), ctx)
    items = [i for i in listing["items"] if i["id"] == sid]
    return bool(items and items[0]["status"] != "compiling" and items[0]["read_status"] != "reading")


async def _wait_until(predicate, timeout: float = 15.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if await predicate():
            return
        await asyncio.sleep(0.08)
    raise TimeoutError("Timed out waiting for async condition")


def test_admin_audit_permission_gate_blocks_regular_users_and_allows_delegated_role(tmp_path: Path) -> None:
    async def _run() -> None:
        bob = _make_context(tmp_path, user_id="bob", display_name="普通员工", admin=False)
        auditor = _make_context(tmp_path, user_id="auditor1", display_name="合规专员", admin=False, extra_ops=("audit.trail.view",))
        admin = _make_context(tmp_path, user_id="admin", display_name="系统管理员", admin=True)

        bob_access = await handlers.library_access(_Request(), bob)
        assert bob_access["is_admin"] is False
        assert bob_access["operations"]["audit.trail.view"] is False

        auditor_access = await handlers.library_access(_Request(), auditor)
        assert auditor_access["operations"]["audit.trail.view"] is True

        # Every admin endpoint must reject bob with 403 operation_forbidden
        for fn, path_params in [
            (handlers.admin_audit_overview, {}),
            (handlers.admin_list_audit_documents, {}),
            (handlers.admin_list_audit_events, {}),
            (handlers.admin_export_audit_csv, {}),
            (handlers.admin_get_audit_document_detail, {"document_id": "d1"}),
            (handlers.admin_preview_desensitized_pdf, {"document_id": "d1"}),
            (handlers.admin_preview_desensitized_item, {"document_id": "d1", "item_id": "report_main"}),
            (handlers.admin_download_desensitized_item, {"document_id": "d1", "item_id": "report_main"}),
            (handlers.admin_download_desensitized_zip, {"document_id": "d1"}),
            (handlers.admin_preview_audit_report, {"document_id": "d1"}),
            (handlers.admin_download_audit_report, {"document_id": "d1"}),
        ]:
            bob.path_params = path_params
            with pytest.raises(ProviderError) as exc:
                await fn(_Request(), bob)
            assert exc.value.status_code == 403
            assert exc.value.code == "operation_forbidden"

        # Even direct Core ProviderDatabase access to `report_audit` must reject bob's read
        with pytest.raises(PermissionError):
            await bob.host.db.query("report_audit")

        # Both admin and delegated `audit.trail.view` user succeed
        ov_auditor = await handlers.admin_audit_overview(_Request(), auditor)
        ov_admin = await handlers.admin_audit_overview(_Request(), admin)
        assert "summary" in ov_auditor
        assert "summary" in ov_admin

    asyncio.run(_run())


def test_cross_user_lifecycle_desensitized_content_and_post_delete_compliance_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        admin = _make_context(tmp_path, user_id="admin", display_name="管理员王工", admin=True)
        bob = _make_context(tmp_path, user_id="bob", display_name="检测员李四", admin=False)

        # 1. Admin creates & prepares a shared audit_rules standard, confirms desensitization, and grants role-qa access
        std_id = "std-rules-2026"
        sdir = standards_service.standard_dir(admin.host, std_id)
        sdir.mkdir(parents=True, exist_ok=True)
        src_std = sdir / "original.md"
        raw_md = RULE_MD.encode("utf-8")
        src_std.write_bytes(raw_md)
        await standards_service.create_standard(
            admin.host,
            standard_id=std_id,
            file_name="审核规范_2026.md",
            file_path=src_std,
            extension=".md",
            size=len(raw_md),
            sha256=hashlib.sha256(raw_md).hexdigest(),
            pages=None,
            uploader=admin.user_id,
            material_type="audit_rules",
        )
        await standards_service.prepare_standard(admin.host, std_id)
        admin.path_params = {"standard_id": std_id}
        await handlers.confirm_standard_desensitization(_Request(payload={"acknowledged_residual_risks": True}), admin)
        await handlers.batch_standard_access(
            _Request(payload={"ids": [std_id], "role_ids": ["role-qa"]}), admin,
        )

        # 2. Bob uploads a report containing sensitive client info + uploads/deletes attachment
        secret_client = "极密客户华东汽车集团股份有限公司"
        pdf_bytes = _make_pdf_bytes([
            "检测报告编号：GDTSQ-2026-9901",
            f"委托单位：{secret_client}",
            "检测项目：低温存储试验 -40℃ 48h",
            "检测结论：符合技术要求",
        ])
        doc_dto = await handlers.upload_document(
            _Request(form={"file": _Upload("低温试验报告_9901.pdf", pdf_bytes)}, ip="192.168.12.66"), bob,
        )
        doc_id = doc_dto["id"]
        bob_store = HostDocumentRepository(bob.host)
        raw_doc = await bob_store.get(doc_id, "bob")
        raw_original_path = Path(raw_doc["file_path"])
        assert raw_original_path.is_file()

        # Bob uploads two attachments and deletes one
        bob.path_params = {"document_id": doc_id}
        att1 = await handlers.upload_attachment(
            _Request(form={"file": _Upload("补充说明.txt", f"联系人：张经理 13812345678\n委托单位：{secret_client}\n样品编号：S-9901".encode("utf-8"))}),
            bob,
        )
        att2 = await handlers.upload_attachment(
            _Request(form={"file": _Upload("临时草稿.txt", b"temp draft")}),
            bob,
        )
        bob.path_params = {"document_id": doc_id, "attachment_id": att2["id"]}
        await handlers.delete_attachment(_Request(), bob)

        # Bob selects the shared standard in material draft and prepares desensitization
        bob.path_params = {"document_id": doc_id}
        draft = await handlers.create_or_load_material_draft(_Request(), bob)
        patched = await handlers.update_material_draft(
            _Request(payload={
                "draft_id": draft["draft_id"],
                "revision": draft["revision"],
                "add_ids": [std_id],
            }),
            bob,
        )
        await handlers.prepare_document_desensitization(
            _Request(payload={
                "draft_id": draft["draft_id"],
                "revision": patched["revision"],
                "attachment_ids": [att1["id"]],
                "sync": True,
            }),
            bob,
        )

        # Bob reviews all active items & confirms desensitization
        manifest_resp = await handlers.get_document_desensitization(_Request(), bob)
        for it in manifest_resp["items"]:
            if not it.get("excluded") and not it.get("reviewed"):
                bob.path_params = {"document_id": doc_id, "item_id": it["item_id"]}
                await handlers.patch_document_desensitization_item(_Request(payload={"reviewed": True}), bob)

        async def _noop_preflight(*_args, **_kwargs):
            return None

        async def _fake_launch(context, store, cur_doc, **kwargs):
            attempt_id = kwargs.get("attempt_id") or cur_doc.get("snapshot_attempt_id") or "run-001"
            run_dir = kwargs.get("attempt_dir") or (Path(cur_doc["file_path"]).parent / "runs" / str(attempt_id))
            run_dir.mkdir(parents=True, exist_ok=True)
            html_path = run_dir / "audit-report.html"
            docx_path = run_dir / "audit-report.docx"
            html_path.write_text("<html><body><h1>审核结论：不通过</h1><p>发现 2 项问题</p></body></html>", encoding="utf-8")
            docx_path.write_bytes(b"PK\x03\x04fake-docx-report")
            (run_dir / "verification.json").write_text(
                json.dumps({
                    "verdict": "不通过",
                    "findings": [{"id": "F-R01-0001", "rule": "R01", "grade": "A"}, {"id": "F-R01-0002", "rule": "R01", "grade": "B"}],
                    "review_findings": [],
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            receipt = kwargs.get("confirmation_receipt") or {}
            updated = await store.update(
                cur_doc["id"],
                status="completed",
                progress=100,
                findings_total=2,
                findings_review=0,
                grade_summary={"A": 1, "B": 1, "C": 0},
                desensitized_path=str(receipt.get("report_desensitized_path") or ""),
                report_path=str(html_path),
                report_generated_at="2026-12-16T04:00:00Z",
                snapshot_attempt_id=str(attempt_id),
            )
            await admin_audit_service.record_event(
                context,
                category="audit",
                action="audit.completed",
                target_type="document",
                target_id=cur_doc["id"],
                target_name=cur_doc["file_name"],
                document_id=cur_doc["id"],
                summary="文档审核完成：不通过（共 2 项问题）",
                details={"verdict": "不通过", "findings_total": 2},
                document_snapshot=updated,
            )
            return updated

        monkeypatch.setattr(audit_service, "_preflight_visual_model", _noop_preflight)
        monkeypatch.setattr(audit_service, "start_confirmed_document_audit", _fake_launch)

        bob.path_params = {"document_id": doc_id}
        await handlers.confirm_document_desensitization(
            _Request(
                payload={
                    "bundle_sha256": manifest_resp["bundle_sha256"],
                    "acknowledged_declaration": True,
                    "acknowledged_residual_risks": True,
                },
                ip="192.168.12.66",
            ),
            bob,
        )

        # 3. Verify Admin sees Bob's live document in ledger with full submission, desensitization & audit details
        docs_live = await handlers.admin_list_audit_documents(_Request(query={"owner": "检测员李四"}), admin)
        assert docs_live["total"] == 1
        live_row = docs_live["items"][0]
        assert live_row["document_id"] == doc_id
        assert live_row["owner_name"] == "检测员李四"
        assert live_row["deleted"] is False
        assert live_row["desensitized"] is True
        assert live_row["desensitization_status"] == "confirmed"
        assert live_row["confirmed_by"] == "检测员李四"
        assert live_row["redaction_count"] >= 1
        assert live_row["audit_status"] == "completed"
        assert live_row["verdict"] == "不通过"
        assert live_row["findings_total"] == 2
        assert live_row["grade_summary"] == {"A": 1, "B": 1, "C": 0}
        assert live_row["has_desensitized_pdf"] is True

        admin.path_params = {"document_id": doc_id}
        live_detail = await handlers.admin_get_audit_document_detail(_Request(), admin)
        assert live_detail["document"]["urls"]["desensitized_pdf"]
        live_pdf_resp = await handlers.admin_preview_desensitized_pdf(_Request(), admin)
        assert live_pdf_resp.status_code == 200
        live_att_item = next(i for i in live_detail["desensitized_items"] if i["category"] == "attachment")
        admin.path_params = {"document_id": doc_id, "item_id": live_att_item["item_id"]}
        live_att_resp = await handlers.admin_preview_desensitized_item(_Request(), admin)
        assert live_att_resp.status_code == 200
        live_att_raw = live_att_resp.body.decode("utf-8")
        assert secret_client not in live_att_raw
        assert "13812345678" not in live_att_raw
        live_att_json = json.loads(live_att_raw)
        assert all("before" not in d for d in (live_att_json.get("diff_preview") or []))

        # 4. Now Bob DELETES his own document!
        bob.path_params = {"document_id": doc_id}
        del_res = await handlers.delete_document(_Request(ip="192.168.12.66"), bob)
        assert del_res["deleted"] is True
        # Raw un-desensitized original file MUST be physically destroyed!
        assert not raw_original_path.exists()
        assert not raw_original_path.parent.exists()

        # Verify compliance archive is a SINGLE compressed `<doc_id>.zip` and ZERO json/jsonl files exist in `_admin_audit/`!
        audit_fs_dir = tmp_path / "reports" / "tenant-a" / "_admin_audit"
        expected_zip = audit_fs_dir / "archive" / f"{doc_id}.zip"
        assert expected_zip.is_file(), "Deleted document must be archived as a single compressed .zip file"
        assert not (audit_fs_dir / "archive" / doc_id).exists(), "Unpacked directory must not exist"
        assert list(audit_fs_dir.rglob("*.json")) == [], "Zero .json files allowed under _admin_audit"
        assert list(audit_fs_dir.rglob("*.jsonl")) == [], "Zero .jsonl files allowed under _admin_audit"
        with zipfile.ZipFile(expected_zip, "r") as arch_zf:
            infos = arch_zf.infolist()
            assert any(info.compress_type == zipfile.ZIP_DEFLATED for info in infos)
            assert not any("original" in info.filename for info in infos)

        # Verify all audit records & deleted_doc snapshot are persisted in the `report_audit` SQL table
        db_audit = await admin.host.db.query("report_audit", page=1, page_size=200)
        assert db_audit["total"] >= 8
        assert any(r["record_type"] == "deleted_doc" and r["document_id"] == doc_id for r in db_audit["items"])

        # 5. Admin STILL sees Bob's deleted document in the audit ledger and can inspect desensitized content & reports!
        docs_after_del = await handlers.admin_list_audit_documents(_Request(query={"lifecycle": "deleted"}), admin)
        assert docs_after_del["total"] == 1
        del_row = docs_after_del["items"][0]
        assert del_row["document_id"] == doc_id
        assert del_row["deleted"] is True
        assert del_row["deleted_by"] == "检测员李四"
        assert del_row["has_desensitized_pdf"] is True
        assert del_row["has_report_html"] is True
        assert del_row["has_report_docx"] is True

        admin.path_params = {"document_id": doc_id}
        detail = await handlers.admin_get_audit_document_detail(_Request(), admin)
        assert detail["document"]["deleted"] is True
        avail_items = [i for i in detail["desensitized_items"] if i["available"]]
        assert len(avail_items) >= 2
        # Ensure raw source_path is NEVER exposed in detail payload
        assert "source_path" not in json.dumps(detail, ensure_ascii=False)

        # Verify desensitized PDF preview AND page PNG preview work directly from `<doc_id>.zip`
        pdf_resp = await handlers.admin_preview_desensitized_pdf(_Request(), admin)
        assert pdf_resp.status_code == 200
        with pymupdf.open(stream=pdf_resp.body, filetype="pdf") as pdoc:
            extracted_pdf_text = "\n".join(page.get_text("text") for page in pdoc)
        assert secret_client not in extracted_pdf_text

        admin.path_params = {"document_id": doc_id, "item_id": "report_main"}
        png_prev_resp = await handlers.admin_preview_desensitized_item(_Request(query={"page": "1"}), admin)
        assert png_prev_resp.status_code == 200
        assert png_prev_resp.media_type == "image/png"
        assert png_prev_resp.body.startswith(b"\x89PNG")

        # Verify attachment text preview works and secret client + phone were redacted
        att_item = next(i for i in avail_items if i["category"] == "attachment")
        admin.path_params = {"document_id": doc_id, "item_id": att_item["item_id"]}
        att_prev_resp = await handlers.admin_preview_desensitized_item(_Request(), admin)
        assert att_prev_resp.status_code == 200
        att_prev = json.loads(att_prev_resp.body.decode("utf-8"))
        assert secret_client not in att_prev.get("content", "")
        assert "13812345678" not in att_prev.get("content", "")

        # Verify desensitized ZIP download & HTML/DOCX report downloads all succeed post-delete
        admin.path_params = {"document_id": doc_id}
        zip_resp = await handlers.admin_download_desensitized_zip(_Request(), admin)
        assert zip_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_resp.body)) as zf:
            names = zf.namelist()
            assert "confirmation-receipt.json" in names
            assert any(n.startswith("01_主报告/") for n in names)

        rep_html_resp = await handlers.admin_preview_audit_report(_Request(), admin)
        assert rep_html_resp.status_code == 200
        assert "审核结论：不通过" in rep_html_resp.body.decode("utf-8")

        rep_docx_resp = await handlers.admin_download_audit_report(_Request(), admin)
        assert rep_docx_resp.status_code == 200
        assert rep_docx_resp.body.startswith(b"PK\x03\x04")

        # Verify full chronological event timeline for this document
        action_codes = [e["action"] for e in detail["events"]]
        for expected_action in (
            "document.upload",
            "attachment.upload",
            "attachment.delete",
            "document.materials_update",
            "desensitization.prepare",
            "desensitization.confirm",
            "audit.completed",
            "document.delete",
        ):
            assert expected_action in action_codes, f"Missing {expected_action} in {action_codes}"

    asyncio.run(_run())


def test_library_update_authorization_deletion_events_filters_backfill_and_csv_export(tmp_path: Path) -> None:
    async def _run() -> None:
        admin = _make_context(tmp_path, user_id="admin", display_name="管理员", admin=True)

        # 1. Create a pre-existing "historical" document in DB without calling handlers.upload_document
        hist_store = HostDocumentRepository(admin.host)
        hist_dir = tmp_path / "reports" / "tenant-a" / "admin" / "documents" / "hist001"
        hist_dir.mkdir(parents=True, exist_ok=True)
        hist_pdf = hist_dir / "original.pdf"
        hist_pdf.write_bytes(_make_pdf_bytes(["历史报告"]))
        await hist_store.create({
            "id": "hist001",
            "file_name": "历史存量报告_2025.pdf",
            "file_path": str(hist_pdf),
            "extension": ".pdf",
            "size": hist_pdf.stat().st_size,
            "sha256": "abc123",
            "status": "completed",
            "progress": 100,
            "findings_total": 0,
            "findings_review": 0,
            "created_at": "2025-11-20T08:00:00Z",
            "updated_at": "2025-11-20T08:15:00Z",
            "report_generated_at": "2025-11-20T08:15:00Z",
        })

        # First overview call triggers historical backfill; second call must NOT duplicate backfilled events
        ov1 = await handlers.admin_audit_overview(_Request(), admin)
        ov2 = await handlers.admin_audit_overview(_Request(), admin)
        assert ov1["summary"]["total_documents"] == 1
        assert ov2["summary"]["total_events"] == ov1["summary"]["total_events"]

        # 2. Tag create / rename / delete, standard upload / update / role authorization / delete
        tag = await handlers.create_tag(_Request(payload={"name": "环境可靠性"}), admin)
        admin.path_params = {"tag_id": tag["id"]}
        await handlers.update_tag(_Request(payload={"name": "车载环境可靠性"}), admin)

        std = await handlers.upload_standard(
            _Request(form={
                "file": _Upload("QC-T-2026标准.txt", b"Standard clauses 1..5"),
                "material_type": "reference",
            }),
            admin,
        )
        sid = std["id"]
        # Wait for reference standard background preparation so it is deletable (not `compiling`)
        await _wait_until(lambda: _is_std_not_compiling(admin, sid))
        await handlers.batch_standard_metadata(
            _Request(payload={"ids": [sid], "material_type": "test_standard", "tag_names": ["车载环境可靠性"]}),
            admin,
        )
        await handlers.batch_standard_access(
            _Request(payload={"ids": [sid], "role_ids": ["role-qa", "role-lab"]}),
            admin,
        )
        await _wait_until(lambda: _is_std_not_compiling(admin, sid))
        del_std_res = await handlers.batch_delete_standards(_Request(payload={"ids": [sid]}), admin)
        assert del_std_res["succeeded"] == 1
        admin.path_params = {"tag_id": tag["id"]}
        await handlers.delete_tag(_Request(), admin)

        # 3. Filter events by category="authorization" and verify resolved role names
        auth_events = await handlers.admin_list_audit_events(_Request(query={"category": "authorization"}), admin)
        assert auth_events["total"] >= 1
        access_ev = next(e for e in auth_events["items"] if e["action"] == "standard.access_update")
        assert "质量审核员" in access_ev["summary"]
        assert "实验室主管" in access_ev["summary"]

        # Filter by category="update" & "deletion"
        upd_events = await handlers.admin_list_audit_events(_Request(query={"category": "update"}), admin)
        assert any(e["action"] in {"standard.update", "tag.rename"} for e in upd_events["items"])

        del_events = await handlers.admin_list_audit_events(_Request(query={"category": "deletion"}), admin)
        assert any(e["action"] == "standard.delete" for e in del_events["items"])
        assert any(e["action"] == "tag.delete" for e in del_events["items"])

        # 4. CSV exports (documents & events) return UTF-8-BOM CSV and log `admin.export_csv`
        doc_csv_resp = await handlers.admin_export_audit_csv(_Request(query={"kind": "documents"}), admin)
        assert doc_csv_resp.status_code == 200
        doc_csv_text = doc_csv_resp.body.decode("utf-8-sig")
        doc_rows = list(csv.reader(io.StringIO(doc_csv_text)))
        assert doc_rows[0][0] == "文档ID"
        assert any("历史存量报告_2025.pdf" in r for r in doc_rows[1:])

        ev_csv_resp = await handlers.admin_export_audit_csv(_Request(query={"kind": "events"}), admin)
        assert ev_csv_resp.status_code == 200
        ev_csv_text = ev_csv_resp.body.decode("utf-8-sig")
        ev_rows = list(csv.reader(io.StringIO(ev_csv_text)))
        assert ev_rows[0][0] == "事件ID"
        assert len(ev_rows) >= 6

    asyncio.run(_run())


def test_legacy_disk_json_and_unpacked_archive_migrate_to_report_audit_table_and_zip(tmp_path: Path) -> None:
    async def _run() -> None:
        admin = _make_context(tmp_path, user_id="admin", display_name="管理员", admin=True)
        base = tmp_path / "reports" / "tenant-a" / "_admin_audit"
        old_arch = base / "archive" / "old_doc_01"
        (old_arch / "desensitization" / "items").mkdir(parents=True, exist_ok=True)
        pdf_bytes = _make_pdf_bytes(["已脱敏归档报告"])
        (old_arch / "desensitized.pdf").write_bytes(pdf_bytes)
        (old_arch / "desensitization" / "items" / "report_main.pdf").write_bytes(pdf_bytes)
        (old_arch / "desensitization" / "bundle-manifest.json").write_text(
            json.dumps({
                "items": [{
                    "item_id": "report_main",
                    "category": "report",
                    "file_name": "旧版归档.pdf",
                    "extension": ".pdf",
                    "desensitized_path": str(old_arch / "desensitization" / "items" / "report_main.pdf"),
                }],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        (base / "events.jsonl").write_text(
            json.dumps({
                "event_id": "legacy_ev_001",
                "timestamp": "2026-12-15T10:00:00Z",
                "actor_id": "admin",
                "actor_name": "管理员",
                "category": "deletion",
                "action": "document.delete",
                "target_type": "document",
                "target_id": "old_doc_01",
                "target_name": "旧版归档.pdf",
                "document_id": "old_doc_01",
                "status": "success",
                "summary": "删除待审文档「旧版归档.pdf」",
                "details": {},
            }, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (base / "ledger.json").write_text(
            json.dumps({
                "old_doc_01": {
                    "document_id": "old_doc_01",
                    "file_name": "旧版归档.pdf",
                    "owner_id": "admin",
                    "owner_name": "管理员",
                    "submitted_at": "2026-12-15T09:00:00Z",
                    "deleted": True,
                    "deleted_at": "2026-12-15T10:00:00Z",
                    "deleted_by": "管理员",
                    "desensitized": True,
                    "desensitization_status": "confirmed",
                    "has_desensitized_pdf": True,
                    "has_desensitized_bundle": True,
                },
            }, ensure_ascii=False),
            encoding="utf-8",
        )

        ov = await handlers.admin_audit_overview(_Request(), admin)
        assert ov["summary"]["deleted_documents"] == 1
        assert not (base / "events.jsonl").exists()
        assert not (base / "ledger.json").exists()
        assert not old_arch.exists()
        assert (base / "archive" / "old_doc_01.zip").is_file()

        admin.path_params = {"document_id": "old_doc_01"}
        resp = await handlers.admin_preview_desensitized_pdf(_Request(), admin)
        assert resp.status_code == 200
        assert resp.body == pdf_bytes

    asyncio.run(_run())


def test_concurrent_admin_audit_queries_coalesce_via_singleflight_and_invalidate_on_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _run() -> None:
        admin = _make_context(tmp_path, user_id="admin", display_name="管理员", admin=True)
        bob = _make_context(tmp_path, user_id="bob", display_name="张三", admin=False)

        await handlers.upload_document(
            _Request(form={"file": _Upload("并发测试报告.pdf", _make_pdf_bytes(["并发审计测试"]))}),
            bob,
        )

        orig_uncached = admin_audit_service._sync_tenant_audit_state_uncached
        call_count = 0

        async def _counted_uncached(ctx):
            nonlocal call_count
            call_count += 1
            await asyncio.sleep(0.03)
            return await orig_uncached(ctx)

        monkeypatch.setattr(admin_audit_service, "_sync_tenant_audit_state_uncached", _counted_uncached)
        admin_audit_service.invalidate_tenant_audit_cache(admin.host)

        ov, docs, evs = await asyncio.gather(
            handlers.admin_audit_overview(_Request(), admin),
            handlers.admin_list_audit_documents(_Request(), admin),
            handlers.admin_list_audit_events(_Request(), admin),
        )
        assert call_count == 1, f"Expected 3 concurrent endpoints to coalesce into 1 sync call, got {call_count}"
        assert ov["summary"]["total_documents"] == 1
        assert docs["total"] == 1
        assert evs["total"] >= 1

        # Subsequent call within TTL hits warm cache (still 1 uncached execution)
        ev2 = await handlers.admin_list_audit_events(_Request(), admin)
        assert ev2["total"] == evs["total"]
        assert call_count == 1

        # Any new audit event immediately invalidates the tenant cache across users
        await handlers.create_tag(_Request(payload={"name": "新标签"}), admin)
        ev3 = await handlers.admin_list_audit_events(_Request(), admin)
        assert ev3["total"] == evs["total"] + 1
        assert call_count == 2

    asyncio.run(_run())


def test_admin_audit_aggregates_per_document_model_call_counts_and_exports_csv(tmp_path: Path) -> None:
    async def _run() -> None:
        admin = _make_context(tmp_path, user_id="admin", display_name="管理员", admin=True)
        uploaded = await handlers.upload_document(
            _Request(form={"file": _Upload("模型调用统计测试.pdf", _make_pdf_bytes(["模型调用统计"]))}),
            admin,
        )
        doc_id = uploaded["id"]
        store = HostDocumentRepository(admin.host)
        doc = await store.get(doc_id, "admin")
        doc_dir = admin_audit_service.resolve_owned_document_dir(admin.host, doc, doc_id)
        run_dir = doc_dir / "runs" / "att-001"
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "model-requests.json").write_text(
            json.dumps({
                "requests": [
                    {"kind": "visual", "started_at": "2026-12-22T00:00:00Z", "completed_at": "2026-12-22T00:00:15Z"},
                    {"kind": "text", "started_at": "2026-12-22T00:00:16Z", "completed_at": "2026-12-22T00:01:00Z"},
                    {"kind": "text", "started_at": "2026-12-22T00:01:01Z", "completed_at": "2026-12-22T00:01:40Z"},
                ]
            }),
            encoding="utf-8",
        )
        (run_dir / "verification.json").write_text(
            json.dumps({"verdict": "不通过", "findings": [{"id": "F-1"}]}),
            encoding="utf-8",
        )
        await store.update(doc_id, status="completed", snapshot_attempt_id="att-001", findings_total=1)
        admin_audit_service.invalidate_tenant_audit_cache(admin.host)

        ov = await handlers.admin_audit_overview(_Request(), admin)
        assert ov["summary"]["model_calls_total"] == 3
        assert ov["summary"]["model_calls_text"] == 2
        assert ov["summary"]["model_calls_visual"] == 1

        docs = await handlers.admin_list_audit_documents(_Request(), admin)
        row = next(it for it in docs["items"] if it["document_id"] == doc_id)
        assert row["model_calls_total"] == 3
        assert row["model_calls_text"] == 2
        assert row["model_calls_visual"] == 1

        csv_bytes, _ = await admin_audit_service.export_audit_csv(admin, _Request(), kind="documents")
        parsed = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
        csv_row = next(r for r in parsed if r["文档ID"] == doc_id)
        assert csv_row["模型调用总次数"] == "3"
        assert csv_row["文本调用次数"] == "2"
        assert csv_row["图像调用次数"] == "1"

    asyncio.run(_run())


